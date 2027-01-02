"""tools/push-bump.sh against a local bare repository: a run can push its pins twice."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "push-bump.sh"
BOT = "github-actions[bot]"
MAIL = "41898282+github-actions[bot]@users.noreply.github.com"
BRANCH = "bump/images-77"


def git(cwd: Path, *args: str) -> str:
    run = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return run.stdout.strip()


@pytest.fixture
def origin(tmp_path):
    """A bare repository with one commit on main."""
    bare = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(tmp_path, "init", "-q", "-b", "main", str(seed))
    (seed / "a.yml").write_text("a: old\n")
    (seed / "b.yml").write_text("b: old\n")
    git(seed, "add", "-A")
    git(seed, "-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-qm", "x")
    git(seed, "push", "-q", str(bare), "main")
    return bare


def attempt(tmp_path: Path, origin: Path, name: str, changes: dict[str, str], **notes):
    """One attempt of the run: a fresh shallow checkout, the pins changed, the script."""
    work = tmp_path / name
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{origin}", str(work))
    for path, text in changes.items():
        (work / path).write_text(text)
    temp = tmp_path / f"{name}-temp"
    temp.mkdir()
    for kind, text in notes.items():
        (temp / f"{kind}.txt").write_text(text)
    env = {
        **os.environ,
        "RUNNER_TEMP": str(temp),
        "GITHUB_STEP_SUMMARY": str(temp / "summary"),
        "GITHUB_RUN_ID": "77",
        "GITHUB_SERVER_URL": "https://example.invalid",
        "GITHUB_REPOSITORY": "o/r",
    }
    return subprocess.run(
        ["bash", str(SCRIPT), "images", "chore(images): pin"],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )


def head(origin: Path) -> str:
    return git(origin, "rev-parse", f"refs/heads/{BRANCH}")


def test_the_first_attempt_pushes_as_the_bot_and_carries_the_notes(tmp_path, origin):
    run = attempt(tmp_path, origin, "one", {"a.yml": "a: new\n"}, settings="S line\n", held="H\n")
    assert run.returncode == 0, run.stderr
    assert git(origin, "log", "-1", "--format=%an|%ae|%cn|%ce", BRANCH) == "|".join(
        [BOT, MAIL, BOT, MAIL]
    )
    body = git(origin, "log", "-1", "--format=%B", BRANCH)
    assert "- a.yml" in body and "S line" in body and "H" in body


def test_the_same_pins_push_nothing_the_second_time(tmp_path, origin):
    attempt(tmp_path, origin, "one", {"a.yml": "a: new\n"})
    first = head(origin)
    run = attempt(tmp_path, origin, "two", {"a.yml": "a: new\n"})
    assert run.returncode == 0, run.stderr
    assert head(origin) == first
    assert "nothing pushed" in run.stdout


def test_other_pins_go_on_top_of_the_same_branch(tmp_path, origin):
    attempt(tmp_path, origin, "one", {"a.yml": "a: new\n"})
    first = head(origin)
    run = attempt(tmp_path, origin, "two", {"a.yml": "a: newer\n", "b.yml": "b: new\n"})
    assert run.returncode == 0, run.stderr
    assert git(origin, "rev-parse", f"{BRANCH}~1") == first
    assert git(origin, "show", f"{BRANCH}:a.yml") == "a: newer"
    assert git(origin, "show", f"{BRANCH}:b.yml") == "b: new"
    assert git(origin, "for-each-ref", "--format=%(refname:short)", "refs/heads/bump") == BRANCH


def test_a_commit_of_somebody_else_on_the_branch_is_left_alone(tmp_path, origin):
    attempt(tmp_path, origin, "one", {"a.yml": "a: new\n"})
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "--branch", BRANCH, str(origin), str(other))
    (other / "c.yml").write_text("c: 1\n")
    git(other, "add", "-A")
    git(other, "-c", "user.name=p", "-c", "user.email=p@example.test", "commit", "-qm", "by hand")
    git(other, "push", "-q", "origin", BRANCH)
    before = head(origin)
    run = attempt(tmp_path, origin, "two", {"a.yml": "a: newer\n"})
    assert run.returncode == 1
    assert "left alone" in run.stdout
    assert head(origin) == before


def test_nothing_to_pin_pushes_nothing(tmp_path, origin):
    run = attempt(tmp_path, origin, "one", {})
    assert run.returncode == 0, run.stderr
    assert git(origin, "for-each-ref", "refs/heads/bump") == ""


# Every place that gives the bot a name also gives it this address (APIARY-5601).
WRITERS = re.compile(r"github-actions\[bot\]@users\.noreply\.github\.com")


def test_every_script_and_workflow_has_the_bots_own_number():
    wrong = [
        f"{path.relative_to(ROOT)}: {line.strip()}"
        for folder in ("tools", ".github")
        for path in sorted((ROOT / folder).rglob("*"))
        if path.suffix in {".sh", ".py", ".yml", ".yaml"}
        for line in path.read_text().splitlines()
        if WRITERS.search(line) and MAIL not in line
    ]
    assert wrong == []
