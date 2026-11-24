"""Index the MoneyThumb export: read the zip as a stream, print totals only, write a per-record index.

Console: counts only, every line screened (``mt.screen``). Row-level results (one line per record) go to
``<out>/export_index.tsv``, which must be outside the repository (normally ``MT_DATA\\work\\index``).

Per record it notes: the export month (from the member name, not the statement dates), the application id,
the error flag, whether ``data`` decodes, which of the 21 sections are present, how many accounts and
deposits it has, and how many checked numbers do not parse in the export's plain format.

Members for the test months (Aug-Sep 2026 and later) are never opened, only counted.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import time
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from mt.fake_export import SECTION_ORDER, TRANS_SECTIONS
from mt.screen import shape

FIRST_TEST_MONTH = "2026-08"  # this month and later are never read
MEMBER = re.compile(r"^statementdata/statementdata_(\d{4}-\d{2})(_upto_\d{4}-\d{2}-\d{2})?\.jsonl\.gz$")
MANIFEST = "statementdata/MANIFEST.tsv"

PLAIN = re.compile(r"^-?(?:\d+|\d*\.\d+)$")  # "1234.56", "-.45", "12"
COUNT = re.compile(r"^\d+$")
ACCOUNT_MONEY = ["starting_balance", "ending_balance", "total_credits", "total_debits", "true_credits",
                 "non-true_credits"]
ACCOUNT_COUNTS = ["#_credits", "#_debits"]

INDEX_COLUMNS = ["member_month", "line", "application_id", "export_month", "part_month", "error", "data_ok",
                 "sections", "missing_sections", "extra_sections", "accounts", "credittrans", "bad_numbers"]


@dataclass
class Totals:
    members_read: int = 0
    members_skipped_test_months: int = 0
    members_other: int = 0
    records: int = 0
    by_month: Counter = field(default_factory=Counter)
    error: int = 0
    error_message: int = 0
    data_not_string: int = 0
    data_not_json: int = 0
    no_accounts: int = 0
    missing_sections: int = 0
    extra_sections: int = 0
    bad_numbers_records: int = 0
    record_failures: Counter = field(default_factory=Counter)  # exception type name -> count
    section_present: Counter = field(default_factory=Counter)
    bad_shapes: Counter = field(default_factory=Counter)  # (group, shape) -> count; shapes only, never values
    accounts: int = 0
    credittrans_rows: int = 0
    manifest_lines: int = 0
    manifest_count_match: int = 0
    manifest_size_match: int = 0  # = stored .gz size
    manifest_size_match_unzipped: int = 0  # = size after gunzip
    manifest_sha_match: int = 0
    manifest_missing: int = 0


class _HashingReader:
    """Reads a member's stored bytes and keeps their size and sha256, for the MANIFEST check."""

    def __init__(self, f):
        self.f = f
        self.sha = hashlib.sha256()
        self.size = 0

    def read(self, n: int = -1) -> bytes:
        b = self.f.read(n)
        self.sha.update(b)
        self.size += len(b)
        return b

    def drain(self) -> None:
        while self.read(1 << 20):
            pass


def _bad_numbers(data: dict, totals: Totals) -> int:
    """How many checked numbers are not in the plain format. Notes their shapes (never values)."""
    bad = 0

    def check(group: str, value, pattern: re.Pattern[str]) -> None:
        nonlocal bad
        if value in ("", None):
            return
        if not isinstance(value, str) or not pattern.match(value):
            bad += 1
            totals.bad_shapes[group, shape(str(value))[:24]] += 1

    for name in TRANS_SECTIONS:
        for row in (data.get(name) or {}).get("data") or []:
            check("transaction amount", row.get("amount"), PLAIN)
    for row in (data.get("accountslist") or {}).get("data") or []:
        for f in ACCOUNT_MONEY:
            check("accountslist money", row.get(f), PLAIN)
        for f in ACCOUNT_COUNTS:
            check("accountslist count", row.get(f), COUNT)
    for row in (data.get("dailybalance") or {}).get("data") or []:
        for k, v in row.items():
            if k.endswith("_balance"):
                check("dailybalance", v, PLAIN)
    return bad


def _index_record(rec: dict, totals: Totals) -> dict:
    out = {
        "application_id": rec.get("application_id", ""),
        "error": int(bool(rec.get("error"))),
        "data_ok": 0, "sections": 0, "missing_sections": 0, "extra_sections": 0,
        "accounts": 0, "credittrans": 0, "bad_numbers": 0,
    }
    totals.error += out["error"]
    totals.error_message += int(bool(rec.get("error_message")))
    raw = rec.get("data")
    if not isinstance(raw, str):
        totals.data_not_string += 1
        return out
    try:
        data = json.loads(raw)
    except ValueError:
        totals.data_not_json += 1
        return out
    if not isinstance(data, dict):
        totals.data_not_json += 1
        return out
    out["data_ok"] = 1
    keys = set(data)
    expected = set(SECTION_ORDER)
    out["sections"] = len(keys & expected)
    out["missing_sections"] = len(expected - keys)
    out["extra_sections"] = len(keys - expected)
    totals.missing_sections += int(out["missing_sections"] > 0)
    totals.extra_sections += int(out["extra_sections"] > 0)
    for k in keys & expected:
        totals.section_present[k] += 1
    out["accounts"] = len((data.get("accountslist") or {}).get("data") or [])
    out["credittrans"] = len((data.get("credittrans") or {}).get("data") or [])
    totals.accounts += out["accounts"]
    totals.credittrans_rows += out["credittrans"]
    totals.no_accounts += int(out["accounts"] == 0)
    out["bad_numbers"] = _bad_numbers(data, totals)
    totals.bad_numbers_records += int(out["bad_numbers"] > 0)
    return out


def check_out_dir(out: Path, repo: Path) -> None:
    """Row-level output must never land inside the repository."""
    out_r, repo_r = out.resolve(), repo.resolve()
    if out_r == repo_r or repo_r in out_r.parents:
        raise ValueError("output folder is inside the repository; use MT_DATA\\work\\index")


def build_index(zip_path: Path, out_dir: Path, repo: Path, progress=None, final_run: bool = False) -> Totals:
    """final_run: also read the test months. Only for the one final run on the test laptop (STARTER.md §4)."""
    check_out_dir(out_dir, repo)
    out_dir.mkdir(parents=True, exist_ok=True)
    totals = Totals()
    manifest: dict[str, list[str]] = {}
    with zipfile.ZipFile(zip_path) as zf, open(out_dir / "export_index.tsv", "w", newline="", encoding="utf-8") as fo:
        writer = csv.writer(fo, delimiter="\t", lineterminator="\n")
        writer.writerow(INDEX_COLUMNS)
        names = zf.namelist()
        if MANIFEST in names:
            for line in zf.read(MANIFEST).decode("utf-8").splitlines():
                parts = line.split("\t")
                if len(parts) == 4:
                    manifest[parts[0]] = parts
            totals.manifest_lines = len(manifest)
        for name in names:
            m = MEMBER.match(name)
            if not m:
                totals.members_other += int(name != MANIFEST)
                continue
            month = m.group(1)
            tag = month + (m.group(2) or "")
            if month >= FIRST_TEST_MONTH and not final_run:
                totals.members_skipped_test_months += 1  # never opened
                continue
            totals.members_read += 1
            n = 0
            unzipped = 0
            with zf.open(name) as raw:
                hr = _HashingReader(raw)
                with gzip.GzipFile(fileobj=hr, mode="rb") as gz:
                    for n, line in enumerate(gz, start=1):
                        totals.records += 1
                        unzipped += len(line)
                        totals.by_month[tag] += 1
                        try:
                            row = _index_record(json.loads(line), totals)
                        except Exception as exc:  # count by type only: messages may hold data
                            totals.record_failures[type(exc).__name__] += 1
                            row = {"application_id": "", "error": "", "data_ok": 0}
                        writer.writerow([
                            tag, n, row.get("application_id", ""), month, int(bool(m.group(2))),
                            *(row.get(c, "") for c in INDEX_COLUMNS[5:]),
                        ])
                        if progress and totals.records % 5000 == 0:
                            progress(totals.records)
                hr.drain()
            entry = manifest.get(tag)
            if entry is None:
                totals.manifest_missing += 1
            else:
                totals.manifest_count_match += int(entry[1] == str(n))
                totals.manifest_size_match += int(entry[2] == str(hr.size))
                totals.manifest_size_match_unzipped += int(entry[2] == str(unzipped))
                totals.manifest_sha_match += int(entry[3].lower() == hr.sha.hexdigest())
    return totals


def report(t: Totals, seconds: float) -> list[str]:
    """Console lines: counts only."""
    read = t.members_read
    lines = [
        f"Members read: {read}   skipped (test months, not opened): {t.members_skipped_test_months}"
        f"   other files: {t.members_other}",
        f"Records: {t.records}   accounts (accountslist rows): {t.accounts}   deposits (credittrans rows): "
        f"{t.credittrans_rows}",
        "",
        "Records per export month:",
        *(f"  {m}  {c}" for m, c in sorted(t.by_month.items())),
        "",
        f"Records with error flag: {t.error}   with an error message: {t.error_message}",
        f"data not a string: {t.data_not_string}   data not valid JSON: {t.data_not_json}",
        f"Records with no accounts: {t.no_accounts}",
        f"Records missing a section: {t.missing_sections}   with an extra section: {t.extra_sections}",
        f"Records with numbers that do not parse: {t.bad_numbers_records}",
        f"Records that failed to index: {sum(t.record_failures.values())}"
        + (f"  ({', '.join(f'{k} {v}' for k, v in t.record_failures.most_common())})" if t.record_failures else ""),
        "",
        "Sections present (records):",
        *(f"  {s:<20} {t.section_present[s]}" for s in SECTION_ORDER),
        "",
        f"MANIFEST lines: {t.manifest_lines}   members not in MANIFEST: {t.manifest_missing}",
        f"MANIFEST matches (of {read} members read): record count {t.manifest_count_match}, "
        f"byte size = .gz size {t.manifest_size_match} / = unzipped size {t.manifest_size_match_unzipped}, "
        f"sha256 of .gz {t.manifest_sha_match}",
    ]
    if t.bad_shapes:
        lines += ["", "Most common shapes of numbers that do not parse (digits -> 9, words -> W):"]
        lines += [f"  {g}: '{s}'  {c}" for (g, s), c in t.bad_shapes.most_common(10)]
    lines += ["", f"Done in {round(seconds)} s."]
    return lines


def run(zip_path: Path, out_dir: Path, repo: Path, say, final_run: bool = False) -> Totals:
    start = time.monotonic()
    if final_run:
        say("Final test run: the test months are read.")
    totals = build_index(zip_path, out_dir, repo, progress=lambda n: say(f"  ... {n} records"), final_run=final_run)
    for line in report(totals, time.monotonic() - start):
        say(line)
    return totals
