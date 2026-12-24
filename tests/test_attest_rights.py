"""Only reuse-attest.yml signs, never for a pull request, and every publisher goes through it."""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
SIGNING = {"id-token", "attestations"}


def jobs():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for name, job in yaml.safe_load(path.read_text())["jobs"].items():
            yield path.name, name, job


def test_no_job_with_steps_signs_except_the_attest_job():
    holders = [
        (file, name)
        for file, name, job in jobs()
        if "steps" in job and SIGNING & set(job.get("permissions", {}))
    ]
    assert holders == [("reuse-attest.yml", "attest")]


def test_the_attest_job_is_closed_to_pull_requests():
    job = yaml.safe_load((WORKFLOWS / "reuse-attest.yml").read_text())["jobs"]["attest"]
    assert job["if"].startswith("github.event_name != 'pull_request' && ")
    assert "refs/heads/main" in job["if"]


@pytest.mark.parametrize("file", ["reuse-images.yml", "base-images.yml"])
def test_every_publisher_signs_what_it_published(file):
    workflow = yaml.safe_load((WORKFLOWS / file).read_text())["jobs"]
    uploads = [
        step["with"]["name"]
        for step in workflow["build"]["steps"]
        if step.get("uses", "").startswith("actions/upload-artifact@")
    ]
    assert any(name.startswith("attest-") for name in uploads)
    assert workflow["attest"]["uses"] == "./.github/workflows/reuse-attest.yml"
    assert "attest" in workflow["gate"]["needs"]


def test_images_are_published_from_main_and_tags_only():
    """The same condition as the signing: a run on another branch builds and stops there."""
    images = yaml.safe_load((WORKFLOWS / "reuse-images.yml").read_text())["jobs"]
    attest = yaml.safe_load((WORKFLOWS / "reuse-attest.yml").read_text())["jobs"]["attest"]
    assert images["plan"]["outputs"]["publish"] == "${{ " + attest["if"] + " }}"
    publishing = [
        step
        for step in images["build"]["steps"]
        if step.get("with", {}).get("push") is True
        or step.get("uses", "").startswith(("docker/login-action@", "actions/upload-artifact@"))
    ]
    assert len(publishing) == 3
    assert {step["if"] for step in publishing} == {"needs.plan.outputs.publish == 'true'"}
    assert "needs.plan.outputs.publish == 'true'" in images["bump"]["if"]


def test_base_images_are_published_from_main_and_tags_only():
    base = yaml.safe_load((WORKFLOWS / "base-images.yml").read_text())["jobs"]
    attest = yaml.safe_load((WORKFLOWS / "reuse-attest.yml").read_text())["jobs"]["attest"]
    assert base["plan"]["outputs"]["publish"] == "${{ " + attest["if"] + " }}"
    steps = base["build"]["steps"]
    build = next(s for s in steps if s.get("id") == "build")
    assert build["with"]["push"] == "${{ needs.plan.outputs.publish == 'true' }}"
    writing = [
        step["if"]
        for step in steps
        if step.get("uses", "").startswith(("docker/login-action@", "actions/upload-artifact@"))
        or "imagetools create" in step.get("run", "")
    ]
    assert set(writing) == {"needs.plan.outputs.publish == 'true'"} and len(writing) == 4
    assert "needs.plan.outputs.publish == 'true'" in base["upstream"]["if"]
