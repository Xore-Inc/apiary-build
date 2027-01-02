#!/usr/bin/env python3
"""platform.json: what the platform has to know about one module repository.

  build   derive it from the repository's stack files, plus platform.extra.json
  check   validate files and refuse a port, subnet, stack or config name used twice

A module repository commits the result of `build --repo NAME --write` and its CI runs
`build --repo NAME`, which fails when the file is out of date. APIARY keeps a copy of every
module's file, pinned by commit and hash, and runs `check` over all of them together with its
own. platform.extra.json holds what a stack file cannot say, such as Filebeat entries. A
repository with its own generator writes the same keys; other keys are allowed and not checked.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

LISTS = ("stacks", "ports", "subnets", "images")
REQUIRED = {
    "stacks": {"name", "path"},
    "ports": {"stack", "node", "port", "proto"},
    "subnets": {"stack", "network", "cidr"},
    "images": {"name", "digest", "stacks"},
}


def stack_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], check=True, capture_output=True, text=True).stdout
    # templates, rendered examples and test fixtures are never deployed.
    return sorted(
        p
        for p in out.splitlines()
        if re.search(r"(^|/)stack\.ya?ml$", p)
        and not re.search(r"/(generated|fixtures?|_?template)/", p)
    )


ALL_OF = " & "


def node(constraints: list[str]) -> str:
    """Where a service runs: a host name, a label such as `sensor=true`, or "" for anywhere.

    Several rules that name no single host are joined, in an order of their own: a service has to
    meet all of them, and the last one alone would not say that.
    """
    hosts, rest = set(), set()
    for rule in constraints:
        m = re.fullmatch(r"\s*(\S+?)\s*(==|!=)\s*(.*?)\s*", rule)
        left, sign, right = m.groups() if m else (rule.strip(), "==", "")
        if (left, sign) == ("node.hostname", "=="):
            hosts.add(right)
        else:
            name = left.removeprefix("node.labels.")
            rest.add(f"{name}{'=' if sign == '==' else '!='}{right}")
    return hosts.pop() if len(hosts) == 1 else ALL_OF.join(sorted(hosts | rest))


def placement(where: str, nodes: dict[str, list[str]]) -> tuple[set[str] | None, str]:
    """(the hosts it can only be on, what is not known about them).

    A part with "=" is a rule, and only `nodes` says which hosts meet it; any other part is a
    host name. One known part is a limit even when another is unknown. None means no limit.
    """
    limit: set[str] | None = None
    unknown = []
    for part in where.split(ALL_OF) if where else []:
        if "=" in part and not nodes.get(part):
            unknown.append(part)
            continue
        here = set(nodes[part]) if "=" in part else {part}
        limit = here if limit is None else limit & here
    if not where:
        return None, "a service without placement can be on any host"
    if limit is not None and not limit:
        return None, f"no host meets {where!r}"
    return limit, f"no hosts are known for {', '.join(map(repr, unknown))}" if unknown else ""


def same_host(one: str, other: str, nodes: dict[str, list[str]]) -> str | None:
    """Why two services could get the same host; None only if that is ruled out."""
    (a, why_a), (b, why_b) = placement(one, nodes), placement(other, nodes)
    if a is not None and b is not None and not a & b:
        return None
    if reasons := [why for why in dict.fromkeys((why_a, why_b)) if why]:
        return f"could be the same host: {'; '.join(reasons)}"
    return f"both on {', '.join(sorted((a or set()) & (b or set())))}"


def derive(repo: str, root: Path = Path(".")) -> dict:
    doc: dict = {"schema": 1, "repo": repo, **{k: [] for k in LISTS}, "configs": {}}
    images: dict[str, set[str]] = {}
    for path in stack_files():
        stack = yaml.safe_load((root / path).read_text())
        folder = re.search(r"(?:^|/)stacks/([^/]+)/stack\.ya?ml$", path)
        name = stack.get("x-apiary-stack") or (folder and folder[1])
        if not name:
            sys.exit(f"{path}: add `x-apiary-stack: <stack name>`, the folder doesn't give it")
        doc["stacks"].append({"name": name, "path": path})
        for service, spec in (stack.get("services") or {}).items():
            if spec.get("image"):
                images.setdefault(spec["image"], set()).add(name)
            deploy = spec.get("deploy") or {}
            placed = node((deploy.get("placement") or {}).get("constraints") or [])
            for port in spec.get("ports") or []:
                if not isinstance(port, dict):
                    sys.exit(f"{path}: {service}: write ports in the long form")
                if not re.fullmatch(r"\d+", str(port["published"])):
                    sys.exit(f"{path}: {service}: port {port['published']} is not a number")
                # Without `mode: host` the swarm opens the port on every node.
                where = placed if port.get("mode") == "host" else ""
                doc["ports"].append(
                    {
                        "stack": name,
                        "node": where,
                        "port": int(port["published"]),
                        "proto": port.get("protocol", "tcp"),
                    }
                )
        for network, spec in (stack.get("networks") or {}).items():
            for pool in ((spec or {}).get("ipam") or {}).get("config") or []:
                doc["subnets"].append({"stack": name, "network": network, "cidr": pool["subnet"]})
        for config, spec in (stack.get("configs") or {}).items():
            file = (spec or {}).get("x-apiary-file")
            if file:
                body = (root / path).parent.joinpath(file).read_bytes()
                full = (spec or {}).get("name") or f"{name}_{config}"
                doc["configs"][full] = hashlib.sha256(body).hexdigest()
    for ref, stacks in sorted(images.items()):
        name, _, digest = ref.partition("@")
        doc["images"].append({"name": name, "digest": digest, "stacks": sorted(stacks)})
    extra = root / "platform.extra.json"
    if extra.is_file():
        added = json.loads(extra.read_text())
        if clash := set(added) & {
            "schema",
            "repo",
            "stacks",
            "ports",
            "subnets",
            "images",
            "configs",
        }:
            sys.exit(f"platform.extra.json: {sorted(clash)} come from the stack files")
        doc.update(added)
    return doc


def problems(docs: list[dict], nodes: dict[str, list[str]] | None = None) -> list[str]:
    out = []
    seen: dict[tuple, str] = {}
    nets: list[tuple] = []
    ports: list[tuple] = []

    def once(kind: str, key: object, who: str) -> None:
        other = seen.setdefault((kind, key), who)
        if other != who:
            out.append(f"{kind} {key} is used by {other} and {who}")

    for doc in docs:
        repo = doc.get("repo", "?")
        if doc.get("schema") != 1:
            out.append(f"{repo}: schema {doc.get('schema')!r} is not 1")
            continue
        for key, fields in REQUIRED.items():
            for row in doc.get(key) or []:
                if not fields <= set(row):
                    out.append(f"{repo}: {key}: {row} lacks {sorted(fields - set(row))}")
        if out:
            continue
        stacks = set()
        for row in doc["stacks"]:
            once("stack", row["name"], f"{repo}:{row['path']}")
            stacks.add(row["name"])
        for row in doc["ports"]:
            key, who = f"{row['port']}/{row['proto']}", f"{repo}:{row['stack']}"
            for other, owner, there in ports:
                if (
                    other == key
                    and owner != who
                    and (why := same_host(there, row["node"], nodes or {}))
                ):
                    out.append(f"host port {key} is used by {owner} and {who} ({why})")
            ports.append((key, who, row["node"]))
            if row.get("public_port"):
                public = f"{row['public_port']}/{row.get('public_proto', row['proto'])}"
                once("public port", public, who)
        for name in doc.get("configs") or {}:
            once("config", name, repo)
        for key in ("ports", "subnets"):
            for row in doc[key]:
                if row["stack"] not in stacks:
                    out.append(f"{repo}: {key}: no stack {row['stack']!r} in this repository")
        for row in doc["subnets"]:
            net = ipaddress.ip_network(row["cidr"])
            who = f"{repo}:{row['stack']}/{row['network']}"
            for other, owner in nets:
                if net.version == other.version and net.overlaps(other):
                    out.append(f"subnet {net} of {who} overlaps {other} of {owner}")
            nets.append((net, who))
        for row in doc["images"]:
            if not row["digest"].startswith("sha256:"):
                out.append(f"{repo}: {row['name']} is not pinned by digest")
    return out


def report(found: list[str]) -> int:
    for line in found:
        print(f"::error::{line}")
    return 1 if found else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build")
    p.add_argument("--repo", required=True)
    p.add_argument("--write", action="store_true")
    p = sub.add_parser("check")
    p.add_argument("files", nargs="+")
    p.add_argument("--nodes", help='JSON: {"sensor=true": ["host", ...]}, what a node means')
    args = parser.parse_args()
    if args.command == "check":
        nodes = json.loads(Path(args.nodes).read_text()) if args.nodes else None
        return report(problems([json.loads(Path(f).read_text()) for f in args.files], nodes))
    doc = derive(args.repo)
    if report(problems([doc])):
        return 1
    text = json.dumps(doc, indent=1, sort_keys=True) + "\n"
    target = Path("platform.json")
    if args.write:
        target.write_text(text)
    elif not target.is_file() or target.read_text() != text:
        return report(["platform.json is out of date: run platform_file.py build --write"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
