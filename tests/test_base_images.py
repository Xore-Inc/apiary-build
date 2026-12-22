import json

import base_images
import pytest

A, B = "sha256:" + "a" * 64, "sha256:" + "b" * 64
ROWS = """images:
  - {dir: alpine-3.25, name: alpine, tag: "3.25", upstream: "alpine:3.25"}
  - {dir: go-1, name: go, tag: "1", upstream: "golang:1"}
"""


@pytest.fixture
def tree(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(base_images, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(base_images, "MANIFEST", tmp_path / "base-images/images.yml")
    first = repo(
        {
            "base-images/images.yml": ROWS,
            "base-images/alpine-3.25/Dockerfile": f"FROM alpine:3.25@{A}\nRUN apk upgrade\n",
            "base-images/go-1/Dockerfile": f"FROM golang:1@{A}\n",
        }
    )
    monkeypatch.setattr(base_images, "resolve_digest", lambda ref: A)
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: 0)
    monkeypatch.setattr(
        base_images,
        "image_label",
        lambda ref, key: base_images.definition_hash(
            next(r for r in base_images.load() if r["image"] + ":" + r["tag"] == ref)
        ),
    )
    return repo, first


def plan(capsys, *args):
    base_images.main(["plan", *args])
    return {r["dir"]: r["reasons"] for r in json.loads(capsys.readouterr().out)}


def test_nothing_to_do_builds_nothing(tree, capsys):
    assert plan(capsys) == {}
    assert set(plan(capsys, "--force")) == {"alpine-3.25", "go-1"}


def test_one_definition_can_be_rebuilt_by_name(tree, capsys):
    assert plan(capsys, "--only", "go-1") == {"go-1": "forced"}
    with pytest.raises(SystemExit):
        plan(capsys, "--only", "go-2")


def test_each_reason_rebuilds(tree, capsys, monkeypatch):
    monkeypatch.setattr(base_images, "resolve_digest", lambda ref: B if "golang" in ref else A)
    assert plan(capsys) == {"go-1": "upstream (aaaaaaaaaaaa -> bbbbbbbbbbbb)"}
    monkeypatch.setattr(base_images, "resolve_digest", lambda ref: A)
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: 3 if "alpine" in ref else 0)
    assert plan(capsys) == {"alpine-3.25": "findings (3)"}
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: 0)
    monkeypatch.setattr(base_images, "image_label", lambda ref, key: None)
    assert set(plan(capsys).values()) == {"not-measured"}


def test_a_pull_request_builds_only_what_it_changes(tree, capsys):
    repo, first = tree
    repo({"base-images/go-1/Dockerfile": f"FROM golang:1@{A}\nRUN true\n"})
    assert plan(capsys, "--changed-since", first) == {"go-1": "changed"}


def test_bump_moves_the_first_from_line(tree, tmp_path, capsys):
    base_images.main(["bump-upstream", "alpine-3.25", B])
    text = (tmp_path / "base-images/alpine-3.25/Dockerfile").read_text()
    assert text == f"FROM alpine:3.25@{B}\nRUN apk upgrade\n"
