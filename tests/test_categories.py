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
    every = {("credit", k): 3 for k in cat.CREDIT_KINDS}
    tc2, _, vc2, _ = load(tmp_path / "out" / "transactions.tsv.gz", every)
    assert len(tc2) < len(tc) and len(vc2) == len(vc)  # July is always measured in full
    assert load(tmp_path / "out" / "transactions.tsv.gz", every)[0] == tc2  # same sample each run


def test_tool_end_to_end_counts_only(tmp_path):
    exp = fx.build_fake_export(tmp_path / "a.zip", records_per_month=6)
    labels.extract(exp.path, tmp_path / "work" / "labels", REPO)
    env = {"MT_DATA": str(tmp_path), "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "train_categories.py"), "--measure", "val"],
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


def test_lender_found_from_a_phrase_in_a_new_description():
    """The exact description was never seen; a learned phrase ('FAKELENDER ONE') still gives the lender."""
    cr, dr = rows(600, 10)
    model = cat.train(cr, dr)
    assert model.lender_of("FAKELENDER ONE DAILY ACH 7781") == "Fakelender One"  # exact
    assert model.lender_of("PAYMENT TO FAKELENDER ONE CORP REF 55") == "Fakelender One"  # phrase
    assert model.lender_of("CARD PURCHASE SUPPLIES") == ""
    assert "FAKELENDER ONE" in model.mca_phrases


def test_phrase_needs_support_and_one_lender():
    rows_ = [{"kind": "mca_out", "lender": "A", "description": "SHARED WORD ALPHA"}] * 6 + \
            [{"kind": "mca_out", "lender": "B", "description": "SHARED WORD BETA"}] * 6 + \
            [{"kind": "mca_out", "lender": "C", "description": "RARE GAMMA"}] * 2
    lp, _ = cat.learn_phrases(rows_)
    assert lp.get("ALPHA") == "A" and lp.get("BETA") == "B"
    assert "SHARED WORD" not in lp  # two lenders
    assert "GAMMA" not in lp  # too few rows


def test_mca_phrase_must_be_mostly_on_mca_rows():
    rows_ = [{"kind": "mca_out", "lender": "A", "description": "ACME FUNDING"}] * 6 + \
            [{"kind": "other", "lender": "", "description": "ACME FUNDING"}] * 20
    lp, mp = cat.learn_phrases(rows_)
    assert "ACME" in lp and "ACME" not in mp


def test_prior_correction_lowers_oversampled_classes():
    texts = ["AAA"] * 50 + ["BBB"] * 50 + ["CCC"] * 50
    labels = ["a"] * 50 + ["b"] * 50 + ["c"] * 50
    plain = cat.fit_linear(texts, labels, ["a", "b", "c"])
    fixed = cat.fit_linear(texts, labels, ["a", "b", "c"], rates={"a": 1.0, "b": 1 / 16, "c": 1 / 16})
    i = fixed.classes.index("a")
    assert fixed.intercept[i] == pytest.approx(plain.intercept[i] - np.log(16), abs=1e-4)
    assert fixed.intercept[fixed.classes.index("b")] == pytest.approx(plain.intercept[plain.classes.index("b")], abs=1e-4)


def test_tuning_slice_is_never_trained_on(tmp_path):
    from mt.category_eval import is_tune
    exp = fx.build_fake_export(tmp_path / "a.zip", records_per_month=20)
    labels.extract(exp.path, tmp_path / "out", REPO)
    tc, td, uc, ud = load(tmp_path / "out" / "transactions.tsv.gz", split="tune")
    assert uc and all(is_tune(r) for r in uc + ud)
    assert not any(is_tune(r) for r in tc + td)
    tc2, td2, vc, _ = load(tmp_path / "out" / "transactions.tsv.gz", split="val")
    assert (len(tc2), len(td2)) == (len(tc), len(td)) and all(r["split"] == "val" for r in vc)


def test_in_train_groups_only_for_july_rows():
    """The 'application in train' flag is set for July rows only; tuning-slice rows get the 'all' line only."""
    cr, dr = rows(300, 11)
    model = cat.train(cr, dr)
    tune_c, tune_d = rows(60, 12)  # split "train": like the tuning slice
    s = measure(model, tune_c, tune_d)
    assert {g for g, _ in s.months} == {"all"}
    val_c, val_d = rows(60, 13, "val")
    assert {g for g, _ in measure(model, val_c, val_d).months} == {"all", "application not in train"}


def _interest_rows(new_true: str) -> list[dict]:
    """Made up: 'other' credits that say interest or dividend; true before the rule change, `new_true` after."""
    out = []
    for i in range(60):
        month = "2025-06" if i < 30 else "2026-03"
        out.append({"split": "train", "export_month": month, "record": str(i), "application_id": f"app{i}",
                    "app_in_train": "0", "date": "2026-03-01", "amount": "1.23", "side": "credit", "kind": "other",
                    "true": "1" if month < "2026" else new_true, "lender": "", "type": "", "number": "",
                    "description": "INTEREST PAYMENT" if i % 2 else "DIVIDEND PAID", "memo": ""})
    return out


def test_interest_and_dividend_are_not_true_revenue_under_the_current_rule(tmp_path):
    """Found on dev PDFs: since 2026-02 MoneyThumb counts interest and dividend credits as not true revenue;
    the model, trained on all months, still called many true."""
    cr, dr = rows(300, 1)
    model = cat.train(cr + _interest_rows("0"), dr)
    assert model.untrue_rules == ["interest_or_dividend"]
    model.save(tmp_path)
    loaded = cat.Model.load(tmp_path)
    got = loaded.credits([{"description": "INTEREST PAYMENT", "amount": "1.23"},
                          {"description": "MONTHLY DIVIDEND", "amount": "2.00"},
                          {"description": "CARD SETTLEMENT BATCH 1234", "amount": "100.00"}])
    assert [t for t, _, _ in got[:2]] == [False, False]
    assert got[2][0] is True


def test_untrue_rule_is_dropped_when_recent_months_disagree():
    cr, dr = rows(300, 1)
    model = cat.train(cr + _interest_rows("1"), dr)
    assert model.untrue_rules == []


def _fee_rows(new_kind: str) -> list[dict]:
    """Made up: debits that say FEE; MCA payments before MoneyThumb's change (2025-08), `new_kind` after."""
    out = []
    for i in range(90):
        month = "2025-03" if i < 60 else "2026-03"
        out.append({"split": "train", "export_month": month, "record": str(i), "application_id": f"app{i}",
                    "app_in_train": "0", "date": "2026-03-01", "amount": "-25.00", "side": "debit",
                    "kind": "mca_out" if month < "2025-08" else new_kind, "true": "", "lender": "", "type": "",
                    "number": "", "description": "FAKELENDER TWO SERVICE FEE", "memo": ""})
    return out


def test_a_fee_is_not_an_mca_payment_under_the_current_rule(tmp_path):
    """Found on dev PDFs: since 2025-08 MoneyThumb never calls a fee an MCA payment; the model, trained on all
    months, still called some fees MCA payments."""
    cr, dr = rows(300, 1)
    model = cat.train(cr, dr + _fee_rows("other"))
    assert model.not_mca_rules == ["fee"]
    model.save(tmp_path)
    loaded = cat.Model.load(tmp_path)
    got = loaded.debits([{"description": "FAKELENDER TWO SERVICE FEE", "amount": "-25.00"},
                         {"description": "FAKELENDER ONE DAILY ACH 7781", "amount": "-25.00"}])
    assert got[0][0] != "mca_out"
    assert got[1][0] == "mca_out"


def test_not_mca_rule_is_dropped_when_recent_months_disagree():
    cr, dr = rows(300, 1)
    model = cat.train(cr, dr + _fee_rows("mca_out"))
    assert model.not_mca_rules == []


@pytest.mark.parametrize("mca_lead, kind", [(1.0, "other"), (6.0, "mca_out")])
def test_a_debit_the_export_leans_to_call_mca_is_not_one_on_a_full_statement(monkeypatch, mca_lead, kind):
    """Found on dev PDFs: the model called too many debits of a full statement MCA payments. A debit the
    trained model only leans to call an MCA payment is now another kind; a clear MCA payment still is one."""
    real_fit = cat.fit_linear

    def fit(texts, labels, classes, seed=0, rates=None):
        if classes != cat.DEBIT_KINDS:
            return real_fit(texts, labels, classes, seed, rates)
        icpt = np.array([mca_lead if c == "mca_out" else 0.0 if c == "other" else -9.0 for c in classes], np.float32)
        return cat.Linear(list(classes), np.zeros((len(classes), cat.N_FEATURES), np.float32), icpt)

    monkeypatch.setattr(cat, "fit_linear", fit)
    cr, dr = rows(300, 1)
    model = cat.train(cr, dr)
    assert model.debits([{"description": "FAKE VENDOR ACH PAYMENT", "amount": "-50.00"}])[0][0] == kind
