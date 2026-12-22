import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/verify-pins.sh"
PIN = "image: ghcr.io/xore-inc/honeypot-{}@sha256:{}\n"


@pytest.fixture
def verify(repo, tmp_path_factory, monkeypatch):
    """Run the script with a gh that refuses the digest 666... and records its calls."""
    repo({"a.yml": PIN.format("a", "1" * 64) + PIN.format("b", "1" * 64)})
    bin_dir = tmp_path_factory.mktemp("bin")
    gh = bin_dir / "gh"
    gh.write_text(f'#!/bin/sh\necho "$3" >>{bin_dir}/calls\ncase $3 in *:6666*) exit 1 ;; esac\n')
    gh.chmod(0o755)
    (bin_dir / "sleep").symlink_to("/bin/true")
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r"}

    def run():
        code = subprocess.run([SCRIPT], env=env, capture_output=True).returncode
        calls = bin_dir / "calls"
        return code, calls.read_text().split() if calls.exists() else []

    return run


def test_current_pins_need_no_check(verify):
    assert verify() == (0, [])


def test_only_new_digests_are_checked(verify):
    Path("a.yml").write_text(PIN.format("a", "2" * 64) + PIN.format("b", "1" * 64))
    code, calls = verify()
    assert code == 0
    assert calls == ["oci://ghcr.io/xore-inc/honeypot-a@sha256:" + "2" * 64]


def test_one_foreign_image_stops_the_bump(verify):
    Path("a.yml").write_text(PIN.format("a", "6" * 64) + PIN.format("b", "2" * 64))
    assert verify()[0] != 0
