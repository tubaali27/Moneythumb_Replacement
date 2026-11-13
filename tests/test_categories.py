"""Category model on made-up rows (no real data)."""

import gzip
import random
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from mt import categories as cat
from mt import fake_export as fx
from mt import labels
from mt.category_eval import load, measure, report
from mt.screen import FLAG

REPO = Path(__file__).resolve().parents[1]

CREDIT_SPECS = [  # description, kind, true, lender
    ("CARD SETTLEMENT BATCH 9912", "other", "1", ""),
    ("MOBILE CHECK DEPOSIT", "other", "1", ""),
    ("ONLINE TRANSFER FROM CHK 4411", "xfer_in", "0", ""),
    ("FAKELENDER ONE FUNDING 7781", "mca_in", "0", "Fakelender One"),
    ("RETURNED ITEM CREDIT", "returned", "0", ""),
]
DEBIT_SPECS = [
    ("CARD PURCHASE SUPPLIES 1234", "other", ""),
    ("ONLINE TRANSFER TO SAV 4412", "xfer_out", ""),
    ("FAKELENDER ONE DAILY ACH 7781", "mca_out", "Fakelender One"),
    ("NSF RETURN ITEM FEE", "nsf", ""),
    ("OVERDRAFT ITEM FEE", "overdraft", ""),
]


def rows(n: int, seed: int, split: str = "train"):
    rng = random.Random(seed)
    cr, dr = [], []
    for i in range(n):
        d, kind, true, lender = rng.choice(CREDIT_SPECS)
        d = d.replace("99", str(rng.randint(10, 99)))
        cr.append({"split": split, "export_month": "2026-06" if split == "train" else "2026-07",
                   "record": str(i % 7), "application_id": f"app{i % 7}", "app_in_train": "0",
                   "date": f"2026-06-{1 + i % 28:02d}", "amount": f"{rng.randint(1, 900)}.{rng.randint(10, 99)}",
                   "side": "credit", "kind": kind, "true": true, "lender": lender, "type": "", "number": "",
                   "description": d, "memo": ""})
        d, kind, lender = rng.choice(DEBIT_SPECS)
        dr.append({**cr[-1], "side": "debit", "amount": "-" + cr[-1]["amount"], "kind": kind, "true": "",
                   "lender": lender, "description": d})
    return cr, dr


def test_norm_text_hides_digits():
    assert cat.norm_text("Deposit #1234 on 06/05", "ref:99-1") == "DEPOSIT 9999 ON 99/99 REF 99 9"
    assert cat.lender_key("FAKELENDER ONE ACH 7781 06/05") == "FAKELENDER ONE ACH"


def test_amount_tokens():
    assert "AMT_ROUND100" in cat.amount_tokens(Decimal("500.00"))
    assert "AMT_WHOLE" not in cat.amount_tokens(Decimal("12.34"))


def test_rules():
    assert cat.rule_kind("NSF FEE ITEM") == "nsf"
    assert cat.rule_kind("Overdraft charge") == "overdraft"
    assert cat.rule_kind("CARD PURCHASE") is None
    _, dr = rows(200, 1)
    prec = cat.rule_precision(dr)
    assert prec["nsf"][0] == prec["nsf"][1] > 0


def test_train_predicts_made_up_categories(tmp_path):
    cr, dr = rows(600, 2)
    model = cat.train(cr, dr)
    vc, vd = rows(200, 3, "val")
    s = measure(model, vc, vd)
    for task, conf in s.confusion.items():
        right = sum(v for (m, o), v in conf.items() if m == o)
        assert right / sum(conf.values()) > 0.97, task
    assert s.lender["agree"] > 0 and s.lender["differ"] == 0
    assert set(model.rules) == {"nsf", "overdraft"}


def test_only_other_credits_can_be_true_revenue():
    """Older export months counted some transfers and returned items as true; MoneyThumb no longer does
    (returned since 2026-02, transfers since 2026-06). Even when training rows say 'true', they stay untrue."""
    cr, dr = rows(600, 8)
    for r in cr:
        if r["kind"] in ("xfer_in", "returned"):
            r["true"] = "1"  # old behaviour in the training rows
    model = cat.train(cr, dr)
    vc, _ = rows(200, 9, "val")
    for r, (true, kind, _) in zip(vc, model.credits(vc)):
        if kind != "other":
            assert not true
    assert any(true for true, _, _ in model.credits(vc))


def test_saved_model_is_plain_arrays_and_predicts_the_same(tmp_path):
    cr, dr = rows(400, 4)
    model = cat.train(cr, dr)
    model.save(tmp_path / "m")
    with np.load(tmp_path / "m" / "categories.npz", allow_pickle=False) as z:  # fails on any pickled object
        assert all(z[k].dtype == np.float32 for k in z.files)
    loaded = cat.Model.load(tmp_path / "m")
    vc, vd = rows(100, 5, "val")
    assert loaded.credits(vc) == model.credits(vc)
    assert loaded.debits(vd) == model.debits(vd)
    assert not list((tmp_path / "m").glob("*.pkl")) and not list((tmp_path / "m").glob("*.joblib"))


def test_report_has_counts_only():
    cr, dr = rows(300, 6)
    vc, vd = rows(100, 7, "val")
    lines = report(measure(cat.train(cr, dr), vc, vd), {"tc": 300, "td": 300, "vc": 100, "vd": 100})
    assert any("within 1%" in ln for ln in lines)
    for ln in lines:
        assert not FLAG.search(ln), ln
        assert "FAKELENDER" not in ln.upper() and "TRANSFER FROM" not in ln


def test_load_splits_and_samples(tmp_path):
    exp = fx.build_fake_export(tmp_path / "a.zip")
    labels.extract(exp.path, tmp_path / "out", REPO)
    tc, td, vc, vd = load(tmp_path / "out" / "transactions.tsv.gz")
    assert tc and td and vc and vd
    assert {r["split"] for r in tc + td} == {"train"} and {r["split"] for r in vc + vd} == {"val"}
    tc2, _, vc2, _ = load(tmp_path / "out" / "transactions.tsv.gz", credit_every=3)
    assert len(tc2) < len(tc) and len(vc2) == len(vc)  # July is always measured in full
    assert load(tmp_path / "out" / "transactions.tsv.gz", credit_every=3)[0] == tc2  # same sample each run


def test_tool_end_to_end_counts_only(tmp_path):
    exp = fx.build_fake_export(tmp_path / "a.zip", records_per_month=6)
    labels.extract(exp.path, tmp_path / "work" / "labels", REPO)
    env = {"MT_DATA": str(tmp_path), "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "train_categories.py")],
                         capture_output=True, text=True, env=env, timeout=300)
    out = res.stdout + res.stderr
    assert res.returncode == 0, out
    assert (tmp_path / "work" / "models" / "categories.npz").is_file()
    assert "credit true/untrue" in out
    for ln in out.splitlines():
        assert not FLAG.search(ln), ln
    for words in fx.REVENUE_DESCRIPTIONS + fx.EXPENSE_DESCRIPTIONS + fx.LENDERS:
        assert words not in out


def test_tool_refuses_model_folder_in_repo(tmp_path):
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "train_categories.py"),
                          "--models", str(REPO / "models_should_not_exist")], capture_output=True, text=True,
                         timeout=120)
    assert res.returncode == 2
    assert not (REPO / "models_should_not_exist").exists()
