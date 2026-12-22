#!/usr/bin/env python3
"""Derived base images: listing, upstream check and rebuild plan.

base-images/images.yml names one derived image per directory under
base-images/. Each is the upstream image pinned in its Dockerfile plus the
package fixes its distribution already ships, published as
ghcr.io/xore-inc/base-<name>:<tag>. base-images.yml drives this script:

  matrix                  JSON list of the definitions (the build matrix)
  bump-upstream DIR SHA   re-pin DIR's FROM line to upstream@SHA
  plan                    decide which definitions to rebuild (JSON list for
                          the build matrix, reasons on stderr)
  definition-hash DIR     sha256 of DIR's Dockerfile (stamped on each build as
                          the apiary.base-image.definition label)

The repositories that use these images re-pin themselves: `images.py base`
points every pin at the digest its tag has now.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "base-images" / "images.yml"
REGISTRY = "ghcr.io/xore-inc"

FROM_RE = re.compile(r"^(FROM\s+(?:--platform=\S+\s+)?)(\S+)", re.M)


def load() -> list[dict]:
    rows = yaml.safe_load(MANIFEST.read_text())["images"]
    for row in rows:
        row["tag"] = str(row["tag"])
        row["image"] = f"{REGISTRY}/base-{row['name']}"
        row["dockerfile"] = f"base-images/{row['dir']}/Dockerfile"
    return rows


def by_dir(rows: list[dict], d: str) -> dict:
    for row in rows:
        if row["dir"] == d:
            return row
    sys.exit(f"base-images: no definition {d!r} in {MANIFEST.relative_to(REPO_ROOT)}")


def pinned_from(row: dict) -> str:
    text = (REPO_ROOT / row["dockerfile"]).read_text()
    m = FROM_RE.search(text)
    if not m:
        sys.exit(f"base-images: {row['dockerfile']} has no FROM line")
    return m.group(2)


def resolve_digest(ref: str) -> str:
    """Current manifest-list digest of ref, as `docker pull ref` would get it."""
    out = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref, "--format", "{{json .Manifest}}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)["digest"]


def definition_hash(row: dict) -> str:
    import hashlib

    return hashlib.sha256((REPO_ROOT / row["dockerfile"]).read_bytes()).hexdigest()


def fixable_findings(ref: str) -> int | None:
    """Fixable CRITICAL/HIGH rows with the gate's flags; None = not measured."""
    proc = subprocess.run(
        [
            "trivy",
            "image",
            "--quiet",
            "--scanners",
            "vuln",
            "--severity",
            "CRITICAL,HIGH",
            "--ignore-unfixed",
            "--format",
            "json",
            ref,
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    doc = json.loads(proc.stdout or "{}")
    return sum(len(r.get("Vulnerabilities") or []) for r in doc.get("Results") or [])


def image_label(ref: str, key: str) -> str | None:
    # skopeo refuses a reference that carries both a tag and a digest
    # ("invalid reference format"); the digest alone names the same image.
    name, _, digest = ref.partition("@")
    if digest and ":" in name.rsplit("/", 1)[-1]:
        ref = f"{name.rsplit(':', 1)[0]}@{digest}"
    proc = subprocess.run(["skopeo", "inspect", f"docker://{ref}"], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return (json.loads(proc.stdout).get("Labels") or {}).get(key)


# What a pull request builds when it changes the loop but no definition.
SAMPLE = "alpine-3.25"


def changed_since(rows: list[dict], rev: str) -> list[dict]:
    """The definitions whose directory or images.yml row differs from REV."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=REPO_ROOT, check=True, capture_output=True, text=True
        ).stdout

    files = git("diff", "--no-renames", "--name-only", rev, "--", "base-images/").splitlines()
    dirs = {f.split("/")[1] for f in files}
    before = {
        r["dir"]: {**r, "tag": str(r["tag"])}
        for r in yaml.safe_load(git("show", f"{rev}:base-images/images.yml"))["images"]
    }
    changed = []
    for row in rows:
        old = before.get(row["dir"])
        if row["dir"] in dirs or old is None or any(row[k] != v for k, v in old.items()):
            changed.append(row)
    return changed or [r for r in rows if r["dir"] == SAMPLE]


def cmd_plan(rows: list[dict], args) -> int:
    """A definition is rebuilt when any of these holds (reason on stderr):

    forced          workflow_dispatch with force, or with the name of this one definition
    changed         a pull_request changes the definition (build check; every
                    other definition is left out, --changed-since)
    definition      the published image was built from a different Dockerfile
    upstream        the upstream tag now resolves to a newer digest
    findings        the published image has fixable CRITICAL/HIGH findings now
    not-measured    the published image could not be scanned or inspected

    Nothing else triggers a rebuild, so an unchanged clean image is not
    re-pinned (and redeployed) just because a week passed.
    """
    if args.changed_since:
        rows = changed_since(rows, args.changed_since)
    if args.only:
        rows = [by_dir(rows, args.only)]
    plan = []
    for row in rows:
        pinned = pinned_from(row).split("@", 1)[1]
        current = resolve_digest(row["upstream"])
        reasons = []
        if args.force or args.only:
            reasons.append("forced")
        if args.changed_since:
            reasons.append("changed")
        else:
            ref = f"{row['image']}:{row['tag']}"
            label = image_label(ref, "apiary.base-image.definition")
            if label is None:
                reasons.append("not-measured")
            elif label != definition_hash(row):
                reasons.append("definition")
            n = fixable_findings(ref)
            if n is None:
                reasons.append("not-measured")
            elif n:
                reasons.append(f"findings ({n})")
        if current != pinned:
            reasons.append(f"upstream ({pinned[7:19]} -> {current[7:19]})")
        print(
            f"{row['dir']}: {', '.join(reasons) or 'current and clean, skipped'}", file=sys.stderr
        )
        if reasons:
            plan.append(
                {
                    "dir": row["dir"],
                    "image": row["image"],
                    "tag": row["tag"],
                    "upstream_digest": current if current != pinned else "",
                    "reasons": ", ".join(reasons),
                }
            )
    print(json.dumps(plan))
    return 0


def cmd_definition_hash(rows: list[dict], args) -> int:
    print(definition_hash(by_dir(rows, args.dir)))
    return 0


def cmd_matrix(rows: list[dict], _args) -> int:
    print(
        json.dumps([{k: r[k] for k in ("dir", "name", "tag", "image", "upstream")} for r in rows])
    )
    return 0


def cmd_bump_upstream(rows: list[dict], args) -> int:
    row = by_dir(rows, args.dir)
    path = REPO_ROOT / row["dockerfile"]
    text = path.read_text()
    new = FROM_RE.sub(lambda m: f"{m.group(1)}{row['upstream']}@{args.digest}", text, count=1)
    path.write_text(new)
    print(f"{row['dockerfile']}: FROM {row['upstream']}@{args.digest}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("matrix")
    b = sub.add_parser("bump-upstream")
    b.add_argument("dir")
    b.add_argument("digest")
    pl = sub.add_parser("plan")
    pl.add_argument("--force", action="store_true")
    pl.add_argument("--changed-since", metavar="REV")
    pl.add_argument("--only", metavar="DIR", help="rebuild this one definition")
    h = sub.add_parser("definition-hash")
    h.add_argument("dir")
    args = p.parse_args(argv)
    rows = load()
    return {
        "matrix": cmd_matrix,
        "bump-upstream": cmd_bump_upstream,
        "plan": cmd_plan,
        "definition-hash": cmd_definition_hash,
    }[args.cmd](rows, args)


if __name__ == "__main__":
    sys.exit(main())
