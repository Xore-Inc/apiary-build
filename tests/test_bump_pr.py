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


# A repository whose branches are in a file; `later` adds or moves branches on the n-th read.
BRANCHES_GH = """#!{python}
import json, os, subprocess, sys
a = sys.argv[1:]
state = os.environ["GH_STATE"]
refs = json.load(open(state))
if a[0] == "api" and "DELETE" in a:
    del refs["heads"][a[-1].split("/git/refs/heads/")[1]]
elif a[0] == "api" and "matching-refs" in " ".join(a):
    prefix = a[a.index("--paginate") + 1].split("/matching-refs/heads/")[1]
    if prefix == "bump/images-":
        refs["reads"] += 1
        refs["heads"].update(refs["later"].pop(str(refs["reads"]), {{}}))
    rows = [
        {{"ref": "refs/heads/" + n, "object": {{"sha": c}}}}
        for n, c in refs["heads"].items() if n.startswith(prefix)
    ]
    subprocess.run(["jq", "-r", a[a.index("--jq") + 1]], input=json.dumps(rows), text=True, check=True)
elif a[:2] == ["pr", "list"]:
    print("seen")
json.dump(refs, open(state, "w"))
"""


def left_after(tmp_path, heads, later=None, **env):
    gh = tmp_path / "gh"
    gh.write_text(BRANCHES_GH.format(python=sys.executable))
    gh.chmod(0o755)
    state = tmp_path / "state"
    state.write_text(json.dumps({"heads": heads, "later": later or {}, "reads": 0}))
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "GH_STATE": str(state), **env}
    run = subprocess.run(
        ["bash", str(SCRIPT), "Xore-Inc/example"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted(json.loads(state.read_text())["heads"]), run.stdout


HEADS = {
    "bump/images-9": "a9",
    "bump/images-10": "a10",
    "bump/images-11": "a11",
    "bump/images-9-notes": "b1",
    "bump/images-old": "b2",
    "bump/base-3": "b3",
    "bump/base-4": "b4",
    "feat/images-1": "b5",
}


def test_overtaken_image_branches_go_and_nothing_else(tmp_path):
    """The newest one already has its pull request here, the way that used to end early."""
    left, _ = left_after(tmp_path, HEADS)
    assert left == sorted(set(HEADS) - {"bump/images-9", "bump/images-10"})
    again, said = left_after(tmp_path, {n: HEADS[n] for n in left})
    assert again == left and "delete" not in said


def test_a_single_branch_and_a_dry_run_delete_nothing(tmp_path):
    assert left_after(tmp_path, {"bump/images-9": "a9"})[0] == ["bump/images-9"]
    left, said = left_after(tmp_path, HEADS, DRY_RUN="1")
    assert left == sorted(HEADS)
    assert said.count("would delete") == 2


def test_a_branch_that_changes_meanwhile_is_left_alone(tmp_path):
    """Read 1 finds the newest, read 2 plans, read 3 comes right before the first deletion."""
    left, said = left_after(
        tmp_path, HEADS, {"3": {"bump/images-9": "ac", "bump/images-12": "a12"}}
    )
    assert "bump/images-9 changed meanwhile" in said
    assert left == sorted({*HEADS, "bump/images-12"} - {"bump/images-10"})
