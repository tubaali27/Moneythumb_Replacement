"""The one command, end to end, on made-up PDFs and a model trained on made-up rows (no real data)."""

import ast
import datetime as dt
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

import pdfgen
from mt import categories as cat
from mt import pipeline
from mt.screen import FLAG

REPO = Path(__file__).resolve().parents[1]
NETWORK_MODULES = {"socket", "urllib", "http", "requests", "ftplib", "smtplib", "httpx", "aiohttp", "telnetlib",
                   "xmlrpc", "imaplib", "poplib", "ssl", "websocket", "websockets", "paramiko", "asyncio"}


def made_up_model(folder: Path) -> Path:
    """A small model trained on made-up rows that look like pdfgen's descriptions."""
    rng = random.Random(1)
    credits, debits = [], []
    for i in range(400):
        w = rng.choice(pdfgen.CREDIT_WORDS)
        credits.append({"description": f"{w} REF {rng.randint(1000, 9999)}", "amount": "100.00", "kind": "other",
                        "true": "1" if i % 5 else "0", "lender": "", "memo": "", "type": ""})
        credits.append({"description": f"ONLINE TRANSFER FROM SAVINGS {i}", "amount": "50.00", "kind": "xfer_in",
                        "true": "0", "lender": "", "memo": "", "type": ""})
        w = rng.choice(pdfgen.DEBIT_WORDS)
        debits.append({"description": f"{w} REF {rng.randint(1000, 9999)}", "amount": "-20.00", "kind": "other",
                       "true": "", "lender": "", "memo": "", "type": ""})
        debits.append({"description": f"FAKELENDER ONE DAILY ACH {i}", "amount": "-245.50", "kind": "mca_out",
                       "true": "", "lender": "Fakelender One", "memo": "", "type": ""})
    model = cat.train(credits, debits)
    model.save(folder)
    return folder


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pipe")
    pdfs = tmp / "pdfs"
    good = pdfs / "1001_app-good"
    bad = pdfs / "1002_app-bad"
    good.mkdir(parents=True)
    bad.mkdir(parents=True)
    a = pdfgen.make_spec("columns", n=10, seed=40)
    b = pdfgen.make_spec("columns", n=10, seed=41, start=dt.date(2026, 7, 1), end=dt.date(2026, 7, 31))
    b.account_digits = a.account_digits
    b.opening = a.closing
    pdfgen.write_pdf(a, good / "june.pdf")
    pdfgen.write_pdf(b, good / "july.pdf")
    c = pdfgen.make_spec("columns", n=8, seed=42, closing_printed=a.closing + 1)  # does not balance
    pdfgen.write_pdf(c, bad / "statement.pdf")
    pdfgen.write_blank_pdf(bad / "blank.pdf")
    data = tmp / "data"
    made_up_model(data / "work" / "models")
    out = tmp / "out"
    env = {"MT_DATA": str(data), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "run_pipeline.py"), str(pdfs), str(out),
                          "--workers", "2"], capture_output=True, text=True, env=env, timeout=300)
    return {"res": res, "out": out, "a": a, "b": b, "pdfs": pdfs, "data": data}


def load(setup, name):
    return json.loads((setup["out"] / f"{name}.json").read_text(encoding="utf-8"))


def test_one_json_per_application(setup):
    assert setup["res"].returncode == 0, setup["res"].stdout + setup["res"].stderr
    assert sorted(p.name for p in setup["out"].iterdir()) == ["1001_app-good.json", "1002_app-bad.json"]
    rec = load(setup, "1001_app-good")
    assert rec["application_id"] == "app-good"


def test_good_application_has_moneythumb_shape_and_amounts_from_the_page(setup):
    rec = load(setup, "1001_app-good")
    d = rec["data"]
    for section in ("accountslist", "credittrans", "dailybalance", "dailycashflow", "monthlycashflow",
                    "monthlynegativedays", "monthlymca", "metrics", "_metadata"):
        assert section in d
    assert len(d["metrics"]["metricdata"]) == 27
    rows = d["accountslist"]["data"]
    assert len(rows) == 2
    a, b = setup["a"], setup["b"]
    june = next(r for r in rows if r["start_date"] == "Jun 1, 2026")
    from decimal import Decimal
    assert Decimal(june["starting_balance"]) == a.opening
    assert Decimal(june["ending_balance"]) == a.closing and Decimal(june["total_credits"]) == a.credits
    assert Decimal(june["total_debits"]) == a.debits
    assert {r["account"] for r in rows} == {"xxxx" + a.account_digits[-4:]}
    assert d["_metadata"]["someTransactionsExcludedDueToValidationFailures"] is False


def test_failed_statements_are_left_out_and_flagged(setup):
    d = load(setup, "1002_app-bad")["data"]
    meta = d["_metadata"]
    assert meta["someTransactionsExcludedDueToValidationFailures"] is True
    assert "no_statement_passed_the_balance_check" in meta["warnings"]
    assert any(w.startswith("statement_not_used_") for w in meta["warnings"])
    assert "accountslist" not in d  # nothing from a statement that does not balance


def test_console_shows_totals_only(setup):
    out = setup["res"].stdout + setup["res"].stderr
    assert "Applications: 2" in out and "passed 2" in out
    for line in out.splitlines():
        assert not FLAG.search(line), line
    for words in pdfgen.CREDIT_WORDS + pdfgen.DEBIT_WORDS:
        assert words not in out
    assert setup["a"].account_digits[-4:] not in out


def test_output_inside_repo_is_refused(setup):
    env = {"MT_DATA": str(setup["data"]), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    target = REPO / "out_should_not_exist"
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "run_pipeline.py"), str(setup["pdfs"]),
                          str(target)], capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 2 and not target.exists()


def test_missing_model_stops_with_a_clear_message(tmp_path):
    (tmp_path / "pdfs").mkdir()
    env = {"MT_DATA": str(tmp_path), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "run_pipeline.py"), str(tmp_path / "pdfs"),
                          str(tmp_path / "out")], capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 2 and "model not found" in res.stdout


def test_application_id_from_folder_name():
    assert pipeline.application_id("123_abc-def") == "abc-def"
    assert pipeline.application_id("statements") == "statements"


# ---------------------------------------------------------------- code checks (Prompt 7)


def _py_files():
    return sorted(p for d in ("mt", "tools") for p in (REPO / d).rglob("*.py"))


def test_no_network_modules_in_the_code():
    """Nothing in the pipeline or tools can send data over the network."""
    for path in _py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for n in names:
                assert n.split(".")[0] not in NETWORK_MODULES, f"{path.name} imports {n}"


def test_only_the_screen_prints():
    """Every console line goes through mt.screen.say (which screens it); only the commit check prints its own
    fixed messages."""
    allowed = {("mt", "screen.py"), ("tools", "check_commit.py")}
    for path in _py_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        prints = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "print"]
        if prints:
            assert (path.parent.name, path.name) in allowed, f"{path.name} calls print()"


# ---------------------------------------------------------------- totals comparison (made-up data)


def test_compare_totals_against_a_made_up_csv(setup, tmp_path):
    """Our JSON vs a MoneyThumb-style accountslist CSV: equal statements count as equal, a changed total differs."""
    import csv as _csv
    from collections import Counter
    from mt import compare_totals as ct
    from mt.mt_csv import NEEDED
    rec = load(setup, "1001_app-good")
    rows = rec["data"]["accountslist"]["data"]
    path = tmp_path / "1001_app-good_accountslist.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=NEEDED)
        w.writeheader()
        for i, r in enumerate(rows):
            out = {k: r.get(k, "") for k in NEEDED}
            if i == 1:
                out["total_credits"] = "1.00"  # MoneyThumb disagrees on one statement
            w.writerow(out)
    c = Counter()
    ct.compare_csv(rec["data"], path, c)
    assert c[("statements", "matched")] == 2
    assert c[("statements", "all fields equal")] == 1 and c[("statements", "some field differs")] == 1
    assert c[("statement fields", "total_credits differs")] == 1


def _csv_of(rows, path, extra=()):
    import csv as _csv
    from mt.mt_csv import NEEDED
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = _csv.DictWriter(f, fieldnames=NEEDED)
        w.writeheader()
        for r in list(rows) + list(extra):
            w.writerow({k: r.get(k, "") for k in NEEDED})
    return path


def test_compare_totals_matches_a_statement_without_account_by_period(setup, tmp_path):
    """An activity printout prints no account number: our statement is matched by its period when it is the
    only one, and MoneyThumb's is the only statement with that period."""
    import copy
    from collections import Counter
    from mt import compare_totals as ct
    rec = load(setup, "1001_app-good")
    rows = rec["data"]["accountslist"]["data"]
    path = _csv_of(rows, tmp_path / "1001_app-good_accountslist.csv")
    ours = copy.deepcopy(rec["data"])
    for r in ours["accountslist"]["data"]:
        r["account"] = ""
    c = Counter()
    ct.compare_csv(ours, path, c)
    assert c[("statements", "matched")] == 2 and c[("statements", "all fields equal")] == 2


def test_compare_totals_does_not_guess_between_two_statements_of_one_period(setup, tmp_path):
    import copy
    from collections import Counter
    from mt import compare_totals as ct
    rec = load(setup, "1001_app-good")
    rows = rec["data"]["accountslist"]["data"]
    other = dict(rows[0], account="xxxx" + str((int(ct._last4(rows[0]["account"]) or 0) + 1111) % 10000).zfill(4))
    path = _csv_of(rows, tmp_path / "1001_app-good_accountslist.csv", extra=[other])
    ours = copy.deepcopy(rec["data"])
    for r in ours["accountslist"]["data"]:
        r["account"] = ""
    c = Counter()
    ct.compare_csv(ours, path, c)
    assert c[("statements", "matched")] == 1  # the period with two MoneyThumb statements is left unmatched


def test_compare_totals_with_csv_folder_only(setup, tmp_path):
    """MoneyThumb's results as per-folder CSVs only (no export zip or index): the tool still compares."""
    rec = load(setup, "1001_app-good")
    folder = tmp_path / "mt_csv" / "1001_app-good"
    folder.mkdir(parents=True)
    _csv_of(rec["data"]["accountslist"]["data"], folder / "1001_app-good_accountslist.csv")
    env = {"MT_DATA": str(tmp_path / "nothing"), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    res = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "compare_totals.py"), str(setup["out"]),
                          "--mt-csv", str(tmp_path / "mt_csv")], capture_output=True, text=True, env=env, timeout=120)
    assert res.returncode == 0, res.stdout[-300:]
    assert "all fields equal: 2" in res.stdout


def test_compare_totals_against_itself_agrees():
    from collections import Counter
    from mt import compare_totals as ct
    from mt.analysis import Stmt, Txn, build
    from decimal import Decimal
    s = Stmt("xxxx1234", 0, dt.date(2026, 6, 1), dt.date(2026, 6, 30), Decimal("10.00"), Decimal("50.00"),
             [Txn(dt.date(2026, 6, 2), Decimal("40.00"), "SALES", true=True)])
    d = build([s])
    c = Counter()
    ct.compare(d, d, c)
    assert c[("statements", "all fields equal")] == 1
    assert c[("applications", "every MoneyThumb statement matched")] == 1
    assert not [k for k in c if k[0] == "metrics" and k[1].endswith("differs")]


def test_an_account_with_no_transactions_is_not_listed(setup, tmp_path):
    """MoneyThumb lists no statement without transactions (0 of its dev statements): an account with no activity
    in a combined PDF (opening = closing, no rows) is left out of the record, not flagged as a failure."""
    from mt import reader
    real = reader.read_pdf_all(pdfgen.write_pdf(setup["a"], tmp_path / "june.pdf"))
    empty = reader.Statement(status="passed", period_start=real[0].period_start, period_end=real[0].period_end,
                             account="xxxx4321", opening=real[0].closing, closing=real[0].closing)
    model = cat.Model.load(setup["data"] / "work" / "models")
    t = pipeline.Totals()
    rec = pipeline.application_record("1_app", [(real + [empty], None)], model, t)
    d = rec["data"]
    assert [r["account"] for r in d["accountslist"]["data"]] == [real[0].account]
    assert d["_metadata"]["warnings"] == [] and d["_metadata"]["someTransactionsExcludedDueToValidationFailures"] is False
    assert t.statements["passed"] == 2 and t.passed_without_transactions == 1
