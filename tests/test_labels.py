"""The label extractor on the made-up export (no real data)."""

import csv
import gzip
import json
import subprocess
import sys
from pathlib import Path

import pytest

from mt import fake_export as fx
from mt import labels
from mt.screen import FLAG

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("labels")
    exp = fx.build_fake_export(tmp / "statementdata.zip")  # 2026-05, 2026-06, 2026-07 (part month)
    totals = labels.extract(exp.path, tmp / "out", REPO)
    with gzip.open(tmp / "out" / "transactions.tsv.gz", "rt", encoding="utf-8") as f:
        txns = list(csv.DictReader(f, delimiter="\t"))
    with open(tmp / "out" / "statements.tsv", encoding="utf-8") as f:
        sts = list(csv.DictReader(f, delimiter="\t"))
    return exp, totals, txns, sts


def _datas(exp):
    return [(name, json.loads(r["data"])) for name, recs in exp.records.items() for r in recs]


def test_splits_by_export_month(run):
    exp, totals, txns, _ = run
    assert {t["split"] for t in txns if t["export_month"] in ("2026-05", "2026-06")} == {"train"}
    assert {t["split"] for t in txns if t["export_month"] == "2026-07"} == {"val"}
    assert totals.records["train"] == 6 and totals.records["val"] == 2  # 2 + 2 + 2 odd records, 2 in July
    assert totals.records_skipped["no data"] == 0


def test_every_credit_once_with_true_label(run):
    exp, _, txns, _ = run
    credits = [t for t in txns if t["side"] == "credit"]
    want = sum(len(d["credittrans"]["data"]) for _, d in _datas(exp))
    assert len(credits) == want
    want_true = sum(len(d["truecredittrans"]["data"]) for _, d in _datas(exp))
    assert sum(t["true"] == "1" for t in credits) == want_true


def test_credit_kinds(run):
    _, _, txns, _ = run
    credits = [t for t in txns if t["side"] == "credit"]
    by_desc = {t["description"]: t["kind"] for t in credits}
    assert by_desc["ONLINE TRANSFER FROM SAVINGS"] == "xfer_in"
    assert by_desc["RETURNED ITEM CREDIT"] == "returned"
    assert all(t["kind"] == "mca_in" and t["lender"] for t in credits if "FUNDING" in t["description"])
    assert all(t["kind"] == "other" and t["true"] == "1" for t in credits if t["description"] in fx.REVENUE_DESCRIPTIONS)


def test_debit_kinds_and_others(run):
    exp, _, txns, _ = run
    debits = [t for t in txns if t["side"] == "debit"]
    assert all(t["amount"].startswith("-") for t in debits)
    kinds = {t["description"]: t["kind"] for t in debits}
    assert kinds["ONLINE TRANSFER TO SAVINGS"] == "xfer_out"
    assert kinds["NSF FEE"] == "nsf" and kinds["OVERDRAFT FEE"] == "overdraft"
    assert all(t["kind"] == "mca_out" and t["lender"] for t in debits if "DAILY ACH" in t["description"])
    # an expense is only known from largetrans (no full debit list): large ones come in as "other", once each
    large_expenses = sum(1 for _, d in _datas(exp) for r in d["largetrans"]["data"]
                         if r["amount"].startswith("-") and r["description"] in fx.EXPENSE_DESCRIPTIONS)
    others = [t for t in debits if t["kind"] == "other"]
    assert len(others) == large_expenses > 0
    assert all(t["description"] in fx.EXPENSE_DESCRIPTIONS and t["accountidx"] != "" for t in others)


def test_statements_copied(run):
    exp, totals, _, sts = run
    want = sum(len(d["accountslist"]["data"]) for _, d in _datas(exp))
    assert len(sts) == want == totals.statements["train"] + totals.statements["val"]
    a = next(d for _, d in _datas(exp) if d["accountslist"]["data"])["accountslist"]["data"][0]
    assert any(s["true_credits"] == a["true_credits"] and s["start_date"] == a["start_date"] for s in sts)


def test_test_months_never_opened(tmp_path):
    """An August member is skipped without reading: here it is not even valid gzip, and nothing fails."""
    exp = fx.build_fake_export(tmp_path / "a.zip")
    months = [(n.split("statementdata_")[1].removesuffix(".jsonl.gz"), recs) for n, recs in exp.records.items()]
    fx.write_export_zip(tmp_path / "b.zip", months + [("2026-08", [])])
    import zipfile
    with zipfile.ZipFile(tmp_path / "b.zip") as zf, zipfile.ZipFile(tmp_path / "c.zip", "w") as out:
        for info in zf.infolist():
            body = b"not gzip" if "2026-08" in info.filename else zf.read(info)
            out.writestr(info, body)
    totals = labels.extract(tmp_path / "c.zip", tmp_path / "out", REPO)
    assert totals.members_skipped_test_months == 1
    assert totals.members_read == 3


def test_output_inside_repo_is_refused(tmp_path):
    exp = fx.build_fake_export(tmp_path / "a.zip")
    with pytest.raises(ValueError):
        labels.extract(exp.path, REPO / "work_labels_should_not_exist", REPO)
    assert not (REPO / "work_labels_should_not_exist").exists()


def test_console_shows_counts_only(tmp_path):
    exp = fx.build_fake_export(tmp_path / "a.zip")
    env = {"MT_DATA": str(tmp_path), "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "extract_labels.py"), "--zip", str(exp.path),
                          "--out", str(tmp_path / "out")], capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 0
    out = res.stdout + res.stderr
    assert "Credits train" in out
    for line in out.splitlines():
        assert not FLAG.search(line)  # no amount or account label reaches the console
    for words in fx.REVENUE_DESCRIPTIONS + fx.EXPENSE_DESCRIPTIONS + fx.LENDERS:
        assert words not in out
