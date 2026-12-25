"""tools/bump-pr.sh against a stand-in gh: one event per pull request, and what it replaces."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "bump-pr.sh"

GH = """#!{python}
import json, os, subprocess, sys
a = sys.argv[1:]
with open(os.environ["GH_LOG"], "a") as log:
    log.write(json.dumps(a) + "\\n")
if a[0] == "api":
    if "matching-refs" in " ".join(a):
        if "bump/images-" in " ".join(a):
            print("refs/heads/bump/images-20")
    elif "compare" in a[1]:
        print(1)
    else:
        print("chore(images): new image digests\\n\\nFrom a run.")
elif a[:2] == ["pr", "create"]:
    print("https://example.invalid/pr/3")
elif a[:2] == ["pr", "list"] and "--head" not in a:
    rows = [
        {{"url": "own-older", "headRefName": "bump/images-10", "isCrossRepository": False}},
        {{"url": "fork", "headRefName": "bump/images-11", "isCrossRepository": True}},
        {{"url": "other-kind", "headRefName": "bump/base-10", "isCrossRepository": False}},
        {{"url": "new", "headRefName": "bump/images-20", "isCrossRepository": False}},
    ]
    jq = ["jq", "-r", a[a.index("--jq") + 1]]
    subprocess.run(jq, input=json.dumps(rows), text=True, check=True)
"""


def test_opens_without_a_label_and_closes_only_its_own_older_bump(tmp_path):
    gh = tmp_path / "gh"
    gh.write_text(GH.format(python=sys.executable))
    gh.chmod(0o755)
    log = tmp_path / "log"
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "GH_LOG": str(log)}
    subprocess.run(["bash", str(SCRIPT), "Xore-Inc/example"], env=env, check=True)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    created = [c for c in calls if c[:2] == ["pr", "create"]]
    assert len(created) == 1 and "--label" not in created[0]
    assert [c[2] for c in calls if c[:2] == ["pr", "close"]] == ["own-older"]
