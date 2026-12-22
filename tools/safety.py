#!/usr/bin/env python3
"""Refuse secrets, deployment values and private files in a public repository.

  files    the tracked files: private keys, tokens, literal credentials, .env files, captures
           and the values of our own deployment
  history  every commit, through gitleaks (`--binary`)

Exceptions live in .github/safety.yml, each with its reason. An exception that matches no
tracked file and no commit fails the check, so none outlives what it was written for:

  files:
    addons/cowrie/image/honeyfs/opt/app/.env: decoy file for attackers to find
  history:
    path/or/prefix/**: why these findings are not secrets
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

EXCEPTIONS = Path(".github/safety.yml")


def joined(*parts: str) -> str:
    """Put a banned value together at run time, so that this file doesn't contain it."""
    return "".join(parts)


BANNED = {
    joined("xo", "re.ro", "cks"): "our public domain",
    joined("87.1", "06.16", "2.235"): "our VPS address",
    joined("192.1", "68.4", "2.250"): "our homeserver address",
    joined("chang", "eme1", "23"): "a known default password",
}
PATTERNS = {
    "private key": r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    "GitHub token": r"\bgh[opsu]_[A-Za-z0-9]{30,}\b",
    "AWS access key": r"\bAKIA[0-9A-Z]{16}\b",
    "Slack token": r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b",
    "literal credential": r"(?m)^[ \t]*[A-Z][A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY)"
    r"[ \t]*=[ \t]*(?!(?:(?i:change.?me)|DECOY_ONLY|\"?\$[\{\(]|\"?<|$))[^#\s]{8,}",
    "credential in a URL": r"(?i)https?://[^/\s:@]+:[^/\s@]+@"
    r"(?![^/\s:@?#]+\.(?:example|test|invalid|localhost)\b)[^/\s:@?#]+",
}
PRIVATE = {".pcap", ".pcapng", ".qcow2", ".img", ".p12", ".pfx", ".key", ".pem"}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def exceptions(kind: str) -> dict[str, str]:
    if not EXCEPTIONS.is_file():
        return {}
    rules = (yaml.safe_load(EXCEPTIONS.read_text()) or {}).get(kind) or {}
    for path, reason in rules.items():
        if not str(reason or "").strip():
            sys.exit(f"{EXCEPTIONS}: {kind}: {path} has no reason")
    return rules


def excused(path: str, rules: dict[str, str], used: set[str]) -> bool:
    hits = [rule for rule in rules if fnmatch.fnmatchcase(path, rule)]
    used.update(hits)
    return bool(hits)


def scan_text(text: str) -> list[tuple[int, str]]:
    found = [
        (text.lower().index(v.lower()), why)
        for v, why in BANNED.items()
        if v.lower() in text.lower()
    ]
    for why, pattern in PATTERNS.items():
        found += [(m.start(), why) for m in re.finditer(pattern, text)]
    return [(text.count("\n", 0, at) + 1, why) for at, why in sorted(found)]


def scan_files(rules: dict[str, str]) -> tuple[list[str], set[str], int]:
    out: list[str] = []
    used: set[str] = set()
    unread = 0
    for path in git("ls-files").splitlines():
        found: list[tuple[int, str]] = []
        if Path(path).suffix.lower() in PRIVATE:
            found.append((0, "private or captured binary"))
        if Path(path).suffix in {".pyc", ".pyo"}:
            found.append((0, "compiled Python, which .gitignore should cover"))
        if Path(path).name == ".env":
            found.append((0, "a deployment .env file"))
        try:
            found += scan_text(Path(path).read_text(encoding="utf-8"))
        except (UnicodeDecodeError, OSError):
            unread += 1
        if found and not excused(path, rules, used):
            out += [f"{path}:{line}: {why}" for line, why in found]
    return out, used, unread


def scan_history(binary: str, rules: dict[str, str]) -> tuple[list[str], set[str]]:
    if git("rev-parse", "--is-shallow-repository").strip() != "false":
        sys.exit("the clone is shallow: fetch the full history first")
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        command = [binary, "detect", "--source", ".", "--no-banner", "--redact", "--exit-code", "0"]
        subprocess.run([*command, "--report-format", "json", "--report-path", report], check=True)
        findings = json.loads(report.read_text())
    used: set[str] = set()
    return [
        f"{f['File']}:{f.get('StartLine', 0)}: {f.get('RuleID')} in commit {f.get('Commit', '')[:10]}"
        for f in findings
        if not excused(f["File"], rules, used)
    ], used


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("kind", choices=["files", "history"])
    parser.add_argument("--binary", default="gitleaks")
    args = parser.parse_args()
    rules = exceptions(args.kind)
    if args.kind == "files":
        found, used, unread = scan_files(rules)
        print(f"{unread} files are not text and were not read")
    else:
        found, used = scan_history(args.binary, rules)
    found += [f"{EXCEPTIONS}: {args.kind}: {rule} matches nothing" for rule in set(rules) - used]
    for line in sorted(set(found)):
        print(f"::error::{line}")
    print(f"{len(found)} finding(s), {len(used)} exception(s) used")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
