"""The made-up export follows docs/EXPORT_SCHEMA.md. Built in tmp_path; no fixture is committed."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import zipfile
from decimal import Decimal

import pytest

from mt import fake_export as fx

AMOUNT = re.compile(r"^-?(?:[1-9]\d*)?\.\d{2}$")  # plain decimal, leading zero dropped, no $ or commas
COUNT = re.compile(r"^\d+$")
PERCENT = re.compile(r"^(?:\d+%)?$")
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHORT = re.compile(r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [1-9]\d?, \d{4}$")
MONTH = re.compile(
    r"^(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4}$")
MEMBER = re.compile(r"^statementdata/statementdata_\d{4}-\d{2}(?:_upto_\d{4}-\d{2}-\d{2})?\.jsonl\.gz$")

TABLE_SECTIONS = [s for s in fx.SECTION_ORDER if s not in ("metrics", "_metadata")]
DEBIT_SECTIONS = ["xferotrans", "nsftrans", "overtrans"]  # returnedtrans rows are credits (real export)


@pytest.fixture(scope="module")
def export(tmp_path_factory):
    path = tmp_path_factory.mktemp("export") / "statementdata.zip"
    return fx.build_fake_export(path)


def read_lines(export):
    """(member, raw line, record) for every record in the zip, read back from disk."""
    out = []
    with zipfile.ZipFile(export.path) as zf:
        for name in zf.namelist():
            if name.endswith(".jsonl.gz"):
                for line in gzip.decompress(zf.read(name)).decode("utf-8").splitlines():
                    out.append((name, line, json.loads(line)))
    return out


def all_data(export):
    return [json.loads(rec["data"]) for _, _, rec in read_lines(export)]


def full_data(export):
    """Records that have accounts."""
    return [d for d in all_data(export) if d["accountslist"]["data"]]


# ---------------------------------------------------------------- zip and manifest


def test_member_names(export):
    with zipfile.ZipFile(export.path) as zf:
        names = zf.namelist()
    assert names[0] == "statementdata/MANIFEST.tsv"
    assert all(n.startswith("statementdata/") for n in names)
    monthly = names[1:]
    assert monthly == [
        "statementdata/statementdata_2026-05.jsonl.gz",
        "statementdata/statementdata_2026-06.jsonl.gz",
        "statementdata/statementdata_2026-07_upto_2026-07-22.jsonl.gz",
    ]
    assert all(MEMBER.match(n) for n in monthly)
    assert "_upto_" in monthly[-1] and all("_upto_" not in n for n in monthly[:-1])


def test_manifest(export):
    with zipfile.ZipFile(export.path) as zf:
        text = zf.read("statementdata/MANIFEST.tsv").decode("utf-8")
        lines = text.splitlines()
        monthly = [n for n in zf.namelist() if n.endswith(".jsonl.gz")]
        assert len(lines) == len(monthly)  # no header, one line per monthly member
        for line, name in zip(lines, monthly):
            month, count, size, sha = line.split("\t")
            blob = zf.read(name)
            assert name == f"statementdata/statementdata_{month}.jsonl.gz"
            assert int(count) == len(gzip.decompress(blob).splitlines())
            assert int(size) == len(blob)
            assert re.fullmatch(r"[0-9a-f]{64}", sha) and sha == hashlib.sha256(blob).hexdigest()
    assert lines[-1].startswith("2026-07_upto_2026-07-22\t")


def test_small_and_deterministic(tmp_path):
    a = fx.build_fake_export(tmp_path / "a.zip")
    b = fx.build_fake_export(tmp_path / "b.zip")
    c = fx.build_fake_export(tmp_path / "c.zip", seed=1)
    assert a.path.read_bytes() == b.path.read_bytes()
    assert a.path.read_bytes() != c.path.read_bytes()
    assert a.path.stat().st_size < 1_000_000


def test_no_test_months(export):
    """Aug-Sep 2026 are test months: nothing in the fake export may fall in them."""
    for _, line, _ in read_lines(export):
        assert not re.search(r"2026-0[89]|(?:Aug|Sep)\w* \d{1,2}, 2026|(?:August|September) 2026", line)


# ---------------------------------------------------------------- records


def test_top_level_keys_and_data_is_string(export):
    lines = read_lines(export)
    assert len(lines) == 2 + 2 + 2 + 2  # 2 per month + an error record and an empty record
    for _, line, rec in lines:
        assert sorted(rec) == sorted(fx.TOP_LEVEL_KEYS)
        assert isinstance(rec["data"], str)
        json.loads(rec["data"])
        assert line.index('"application_id"') > line.index('"data"')


def test_odd_records(export):
    recs = [rec for _, _, rec in read_lines(export)]
    assert sum(1 for r in recs if r["error"]) == 1
    assert sum(1 for r in recs if not json.loads(r["data"])["accountslist"]["data"]) == 2


def test_21_sections_and_table_shape(export):
    for data in all_data(export):
        assert list(data) == fx.SECTION_ORDER and len(data) == 21
        for name in TABLE_SECTIONS:
            sec = data[name]
            assert set(sec) == {"columns", "data", "labels", "total"}
            assert isinstance(sec["total"], str)
            assert len(sec["columns"]) == len(sec["labels"])
            assert all(set(c) == {"data", "name"} and c["data"] == c["name"] for c in sec["columns"])
            assert all(set(lab) == {"label", "name"} for lab in sec["labels"])
            assert [c["name"] for c in sec["columns"]] == [lab["name"] for lab in sec["labels"]]
        assert set(data["_metadata"]) == set(fx.METADATA_KEYS)
        rows = data["metrics"]["metricdata"]
        assert len(rows) == 27 and all(len(r) == 3 and all(isinstance(v, str) for v in r) for r in rows)
        assert [r[0] for r in rows] == fx.METRIC_NAMES


def test_row_fields(export):
    for data in full_data(export):
        for name, fields in fx.TRANS_SECTIONS.items():
            assert all(list(r) == fields for r in data[name]["data"])
        assert len(data["credittrans"]["columns"]) == 8
        assert all(list(r) == fx.LARGETRANS_FIELDS for r in data["largetrans"]["data"])
        assert all(list(r) == fx.MONTHLYMCA_FIELDS for r in data["monthlymca"]["data"])
        assert all(list(r) == fx.THUMBPRINT_FIELDS for r in data["thumbprints"]["data"])
        acc = data["accountslist"]
        assert len(fx.ACCOUNTSLIST_FIELDS) == 110 == len(set(fx.ACCOUNTSLIST_FIELDS))
        assert all(list(r) == fx.ACCOUNTSLIST_FIELDS for r in acc["data"])
        assert len(acc["columns"]) == 109


def test_wide_sections_per_account(export):
    seen = set()
    for data in full_data(export):
        labels = sorted({r["account"] for r in data["accountslist"]["data"]})
        assert all(re.fullmatch(r"xxxx\d{4}", lab) for lab in labels)
        k = len(labels)
        seen.add(k)
        assert len(data["dailybalance"]["columns"]) == 1 + 2 * k  # 3 for one account, 5 for two
        assert len(data["dailycashflow"]["columns"]) == 1 + 2 * k
        assert len(data["monthlycashflow"]["columns"]) == 1 + 2 * k
        for lab in labels:
            row = data["dailybalance"]["data"][-1]
            assert f"{lab}_balance" in row and f"{lab}_true_balance" in row
            assert f"{lab}_cash_flow" in data["dailycashflow"]["data"][0]
            neg = data["monthlynegativedays"]["data"][0]
            for suffix in ("total_count", "true_total_count", "weekdays_with_negative_balance",
                           "weekdays_with_true_negative_balance"):
                assert f"{lab}_{suffix}" in neg
        assert {"month", "DT_RowId", "combined_total_count",
                "combined_weekdays_with_negative_balance"} <= set(data["monthlynegativedays"]["data"][0])
    assert seen == {1, 2}  # both shapes are covered


# ---------------------------------------------------------------- formats


def test_transaction_formats(export):
    for data in full_data(export):
        for name in fx.TRANS_SECTIONS:
            for r in data[name]["data"]:
                assert AMOUNT.match(r["amount"]), name
                assert ISO.match(r["date"])
        for name in DEBIT_SECTIONS:
            assert all(r["amount"].startswith("-") for r in data[name]["data"])
        for name in ("credittrans", "truecredittrans", "untruecredittrans", "xferitrans", "returnedtrans"):
            assert all(not r["amount"].startswith("-") for r in data[name]["data"])
        mca = data["mcatrans"]["data"]
        assert mca and all(r["lender"] for r in mca)
        assert any(r["amount"].startswith("-") for r in mca) and any(not r["amount"].startswith("-") for r in mca)
        for r in data["largetrans"]["data"]:
            assert AMOUNT.match(r["amount"]) and ISO.match(r["date"])
    amounts = [r["amount"] for d in full_data(export) for r in d["credittrans"]["data"]]
    assert ".45" in amounts  # leading zero dropped


def test_daily_and_monthly_formats(export):
    blanks = set()
    for data in full_data(export):
        for name in ("dailybalance", "dailycashflow"):
            assert data[name]["total"] == "0.00"
            for r in data[name]["data"]:
                assert ISO.match(r["date"])
                for k, v in r.items():
                    if k in ("date", "DT_RowId"):
                        continue
                    if v in ("", None):
                        blanks.add(v)
                    else:
                        assert AMOUNT.match(v), (name, k)
        for r in data["monthlycashflow"]["data"]:
            assert MONTH.match(r["month"]) and MONTH.match(r["date"])
        for name in ("monthlymca", "monthlynegativedays", "monthlyrecovery"):
            assert all(MONTH.match(r["month"]) for r in data[name]["data"])
        for r in data["monthlynegativedays"]["data"]:
            assert all(COUNT.match(v) for k, v in r.items() if k not in ("month", "DT_RowId"))
        assert all(ISO.match(r["end_date"]) for r in data["thumbprints"]["data"])
        assert data["monthlyrecovery"]["data"] == []  # an empty section: no rows, only a total
    assert blanks == {"", None}  # both "" and null balance cells are covered


def test_accountslist_formats(export):
    for data in full_data(export):
        for r in data["accountslist"]["data"]:
            for f in fx.ACCOUNTSLIST_MONEY_FIELDS:
                assert AMOUNT.match(r[f]), f
            for f in fx.ACCOUNTSLIST_COUNT_FIELDS:
                assert COUNT.match(r[f]), f
            for f in fx.ACCOUNTSLIST_PERCENT_FIELDS:
                assert PERCENT.match(r[f]), f
            assert SHORT.match(r["start_date"]) and SHORT.match(r["ending_date"])
            assert MONTH.match(r["statement_month_name_and_year"])


def test_section_totals_display_style(export):
    for data in full_data(export):
        assert re.fullmatch(r"-?\$\d{1,3}(?:,\d{3})*\.\d{2}", data["credittrans"]["total"])
        total = sum(Decimal(r["amount"]) for r in data["credittrans"]["data"])
        assert data["credittrans"]["total"] == fx.fmt_display(total)


# ---------------------------------------------------------------- consistency


def test_every_statement_balances(export):
    n = 0
    for data in full_data(export):
        credits = data["credittrans"]["data"]
        for r in data["accountslist"]["data"]:
            n += 1
            opening, closing = Decimal(r["starting_balance"]), Decimal(r["ending_balance"])
            cr, dr = Decimal(r["total_credits"]), Decimal(r["total_debits"])
            assert opening + cr - dr == closing
            # credittrans holds every deposit: they add up to total_credits for the statement
            month = r["statement_month_name_and_year"]
            mine = [c for c in credits if c["accountidx"] == r["accountidx"]
                    and fx.fmt_month(int(c["date"][:4]), int(c["date"][5:7])) == month]
            assert sum(Decimal(c["amount"]) for c in mine) == cr
            assert str(len(mine)) == r["#_credits"]
    assert n > 0


def test_statements_chain_and_match_daily_balance(export):
    for data in full_data(export):
        rows = data["accountslist"]["data"]
        daily = {r["date"]: r for r in data["dailybalance"]["data"]}
        for acct in {r["account"] for r in rows}:
            mine = [r for r in rows if r["account"] == acct]
            for prev, nxt in zip(mine, mine[1:]):
                assert prev["ending_balance"] == nxt["starting_balance"]
            last = data["dailybalance"]["data"][-1]
            assert last[f"{acct}_balance"] == mine[-1]["ending_balance"]
        assert daily  # one row per day


@pytest.mark.parametrize(
    "value, text",
    [("1234.56", "1234.56"), ("-1234.56", "-1234.56"), ("0.45", ".45"), ("-0.45", "-.45"), ("12", "12.00")],
)
def test_fmt_amount(value, text):
    assert fx.fmt_amount(Decimal(value)) == text


def test_date_formats():
    import datetime as dt

    d = dt.date(2026, 6, 1)
    assert fx.fmt_iso(d) == "2026-06-01"
    assert fx.fmt_short(d) == "Jun 1, 2026"
    assert fx.fmt_month(2026, 6) == "June 2026"
    assert fx.fmt_display(Decimal("1234")) == "$1,234.00"
