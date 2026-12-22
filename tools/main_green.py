#!/usr/bin/env python3
"""Fail a pull request while main is red.

A pull request's own checks say nothing about main. This reads the newest finished run of each
named workflow on main. The label `fixes-main` lets the pull request through that repairs it.
Usage: main_green.py ci.yml images.yml   (GITHUB_REPOSITORY, GITHUB_EVENT_PATH, GH_TOKEN)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

GOOD = {"success", "skipped", "neutral"}


def newest(repo: str, workflow: str) -> dict | None:
    path = (
        f"repos/{repo}/actions/workflows/{workflow}/runs?branch=main&status=completed&per_page=20"
    )
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout
    # A cancelled run was replaced by a newer one and says nothing. Pull requests from a fork's
    # own main branch carry the same branch name, so only runs of main itself count.
    runs = [
        r
        for r in json.loads(out)["workflow_runs"]
        if r["event"] not in {"pull_request", "pull_request_target"}
        and r["conclusion"] != "cancelled"
    ]
    return runs[0] if runs else None


def main() -> int:
    repo = os.environ["GITHUB_REPOSITORY"]
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    labels = {label["name"] for label in event.get("pull_request", {}).get("labels", [])}
    red = 0
    for workflow in sys.argv[1:]:
        run = newest(repo, workflow)
        state = run["conclusion"] if run else "no finished run"
        print(f"{workflow}: {state} {run['html_url'] if run else ''}")
        red += run is not None and state not in GOOD
    if red and "fixes-main" in labels:
        print("main is red; this pull request carries `fixes-main`")
        return 0
    if red:
        print("::error::main is red. Repair it first, then run this check again.")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
