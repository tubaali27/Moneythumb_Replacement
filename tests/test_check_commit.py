"""The commit check refuses data files and secrets.

Every sample secret is assembled at run time, so this file itself passes the check.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import check_commit as cc

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "tools" / "check_commit.py"


def rules(path: str, text: str | bytes = b"") -> set[str]:
    data = text.encode() if isinstance(text, str) else text
    return {f.rule for f in cc.check_file(path, data)}


@pytest.mark.parametrize(
    "path",
    ["a.pdf", "A.PDF", "x.csv", "x.json", "x.jsonl", "x.jsonl.gz", "x.zip", "x.xlsx", "x.tsv", "x.pdf.txt",
     "x.parquet", "x.pkl"],
)
def test_data_file_types_refused(path):
    assert "data-file-type" in rules(path)


@pytest.mark.parametrize("path", ["mt-data/notes.txt", "C:\\mt-data\\x.txt", "work/x.py", "moneythumb-data/a.md"])
def test_data_folders_refused(path):
    assert "data-folder" in rules(path)


@pytest.mark.parametrize("path", [".env", ".env.local", "id_rsa"])
def test_secret_files_refused(path):
    assert "blocked-name" in rules(path)


@pytest.mark.parametrize(
    "magic, rule",
    [(b"%" + b"PDF-1.7\n", "pdf-content"), (b"PK\x03\x04rest", "zip-content"), (b"\x1f\x8bxx", "gzip-content")],
)
def test_renamed_data_files_refused(magic, rule):
    assert rule in rules("innocent.txt", magic)


def test_over_1mb_refused():
    assert "over-1MB" in rules("big.txt", b"a" * (cc.MAX_BYTES + 1))
    assert "over-1MB" not in rules("ok.txt", b"a" * cc.MAX_BYTES)


def test_long_line_is_fast():
    """One long line just under 1 MB must not make the rules slow (a leading \\w* made it quadratic)."""
    import time

    start = time.perf_counter()
    rules("long.txt", b"a" * (cc.MAX_BYTES - 1))
    assert time.perf_counter() - start < 5


SECRETS = {
    "private-key": "-----BEGIN " + "RSA PRIVATE KEY-----",
    "aws-key": "AKIA" + "Q" * 16,
    "github-token": "ghp_" + "a1" * 18,
    "anthropic-key": "sk-" + "ant-" + "x" * 30,
    "openai-key": "sk-" + "proj-" + "y" * 30,
    "slack-token": "xox" + "b-" + "1" * 12,
    "google-key": "AIza" + "B" * 35,
    "jwt": "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + "." + "c" * 12,
    "password-in-url": "postgres://user:" + "hunter2" + "@host/db",
    "secret-assignment": "api_key = '" + "Z" * 20 + "'",
    "ssn": "id " + "123" + "-45-" + "6789" + " here",
    "card-number": "card " + "4111 " * 3 + "1111",
    "long-account-number": "acct " + "1234" + "5678" + "9012",
}


@pytest.mark.parametrize("rule, text", SECRETS.items())
def test_secrets_refused(rule, text):
    assert rule in rules("code.py", "x = 1\n" + text + "\n")


@pytest.mark.parametrize(
    "text",
    [
        "date = '2026-06-01'",
        "amount = '1234.56'",
        "label = 'xxxx1234'",
        "MAX_BYTES = 1_000_000",
        "n = 1000000",
        "sha = 'ab" + "12345" + "67890" + "cd'",  # digits inside a hex hash
        "token_count = 12",
        "version = '9.2.0'",
    ],
)
def test_ordinary_code_passes(text):
    assert rules("code.py", text) == set()


def test_date_style_version_pin_passes():
    """A package pinned to a date-like version (8 digits after '==') is not an account number."""
    assert rules("requirements.txt", "pdfminer.six==" + "2026" + "0107\n") == set()


@pytest.mark.parametrize("text", ["acct=" + "1234" + "56789", "acct = " + "1234" + "56789", "x: " + "1234" + "5678"])
def test_long_number_after_single_equals_still_refused(text):
    assert "long-account-number" in rules("code.py", text)


def test_findings_never_show_the_value():
    secret = "AKIA" + "Q" * 16
    for f in cc.check_file("code.py", f"k = '{secret}'".encode()):
        assert secret not in str(f)


def test_this_repo_passes():
    """Every tracked file passes (what CI runs). Run from the repo."""
    if shutil.which("git") is None:
        pytest.skip("git not available")
    result = subprocess.run([sys.executable, "-I", str(SCRIPT), "--all"], cwd=REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


@pytest.fixture
def git_repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not available")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=env)
    return tmp_path, env


def run_staged(repo: Path, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(SCRIPT), "--staged"], cwd=repo, env=env,
                          capture_output=True, text=True)


def test_staged_clean_file_passes(git_repo):
    repo, env = git_repo
    (repo / "ok.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "ok.py"], cwd=repo, check=True, env=env)
    result = run_staged(repo, env)
    assert result.returncode == 0, result.stdout


def test_staged_data_file_refused_even_if_forced(git_repo):
    repo, env = git_repo
    (repo / ".gitignore").write_text("*.pdf\n")
    (repo / "statement.pdf").write_bytes(b"%" + b"PDF-1.4\n")
    subprocess.run(["git", "add", "-f", "statement.pdf"], cwd=repo, check=True, env=env)
    result = run_staged(repo, env)
    assert result.returncode == 1
    assert "statement.pdf: data-file-type" in result.stdout


def test_staged_version_is_checked_not_working_copy(git_repo):
    repo, env = git_repo
    f = repo / "notes.txt"
    f.write_text("acct " + "1234" + "5678" + "9012\n")
    subprocess.run(["git", "add", "notes.txt"], cwd=repo, check=True, env=env)
    f.write_text("clean now, but the staged copy is not\n")
    result = run_staged(repo, env)
    assert result.returncode == 1
    assert "long-account-number" in result.stdout
