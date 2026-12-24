"""The packages of an image, and what differs between two images (used by base_images.py)."""

from __future__ import annotations

import json
import re
import subprocess


def scan(ref: str) -> dict[str, list[str]]:
    """`type: name` -> the versions of every package in the image."""
    run = subprocess.run(
        [
            *("trivy", "image", "--quiet", "--scanners", "vuln", "--list-all-pkgs"),
            *("--timeout", "30m", "--format", "json", "--", ref),
        ],
        capture_output=True,
        text=True,
    )
    if run.returncode != 0:
        raise RuntimeError(f"trivy {ref}: {run.stderr.strip()[-400:]}")
    return listed(json.loads(run.stdout))


def listed(doc: dict) -> dict[str, list[str]]:
    packages: dict[str, set[str]] = {}
    for result in doc.get("Results") or []:
        for package in result.get("Packages") or []:
            version = package.get("Version") or ""
            if package.get("Release"):
                version += f"-{package['Release']}"
            # A Python program built from a git tree carries the day of the build. No update.
            version = re.sub(r"\.d\d{8}$", "", version)
            # The program built in the image is a package too, without a version of its own.
            if version and package.get("Relationship") != "root":
                packages.setdefault(f"{result.get('Type')}: {package['Name']}", set()).add(version)
    config = (doc.get("Metadata") or {}).get("ImageConfig") or {}
    # trivy doesn't list a runtime that was compiled into its base image. The official images
    # name it in the environment (PYTHON_VERSION, NODE_VERSION).
    for entry in (config.get("config") or {}).get("Env") or []:
        name, _, version = entry.partition("=")
        if name.endswith("_VERSION") and version:
            packages[f"env: {name}"] = {version}
    return {name: sorted(versions) for name, versions in packages.items()}


def changed(old: dict[str, list[str]], new: dict[str, list[str]]) -> list[str]:
    """`name old -> new` for every package whose versions differ."""
    return [
        f"{name.split(': ', 1)[1]} {', '.join(old.get(name, [])) or 'none'}"
        f" -> {', '.join(new.get(name, [])) or 'removed'}"
        for name in sorted(old.keys() | new.keys())
        if old.get(name) != new.get(name)
    ]
