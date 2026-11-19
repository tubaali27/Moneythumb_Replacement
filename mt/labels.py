"""Labelled transactions from the MoneyThumb export, for learning categories (PROMPTS.md, Prompt 5).

What the export holds (checked by counts on a training month, see docs/CATEGORIES.md):
- ``credittrans`` lists every credit; each is in exactly one of ``truecredittrans`` / ``untruecredittrans``.
  Transfers in, MCA fundings and returned items are credits too, linked by ``id``.
- There is no full list of debits. Labelled debits are in ``xferotrans``, ``mcatrans`` (amount <= 0),
  ``nsftrans`` and ``overtrans`` (no debit is in two of them). Unlabelled debits ("other") are taken from
  ``reptrans`` and ``largetrans`` when they are in no labelled section.

Splits by export month: May 2024 - June 2026 = train, July 2026 = val. August 2026 and later (the test months)
are never opened. Rows (with descriptions: real data) go to ``MT_DATA\\work\\labels`` only; the console gets
counts only.
"""

from __future__ import annotations

import csv
import gzip
import json
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from mt.export_index import FIRST_TEST_MONTH, MEMBER

VAL_MONTH = "2026-07"
TXN_COLUMNS = ["split", "export_month", "record", "application_id", "app_in_train", "accountidx", "date",
               "amount", "side", "kind", "true", "lender", "type", "number", "description", "memo"]
STATEMENT_FIELDS = ["start_date", "ending_date", "total_credits", "true_credits", "non-true_credits",
                    "total_debits", "incoming_transfers_total", "outgoing_transfers_total", "mca_credits",
                    "mca_debits", "total_nsf's", "total_overdraft_amount", "total_returns", "#_credits",
                    "#_true_credits", "#_debits"]
STATEMENT_COLUMNS = ["split", "export_month", "record", "application_id", "app_in_train", "accountidx",
                     *STATEMENT_FIELDS]
CREDIT_KINDS = [("xferitrans", "xfer_in"), ("mcatrans", "mca_in"), ("returnedtrans", "returned")]
DEBIT_KINDS = [("xferotrans", "xfer_out"), ("mcatrans", "mca_out"), ("nsftrans", "nsf"), ("overtrans", "overdraft")]


@dataclass
class Totals:
    members_read: int = 0
    members_skipped_test_months: int = 0
    records: Counter = field(default_factory=Counter)  # split -> records with data
    records_skipped: Counter = field(default_factory=Counter)  # reason -> records
    val_records_app_in_train: int = 0
    credits: Counter = field(default_factory=Counter)  # (split, kind, true) -> rows
    debits: Counter = field(default_factory=Counter)  # (split, kind) -> rows
    credit_kind_overlaps: int = 0
    statements: Counter = field(default_factory=Counter)  # split -> accountslist rows


def _rows(data: dict, section: str) -> list[dict]:
    sec = data.get(section)
    if not isinstance(sec, dict):
        return []
    rows = sec.get("data")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _neg(amount) -> bool:
    return str(amount or "").strip().startswith("-")


def _clean(text) -> str:
    """Tabs and line breaks would break the TSV; nothing else is changed."""
    return " ".join(str(text or "").split())


def record_rows(data: dict) -> tuple[list[dict], list[dict], int]:
    """(credit rows, debit rows, credits in two labelled sections) of one record, each a dict with accountidx, date, amount, kind, true, lender,
    type, number, description, memo. Amounts are copied as written."""
    def base(r: dict) -> dict:
        return {k: _clean(r.get(k)) for k in ("accountidx", "date", "amount", "type", "number", "description", "memo")}

    true_ids = {r.get("id") for r in _rows(data, "truecredittrans")}
    kind_of: dict = {}
    lender_of: dict = {}
    overlaps = 0
    for section, kind in CREDIT_KINDS:
        for r in _rows(data, section):
            if _neg(r.get("amount")):
                continue
            if r.get("id") in kind_of:
                overlaps += 1
                continue
            kind_of[r.get("id")] = kind
            if section == "mcatrans":
                lender_of[r.get("id")] = _clean(r.get("lender"))
    credits = []
    for r in _rows(data, "credittrans"):
        row = base(r)
        row.update(kind=kind_of.get(r.get("id"), "other"), true=int(r.get("id") in true_ids),
                   lender=lender_of.get(r.get("id"), ""))
        credits.append(row)

    debits = []
    labelled_keys: set = set()
    labelled_ids: set = set()
    for section, kind in DEBIT_KINDS:
        for r in _rows(data, section):
            if section == "mcatrans" and not (_neg(r.get("amount")) or _is_zero(r.get("amount"))):
                continue
            row = base(r)
            row.update(kind=kind, true="", lender=_clean(r.get("lender")) if section == "mcatrans" else "")
            debits.append(row)
            labelled_ids.add(r.get("id"))
            labelled_keys.add((row["accountidx"], row["date"], row["amount"]))
    # unlabelled debits: recurring (reptrans, has ids) and large ones (largetrans, account label only)
    seen = set(labelled_keys)
    for r in _rows(data, "reptrans"):
        row = base(r)
        key = (row["accountidx"], row["date"], row["amount"])
        if r.get("id") in labelled_ids or key in seen or not _neg(row["amount"]):
            continue
        seen.add(key)
        row.update(kind="other", true="", lender="")
        debits.append(row)
    idx_of = {_clean(a.get("account")): _clean(a.get("accountidx")) for a in _rows(data, "accountslist")}
    for r in _rows(data, "largetrans"):
        if not _neg(r.get("amount")):
            continue
        row = {"accountidx": idx_of.get(_clean(r.get("account")), ""), "date": _clean(r.get("date")),
               "amount": _clean(r.get("amount")), "type": _clean(r.get("type")),
               "number": _clean(r.get("checkNumber")), "description": _clean(r.get("description")),
               "memo": _clean(r.get("memo"))}
        key = (row["accountidx"], row["date"], row["amount"])
        if key in seen:
            continue
        seen.add(key)
        row.update(kind="other", true="", lender="")
        debits.append(row)
    return credits, debits, overlaps


def _is_zero(amount) -> bool:
    try:
        return float(str(amount).replace(",", "").replace("$", "") or "nan") == 0
    except ValueError:
        return False


def check_out_dir(out: Path, repo: Path) -> None:
    out_r, repo_r = out.resolve(), repo.resolve()
    if out_r == repo_r or repo_r in out_r.parents:
        raise ValueError("output folder is inside the repository; use MT_DATA\\work\\labels")


def extract(zip_path: Path, out_dir: Path, repo: Path, progress=None) -> Totals:
    check_out_dir(out_dir, repo)
    out_dir.mkdir(parents=True, exist_ok=True)
    t = Totals()
    train_apps: set[str] = set()
    with zipfile.ZipFile(zip_path) as zf, \
            gzip.open(out_dir / "transactions.tsv.gz", "wt", newline="", encoding="utf-8") as ft, \
            open(out_dir / "statements.tsv", "w", newline="", encoding="utf-8") as fs:
        wt = csv.writer(ft, delimiter="\t", lineterminator="\n")
        ws = csv.writer(fs, delimiter="\t", lineterminator="\n")
        wt.writerow(TXN_COLUMNS)
        ws.writerow(STATEMENT_COLUMNS)
        members = [(MEMBER.match(n), n) for n in zf.namelist() if MEMBER.match(n)]
        for m, name in sorted(members, key=lambda x: x[1]):  # by month: train months first, July last
            month = m.group(1)
            if month >= FIRST_TEST_MONTH:
                t.members_skipped_test_months += 1  # never opened
                continue
            split = "val" if month == VAL_MONTH else "train"
            t.members_read += 1
            with zf.open(name) as raw, gzip.GzipFile(fileobj=raw) as gz:
                for n, line in enumerate(gz, start=1):
                    try:
                        rec = json.loads(line)
                        data = json.loads(rec.get("data") or "null")
                    except Exception as exc:  # count by type only: messages may hold data
                        t.records_skipped[f"unreadable ({type(exc).__name__})"] += 1
                        continue
                    if not isinstance(data, dict):
                        t.records_skipped["no data"] += 1
                        continue
                    app = _clean(rec.get("application_id"))
                    in_train = int(split == "val" and app in train_apps)
                    if split == "train":
                        train_apps.add(app)
                    t.records[split] += 1
                    t.val_records_app_in_train += in_train
                    credits, debits, overlaps = record_rows(data)
                    t.credit_kind_overlaps += overlaps
                    head = [split, month, n, app, in_train]
                    for side, rows in (("credit", credits), ("debit", debits)):
                        for r in rows:
                            wt.writerow([*head, r["accountidx"], r["date"], r["amount"], side, r["kind"], r["true"],
                                         r["lender"], r["type"], r["number"], r["description"], r["memo"]])
                            if side == "credit":
                                t.credits[split, r["kind"], r["true"]] += 1
                            else:
                                t.debits[split, r["kind"]] += 1
                    for a in _rows(data, "accountslist"):
                        ws.writerow([*head, _clean(a.get("accountidx")), *(_clean(a.get(f)) for f in STATEMENT_FIELDS)])
                        t.statements[split] += 1
                    if progress and sum(t.records.values()) % 5000 == 0:
                        progress(sum(t.records.values()))
    return t


def report(t: Totals, seconds: float) -> list[str]:
    out = [f"Export members read: {t.members_read}   test-month members never opened: {t.members_skipped_test_months}",
           f"Records with data: train {t.records['train']}   val {t.records['val']}"
           f"   (val records whose application is also in train: {t.val_records_app_in_train})"]
    if t.records_skipped:
        out.append("Records skipped: " + ", ".join(f"{k} {v}" for k, v in sorted(t.records_skipped.items())))
    out.append(f"Statements (accountslist rows): train {t.statements['train']}   val {t.statements['val']}")
    for split in ("train", "val"):
        cr = {k: v for k, v in t.credits.items() if k[0] == split}
        out.append(f"Credits {split}: " + ", ".join(
            f"{kind} {'true' if tr == 1 else 'untrue'} {v}" for (_, kind, tr), v in sorted(cr.items())))
        dr = {k: v for k, v in t.debits.items() if k[0] == split}
        out.append(f"Debits {split}: " + ", ".join(f"{kind} {v}" for (_, kind), v in sorted(dr.items())))
    out.append(f"Credits in two labelled sections (first kept): {t.credit_kind_overlaps}")
    out.append(f"Done in {seconds:.0f} s.")
    return out
