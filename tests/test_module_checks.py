"""The checks a module repository gets from the shared gates, each on a wrong example."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
PINNED = "example.test/img@sha256:" + "a" * 64


def run(tool, *args):
    command = [str(TOOLS / tool)] if tool.endswith(".sh") else [sys.executable, str(TOOLS / tool)]
    return subprocess.run([*command, *args], capture_output=True, text=True)


def stack(extra="", image=PINNED, node="node.labels.sensor == false"):
    return f"""
services:
  web:
    image: {image}
    {extra}
    healthcheck: {{test: [CMD, "true"]}}
    deploy:
      placement: {{constraints: ["{node}"]}}
      restart_policy: {{condition: any}}
      update_config: {{order: stop-first, failure_action: rollback, monitor: 30s}}
      rollback_config: {{order: stop-first, failure_action: pause}}
      labels: {{apiary.pause: safe, apiary.pause.reason: a test}}
"""


def test_an_unlisted_lock_fails(repo):
    repo({"worker/requirements.lock": "x==1\n", "worker/requirements.txt": "x==1\n"})
    result = run("python-locks.sh")
    assert result.returncode == 1 and "worker/requirements.lock" in result.stderr


def test_a_repository_without_locks_passes(repo):
    repo({"a.txt": "x\n"})
    assert run("python-locks.sh").returncode == 0


def test_a_listed_exposure_passes_and_a_stale_one_fails(repo):
    compose = "services:\n  web:\n    privileged: true\n"
    row = "- {file: compose.yml, service: web, rule: C001, reason: it has to}\n"
    repo({"compose.yml": compose})
    assert run("check-compose-misconfig.py").returncode == 1
    repo({".github/compose-exceptions.yml": row})
    assert run("check-compose-misconfig.py").returncode == 0
    repo({"compose.yml": "services:\n  web: {}\n"})
    assert run("check-compose-misconfig.py").returncode == 1


def test_stack_files_are_read(repo):
    repo({"stacks/x/stack.yml": "services:\n  web:\n    privileged: true\n"})
    assert "C001" in run("check-compose-misconfig.py").stderr


def test_a_good_stack_passes(repo):
    repo({"addons/web/stack.yml": stack()})
    result = run("check-swarm-stacks.py")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("text", "said"),
    [
        (stack(image="nginx:latest"), "pinned by digest"),
        (stack(extra="build: ."), "cannot build"),
        (stack(extra="restart: always"), "restart"),
    ],
)
def test_a_wrong_stack_fails(repo, text, said):
    repo({"addons/web/stack.yml": text})
    result = run("check-swarm-stacks.py")
    assert result.returncode == 1 and said in result.stderr


def test_a_port_must_be_listed_where_the_lists_are(repo):
    ports = "ports: [{published: 23, target: 23, mode: host}]\n    networks: [n]"
    repo({"stacks/web/stack.yml": stack(extra=ports, node="node.labels.sensor == true")})
    assert run("check-swarm-stacks.py").returncode == 0
    repo({"ops/firewall/hosts/homeserver-swarm-host-ports.txt": "tcp 22\n"})
    assert "is not in" in run("check-swarm-stacks.py").stderr


def test_a_changed_config_needs_a_new_name(repo):
    text = stack() + "configs:\n  c: {external: true, name: c_v1, x-apiary-file: c.txt}\n"
    repo({"stacks/web/stack.yml": text, "stacks/web/c.txt": "1\n"})
    assert run("check-swarm-stacks.py", "--record-configs").returncode == 0
    repo({"stacks/web/c.txt": "2\n"})
    assert "c_v2" in run("check-swarm-stacks.py").stderr


def test_a_worker_with_an_api_credential_fails(repo):
    env = "environment: {WORKER_LOOPS: a, BACKEND_ROLE: worker, SERVICE_TOKEN_FILE: /x}"
    repo({"stacks/web/stack.yml": stack(extra=env)})
    assert run("check-backend-boot-contract.py").returncode == 1


def test_a_local_time_with_a_z_fails(repo):
    stamp = 'print(time.strftime("%Y-%m-%dT%H:%M:%SZ"))'  # utc-verified: the wrong example
    repo({"a.py": f"import time\n{stamp}\n"})
    assert run("check-timestamp-utc.py").returncode == 1


def test_a_broken_link_fails(repo):
    repo({"README.md": "[x](gone.md)\n"})
    assert run("check-doc-links.py").returncode == 1


def report(tmp_path, *targets, severity=None):
    results = [{"Target": t, "Type": k, "Vulnerabilities": []} for t, k in targets]
    if severity:
        results[0]["Vulnerabilities"] = [
            {
                "Severity": severity,
                "VulnerabilityID": "X-1",
                "PkgName": "p",
                "InstalledVersion": "1",
            }
        ]
    path = tmp_path / "report.json"
    path.write_text(json.dumps({"Results": results}))
    return str(path)


def test_the_audit_fails_on_a_finding_and_on_a_file_it_did_not_read(repo, tmp_path_factory):
    out = tmp_path_factory.mktemp("report")
    repo({"go.mod": "module x\n", "a/requirements.txt": "x==1\n"})
    both = [("go.mod", "gomod"), ("a/requirements.txt", "pip")]
    assert run("check-dependency-audit.py", report(out, *both)).returncode == 0
    assert run("check-dependency-audit.py", report(out, *both, severity="HIGH")).returncode == 1
    assert "read no pip" in run("check-dependency-audit.py", report(out, both[0])).stderr


def test_base_images_of_dockerfiles_compose_and_stacks_are_listed(repo):
    repo(
        {
            "a/Dockerfile": "FROM debian:1 AS b\nFROM b\nFROM scratch\n",
            "compose.yml": "services:\n  p:\n    image: traefik:1\n",
            "addons/web/stack.yml": "services:\n  p:\n    image: ghcr.io/xore-inc/base-redis:8\n",
        }
    )
    listed = run("list-docker-base-images.py").stdout.split()
    assert listed == ["debian:1", "ghcr.io/xore-inc/base-redis:8", "traefik:1"]


def test_every_image_a_stack_pulls_is_listed_but_the_ones_built_from_source(repo):
    services = {
        "a": "registry:3",
        "b": "quay.io/x/y:1",
        "c": "ghcr.io/xore-inc/honeypot-web@sha256:" + "1" * 64,
        "d": "ghcr.io/xore-inc/base-redis:8",
    }
    rows = "".join(f"  {n}:\n    image: {image}\n" for n, image in services.items())
    repo({"stacks/x/stack.yml": "services:\n" + rows})
    listed = run("list-docker-base-images.py").stdout.split()
    assert listed == ["ghcr.io/xore-inc/base-redis:8", "quay.io/x/y:1", "registry:3"]


def test_a_config_file_outside_the_stack_directory_is_not_read(repo):
    text = stack() + "configs:\n  c: {external: true, name: c_v1, x-apiary-file: ../../secret}\n"
    repo({"stacks/web/stack.yml": text, "secret": "1\n"})
    assert run("check-swarm-stacks.py", "--record-configs").returncode == 1
    assert Path(".github/config-versions.json").read_text() == "{}\n"
