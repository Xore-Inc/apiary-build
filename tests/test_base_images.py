import json

import base_images
import packages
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
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: (0, 0))
    monkeypatch.setattr(base_images, "age", lambda row, now: base_images.timedelta(days=4))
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
    monkeypatch.setattr(
        base_images, "fixable_findings", lambda ref: (3, 0) if "alpine" in ref else (0, 2)
    )
    assert plan(capsys) == {"alpine-3.25": "findings (3)", "go-1": "medium (2)"}
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: (0, 0))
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


def test_a_medium_finding_counts_only_where_a_rebuild_installs_the_fix(monkeypatch):
    def rows(*severities: str) -> list[dict]:
        return [{"Severity": s} for s in severities]

    class Done:
        returncode = 0
        stdout = json.dumps(
            {
                "Results": [
                    {"Class": "os-pkgs", "Vulnerabilities": rows("HIGH", "MEDIUM", "MEDIUM")},
                    {"Class": "lang-pkgs", "Vulnerabilities": rows("CRITICAL", "MEDIUM")},
                ]
            }
        )

    monkeypatch.setattr(base_images.subprocess, "run", lambda *a, **k: Done())
    assert base_images.fixable_findings("x") == (2, 2)
    Done.returncode = 1
    assert base_images.fixable_findings("x") is None


def test_only_the_oldest_images_are_rebuilt_for_their_age(tree, capsys, monkeypatch):
    days = {"alpine-3.25": 20, "go-1": 30}
    monkeypatch.setattr(
        base_images, "age", lambda row, now: base_images.timedelta(days=days[row["dir"]])
    )
    monkeypatch.setattr(base_images, "AGED_PER_RUN", 1)
    base_images.main(["plan"])
    out = capsys.readouterr()
    assert [(r["dir"], r["reasons"], r["compare"]) for r in json.loads(out.out)] == [
        ("go-1", "age (30 days)", True)
    ]
    assert "alpine-3.25: age (20 days), left for a later run" in out.err
    # Another reason is no age rebuild: its tag moves without a comparison.
    base_images.main(["plan", "--force"])
    assert not any(r["compare"] for r in json.loads(capsys.readouterr().out))


def test_the_age_is_that_of_the_newest_clean_build(monkeypatch):
    row = {"image": "r/base-x", "tag": "1"}
    now = base_images.datetime(2026, 12, 21, 11, tzinfo=base_images.UTC)
    built = {"r/base-x:1": {"Created": "2026-12-01T10:00:00.123456789Z"}}
    monkeypatch.setattr(base_images, "inspect_image", built.get)
    assert base_images.age(row, now).days == 20
    built["r/base-x:1-newest"] = {"Created": "2026-12-20T10:00:00Z"}
    assert base_images.age(row, now).days == 1
    built.clear()
    assert base_images.age(row, now).days == 0


def test_a_new_compiler_moves_in_the_definitions_that_build_with_it(tree, tmp_path, monkeypatch):
    repo, _ = tree
    ours = "ghcr.io/xore-inc/base-golang:1.27"
    tool = f"FROM {ours}@{A} AS build\nFROM alpine:3.25@{A}\n"
    repo(
        {
            "base-images/images.yml": ROWS.replace(
                'dir: go-1, name: go, tag: "1"', 'dir: go-1, name: golang, tag: "1.27"'
            ),
            "base-images/alpine-3.25/Dockerfile": tool,
        }
    )
    monkeypatch.setattr(base_images, "resolve_digest", lambda ref: B if ref == ours else A)
    base_images.main(["bump-compilers"])
    text = (tmp_path / "base-images/alpine-3.25/Dockerfile").read_text()
    assert text == tool.replace(f"{ours}@{A}", f"{ours}@{B}")
    assert (tmp_path / "base-images/go-1/Dockerfile").read_text() == f"FROM golang:1@{A}\n"


def test_same_packages_ignores_build_dates_and_the_program_itself(monkeypatch, capsys):
    def image(version: str, day: str) -> dict:
        rows = [
            {"Name": "openssl", "Version": version, "Release": "r1"},
            {"Name": "cowrie", "Version": f"0.1.dev1+gabc.d{day}"},
            {"Name": "main", "Version": day, "Relationship": "root"},
        ]
        env = {"config": {"Env": ["PYTHON_VERSION=3.15.1", "PATH=/bin"]}}
        return {
            "Metadata": {"ImageConfig": env},
            "Results": [{"Type": "alpine", "Packages": rows}],
        }

    docs = {"old": image("3.5.1", "20261201"), "same": image("3.5.1", "20261220")}
    docs["new"] = image("3.5.2", "20261220")
    monkeypatch.setattr(packages, "scan", lambda ref: packages.listed(docs[ref]))
    assert base_images.main(["same-packages", "same", "old"]) == 0
    assert base_images.main(["same-packages", "new", "old"]) == 1
    assert "openssl 3.5.1-r1 -> 3.5.2-r1" in capsys.readouterr().out


def test_a_medium_finding_that_stays_is_not_tried_every_day(tree, capsys, monkeypatch):
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: (0, 5))
    base_images.main(["plan"])
    assert [r["compare"] for r in json.loads(capsys.readouterr().out)] == [True, True]
    monkeypatch.setattr(base_images, "age", lambda row, now: base_images.timedelta(days=1))
    base_images.main(["plan"])
    out = capsys.readouterr()
    assert json.loads(out.out) == [] and "medium (5), built 1 days ago" in out.err
    # A high finding is answered at once, and its tag moves without a comparison.
    monkeypatch.setattr(base_images, "fixable_findings", lambda ref: (1, 5))
    base_images.main(["plan"])
    assert [r["compare"] for r in json.loads(capsys.readouterr().out)] == [False, False]


def test_the_recipe_ignores_digests_and_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setattr(base_images, "REPO_ROOT", tmp_path)
    row, dockerfile = {"dockerfile": "Dockerfile"}, tmp_path / "Dockerfile"

    def hashes(digest, user):
        dockerfile.write_text(f"FROM alpine:3.25@sha256:{digest * 64}\nUSER {user}\n")
        return base_images.definition_hash(row), base_images.recipe_hash(row)

    first, newer, other = hashes("1", "root"), hashes("2", "root"), hashes("1", "nobody")
    assert first[0] != newer[0] and first[1] == newer[1]
    assert first[1] != other[1]
