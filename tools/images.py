#!/usr/bin/env python3
"""Images of one module repository: what to build, and which digests its files pin.

.github/images.yml lists them, one row per image:

  images:
    - image: endlessh-honeypot          # published as ghcr.io/xore-inc/honeypot-endlessh-honeypot
      context: addons/endlessh/image
      dockerfile: Dockerfile            # optional, relative to the context
      stamp: true                       # optional: pass GIT_SHA as a build argument
      smoke: addons/endlessh/smoke.sh   # optional: run with IMAGE=<reference> before publishing
      findings: "reason"                # optional: report fixable findings without failing

  plan     the rows to build, as a JSON matrix
  collect  the published digest of every row, as JSON
  pin      write digests into every tracked YAML and JSON file that pins them
  base     look up the current digest of every base image the repository pins

An image is named by its source: `src-<hash>` covers every tracked file of the build context
and the row itself. When the registry already has that tag, nothing has changed and nothing is
built. A pull request compares the same hash with its base instead, because a fork cannot read
the registry. A build context therefore must not contain a file that pins an image: a digest
bump would count as a change and never come to rest. `plan` refuses such a row.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

REGISTRY = "ghcr.io/xore-inc"
ROWS = ".github/images.yml"
DIGEST = r"sha256:[0-9a-f]{64}"
KEYS = {"image", "context", "dockerfile", "stamp", "smoke", "findings"}
PINS = re.compile(rf"{re.escape(REGISTRY)}/(?P<name>[a-z0-9._-]+)(?P<tag>:[\w.-]+)?@{DIGEST}")
PIN_FILES = re.compile(r"\.(ya?ml|json)$")
# Where a base image is used. Not JSON: the render command rewrites generated files, and the
# rest (approved models, benchmark records) states facts that a bump must not change.
BASE_FILES = re.compile(
    r"^(?!docs/|(?:.*/)?(?:tests?|vendor)/)"
    r"(?:.*/)?(?:(?:Dockerfile|Containerfile)[^/]*|[^/]*(?:\.(?:ya?ml|sh|service|py)|\.env\.example))$"
)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def reference(row: dict) -> str:
    return f"{REGISTRY}/honeypot-{row['image']}"


def load(text: str) -> list[dict]:
    rows = (yaml.safe_load(text) or {}).get("images") or []
    names = set()
    for row in rows:
        unknown = set(row) - KEYS
        if unknown or not {"image", "context"} <= set(row):
            sys.exit(f"{ROWS}: bad row {row} (unknown: {sorted(unknown)})")
        if row["image"] in names:
            sys.exit(f"{ROWS}: {row['image']} is listed twice")
        names.add(row["image"])
    return rows


def rows_at(rev: str) -> list[dict]:
    try:
        return load(git("show", f"{rev}:{ROWS}"))
    except subprocess.CalledProcessError:
        return []


def source_tag(row: dict, rev: str = "HEAD") -> str:
    files = git("ls-tree", "-r", rev, "--", row["context"].rstrip("/") + "/")
    if not files:
        sys.exit(f"{ROWS}: {row['image']}: no tracked file in {row['context']}")
    built = {k: v for k, v in row.items() if k in {"image", "context", "dockerfile", "stamp"}}
    text = json.dumps(built, sort_keys=True) + "\n" + files
    return "src-" + hashlib.sha256(text.encode()).hexdigest()[:24]


def refuse_pins(row: dict) -> None:
    prefix = row["context"].rstrip("/") + "/"
    for path in git("ls-files", "--", prefix).splitlines():
        if PIN_FILES.search(path) and "honeypot-" in "".join(
            m["name"] for m in PINS.finditer(Path(path).read_text(errors="replace"))
        ):
            sys.exit(f"{ROWS}: {row['image']}: {path} pins an image inside its build context")


def digest_of(ref: str) -> str | None:
    """Digest of a tag; None when the registry says it does not exist."""
    for attempt in range(4):
        run = subprocess.run(
            ["docker", "buildx", "imagetools", "inspect", ref, "--format", "{{json .Manifest}}"],
            capture_output=True,
            text=True,
        )
        if run.returncode == 0:
            return json.loads(run.stdout)["digest"]
        if re.search(r"not found|manifest unknown|name unknown", run.stderr, re.I):
            return None
        time.sleep(5 * attempt)
    sys.exit(f"cannot read {ref}: {run.stderr.strip()[-300:]}")


def plan(args) -> int:
    rows = load(Path(ROWS).read_text())
    base = {r["image"]: r for r in rows_at(args.base)} if args.base else {}
    build = []
    for row in rows:
        refuse_pins(row)
        tag = source_tag(row)
        if args.full:
            why = "full build"
        elif args.base:
            old = base.get(row["image"])
            same = old and subprocess.run(
                ["git", "cat-file", "-e", f"{args.base}:{old['context']}"], capture_output=True
            )
            changed = not same or same.returncode or source_tag(old, args.base) != tag
            why = "changed in this pull request" if changed else None
        else:
            why = None if digest_of(f"{reference(row)}:{tag}") else "source not published yet"
        print(f"{row['image']:32} {why or 'unchanged'}", file=sys.stderr)
        if why:
            build.append({**row, "ref": reference(row), "source_tag": tag})
    out = f"count={len(build)}\nmatrix={json.dumps({'include': build})}\n"
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a") as f:
            f.write(out)
    print(out, end="")
    return 0


def collect(args) -> int:
    found = {}
    for row in load(Path(ROWS).read_text()):
        digest = digest_of(f"{reference(row)}:{source_tag(row)}")
        if digest is None:
            print(f"{row['image']}: not published", file=sys.stderr)
            continue
        found[reference(row)] = digest
    Path(args.out).write_text(json.dumps(found, indent=1, sort_keys=True) + "\n")
    return 0


def rewrite(digests: dict[str, str], files: re.Pattern) -> list[str]:
    """Point every pin of a known image (`name` or `name:tag`) at its digest."""
    changed = []
    for path in git("ls-files").splitlines():
        if not files.search(path) or "/vendor/" in path:
            continue
        try:
            text = Path(path).read_text()
        except (UnicodeDecodeError, FileNotFoundError):
            continue

        def new(m: re.Match) -> str:
            name = f"{REGISTRY}/{m['name']}"
            tagged = name + (m["tag"] or "")
            digest = digests.get(tagged) or digests.get(name)
            return f"{tagged}@{digest}" if digest else m[0]

        updated = PINS.sub(new, text)
        if updated != text:
            Path(path).write_text(updated)
            changed.append(path)
    return changed


def pin(args) -> int:
    changed = rewrite(json.loads(Path(args.digests).read_text()), PIN_FILES)
    print("\n".join(changed) or "every pin is current")
    return 0


def base(args) -> int:
    pinned = set()
    for path in git("ls-files").splitlines():
        if BASE_FILES.search(path) and Path(path).is_file():
            for m in PINS.finditer(Path(path).read_text(errors="replace")):
                if m["name"].startswith("base-") and m["tag"]:
                    pinned.add(f"{REGISTRY}/{m['name']}{m['tag']}")
    current = {ref: digest_of(ref) for ref in sorted(pinned)}
    for ref in [r for r, d in current.items() if d is None]:
        sys.exit(f"{ref} is pinned here but no longer published")
    print("\n".join(rewrite(current, BASE_FILES)) or "every base image is current")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = parser.add_subparsers(required=True)
    p = sub.add_parser("plan")
    p.add_argument("--base", default="", help="compare with this commit (pull requests)")
    p.add_argument("--full", action="store_true")
    p.set_defaults(run=plan)
    p = sub.add_parser("collect")
    p.add_argument("--out", required=True)
    p.set_defaults(run=collect)
    p = sub.add_parser("pin")
    p.add_argument("digests")
    p.set_defaults(run=pin)
    p = sub.add_parser("base")
    p.set_defaults(run=base)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
