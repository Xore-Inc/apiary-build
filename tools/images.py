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
      hold: "reason"                    # optional: a person moves its pin, `pin` only reports it

  plan     the rows to build, as a JSON matrix
  collect  the published digest of every row, as JSON
  pin      write digests into every tracked YAML and JSON file that pins them
  base     move the pins of the base images whose tag brings something: another package, a
           Dockerfile that changed, or other start settings (user, command, ...), which the text
           of the bump then names. A plain rebuild leaves the pin where it is.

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

import packages
import yaml

REGISTRY = "ghcr.io/xore-inc"
ROWS = ".github/images.yml"
DIGEST = r"sha256:[0-9a-f]{64}"
KEYS = {"image", "context", "dockerfile", "stamp", "smoke", "findings", "hold"}
PINS = re.compile(rf"{re.escape(REGISTRY)}/(?P<name>[a-z0-9._-]+)(?P<tag>:[\w.-]+)?@{DIGEST}")
# Label of a base image: hash of its Dockerfile without the digests in it (base_images.py).
RECIPE = "apiary.base-image.recipe"
PIN_FILES = re.compile(r"\.(ya?ml|json)$")
# Where a base image is used, vendored trees included: only references to our own images move.
# Not JSON: the render command rewrites generated files, and the rest (approved models, benchmark
# records) states facts that a bump must not change.
BASE_FILES = re.compile(
    r"^(?!docs/|(?:.*/)?tests?/)"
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


def rewrite(
    digests: dict[str, str],
    files: re.Pattern,
    hold: tuple[str, ...] = (),
    keep: frozenset[str] = frozenset(),
) -> list[str]:
    """Point every pin of a known image (`name` or `name:tag`) at its digest.

    Paths that start with a prefix in `hold` stay as they are, and so do the pins in `keep`.
    """
    changed = []
    for path in git("ls-files").splitlines():
        if (
            not files.search(path)
            or path.startswith(hold)
            or (files is PIN_FILES and "/vendor/" in path)
        ):
            continue
        try:
            text = Path(path).read_text()
        except (UnicodeDecodeError, FileNotFoundError):
            continue

        def new(m: re.Match) -> str:
            name = f"{REGISTRY}/{m['name']}"
            tagged = name + (m["tag"] or "")
            digest = digests.get(tagged) or digests.get(name)
            return f"{tagged}@{digest}" if digest and m[0] not in keep else m[0]

        updated = PINS.sub(new, text)
        if updated != text:
            Path(path).write_text(updated)
            changed.append(path)
    return changed


def report_held(lines: list[str]) -> None:
    """Name every held image that is behind, on stdout and in the text of the bump."""
    if lines:
        print("\n".join(lines))
        if os.environ.get("RUNNER_TEMP"):
            (Path(os.environ["RUNNER_TEMP"]) / "held.txt").write_text("\n".join(lines) + "\n")


def behind(
    digests: dict[str, str],
    files: re.Pattern,
    prefix: tuple[str, ...],
    keep: frozenset[str] = frozenset(),
) -> list[str]:
    """`path: name:tag` of every pin below `prefix` that is not at its digest or in `keep`."""
    found = set()
    for path in git("ls-files").splitlines():
        if files.search(path) and path.startswith(prefix) and Path(path).is_file():
            for m in PINS.finditer(Path(path).read_text(errors="replace")):
                name = f"{REGISTRY}/{m['name']}"
                digest = digests.get(name + (m["tag"] or "")) or digests.get(name)
                if digest and not m[0].endswith(digest) and m[0] not in keep:
                    found.add(f"{path}: {name}{m['tag'] or ''}, newest is {digest}")
    return sorted(found)


def pin(args) -> int:
    digests = json.loads(Path(args.digests).read_text())
    held = {reference(r): r["hold"] for r in load(Path(ROWS).read_text()) if r.get("hold")}
    moving = {ref: d for ref, d in digests.items() if ref not in held}
    print("\n".join(rewrite(moving, PIN_FILES)) or "every pin is current")
    report_held(
        [
            f"Not moved ({reason}): {line}"
            for ref, reason in held.items()
            for line in behind({ref: digests[ref]} if ref in digests else {}, PIN_FILES, ("",))
        ]
    )
    return 0


# What an image says about how it starts, as its config names it. Everything else in the config
# is compared too, under its own name, except what only describes the build.
SETTINGS = {
    "Entrypoint": "entry point",
    "Cmd": "command",
    "User": "user",
    "Env": "environment",
    "ExposedPorts": "ports",
    "WorkingDir": "working directory",
    "Volumes": "volumes",
    "StopSignal": "stop signal",
    "Healthcheck": "health check",
}
BUILD_ONLY = {"Labels", "Image", "ArgsEscaped", "Hostname", "Domainname", "AttachStdin"}
BUILD_ONLY |= {"AttachStdout", "AttachStderr", "Tty", "OpenStdin", "StdinOnce"}


def config(ref: str) -> dict:
    # --raw: the converted form drops what OCI does not define, the health check among it.
    run = subprocess.run(
        ["skopeo", "inspect", "--config", "--raw", f"docker://{ref}"],
        capture_output=True,
        text=True,
    )
    if run.returncode:
        sys.exit(f"cannot inspect {ref}: {run.stderr.strip()[-300:]}")
    return json.loads(run.stdout).get("config") or {}


def changed_settings(was: dict, now: dict) -> list[str]:
    """The names of the start settings that differ; never their values."""
    return sorted(
        SETTINGS.get(key, key)
        for key in (was.keys() | now.keys()) - BUILD_ONLY
        if (was.get(key) or None) != (now.get(key) or None)
    )


def brings(name: str, old: str, new: str) -> tuple[list[str], bool]:
    """(start settings that differ, whether anything does): settings, recipe or packages.

    The recipe label leaves out the digests of the parent images, so a parent's new start
    command shows only in the settings. An image from before the label has no recipe to compare.
    """
    before, after = f"{name}@{old}", f"{name}@{new}"
    was, now = config(before), config(after)
    label, new_label = ((c.get("Labels") or {}).get(RECIPE) for c in (was, now))
    settings = changed_settings(was, now)
    if settings or (label and new_label and label != new_label):
        return settings, True
    return [], bool(packages.changed(packages.scan(before), packages.scan(after)))


def report_settings(lines: list[str]) -> None:
    """Name every image that now starts differently, on stdout and in the text of the bump."""
    if lines:
        print("\n".join(lines))
        if os.environ.get("RUNNER_TEMP"):
            (Path(os.environ["RUNNER_TEMP"]) / "settings.txt").write_text("\n".join(lines) + "\n")


def base(args) -> int:
    pins = {}
    for path in git("ls-files").splitlines():
        if BASE_FILES.search(path) and Path(path).is_file():
            for m in PINS.finditer(Path(path).read_text(errors="replace")):
                if m["name"].startswith("base-") and m["tag"]:
                    pins[m[0]] = f"{REGISTRY}/{m['name']}{m['tag']}"
    current = {ref: digest_of(ref) for ref in sorted(set(pins.values()))}
    for ref in [r for r, d in current.items() if d is None]:
        sys.exit(f"{ref} is pinned here but no longer published")
    keep, starts_differently, seen = set(), set(), {}
    for text, ref in sorted(pins.items()):
        old = text.split("@")[1]
        if old == current[ref]:
            continue
        if (ref, old) not in seen:
            seen[ref, old] = brings(ref.rsplit(":", 1)[0], old, current[ref])
        settings, anything = seen[ref, old]
        if not anything:
            print(f"{ref}: rebuilt, but nothing in it differs. The pin {old[:19]} stays.")
            keep.add(text)
        elif settings:
            starts_differently.add(
                f"Starts differently, read before the deploy: {ref}: {', '.join(settings)}"
            )
    keep = frozenset(keep)
    report_settings(sorted(starts_differently))
    named = {h for h in args.hold.split() if h.startswith("base-")}
    hold = tuple(h for h in args.hold.split() if h not in named)
    for prefix in hold:
        if not git("ls-files", "--", prefix):
            sys.exit(f"on hold, but no such path: {prefix}")
    held = {ref for ref in current if ref.rsplit("/", 1)[1].split(":")[0] in named}
    if len({ref.rsplit(":", 1)[0] for ref in held}) != len(named):
        sys.exit(f"on hold, but not pinned here: one of {sorted(named)}")
    moving = {ref: digest for ref, digest in current.items() if ref not in held}
    print("\n".join(rewrite(moving, BASE_FILES, hold, keep)) or "no pin moves")
    waiting = behind({ref: current[ref] for ref in held}, BASE_FILES, ("",), keep)
    if hold:
        waiting += behind(current, BASE_FILES, hold, keep)
    report_held([f"Not moved (a person does): {line}" for line in sorted(set(waiting))])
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
    p.add_argument(
        "--hold",
        default="",
        help="what stays: paths (stacks/keycloak/) or base images (base-ollama)",
    )
    p.set_defaults(run=base)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
