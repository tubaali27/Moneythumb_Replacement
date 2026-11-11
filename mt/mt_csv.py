"""Load MoneyThumb's per-application figures (``work\\mt_csv\\<folder>\\<folder>_accountslist.csv``).

One row per account per statement: the answer key for the reader. Column names are the accountslist field
names from docs/EXPORT_SCHEMA.md. Files are UTF-8 with BOM. Values are parsed, never printed.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

NEEDED = ["account", "start_date", "ending_date", "starting_balance", "ending_balance", "total_credits",
          "total_debits", "#_credits", "#_debits", "bank_name"]

_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                           "nov", "dec"])}


@dataclass
class MtRow:
    last4: str | None
    start: dt.date | None
    end: dt.date | None
    opening: Decimal | None
    closing: Decimal | None
    credits: Decimal | None
    debits: Decimal | None  # as written (sign kept, to count which sign MoneyThumb uses)
    n_credits: int | None
    n_debits: int | None
    bank: str


def parse_mt_amount(text: str | None) -> Decimal | None:
    """'1234.56', '-.45', '$1,234.00', '(5.00)' -> Decimal; '' or anything else -> None."""
    if text is None:
        return None
    s = text.strip().replace(",", "").replace("$", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if not re.fullmatch(r"-?(?:\d+|\d*\.\d+)", s):
        return None
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def parse_mt_date(text: str | None) -> dt.date | None:
    """'Jun 1, 2026' (accountslist), also '2026-06-01' and '06/01/2026'."""
    if not text:
        return None
    s = text.strip()
    try:
        m = re.fullmatch(r"([A-Za-z]{3})[a-z]*\.? (\d{1,2}),? (\d{4})", s)
        if m and m.group(1).lower() in _MONTHS:
            return dt.date(int(m.group(3)), _MONTHS[m.group(1).lower()], int(m.group(2)))
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
        if m:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
        if m:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None
    return None


def last4(label: str | None) -> str | None:
    """Account label ('xxxx1234', '1234', '9xxx1234') -> its last 4 digits, if it ends in 4 digits."""
    if not label:
        return None
    m = re.search(r"(\d{4})\s*$", label.strip())
    return m.group(1) if m else None


def _int(text: str | None) -> int | None:
    return int(text) if text and text.strip().isdigit() else None


@dataclass
class MtFile:
    rows: list[MtRow]
    missing_columns: list[str]  # names from NEEDED only, never from the file


def load_accountslist(path: Path) -> MtFile:
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        header = set(reader.fieldnames or [])
        missing = [c for c in NEEDED if c not in header]
        rows = []
        for r in reader:
            rows.append(MtRow(
                last4=last4(r.get("account")),
                start=parse_mt_date(r.get("start_date")),
                end=parse_mt_date(r.get("ending_date")),
                opening=parse_mt_amount(r.get("starting_balance")),
                closing=parse_mt_amount(r.get("ending_balance")),
                credits=parse_mt_amount(r.get("total_credits")),
                debits=parse_mt_amount(r.get("total_debits")),
                n_credits=_int(r.get("#_credits")),
                n_debits=_int(r.get("#_debits")),
                bank=(r.get("bank_name") or "").strip(),
            ))
    return MtFile(rows, missing)
