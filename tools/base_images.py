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
  same-packages NEW OLD   exit 0 when no package differs (rebuilds for age or medium findings)
  bump-compilers          point the definitions at the newest compiler images: a
                          Go program carries the standard library it was built with
  definition-hash DIR     sha256 of DIR's Dockerfile (stamped on each build as
                          the apiary.base-image.definition label)
  recipe-hash DIR         the same without the digests in it (label
                          apiary.base-image.recipe)

The repositories that use these images re-pin themselves: `images.py base`
points every pin at the digest its tag has now.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import packages
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = REPO_ROOT / "base-images" / "images.yml"
REGISTRY = "ghcr.io/xore-inc"

# Definitions whose output other definitions compile into their own image.
COMPILERS = ("golang",)
# A rebuild also brings what no scanner reports yet, so no image gets older than this. At most
# AGED_PER_RUN a day, oldest first: the definitions were built in groups and would otherwise all
# be due in the same night.
MAX_AGE = timedelta(days=14)
AGED_PER_RUN = 4
# A medium finding is tried again only this often. Some name a fix that the distribution never
# ships to us (dionaea's Ubuntu 18.04), so a rebuild a day would never end.
MEDIUM_AGAIN = timedelta(days=3)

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


def recipe_hash(row: dict) -> str:
    """Like definition_hash, without the digests of the images it is built from.

    It tells a change somebody made from a newer upstream build of the same packages.
    """
    import hashlib

    text = (REPO_ROOT / row["dockerfile"]).read_text()
    return hashlib.sha256(re.sub(r"@sha256:[0-9a-f]{64}", "", text).encode()).hexdigest()


def fixable_findings(ref: str) -> tuple[int, int] | None:
    """Fixable findings a rebuild answers; None = not measured.

    First the CRITICAL/HIGH rows with the gate's flags. Then the MEDIUM rows of the
    distribution's packages: an upgrade in the rebuild installs those fixes. A MEDIUM finding in
    a program or library that the vendor bundles stays after a rebuild, so it is no reason for
    one; it goes when the upstream tag moves.
    """
    proc = subprocess.run(
        [
            "trivy",
            "image",
            "--quiet",
            "--scanners",
            "vuln",
            "--severity",
            "CRITICAL,HIGH,MEDIUM",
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
    gated = medium = 0
    for result in json.loads(proc.stdout or "{}").get("Results") or []:
        for row in result.get("Vulnerabilities") or []:
            if row["Severity"] != "MEDIUM":
                gated += 1
            elif result.get("Class") == "os-pkgs":
                medium += 1
    return gated, medium


def inspect_image(ref: str) -> dict | None:
    # skopeo refuses a reference that carries both a tag and a digest
    # ("invalid reference format"); the digest alone names the same image.
    name, _, digest = ref.partition("@")
    if digest and ":" in name.rsplit("/", 1)[-1]:
        ref = f"{name.rsplit(':', 1)[0]}@{digest}"
    proc = subprocess.run(["skopeo", "inspect", f"docker://{ref}"], capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    return json.loads(proc.stdout)


def image_label(ref: str, key: str) -> str | None:
    return ((inspect_image(ref) or {}).get("Labels") or {}).get(key)


def age(row: dict, now: datetime) -> timedelta:
    """Age of the newest clean build; 0 when unknown.

    `<tag>-newest` names it. The tag itself stays on the older image when a rebuild changed no
    package, and the image would be due again every night.
    """
    ref = f"{row['image']}:{row['tag']}"
    created = ((inspect_image(f"{ref}-newest") or inspect_image(ref)) or {}).get("Created")
    return now - datetime.fromisoformat(created) if created else timedelta(0)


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
    medium          ... or fixable MEDIUM ones in the distribution's packages, when the newest
                    build is older than MEDIUM_AGAIN
    not-measured    the published image could not be scanned or inspected
    age             the newest build is older than MAX_AGE (the AGED_PER_RUN oldest per run).

    A rebuild for age or medium findings alone moves the tag only when a package changed, so
    nothing is redeployed for the same packages.
    """
    if args.changed_since:
        rows = changed_since(rows, args.changed_since)
    if args.only:
        rows = [by_dir(rows, args.only)]
    plan, aged, now = [], [], datetime.now(UTC)
    for row in rows:
        pinned = pinned_from(row).split("@", 1)[1]
        current = resolve_digest(row["upstream"])
        reasons, medium = [], []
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
            found = fixable_findings(ref)
            if found is None:
                reasons.append("not-measured")
            else:
                if found[0]:
                    reasons.append(f"findings ({found[0]})")
                if found[1]:
                    medium.append(f"medium ({found[1]})")
        if current != pinned:
            reasons.append(f"upstream ({pinned[7:19]} -> {current[7:19]})")
        old = age(row, now)
        only_medium = bool(medium) and not reasons
        entry = {
            "dir": row["dir"],
            "image": row["image"],
            "tag": row["tag"],
            "upstream_digest": current if current != pinned else "",
            "reasons": ", ".join(reasons + medium),
            "compare": only_medium,
        }
        if only_medium and old < MEDIUM_AGAIN:
            print(f"{row['dir']}: {entry['reasons']}, built {old.days} days ago", file=sys.stderr)
            continue
        if reasons or medium:
            plan.append(entry)
        elif old > MAX_AGE:
            aged.append((old, entry | {"compare": True, "reasons": f"age ({old.days} days)"}))
            continue
        print(f"{row['dir']}: {entry['reasons'] or 'current and clean, skipped'}", file=sys.stderr)
    aged.sort(key=lambda item: item[0], reverse=True)
    for number, (_, entry) in enumerate(aged):
        due = number < AGED_PER_RUN
        later = "" if due else ", left for a later run"
        print(f"{entry['dir']}: {entry['reasons']}{later}", file=sys.stderr)
        if due:
            plan.append(entry)
    print(json.dumps(plan))
    return 0


def cmd_same_packages(_rows: list[dict], args) -> int:
    changed = packages.changed(packages.scan(args.old), packages.scan(args.new))
    print("\n".join(changed) or "no package changed")
    return 1 if changed else 0


def cmd_bump_compilers(rows: list[dict], _args) -> int:
    """The changed Dockerfile gives a definition a new hash, so the next run builds it."""
    for compiler in (r for r in rows if r["name"] in COMPILERS):
        ref = f"{compiler['image']}:{compiler['tag']}"
        digest = resolve_digest(ref)
        pin = re.compile(rf"{re.escape(ref)}@sha256:[0-9a-f]{{64}}")
        for row in rows:
            path = REPO_ROOT / row["dockerfile"]
            text = path.read_text()
            new = pin.sub(f"{ref}@{digest}", text)
            if new != text:
                path.write_text(new)
                print(f"{row['dockerfile']}: {ref}@{digest}")
    return 0


def cmd_definition_hash(rows: list[dict], args) -> int:
    print(definition_hash(by_dir(rows, args.dir)))
    return 0


def cmd_recipe_hash(rows: list[dict], args) -> int:
    print(recipe_hash(by_dir(rows, args.dir)))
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
    s = sub.add_parser("same-packages")
    s.add_argument("new")
    s.add_argument("old")
    sub.add_parser("bump-compilers")
    for name in ("definition-hash", "recipe-hash"):
        sub.add_parser(name).add_argument("dir")
    args = p.parse_args(argv)
    rows = load()
    return {
        "matrix": cmd_matrix,
        "bump-upstream": cmd_bump_upstream,
        "plan": cmd_plan,
        "same-packages": cmd_same_packages,
        "bump-compilers": cmd_bump_compilers,
        "definition-hash": cmd_definition_hash,
        "recipe-hash": cmd_recipe_hash,
    }[args.cmd](rows, args)


if __name__ == "__main__":
    sys.exit(main())
