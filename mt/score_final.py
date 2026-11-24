"""Score the final run: our JSON per application against MoneyThumb's answer key. Counts only.

Follows SCORING_RULE_FOR_FINAL_RUN.md (Farwa's one-page rule; built from that description, no code shared):

- Applications: the folders in the list file (297). The denominator is always that number. No output for an
  application, or for a section, is "not equal" for that section.
- MoneyThumb's side: the latest record per application, reading the export's monthly files in month order (the
  last record wins); records with an ``error`` are skipped.
- Unit: one section of one application. It passes when our rows and MoneyThumb's rows are the same multiset.
- Before comparing: dates written ``Jun 1, 2026`` are read as dates; row ids (DT_RowId, id, matches,
  accountidx) are left out; numbers are compared as numbers (``.50`` = ``0.50``, ``25`` = ``25.00``, a ``%``
  sign is dropped).
- Row keys per section: see KEYS below.

Choices the rule does not state (also printed in the report): a missing value (null) equals an empty string;
other text is compared exactly; ISO dates (``2026-06-01``) are compared as text.

A second column counts equal sections among the "fully read" applications: every statement of ours passed the
balance check (nothing left out except parts that are not statements; ``_metadata`` of our JSON).
"""

from __future__ import annotations

import codecs
import datetime as dt
import gzip
import json
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROW_IDS = {"DT_RowId", "id", "matches", "accountidx"}
DATE_AND_AMOUNT = ("credittrans", "truecredittrans", "untruecredittrans", "xferitrans", "xferotrans", "nsftrans",
                   "overtrans", "returnedtrans")
WHOLE_ROW = ("dailybalance", "dailycashflow", "monthlycashflow", "monthlynegativedays", "monthlymca",
             "monthlyrecovery")
SECTIONS = ("metrics", "accountslist", *DATE_AND_AMOUNT, "mcatrans", *WHOLE_ROW)
ACCOUNTSLIST_KEY = ("start_date", "ending_date", "starting_balance", "ending_balance", "total_credits",
                    "total_debits")
MEMBER = re.compile(r"^statementdata/statementdata_(\d{4}-\d{2}(?:_upto_\d{4}-\d{2}-\d{2})?)\.jsonl\.gz$")
NUMBER = re.compile(r"^-?(?:\d+|\d*\.\d+)$")
SHORT_DATE = re.compile(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}$")
STATEMENTS = re.compile(r"Statements: passed (\d+), failed the balance check (\d+), not read (\d+)")
CHOICES = ("null = empty string", "other text compared exactly", "ISO dates compared as text")


def norm(v):
    """One value, ready to compare."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    if not isinstance(v, str):
        return json.dumps(v, sort_keys=True)
    s = v.strip()
    t = s[:-1] if s.endswith("%") else s
    if NUMBER.match(t):
        try:
            return Decimal(t)
        except InvalidOperation:
            return s
    if SHORT_DATE.match(s):
        try:
            return dt.datetime.strptime(s, "%b %d, %Y").date()
        except ValueError:
            return s
    return s


def lender(v) -> str:
    return re.sub(r"\d", "0", " ".join(str(v or "").upper().split()))


def last4(v) -> str:
    return "".join(ch for ch in str(v or "") if ch.isdigit())[-4:]


def row_key(section: str, row):
    if section == "metrics":
        r = list(row) if isinstance(row, (list, tuple)) else [row]
        r += [None] * (3 - len(r))
        return tuple(norm(x) for x in r[:3])
    if not isinstance(row, dict):
        return ("<not a row>", norm(row))
    if section in DATE_AND_AMOUNT:
        return norm(row.get("date")), norm(row.get("amount"))
    if section == "mcatrans":
        return norm(row.get("date")), norm(row.get("amount")), lender(row.get("lender"))
    if section == "accountslist":
        return (last4(row.get("account")), *(norm(row.get(f)) for f in ACCOUNTSLIST_KEY))
    return tuple(sorted(((k, norm(v)) for k, v in row.items() if k not in ROW_IDS), key=lambda kv: kv[0]))


def rows_of(data, section: str) -> list | None:
    """The section's rows, or None when the section is missing."""
    if not isinstance(data, dict) or not isinstance(data.get(section), dict):
        return None
    rows = data[section].get("metricdata" if section == "metrics" else "data")
    return rows if isinstance(rows, list) else None


# A part the reader found is not a bank statement at all (e.g. an application form): it has no balance to check.
NOT_A_STATEMENT = "statement_not_used_not_statement"


def fully_read(data) -> bool:
    """Every statement of ours passed the balance check: at least one passed, and nothing was left out except
    parts that are not statements (``_metadata`` warnings written by mt.pipeline)."""
    meta = data.get("_metadata") if isinstance(data, dict) else None
    if not isinstance(meta, dict) or meta.get("missingBalanceData") is not False:
        return False
    if meta.get("someTransactionsExcludedDueToValidationFailures") is False:
        return True
    warnings = meta.get("warnings")
    return isinstance(warnings, list) and bool(warnings) and set(warnings) <= {NOT_A_STATEMENT}


@dataclass
class Score:
    listed: int = 0
    ours_found: int = 0
    theirs_found: int = 0
    theirs_skipped_error: int = 0
    theirs_bad_records: Counter = field(default_factory=Counter)  # exception type -> count
    fully_read: int = 0
    equal: Counter = field(default_factory=Counter)  # section -> applications equal
    equal_fully_read: Counter = field(default_factory=Counter)
    rows_ours: Counter = field(default_factory=Counter)
    rows_theirs: Counter = field(default_factory=Counter)
    rows_common: Counter = field(default_factory=Counter)
    statements: dict | None = None  # passed / failed / not checked, from the pipeline's printed totals


def read_list(list_file: Path) -> list[str]:
    folders = [ln.strip().rstrip("/\\") for ln in list_file.read_text(encoding="utf-8-sig").splitlines()]
    return list(dict.fromkeys(f for f in folders if f))


def app_id(folder: str) -> str:
    return folder.split("_", 1)[1] if "_" in folder else folder


def load_answer_key(zip_path: Path, wanted: set[str], s: Score) -> dict[str, dict]:
    """application_id -> MoneyThumb's data (latest record without an error)."""
    out: dict[str, dict] = {}
    with zipfile.ZipFile(zip_path) as zf:
        members = sorted((m.group(1), name) for name in zf.namelist() if (m := MEMBER.match(name)))
        for _, name in members:
            with zf.open(name) as raw, gzip.GzipFile(fileobj=raw) as gz:
                for line in gz:
                    try:
                        rec = json.loads(line)
                        a = rec.get("application_id")
                        if a not in wanted:
                            continue
                        if rec.get("error"):
                            s.theirs_skipped_error += 1
                            continue
                        data = rec.get("data")
                        data = json.loads(data) if isinstance(data, str) else data
                        if not isinstance(data, dict):
                            raise ValueError
                        out[a] = data
                    except Exception as exc:  # count by type only: messages may hold data
                        s.theirs_bad_records[type(exc).__name__] += 1
    return out


def read_statement_totals(log: Path) -> dict | None:
    raw = log.read_bytes()  # PowerShell's ">" writes UTF-16 with a BOM; cmd and bash write UTF-8
    utf16 = raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
    text = raw.decode("utf-16") if utf16 else raw.decode("utf-8-sig", "replace")
    for line in text.splitlines():
        m = STATEMENTS.search(line)
        if m:
            return {"passed": int(m[1]), "failed": int(m[2]), "not checked": int(m[3])}
    return None


def score(ours_dir: Path, zip_path: Path, list_file: Path, pipeline_log: Path | None = None) -> Score:
    s = Score()
    folders = read_list(list_file)
    s.listed = len(folders)
    theirs = load_answer_key(zip_path, {app_id(f) for f in folders}, s)
    s.theirs_found = len(theirs)
    for folder in folders:
        p = ours_dir / f"{folder}.json"
        mine = None
        if p.is_file():
            try:
                rec = json.loads(p.read_text(encoding="utf-8"))
                mine = rec.get("data") if isinstance(rec, dict) else None
            except ValueError:
                mine = None
        s.ours_found += mine is not None
        full = mine is not None and fully_read(mine)
        s.fully_read += full
        mt = theirs.get(app_id(folder))
        for section in SECTIONS:
            a, b = rows_of(mine, section), rows_of(mt, section)
            ca = Counter(row_key(section, r) for r in a or [])
            cb = Counter(row_key(section, r) for r in b or [])
            s.rows_ours[section] += sum(ca.values())
            s.rows_theirs[section] += sum(cb.values())
            s.rows_common[section] += sum((ca & cb).values())
            if a is not None and b is not None and ca == cb:
                s.equal[section] += 1
                s.equal_fully_read[section] += full
    if pipeline_log is not None and pipeline_log.is_file():
        s.statements = read_statement_totals(pipeline_log)
    return s


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f}%" if d else "-"


def report(s: Score, notes: list[str] = ()) -> list[str]:
    """Counts only. Percentages with one decimal."""
    out = [
        f"Applications listed: {s.listed}   our JSON files: {s.ours_found}   MoneyThumb records: {s.theirs_found}"
        f"   (skipped with error: {s.theirs_skipped_error}"
        + (", unreadable: " + ", ".join(f"{k} {v}" for k, v in sorted(s.theirs_bad_records.items()))
           if s.theirs_bad_records else "") + ")",
        f"Fully read applications (every statement passed the balance check): {s.fully_read} of {s.listed}",
    ]
    if s.statements:
        st = s.statements
        out.append(f"Balance check (statements): passed {st['passed']}, failed {st['failed']}, "
                   f"not checked {st['not checked']}")
    out += ["", f"{'Section':<20} {'equal / ' + str(s.listed):>12} {'%':>7} {'fully read / ' + str(s.fully_read):>18}"
                f" {'%':>7} {'rows ours':>10} {'rows MT':>10} {'in common':>10}"]
    for sec in SECTIONS:
        out.append(f"{sec:<20} {s.equal[sec]:>12} {_pct(s.equal[sec], s.listed):>7} "
                   f"{s.equal_fully_read[sec]:>18} {_pct(s.equal_fully_read[sec], s.fully_read):>7} "
                   f"{s.rows_ours[sec]:>10} {s.rows_theirs[sec]:>10} {s.rows_common[sec]:>10}")
    out += ["", "Choices the rule does not state: " + "; ".join(CHOICES) + "."]
    out += [f"Note: {n}" for n in notes]
    return out
