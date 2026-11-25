"""Ordinary debits from the dev PDFs: training rows of kind "other" that the export cannot give.

The export lists only some debits (transfers out, MCA payments, NSF, overdrafts, large or recurring ones), so a
model trained on it alone has never seen an ordinary card purchase and calls too many debits MCA payments or
transfers out. A dev statement whose MoneyThumb totals count no MCA payment, no transfer out, no NSF and no
overdraft has only ordinary debits: every debit our reader read from it is an "other" debit.

Only statements that passed the balance check and equal MoneyThumb on all four totals are used, from the dev part
only (the held-out 1 in 5 folders are kept for measuring). Rows are written under MT_DATA, never printed.
"""

from __future__ import annotations

import csv
import gzip
from collections import Counter
from pathlib import Path
from typing import Callable

from mt import reader
from mt.guard import refuse_test_set
from mt.reader_eval import is_held_out

# MoneyThumb accountslist counts that must all be 0 (a statement with no special debit at all).
SPECIAL_COUNTS = ("#_mca_loan_payments", "#_outgoing_transfers", "#_nsf's", "#_od's")
FIELDS = ("side", "kind", "true", "lender", "type", "description", "memo", "amount")
EQUAL = ("opening_equal", "closing_equal", "credits_equal", "debits_equal")


def no_special_debits(mt_row: dict) -> bool:
    """MoneyThumb counts no MCA payment, transfer out, NSF or overdraft (every count present and "0")."""
    return all((mt_row.get(c) or "").strip() == "0" for c in SPECIAL_COUNTS)


def usable_statements(statements_tsv: Path) -> dict[tuple[str, str], list[tuple[int, int]]]:
    """(folder, pdf) -> [(statement index, MoneyThumb row index)] for dev statements read exactly."""
    out: dict[tuple[str, str], list[tuple[int, int]]] = {}
    with open(statements_tsv, encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            if (r["status"] == "passed" and r["mt_row"].isdigit() and not is_held_out(r["folder"])
                    and all(r[c] == "1" for c in EQUAL)):
                out.setdefault((r["folder"], r["pdf"]), []).append((int(r["statement"]), int(r["mt_row"])))
    return out


def ordinary_debits(data: Path, statements_tsv: Path,
                    read: Callable[[Path], list] = reader.read_pdf_all) -> tuple[list[dict], Counter]:
    """Training rows (kind "other") and counts: statements used / left out."""
    rows: list[dict] = []
    counts: Counter = Counter()
    for (folder, pdf), items in sorted(usable_statements(statements_tsv).items()):
        path = data / "raw" / "r2_dev" / folder / pdf
        refuse_test_set(path)
        csv_path = data / "work" / "mt_csv" / folder / f"{folder}_accountslist.csv"
        if not csv_path.is_file():
            counts["statements without MoneyThumb CSV"] += len(items)
            continue
        with open(csv_path, encoding="utf-8-sig", newline="") as f:
            mt = list(csv.DictReader(f))
        sts = None
        for st_i, mt_i in items:
            if mt_i >= len(mt) or not no_special_debits(mt[mt_i]):
                counts["statements with special debits (not used)"] += 1
                continue
            sts = sts if sts is not None else read(path)
            if st_i >= len(sts) or sts[st_i].status != "passed":
                counts["statements not found again (not used)"] += 1
                continue
            counts["statements used"] += 1
            for t in sts[st_i].transactions:
                if t.direction == "debit":
                    rows.append({"side": "debit", "kind": "other", "true": "", "lender": "", "type": "",
                                 "description": t.description, "memo": "", "amount": f"-{t.amount}"})
    counts["ordinary debits"] = len(rows)
    return rows, counts


def write_rows(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, delimiter="\t")
        w.writeheader()
        w.writerows(rows)


def load_rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        return [dict(r) for r in csv.DictReader(f, delimiter="\t")]
