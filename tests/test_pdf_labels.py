"""Ordinary debits from dev PDFs as extra training rows (made-up statements and CSVs only)."""

from __future__ import annotations

import csv
import datetime as dt
import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from mt import fake_export as fx
from mt import labels
from mt import pdf_labels as pl
from mt import reader
from mt.reader_eval import is_held_out
from mt.screen import FLAG

REPO = Path(__file__).resolve().parents[1]
ZERO = {c: "0" for c in pl.SPECIAL_COUNTS}


def _folder(held_out: bool, start: int = 0) -> str:
    return next(f"{i}_app{i}" for i in range(start, 10_000) if is_held_out(f"{i}_app{i}") == held_out)


def _statement(*amounts: str) -> reader.Statement:
    st = reader.Statement(status="passed")
    for i, a in enumerate(amounts):
        v = Decimal(a)
        st.transactions.append(reader.Transaction(dt.date(2026, 6, 1 + i), f"MADE UP ROW {i}", abs(v),
                                                  "credit" if v > 0 else "debit", None, 1))
    return st


def test_no_special_debits():
    assert pl.no_special_debits(ZERO)
    assert not pl.no_special_debits({**ZERO, "#_mca_loan_payments": "2"})
    assert not pl.no_special_debits({**ZERO, "#_od's": ""})
    assert not pl.no_special_debits({k: v for k, v in ZERO.items() if k != "#_nsf's"})


def test_only_exact_dev_statements_without_special_debits_are_used(tmp_path):
    dev, dev2, held = _folder(False), _folder(False, 1 + int(_folder(False).split("_")[0])), _folder(True)
    tsv = tmp_path / "work" / "reader_out" / "statements.tsv"
    tsv.parent.mkdir(parents=True)
    head = ["folder", "part", "pdf", "statement", "status", "mt_row", *pl.EQUAL]
    rows = [[dev, "dev", "a.pdf", "0", "passed", "0", "1", "1", "1", "1"],   # used
            [dev, "dev", "a.pdf", "1", "passed", "1", "1", "1", "1", "1"],   # MoneyThumb counts an MCA payment
            [dev, "dev", "a.pdf", "2", "passed", "0", "1", "1", "0", "1"],   # not equal to MoneyThumb
            [dev2, "dev", "b.pdf", "0", "failed", "0", "1", "1", "1", "1"],  # failed the balance check
            [held, "dev", "c.pdf", "0", "passed", "0", "1", "1", "1", "1"]]  # held-out folder
    with open(tsv, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, delimiter="\t").writerows([head, *rows])
    for folder in (dev, dev2, held):
        p = tmp_path / "work" / "mt_csv" / folder / f"{folder}_accountslist.csv"
        p.parent.mkdir(parents=True)
        with open(p, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(ZERO))
            w.writeheader()
            w.writerows([ZERO, {**ZERO, "#_mca_loan_payments": "3"}])
    read_calls = []

    def fake_read(path):
        read_calls.append(path.name)
        return [_statement("100.00", "-20.00", "-5.50"), _statement("-7.00"), _statement("-9.00")]

    out, counts = pl.ordinary_debits(tmp_path, tsv, read=fake_read)
    assert [(r["kind"], r["amount"], r["side"]) for r in out] == [("other", "-20.00", "debit"),
                                                                  ("other", "-5.50", "debit")]
    assert counts["statements used"] == 1 and counts["statements with special debits (not used)"] == 1
    assert read_calls == ["a.pdf"]
    pl.write_rows(out, tmp_path / "x.tsv.gz")
    assert pl.load_rows(tmp_path / "x.tsv.gz") == out


def test_training_tool_adds_the_ordinary_debits(tmp_path):
    exp = fx.build_fake_export(tmp_path / "a.zip", records_per_month=6)
    labels.extract(exp.path, tmp_path / "work" / "labels", REPO)
    extra = [{"side": "debit", "kind": "other", "true": "", "lender": "", "type": "", "memo": "",
              "description": f"MADE UP CARD PURCHASE {i}", "amount": "-12.00"} for i in range(3)]
    pl.write_rows(extra, tmp_path / "work" / "labels" / "pdf_ordinary_debits.tsv.gz")
    env = {"MT_DATA": str(tmp_path), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "train_categories.py"), "--measure", "val",
                          "--models", str(tmp_path / "work" / "models_v2")],
                         capture_output=True, text=True, env=env, timeout=300)
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    assert "Ordinary debits from dev PDFs added to training: 3" in out
    assert (tmp_path / "work" / "models_v2" / "categories.npz").is_file()
    assert not any(FLAG.search(ln) for ln in out.splitlines())


def test_extract_tool_counts_only_and_refuses_the_test_set(tmp_path):
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "extract_pdf_debits.py"), "--data", str(tmp_path),
                          "--out", str(tmp_path / "work" / "test_list" / "x.tsv.gz")],
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 2 and "Refused" in res.stdout
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "extract_pdf_debits.py"), "--data", str(tmp_path)],
                         capture_output=True, text=True, timeout=120)
    assert res.returncode == 2 and "reader_eval" in res.stdout
