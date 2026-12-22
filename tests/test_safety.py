import io
import sys
import urllib.error

import attribution
import main_green
import pytest
import safety

KEY = "-----BEGIN " + "PRIVATE KEY-----"


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["safety.py", *args])
    return safety.main()


def test_a_clean_repository_passes(repo, monkeypatch):
    repo({"a.txt": "TOKEN=${TOKEN}\nhttps://u:p@host.example/\n"})
    assert run(monkeypatch, "files") == 0


@pytest.mark.parametrize(
    "path,text",
    [
        ("a.txt", KEY),
        ("a.txt", "see https://" + next(iter(safety.BANNED)) + "/"),
        ("a.sh", "API_TOKEN=" + "abcdefgh1234"),
        ("a.txt", "https://user:" + "pass@host.org/"),
        ("x/.env", "A=1"),
        ("trace.pcap", "x"),
        ("__pycache__/a.cpython-315.pyc", "x"),
    ],
)
def test_each_kind_is_found(repo, monkeypatch, capsys, path, text):
    repo({path: text})
    assert run(monkeypatch, "files") == 1
    assert f"::error::{path}:" in capsys.readouterr().out


def test_an_exception_needs_a_reason_and_a_use(repo, monkeypatch, capsys):
    repo({"decoy/key": KEY, ".github/safety.yml": "files:\n  decoy/*: bait for attackers\n"})
    assert run(monkeypatch, "files") == 0
    repo({"decoy/key": "nothing"})
    assert run(monkeypatch, "files") == 1
    assert "matches nothing" in capsys.readouterr().out
    repo({".github/safety.yml": "files:\n  decoy/*:\n"})
    with pytest.raises(SystemExit, match="no reason"):
        run(monkeypatch, "files")


def test_attribution_finds_trailers_and_leaves_prose_alone():
    trailer = "Co-authored-by: " + "Claude <x@example.test>"
    assert attribution.findings(trailer)
    assert not attribution.findings("The Claude API answers with a stream.")


def test_attribution_repeats_a_server_error_but_not_a_refusal(monkeypatch):
    answers = []

    def urlopen(req, timeout):
        code = answers.pop(0)
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)
        return io.BytesIO(b"[1]")

    monkeypatch.setattr(attribution.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(attribution.time, "sleep", lambda seconds: None)
    answers[:] = [503, 200]
    assert attribution._api("https://api.example.test", "t") == [1]
    for codes in ([404, 200], [503, 503, 503, 200]):
        answers[:] = codes
        with pytest.raises(urllib.error.HTTPError):
            attribution._api("https://api.example.test", "t")
        assert answers == [200]


@pytest.mark.parametrize(
    "state,label,code",
    [("success", None, 0), ("failure", None, 1), ("failure", "fixes-main", 0), (None, None, 0)],
)
def test_main_green(tmp_path, monkeypatch, state, label, code):
    event = tmp_path / "event.json"
    labels = f'[{{"name": "{label}"}}]' if label else "[]"
    event.write_text(f'{{"pull_request": {{"labels": {labels}}}}}')
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(sys, "argv", ["main_green.py", "ci.yml"])
    run = state and {"conclusion": state, "html_url": "u"}
    monkeypatch.setattr(main_green, "newest", lambda repo, workflow: run)
    assert main_green.main() == code
