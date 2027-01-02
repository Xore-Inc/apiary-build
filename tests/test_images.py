import json
import subprocess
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
        "a/vendor/Dockerfile",
    ]
    kept = [
        "docs/a.yml",
        "a/tests/x.py",
        "test/x.sh",
        "a/models.json",
        "a.md",
    ]
    assert [p for p in used + kept if images.BASE_FILES.search(p)] == used


def test_base_moves_every_pinned_base_image(repo, monkeypatch):
    repo(files())
    monkeypatch.setattr(sys, "argv", ["images.py", "base"])
    monkeypatch.setattr(images, "digest_of", lambda ref: NEW if ref == BASE else None)
    monkeypatch.setattr(images, "brings", lambda *_: ([], True))
    images.main()
    assert Path("a/image/Dockerfile").read_text() == f"FROM {BASE}@{NEW}\n"
    assert OLD in Path("a/stack.yml").read_text()


def test_a_held_image_is_named_and_not_moved(repo, monkeypatch, tmp_path_factory, capsys):
    temp = tmp_path_factory.mktemp("runner")
    monkeypatch.setenv("RUNNER_TEMP", str(temp))
    kept = "ghcr.io/xore-inc/base-keycloak:26"
    repo(
        files(
            **{
                ".github/images.yml": ROWS.replace("a/image\n", "a/image\n    hold: a decoy\n", 1),
                "k/Dockerfile": f"FROM {kept}@{OLD}\nFROM {BASE}@{OLD}\n",
            }
        )
    )
    digests = temp / "digests.json"
    digests.write_text(json.dumps({A: NEW}))
    monkeypatch.setattr(sys, "argv", ["images.py", "pin", str(digests)])
    images.main()
    assert OLD in Path("a/stack.yml").read_text()
    assert (temp / "held.txt").read_text() == (
        f"Not moved (a decoy): a/stack.yml: {A}, newest is {NEW}\n"
    )

    monkeypatch.setattr(images, "digest_of", lambda ref: NEW)
    monkeypatch.setattr(images, "brings", lambda *_: ([], True))
    monkeypatch.setattr(sys, "argv", ["images.py", "base", "--hold", "k/"])
    images.main()
    assert Path("a/image/Dockerfile").read_text() == f"FROM {BASE}@{NEW}\n"
    assert Path("k/Dockerfile").read_text() == f"FROM {kept}@{OLD}\nFROM {BASE}@{OLD}\n"
    assert kept in (temp / "held.txt").read_text()

    monkeypatch.setattr(sys, "argv", ["images.py", "base", "--hold", "typo/"])
    with pytest.raises(SystemExit, match="no such path"):
        images.main()


def test_a_base_image_on_hold_stays_wherever_it_is_pinned(repo, monkeypatch, tmp_path_factory):
    temp = tmp_path_factory.mktemp("runner")
    monkeypatch.setenv("RUNNER_TEMP", str(temp))
    kept = f"ghcr.io/xore-inc/base-ollama:0.40@{OLD}"
    repo(files(**{"x/stack.yml": f"image: {kept}\n", "y/stack.yml": f"image: {kept}\n"}))
    monkeypatch.setattr(images, "digest_of", lambda ref: NEW)
    monkeypatch.setattr(images, "brings", lambda *_: ([], True))
    monkeypatch.setattr(sys, "argv", ["images.py", "base", "--hold", "base-ollama"])
    images.main()
    assert BASE + "@" + NEW in Path("a/image/Dockerfile").read_text()
    assert kept in Path("x/stack.yml").read_text() and kept in Path("y/stack.yml").read_text()
    assert (temp / "held.txt").read_text().count("base-ollama:0.40, newest is") == 2

    monkeypatch.setattr(sys, "argv", ["images.py", "base", "--hold", "base-typo"])
    with pytest.raises(SystemExit, match="not pinned here"):
        images.main()


def settings(recipe=None, user="root"):
    return {"User": user, "Labels": {images.RECIPE: recipe} if recipe else None}


@pytest.mark.parametrize(
    ("was", "now", "same_packages", "moves"),
    [
        (settings("a"), settings("a"), True, False),
        (settings("a"), settings("a"), False, True),
        (settings("a"), settings("b"), True, True),
        # The pinned image is from before the label.
        (settings(), settings("a"), True, False),
        (settings(), settings("a"), False, True),
        (settings(), settings("a", user="nobody"), True, True),
    ],
)
def test_a_plain_rebuild_moves_no_base_pin(repo, monkeypatch, was, now, same_packages, moves):
    repo(files())
    monkeypatch.setattr(images, "digest_of", lambda ref: NEW)
    monkeypatch.setattr(images, "config", lambda ref: dict(was if OLD in ref else now))
    monkeypatch.setattr(
        images.packages,
        "scan",
        lambda ref: {"apk: musl": ["1" if same_packages or OLD in ref else "2"]},
    )
    monkeypatch.setattr(sys, "argv", ["images.py", "base"])
    images.main()
    assert (NEW in Path("a/image/Dockerfile").read_text()) is moves


@pytest.mark.parametrize(
    ("key", "value", "name"),
    [
        ("Cmd", ["serve", "--other"], "command"),
        ("Entrypoint", ["/new.sh"], "entry point"),
        ("User", "nobody", "user"),
        ("Env", ["PATH=/bin", "DEBUG=1"], "environment"),
        ("ExposedPorts", {"81/tcp": {}}, "ports"),
        ("WorkingDir", "/srv", "working directory"),
        ("Healthcheck", {"Test": ["CMD", "true"]}, "health check"),
        ("Shell", ["/bin/ash", "-c"], "Shell"),
    ],
)
def test_other_start_settings_move_the_pin_and_are_named(
    repo, monkeypatch, capsys, tmp_path_factory, key, value, name
):
    """Same recipe, same packages: a parent that now starts differently still counts."""
    temp = tmp_path_factory.mktemp("runner")
    monkeypatch.setenv("RUNNER_TEMP", str(temp))
    repo(files())
    before = {"Env": ["PATH=/bin"], "Cmd": ["serve"], "Labels": {images.RECIPE: "a"}}
    after = {**before, key: value}
    monkeypatch.setattr(images, "digest_of", lambda ref: NEW)
    monkeypatch.setattr(images, "config", lambda ref: before if OLD in ref else after)
    monkeypatch.setattr(images.packages, "scan", lambda ref: {"apk: musl": ["1"]})
    monkeypatch.setattr(sys, "argv", ["images.py", "base"])
    images.main()
    assert NEW in Path("a/image/Dockerfile").read_text()
    line = f"Starts differently, read before the deploy: {BASE}: {name}\n"
    assert (temp / "settings.txt").read_text() == line
    assert line in capsys.readouterr().out
    # The names only: a setting's value can be long and says nothing here.
    assert "--other" not in line and "DEBUG" not in line


def test_a_held_image_that_starts_differently_is_named_and_stays(
    repo, monkeypatch, tmp_path_factory
):
    temp = tmp_path_factory.mktemp("runner")
    monkeypatch.setenv("RUNNER_TEMP", str(temp))
    repo(files())
    monkeypatch.setattr(images, "digest_of", lambda ref: NEW)
    monkeypatch.setattr(images, "config", lambda ref: {"User": "a" if OLD in ref else "b"})
    monkeypatch.setattr(sys, "argv", ["images.py", "base", "--hold", "base-alpine"])
    images.main()
    assert OLD in Path("a/image/Dockerfile").read_text()
    assert "user" in (temp / "settings.txt").read_text()
    assert "base-alpine:3.25, newest is" in (temp / "held.txt").read_text()


def test_the_config_is_read_as_built_and_a_new_build_time_is_no_change(monkeypatch):
    def skopeo(args, **_):
        assert "--raw" in args and "--config" in args
        created = "2026-01-01" if OLD in args[-1] else "2026-02-02"
        config = {"Healthcheck": {"Test": ["CMD", "true"]}, "Labels": {"built": created}}
        text = json.dumps({"created": created, "config": config})
        return subprocess.CompletedProcess(args, 0, text, "")

    monkeypatch.setattr(images.subprocess, "run", skopeo)
    was, now = images.config(f"x@{OLD}"), images.config(f"x@{NEW}")
    assert "Healthcheck" in was
    assert images.changed_settings(was, now) == []
