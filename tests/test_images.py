import json
import sys
from pathlib import Path

import images
import pytest

ROWS = "images:\n  - image: a\n    context: a/image\n  - image: b\n    context: b/image\n"
OLD, NEW = "sha256:" + "1" * 64, "sha256:" + "2" * 64
A = "ghcr.io/xore-inc/honeypot-a"
BASE = "ghcr.io/xore-inc/base-alpine:3.25"


def files(**extra):
    return {
        ".github/images.yml": ROWS,
        "a/image/Dockerfile": f"FROM {BASE}@{OLD}\n",
        "b/image/Dockerfile": "FROM scratch\n",
        "a/stack.yml": f"services: {{a: {{image: {A}@{OLD}}}}}\n",
        **extra,
    }


def plan(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["images.py", "plan", *args])
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    images.main()
    out = capsys.readouterr().out
    rows = json.loads(out.split("matrix=")[1])["include"]
    assert out.startswith(f"count={len(rows)}\n")
    return [r["image"] for r in rows]


def test_a_pull_request_builds_only_what_it_changes(repo, monkeypatch, capsys):
    base = repo(files())
    repo({"a/image/main.go": "package main\n"})
    assert plan(monkeypatch, capsys, "--base", base) == ["a"]


def test_a_changed_row_builds_that_image(repo, monkeypatch, capsys):
    base = repo(files())
    repo({".github/images.yml": ROWS + "    stamp: true\n"})
    assert plan(monkeypatch, capsys, "--base", base) == ["b"]


def test_a_digest_bump_builds_nothing(repo, monkeypatch, capsys):
    base = repo(files())
    repo({"a/stack.yml": f"services: {{a: {{image: {A}@{NEW}}}}}\n"})
    assert plan(monkeypatch, capsys, "--base", base) == []


def test_a_new_image_and_a_file_moved_away_are_changes(repo, monkeypatch, capsys):
    base = repo(files(**{"b/image/x": "1"}))
    Path("b/image/x").rename("b/x")
    repo({".github/images.yml": ROWS + "  - image: c\n    context: c\n", "c/Dockerfile": "FROM b"})
    assert plan(monkeypatch, capsys, "--base", base) == ["b", "c"]


def test_main_builds_what_the_registry_lacks(repo, monkeypatch, capsys):
    repo(files())
    monkeypatch.setattr(images, "digest_of", lambda ref: OLD if "honeypot-a:" in ref else None)
    assert plan(monkeypatch, capsys) == ["b"]
    assert plan(monkeypatch, capsys, "--full") == ["a", "b"]


def test_a_pin_inside_a_build_context_is_refused(repo, monkeypatch, capsys):
    repo(files(**{"a/image/stack.yml": f"image: {A}@{OLD}\n"}))
    with pytest.raises(SystemExit, match="inside its build context"):
        plan(monkeypatch, capsys, "--full")


def test_unknown_keys_and_duplicates_are_refused():
    with pytest.raises(SystemExit, match="typo"):
        images.load("images: [{image: a, context: a, typo: 1}]")
    with pytest.raises(SystemExit, match="listed twice"):
        images.load("images: [{image: a, context: a}, {image: a, context: b}]")


def test_pin_moves_only_known_images(repo):
    other = f"image: ghcr.io/xore-inc/honeypot-ab@{OLD}\n"
    repo(files(**{"c/stack.yml": other, "README.md": f"{A}@{OLD}"}))
    assert images.rewrite({A: NEW}, images.PIN_FILES) == ["a/stack.yml"]
    assert f"{A}@{NEW}" in Path("a/stack.yml").read_text()
    assert Path("c/stack.yml").read_text() == other


def test_base_covers_scripts_and_leaves_records_tests_and_docs_alone():
    used = [
        "Dockerfile",
        "a/Dockerfile.api",
        "a/stack.yml",
        "a/queue.py",
        "a/x.sh",
        "a/.env.example",
    ]
    kept = [
        "docs/a.yml",
        "a/tests/x.py",
        "test/x.sh",
        "a/vendor/Dockerfile",
        "a/models.json",
        "a.md",
    ]
    assert [p for p in used + kept if images.BASE_FILES.search(p)] == used


def test_base_moves_every_pinned_base_image(repo, monkeypatch):
    repo(files())
    monkeypatch.setattr(sys, "argv", ["images.py", "base"])
    monkeypatch.setattr(images, "digest_of", lambda ref: NEW if ref == BASE else None)
    images.main()
    assert Path("a/image/Dockerfile").read_text() == f"FROM {BASE}@{NEW}\n"
    assert OLD in Path("a/stack.yml").read_text()
