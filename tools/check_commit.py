"""Refuse commits that could carry merchant data or secrets.

Used by the git pre-commit hook (``--staged``) and by CI (``--all``). Standard library only, so it can run
with ``python -I`` before any package is installed.

It refuses:
- data file types (by extension, and by content: PDF, zip and gzip files are caught even when renamed);
- paths inside a data folder;
- any file over 1 MB;
- text that looks like a private key, an API key or token, a password in a URL or an assignment,
  an SSN, a card number or a long account number.

Findings name the file, the rule and the line number only. The matched text is never printed, so a
secret is not copied to the screen or into a CI log.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath

MAX_BYTES = 1_000_000  # 1 MB (decimal: the stricter reading)

BLOCKED_EXTENSIONS = {
    ".pdf", ".csv", ".tsv", ".json", ".jsonl", ".ndjson", ".gz", ".zip", ".7z", ".rar", ".tar", ".tgz",
    ".bz2", ".xz", ".xlsx", ".xls", ".xlsm", ".ods", ".parquet", ".feather", ".npz", ".npy", ".pkl",
    ".pickle", ".joblib", ".db", ".sqlite", ".sqlite3", ".ofx", ".qfx", ".qbo",
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp",  # screenshots or scans of statements
    ".pem", ".key", ".p12", ".pfx",
}
BLOCKED_NAMES = {".env", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".netrc", ".pypirc"}
DATA_DIRS = {"mt-data", "moneythumb-data", "data", "raw", "work", "statementdata", "r2_dev", "mt_csv"}

MAGIC = [
    (b"%PDF", "pdf-content"),
    (b"PK\x03\x04", "zip-content"),
    (b"\x1f\x8b", "gzip-content"),
]

# (rule name, compiled pattern). Patterns are written so this file does not match itself.
TEXT_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("openai-key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{20,}")),
    ("stripe-key", re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("azure-key", re.compile(r"(?i)\bAccountKey=[A-Za-z0-9+/=]{40,}")),
    # Scheme length is bounded: an unbounded one made the search quadratic on long lines.
    ("password-in-url", re.compile(r"\b[a-z][a-z0-9+.\-]{0,30}://[^/\s:@]+:[^/\s:@]+@")),
    (
        "secret-assignment",
        re.compile(
            # No leading \w*: it made the search quadratic on long lines. "my_api_key" still matches.
            r"(?i)(?:api[_\-]?key|secret|token|passw(?:or)?d|pwd|credential)\w*\s*[:=]\s*"
            r"[\"'][^\"'\s]{12,}[\"']"
        ),
    ),
    ("ssn", re.compile(r"(?<![\w\-])\d{3}-\d{2}-\d{4}(?![\w\-])")),
    ("card-number", re.compile(r"(?<![\w\-])\d{4}[ \-]\d{4}[ \-]\d{4}(?:[ \-]\d{1,7})?(?![\w\-])")),
    # 8+ digits in a row, not part of a longer word or number (e.g. not inside a hex hash).
    # Only exception: a pinned version right after "==" (some packages use dates as versions).
    ("long-account-number", re.compile(r"(?<![\w.\-])(?<!==)\d{8,}(?![\w.\-])")),
]


@dataclass(frozen=True)
class Finding:
    path: str
    rule: str
    line: int | None = None

    def __str__(self) -> str:
        where = f":{self.line}" if self.line is not None else ""
        return f"{self.path}{where}: {self.rule}"


def check_path(path: str) -> list[Finding]:
    """Rules that need only the file's path."""
    found: list[Finding] = []
    p = PurePosixPath(path.replace("\\", "/"))
    name = p.name.lower()
    if name in BLOCKED_NAMES or name.startswith(".env."):
        found.append(Finding(path, "blocked-name"))
    # Every suffix counts, so "x.pdf.txt" and "x.jsonl.gz" are both caught.
    if any(s.lower() in BLOCKED_EXTENSIONS for s in p.suffixes):
        found.append(Finding(path, "data-file-type"))
    if any(part.lower() in DATA_DIRS for part in p.parts[:-1]):
        found.append(Finding(path, "data-folder"))
    return found


def check_content(path: str, data: bytes) -> list[Finding]:
    """Rules on the file's bytes."""
    found: list[Finding] = []
    if len(data) > MAX_BYTES:
        found.append(Finding(path, "over-1MB"))
    for magic, rule in MAGIC:
        if data.startswith(magic):
            found.append(Finding(path, rule))
    text = data.decode("utf-8", errors="ignore")
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in TEXT_RULES:
            if pattern.search(line):
                found.append(Finding(path, rule, lineno))
    return found


def check_file(path: str, data: bytes) -> list[Finding]:
    return check_path(path) + check_content(path, data)


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


def staged_files() -> list[str]:
    out = _git("diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    return [p for p in out.decode("utf-8").split("\0") if p]


def tracked_files() -> list[str]:
    out = _git("ls-files", "-z")
    return [p for p in out.decode("utf-8").split("\0") if p]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="check the staged version of staged files (default)")
    mode.add_argument("--all", action="store_true", help="check every tracked file (CI)")
    args = parser.parse_args(argv)

    if args.all:
        paths = tracked_files()
        read = lambda p: open(p, "rb").read()  # noqa: E731
    else:
        paths = staged_files()
        read = lambda p: _git("show", f":{p}")  # noqa: E731  (what will be committed, not the working copy)

    findings: list[Finding] = []
    for path in paths:
        findings += check_file(path, read(path))

    if findings:
        print(f"Commit check: {len(findings)} problem(s) in {len({f.path for f in findings})} file(s).")
        for f in findings:
            print(f"  {f}")
        print("Fix the file (remove it, or remove the value). Do not skip or weaken this check.")
        return 1
    print(f"Commit check: {len(paths)} file(s) OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
