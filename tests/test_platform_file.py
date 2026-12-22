import copy
import json
import sys
from pathlib import Path

import platform_file
import pytest

STACK = """
x-apiary-stack: sensor-a
services:
  a:
    image: ghcr.io/xore-inc/honeypot-a@sha256:11
    ports:
    - {target: 22, published: 19024, protocol: tcp, mode: host}
    deploy: {placement: {constraints: [node.labels.sensor == true]}}
networks:
  decoy: {ipam: {config: [{subnet: 10.200.9.0/24}]}}
configs:
  page: {name: sensor-a_page_v1, x-apiary-file: ./page.txt}
"""


def derived(repo, **extra):
    repo({"addons/a/stack.yml": STACK, "addons/a/page.txt": "hi", **extra})
    return platform_file.derive("one")


def other(doc, repo="two", stack="sensor-b"):
    doc = copy.deepcopy(doc)
    doc["repo"] = repo
    doc["stacks"][0]["name"] = stack
    for key in ("ports", "subnets"):
        doc[key][0]["stack"] = stack
    doc["configs"] = {}
    return doc


def test_it_reads_the_stack(repo):
    doc = derived(repo)
    assert doc["stacks"] == [{"name": "sensor-a", "path": "addons/a/stack.yml"}]
    assert doc["ports"][0]["port"] == 19024
    assert doc["subnets"][0]["cidr"] == "10.200.9.0/24"
    assert list(doc["configs"]) == ["sensor-a_page_v1"]
    assert platform_file.problems([doc]) == []


def test_two_repositories_cannot_share_a_port_or_subnet(repo):
    doc = derived(repo)
    twin = other(doc)
    twin["subnets"][0]["cidr"] = "10.200.9.128/25"
    found = "\n".join(platform_file.problems([doc, twin]))
    assert "host port 19024/tcp is used by one:sensor-a and two:sensor-b" in found
    assert "overlaps 10.200.9.0/24" in found


def test_a_public_port_belongs_to_one_stack(repo):
    doc = derived(repo)
    twin = other(doc)
    twin["subnets"], twin["ports"][0]["port"] = [], 19025
    doc["ports"][0]["public_port"] = twin["ports"][0]["public_port"] = 22
    assert "public port 22/tcp" in platform_file.problems([doc, twin])[0]


def test_the_same_port_on_another_host_is_fine_once_the_labels_are_known(repo):
    doc = derived(repo)
    twin = other(doc)
    twin["subnets"] = []
    twin["ports"][0]["node"] = "edge"
    assert platform_file.problems([doc, twin])
    assert platform_file.problems([doc, twin], {"sensor=true": ["home"]}) == []
    assert platform_file.problems([doc, twin], {"sensor=true": ["home", "edge"]})


def test_a_stack_without_a_name_and_a_port_without_a_number_are_refused(repo):
    repo(
        {
            "addons/a/stack.yml": STACK.replace("x-apiary-stack: sensor-a", ""),
            "addons/a/page.txt": "",
        }
    )
    with pytest.raises(SystemExit, match="x-apiary-stack"):
        platform_file.derive("one")
    repo({"addons/a/stack.yml": STACK.replace("19024", '"${PORT}"')})
    with pytest.raises(SystemExit, match="not a number"):
        platform_file.derive("one")


def test_an_old_file_fails_and_write_repairs_it(repo, monkeypatch):
    derived(
        repo,
        **{"platform.extra.json": json.dumps({"sensors": [{"name": "a", "stack": "sensor-a"}]})},
    )
    build = ["platform_file.py", "build", "--repo", "one"]
    monkeypatch.setattr(sys, "argv", build)
    assert platform_file.main() == 1
    monkeypatch.setattr(sys, "argv", [*build, "--write"])
    assert platform_file.main() == 0
    monkeypatch.setattr(sys, "argv", build)
    assert platform_file.main() == 0
    assert json.loads(Path("platform.json").read_text())["sensors"][0]["name"] == "a"


def test_an_entry_for_a_missing_stack_is_refused(repo):
    doc = derived(repo)
    doc["ports"][0]["stack"] = "gone"
    assert "no stack 'gone'" in platform_file.problems([doc])[0]
