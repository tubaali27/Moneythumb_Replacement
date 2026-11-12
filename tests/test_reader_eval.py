"""The reader evaluation, on a made-up MT_DATA folder (PDFs from tests/pdfgen.py, made-up MoneyThumb CSVs)."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import logging
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

import pdfgen
from mt import reader_eval as ev
from mt.fake_export import fmt_amount, fmt_short
from mt.mt_csv import NEEDED, MtRow, load_accountslist, parse_mt_amount, parse_mt_date
from mt.screen import FLAG

REPO = Path(__file__).resolve().parents[1]
BANK_A, BANK_B = "MADE UP BANK A", "MADE UP BANK B"


def folder_name(i: int, want_held_out: bool) -> str:
    """'<number>_<application id>' made up at run time, landing in the wanted part."""
    k = 0
    while True:
        name = f"{i}_" + hashlib.sha256(f"app{i}-{k}".encode()).hexdigest()[:32]
        if ev.is_held_out(name) == want_held_out:
            return name
        k += 1


def mt_row(spec: pdfgen.Spec, bank: str, credits_delta: Decimal = Decimal(0)) -> dict:
    row = {c: "" for c in NEEDED}
    row.update({
        "account": "xxxx" + spec.account_digits[-4:],
        "start_date": fmt_short(spec.start),
        "ending_date": fmt_short(spec.end),
        "starting_balance": fmt_amount(spec.opening),
        "ending_balance": fmt_amount(spec.closing),
        "total_credits": fmt_amount(spec.credits + credits_delta),
        "total_debits": fmt_amount(spec.debits),
        "#_credits": str(sum(t.amount > 0 for t in spec.txns)),
        "#_debits": str(sum(t.amount < 0 for t in spec.txns)),
        "bank_name": bank,
        "statement_month": "June",
    })
    return row


def write_mt_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


@pytest.fixture(scope="module")
def fake_data(tmp_path_factory):
    """A made-up MT_DATA folder. Returns (root, things that must never reach the console)."""
    root = tmp_path_factory.mktemp("mtdata")
    raw = root / "raw" / "r2_dev"
    mt = root / "work" / "mt_csv"
    a, b, c, d = folder_name(1, False), folder_name(2, True), folder_name(3, False), folder_name(4, False)
    secrets: list[str] = [a, b, c, d, BANK_A, BANK_B]

    # Folder a (dev): 2 good statements, 1 that does not balance, 1 blank page, 1 broken file.
    (raw / a).mkdir(parents=True)
    good1 = pdfgen.make_spec("columns", n=12, seed=11)
    good2 = pdfgen.make_spec("signed", n=12, seed=12)
    bad = pdfgen.make_spec("sections", n=12, seed=13)
    bad.closing_printed = bad.closing + Decimal("5.00")
    for name, spec in [("stmt_one.pdf", good1), ("stmt_two.pdf", good2), ("stmt_three.pdf", bad)]:
        pdfgen.write_pdf(spec, raw / a / name)
    pdfgen.write_blank_pdf(raw / a / "scan.pdf")
    (raw / a / "broken.pdf").write_bytes(b"this is not a pdf at all")
    write_mt_csv(mt / a / f"{a}_accountslist.csv", [mt_row(good1, BANK_A), mt_row(good2, BANK_A),
                                                    mt_row(bad, BANK_A)])

    # Folder b (held-out): 1 good statement; MoneyThumb's credits differ by 1.00.
    (raw / b).mkdir(parents=True)
    good3 = pdfgen.make_spec("columns", n=10, seed=14)
    pdfgen.write_pdf(good3, raw / b / "june.pdf")
    write_mt_csv(mt / b / f"{b}_accountslist.csv", [mt_row(good3, BANK_B, credits_delta=Decimal("1.00"))])

    # Folder c is listed but missing; folder d has a PDF but no MoneyThumb CSV.
    (raw / d).mkdir(parents=True)
    good4 = pdfgen.make_spec("signed", n=8, seed=15)
    pdfgen.write_pdf(good4, raw / d / "may.pdf")

    batch = root / "work" / "index" / "batch_dev.txt"
    batch.parent.mkdir(parents=True)
    batch.write_text("\n".join([a, b, c, d]) + "\n", encoding="utf-8")

    for spec in (good1, good2, bad, good3, good4):
        secrets += [spec.account_digits[-4:], fmt_amount(spec.opening), f"{spec.opening:,.2f}",
                    fmt_amount(spec.closing), *(t.lines[0] for t in spec.txns)]
    secrets += ["stmt_one", "stmt_two", "stmt_three", "scan.pdf", "broken.pdf", "june.pdf", "may.pdf"]
    return root, secrets


def test_counts(fake_data, tmp_path):
    root, _ = fake_data
    t = ev.evaluate(root, tmp_path / "out", REPO, workers=1)
    assert t.folders_listed == 4 and t.folders_missing == 1 and t.folders_no_mt_csv == 1
    assert t.pdfs == {"dev": 6, "held_out": 1}
    assert t.status["dev"] == {"passed": 3, "failed": 1, "not_read": 2}
    assert t.status["held_out"] == {"passed": 1}
    assert t.errors and sum(t.errors.values()) == 1
    assert t.problems["balance_mismatch"] == 1 and t.problems["no_text"] == 1
    assert t.mt_rows == {"dev": 3, "held_out": 1}
    assert t.matched == {"dev": 3, "held_out": 1}
    # dev: 2 good statements equal on all four; the bad one differs on closing only
    assert t.equal["dev"] == {"opening": 3, "closing": 2, "credits": 3, "debits": 3, "all four": 2}
    assert t.equal_passed["dev"]["all four"] == 2
    # held-out: MoneyThumb's credits differ
    assert +t.equal["held_out"] == {"opening": 1, "closing": 1, "debits": 1}  # + drops zero counts
    assert t.mt_debits_sign["positive"] == 4
    assert not t.mt_csv_missing_columns


def test_batch_lines_with_trailing_slash(fake_data, tmp_path):
    """batch_dev.txt lines can end in '/'. The first version kept it, so no MoneyThumb CSV was ever found."""
    import shutil

    root, _ = fake_data
    copy = tmp_path / "data"
    shutil.copytree(root, copy)
    batch = copy / "work" / "index" / "batch_dev.txt"
    names = [n for n in batch.read_text(encoding="utf-8").splitlines() if n]
    batch.write_text("".join(f"{n}/\n" for n in names), encoding="utf-8")
    t = ev.evaluate(copy, tmp_path / "out", REPO, workers=1)
    assert t.folders_no_mt_csv == 1 and t.mt_rows == {"dev": 3, "held_out": 1}
    assert t.matched == {"dev": 3, "held_out": 1}


def test_outputs_written_outside_repo(fake_data, tmp_path):
    root, _ = fake_data
    ev.evaluate(root, tmp_path / "out", REPO, workers=1)
    with open(tmp_path / "out" / "statements.tsv", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f, delimiter="\t"))) == 7
    with open(tmp_path / "out" / "banks.tsv", encoding="utf-8") as f:
        banks = {r["bank_name"] for r in csv.DictReader(f, delimiter="\t")}
    assert {BANK_A, BANK_B} <= banks
    with pytest.raises(ValueError):
        ev.evaluate(root, REPO / "work" / "reader_out", REPO, workers=1)


def test_report_has_counts_only(fake_data, tmp_path):
    root, secrets = fake_data
    lines = ev.report(ev.evaluate(root, tmp_path / "out", REPO, workers=1), 1.0)
    text = "\n".join(lines)
    assert not FLAG.search(text)
    for s in secrets:
        assert s not in text
    assert "bank 1" in text


def test_command_end_to_end_no_leaks(fake_data, tmp_path):
    """The real command with 2 worker processes: nothing private reaches stdout or stderr."""
    root, secrets = fake_data
    result = subprocess.run(
        [sys.executable, "-I", str(REPO / "tools" / "reader_eval.py"), "--data", str(root),
         "--out", str(tmp_path / "out"), "--workers", "2"],
        cwd=tmp_path, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout[-2000:]
    both = result.stdout + result.stderr
    assert "passed: 3" in result.stdout and "== held-out ==" in result.stdout
    assert result.stderr == ""
    assert not FLAG.search(both)
    for s in secrets:
        assert s not in both, "a private value reached the console"
    assert not re.search(r"\d{5,}", both)  # no long numbers (ids, account digits) at all


def test_command_missing_data(tmp_path):
    result = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "reader_eval.py"), "--data",
                             str(tmp_path)], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 2 and "not found" in result.stdout


def test_errors_are_type_names_only(tmp_path):
    p = tmp_path / "x.pdf"
    p.write_bytes(b"ACCOUNT " + b"1234" + b"5678" + b" secret text")
    st, err = ev.read_one(str(p))
    assert st is None and err.isidentifier() and "secret" not in err


QUIET_CHECK = """
import logging, sys
sys.path.insert(0, sys.argv[1])
from mt import reader_eval as ev
ev.quiet()
for name in ("pdfminer.pdffont", "pdfminer.pdfinterp", "pdfplumber.page"):
    logging.getLogger(name).warning("made-up library warning %r", None)
    logging.getLogger(name).error("made-up library error")
"""


def test_quiet_silences_child_loggers(tmp_path):
    """A warning from a child logger (as pdfminer.pdffont logs) must not reach the console.
    The first version only disabled the parent, and Python's last-resort handler printed the child's warning.
    Runs in a fresh process (like each PDF worker), so earlier tests cannot change the logging setup."""
    result = subprocess.run([sys.executable, "-I", "-c", QUIET_CHECK, str(REPO)], cwd=tmp_path,
                            capture_output=True, text=True)
    assert result.returncode == 0
    assert result.stdout == "" and result.stderr == ""


# ---------------------------------------------------------------- matching and parsing


def _row(last4, start, end, **kw) -> MtRow:
    return MtRow(last4, start, end, kw.get("opening"), kw.get("closing"), kw.get("credits"), kw.get("debits"),
                 None, None, "")


def test_match_by_account_and_period():
    from mt.reader import Statement

    june = (dt.date(2026, 6, 1), dt.date(2026, 6, 30))
    rows = [_row("1111", *june), _row("2222", *june), _row("2222", dt.date(2026, 5, 1), dt.date(2026, 5, 31))]
    st = Statement(period_start=june[0], period_end=dt.date(2026, 6, 29), account="xxxx2222")
    assert ev.match(st, rows, set()) == 1
    assert ev.match(st, rows, {1}) is None  # each MoneyThumb row is used once
    st.account = None  # no account: only a unique period counts
    assert ev.match(st, rows, set()) is None
    assert ev.match(st, rows[2:] + rows[:1], set()) == 1


def test_compare_uses_size_of_debits():
    from mt.reader import Statement, Transaction

    st = Statement(opening=Decimal("10.00"), closing=Decimal("5.00"),
                   transactions=[Transaction(dt.date(2026, 6, 2), "x", Decimal("5.00"), "debit", None, 1)])
    for debits in (Decimal("5.00"), Decimal("-5.00")):
        r = _row("1", None, None, opening=Decimal("10.00"), closing=Decimal("5.00"), credits=Decimal(0),
                 debits=debits)
        assert ev.compare(st, r) == {"opening": True, "closing": True, "credits": True, "debits": True}


def test_held_out_is_stable_and_about_one_in_five():
    names = [f"{i}_x" for i in range(1000)]
    share = sum(map(ev.is_held_out, names)) / len(names)
    assert 0.15 < share < 0.25
    assert [ev.is_held_out(n) for n in names] == [ev.is_held_out(n) for n in names]


@pytest.mark.parametrize("text, value", [("1234.56", "1234.56"), ("-.45", "-0.45"), ("$1,234.00", "1234.00"),
                                         ("(5.00)", "-5.00"), ("", None), ("abc", None), (None, None)])
def test_parse_mt_amount(text, value):
    assert parse_mt_amount(text) == (Decimal(value) if value else None)


@pytest.mark.parametrize("text, value", [("Jun 1, 2026", dt.date(2026, 6, 1)), ("2026-06-01", dt.date(2026, 6, 1)),
                                         ("06/01/2026", dt.date(2026, 6, 1)), ("Jun 31, 2026", None), ("", None)])
def test_parse_mt_date(text, value):
    assert parse_mt_date(text) == value


def test_missing_columns_named_from_our_list_only(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("account,some_private_header\nxxxx" + "1234,1\n", encoding="utf-8-sig")
    mt = load_accountslist(p)
    assert "some_private_header" not in mt.missing_columns
    assert set(mt.missing_columns) == set(NEEDED) - {"account"}


def test_combined_pdf_counts_two_statements_and_matches_both(tmp_path):
    a = pdfgen.make_spec("columns", n=8, seed=41)
    b = pdfgen.make_spec("columns", n=8, seed=42)
    b.account_digits = a.account_digits[:-4] + str((int(a.account_digits[-4:]) + 1111) % 10000).zfill(4)
    folder = folder_name(9, False)
    (tmp_path / "raw" / "r2_dev" / folder).mkdir(parents=True)
    pdfgen.write_combined_pdf([a, b], tmp_path / "raw" / "r2_dev" / folder / "combined.pdf")
    write_mt_csv(tmp_path / "work" / "mt_csv" / folder / f"{folder}_accountslist.csv",
                 [mt_row(a, BANK_A), mt_row(b, BANK_A)])
    t = ev.evaluate(tmp_path, tmp_path / "out", REPO, workers=1)
    assert t.pdfs["dev"] == 1 and t.statements["dev"] == 2 and t.split_pdfs["dev"] == 1
    assert t.status["dev"] == {"passed": 2}
    assert t.matched["dev"] == 2 and t.equal["dev"]["all four"] == 2
    with open(tmp_path / "out" / "statements.tsv", encoding="utf-8") as f:
        assert [r["statement"] for r in csv.DictReader(f, delimiter="\t")] == ["0", "1"]
