"""The PDF reader, on made-up PDFs built in tmp_path (tests/pdfgen.py)."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from decimal import Decimal

import pytest

import pdfgen
from mt import reader


def read(spec: pdfgen.Spec, tmp_path, name: str = "st.pdf") -> reader.Statement:
    return reader.read_pdf(pdfgen.write_pdf(spec, tmp_path / name))


def as_rows(txns) -> Counter:
    """Compare as a multiset: (date, signed amount, description)."""
    return Counter((t.date, t.amount if t.direction == "credit" else -t.amount, t.description) for t in txns)


def expected_rows(spec: pdfgen.Spec) -> Counter:
    return Counter((t.date, t.amount, t.description) for t in spec.txns)


# ---------------------------------------------------------------- each layout reads exactly


@pytest.mark.parametrize("layout", ["columns", "sections", "signed"])
def test_layout_passes_and_matches(layout, tmp_path):
    spec = pdfgen.make_spec(layout, n=15, seed=3)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert st.problems == []
    assert st.period_start == spec.start and st.period_end == spec.end
    assert st.account == "xxxx" + spec.account_digits[-4:]
    assert st.opening == spec.opening and st.closing == spec.closing
    assert st.credits == spec.credits and st.debits == spec.debits
    assert as_rows(st.transactions) == expected_rows(spec)
    assert all(t.amount > 0 for t in st.transactions)
    assert all(t.page == 1 for t in st.transactions)


@pytest.mark.parametrize("style", ["minus", "parens", "trailing"])
def test_signed_negative_styles(style, tmp_path):
    spec = pdfgen.make_spec("signed", n=10, seed=5, neg_style=style)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == expected_rows(spec)


def test_running_balance_is_read(tmp_path):
    spec = pdfgen.make_spec("columns", n=8, seed=1)
    st = read(spec, tmp_path)
    running = spec.opening
    for t, want in zip(st.transactions, spec.txns):
        running += want.amount
        assert t.balance == running


def test_sections_daily_balance_table_is_not_read_as_transactions(tmp_path):
    spec = pdfgen.make_spec("sections", n=12, seed=2)
    st = read(spec, tmp_path)
    assert len(st.transactions) == len(spec.txns)
    assert st.printed_total_credits == spec.credits and st.printed_total_debits == spec.debits
    assert st.warnings == []


@pytest.mark.parametrize("layout", ["columns", "sections", "signed"])
def test_multi_page_with_wrapped_descriptions(layout, tmp_path):
    spec = pdfgen.make_spec(layout, n=110, seed=7, wrap_every=4)
    st = read(spec, tmp_path)
    assert st.pages >= 2
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == expected_rows(spec)  # wrapped lines joined, no footers in descriptions
    assert {t.page for t in st.transactions} == set(range(1, st.pages + 1))
    assert not any("Page" in t.description for t in st.transactions)


def test_year_crossing_period(tmp_path):
    spec = pdfgen.make_spec("columns", n=12, seed=4, start=dt.date(2025, 12, 15), end=dt.date(2026, 1, 14))
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert {t.date.year for t in st.transactions} == {t.date.year for t in spec.txns}
    assert as_rows(st.transactions) == expected_rows(spec)


# ---------------------------------------------------------------- failures are flagged, never passed


@pytest.mark.parametrize("layout", ["columns", "sections", "signed"])
def test_wrong_closing_fails(layout, tmp_path):
    spec = pdfgen.make_spec(layout, n=10, seed=6)
    spec.closing_printed = spec.closing + Decimal("0.01")  # one cent off
    st = read(spec, tmp_path)
    assert st.status == "failed"
    assert "balance_mismatch" in st.problems


@pytest.mark.parametrize("layout", ["columns", "signed"])
def test_wrong_running_balance_fails(layout, tmp_path):
    spec = pdfgen.make_spec(layout, n=10, seed=8, bad_balance_row=4)
    st = read(spec, tmp_path)
    assert st.status == "failed"
    assert st.problems == ["running_balance"]  # the statement totals still agree; one row does not


def test_blank_pdf_not_read(tmp_path):
    st = reader.read_pdf(pdfgen.write_blank_pdf(tmp_path / "blank.pdf"))
    assert st.status == "not_read" and st.problems == ["no_text"]


def test_missing_closing_fails():
    words = [reader.Word("Opening", 50, 80, 100, 1), reader.Word("Balance", 82, 110, 100, 1),
             reader.Word("10.00", 500, 520, 100, 1)]
    st = reader.read_lines(reader.group_lines(words), 1)
    assert st.status == "failed" and "no_closing_balance" in st.problems


def test_problem_codes_hold_no_values(tmp_path):
    spec = pdfgen.make_spec("columns", n=10, seed=6)
    spec.closing_printed = spec.closing + Decimal("1.00")
    st = read(spec, tmp_path)
    assert all(code.replace("_", "").isalpha() for code in st.problems + st.warnings)


def test_account_never_keeps_more_than_4_digits(tmp_path):
    spec = pdfgen.make_spec("sections", n=5, seed=9)  # prints the full made-up number
    st = read(spec, tmp_path)
    assert st.account == "xxxx" + spec.account_digits[-4:]
    assert spec.account_digits not in repr(st)


@pytest.mark.parametrize("style", ["at_masked", "groups"])
def test_account_number_styles(style, tmp_path):
    """Found on dev (shapes only): '@XXXXXXXXXX@9999' masking, and 'Account number: 9999 9999 ...' in groups."""
    spec = pdfgen.make_spec("columns", n=8, seed=29, account_style=style)
    st = read(spec, tmp_path)
    assert st.account == "xxxx" + spec.account_digits[-4:]
    assert spec.account_digits not in repr(st)
    assert st.status == "passed", st.problems


@pytest.mark.parametrize(
    "lines, want",
    [
        (["Account number: 1234 5678"], "xxxx5678"),
        (["Acct No. 123 456 7890 Page 1 of 3"], "xxxx7890"),
        (["Primary Account @XXXXXXXXXX@4321"], "xxxx4321"),
        # groups that are too short are not an account number (a zip code and a street number)
        (["Account number: 1234"], None),
        # a transaction row (date and amount) that names another account is never the account line
        (["06/05 Transfer to account XXXX9876 250.00", "Account Number: XXXX1234"], "xxxx1234"),
        (["06/05/2026 Online transfer from account 1234567 1,250.00"], None),
    ],
)
def test_find_account(lines, want):
    assert reader.find_account(lines) == want


# ---------------------------------------------------------------- helpers


@pytest.mark.parametrize(
    "text, value",
    [("1,234.56", "1234.56"), ("$1,234.56", "1234.56"), ("-1,234.56", "-1234.56"), ("(1,234.56)", "-1234.56"),
     ("1,234.56-", "-1234.56"), ("-$5.00", "-5.00"), ("$-5.00", "-5.00"), ("0.45", "0.45"), (".45", "0.45"),
     ("12", None), ("2026", None), ("1,234.5", None), ("12/31", None), ("1234,56", None), ("REF", None)],
)
def test_parse_amount(text, value):
    got = reader.parse_amount(text)
    assert got == (Decimal(value) if value else None)


P = (dt.date(2026, 6, 1), dt.date(2026, 6, 30))
X = (dt.date(2025, 12, 15), dt.date(2026, 1, 14))


@pytest.mark.parametrize(
    "words, period, want, used",
    [
        (["06/05", "X"], P, dt.date(2026, 6, 5), 1),
        (["06/05/26"], P, dt.date(2026, 6, 5), 1),
        (["06/05/2026"], P, dt.date(2026, 6, 5), 1),
        (["2026-06-05"], P, dt.date(2026, 6, 5), 1),
        (["Jun", "05", "X"], P, dt.date(2026, 6, 5), 2),
        (["June", "5,", "2026"], P, dt.date(2026, 6, 5), 3),
        (["12/20"], X, dt.date(2025, 12, 20), 1),
        (["01/03"], X, dt.date(2026, 1, 3), 1),
        (["CHECK", "1234"], P, None, 0),
        (["May", "Day"], P, None, 0),
        (["13/45"], P, None, 1),
    ],
)
def test_leading_date(words, period, want, used):
    assert reader.leading_date(words, *period) == (want, used)


@pytest.mark.parametrize(
    "line, start, end",
    [
        ("Statement Period: 06/01/2026 - 06/30/2026", dt.date(2026, 6, 1), dt.date(2026, 6, 30)),
        ("June 1, 2026 through June 30, 2026", dt.date(2026, 6, 1), dt.date(2026, 6, 30)),
        ("For the period 06/01/26 to 06/30/26", dt.date(2026, 6, 1), dt.date(2026, 6, 30)),
        ("Dec 15, 2025 thru Jan 14, 2026", dt.date(2025, 12, 15), dt.date(2026, 1, 14)),
    ],
)
def test_find_period(line, start, end):
    assert reader.find_period(["other text", line]) == (start, end)


# ---------------------------------------------------------------- layouts found on dev statements (shapes only)


def test_checks_paid_rows_number_then_date(tmp_path):
    """'1040 ^ 06/05 123.45' and '1043 * ^ 06/09 50.00': check number and marks before the date."""
    spec = pdfgen.make_spec("sections", n=10, seed=21, checks=6)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == expected_rows(spec)
    assert sum(t.description.isdigit() and t.direction == "debit" for t in st.transactions) == 6


@pytest.mark.parametrize("layout", ["columns", "sections", "signed"])
def test_description_with_word_total_is_a_transaction(layout, tmp_path):
    spec = pdfgen.make_spec(layout, n=10, seed=22, total_word=True)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == expected_rows(spec)


def test_fine_print_sentence_is_not_a_heading(tmp_path):
    """A long sentence with 'withdrawals' under the deposits heading must not turn deposits into debits."""
    spec = pdfgen.make_spec("sections", n=12, seed=23, fine_print=True)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == expected_rows(spec)


@pytest.mark.parametrize("style", ["table", "average"])
def test_summary_styles(style, tmp_path):
    """'table': a 2-line header (Beginning ... Ending) with the amounts on the row below.
    'average': 'Beginning Balance A  Average Daily Balance A' on one line: the amount after the label counts."""
    spec = pdfgen.make_spec("columns", n=12, seed=24, summary_style=style)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert st.opening == spec.opening and st.closing == spec.closing


def test_period_over_three_lines_with_address_on_the_left(tmp_path):
    spec = pdfgen.make_spec("columns", n=12, seed=25, period_style="stacked")
    st = read(spec, tmp_path)
    assert (st.period_start, st.period_end) == (spec.start, spec.end)
    assert st.status == "passed", st.problems


@pytest.mark.parametrize("start, end", [(dt.date(2026, 6, 1), dt.date(2026, 6, 30)),
                                        (dt.date(2026, 5, 12), dt.date(2026, 6, 11))])
def test_period_from_new_balance_as_of_date(start, end, tmp_path):
    """No period line; only 'Your new balance as of 06/30/2026 is $X'. The end date is printed; the start is
    estimated the way MoneyThumb's periods run (a calendar month, or one month back plus a day) and flagged."""
    spec = pdfgen.make_spec("columns", n=12, seed=27, start=start, end=end, period_style="as_of")
    st = read(spec, tmp_path)
    assert (st.period_start, st.period_end) == (start, end)
    assert "period_start_estimated" in st.warnings
    assert st.status == "passed", st.problems
    assert st.opening == spec.opening and st.closing == spec.closing
    assert as_rows(st.transactions) == expected_rows(spec)


def test_period_from_beginning_and_ending_balance_dates(tmp_path):
    """'Beginning balance 6-01-26 $X' / 'Ending balance 6-30-26 $X': both dates printed, nothing estimated."""
    spec = pdfgen.make_spec("columns", n=12, seed=28, period_style="balance_dates")
    st = read(spec, tmp_path)
    assert (st.period_start, st.period_end) == (spec.start, spec.end)
    assert "period_start_estimated" not in st.warnings
    assert st.status == "passed", st.problems
    assert st.opening == spec.opening and st.closing == spec.closing


@pytest.mark.parametrize(
    "lines, want",
    [
        (["Your new balance as of 07/31/2026 is $1,000.00"], (dt.date(2026, 7, 1), dt.date(2026, 7, 31), True)),
        (["Ending daily balance as of 07/14/26 500.00"], (dt.date(2026, 6, 15), dt.date(2026, 7, 14), True)),
        (["Beginning balance 7-01-26 10.00", "Ending balance 7-31-26 20.00"],
         (dt.date(2026, 7, 1), dt.date(2026, 7, 31), False)),
        (["Feb 28 balance 1.00", "Ending balance 3-31-26 2.00"], (dt.date(2026, 3, 1), dt.date(2026, 3, 31), True)),
        # no amount on the line: a date in a sentence, not a balance line
        (["Your new balance as of 07/31/2026 will be shown online"], (None, None, False)),
        # a beginning date alone gives no end
        (["Beginning balance 7-01-26 10.00"], (None, None, False)),
        # a list of daily ending balances: no single end date, so no period
        (["Ending balance on 07/14/2026 5.00", "Ending balance on 07/15/2026 6.00"], (None, None, False)),
        # interest rates 'as of' a date are not balances
        (["Rates as of 07/31/2026 0.05%"], (None, None, False)),
    ],
)
def test_period_from_balance_lines(lines, want):
    assert reader.period_from_balance_lines(lines) == want


def test_period_line_still_wins_over_balance_dates():
    """The fallback runs only when no period was found, so statements that read today are unchanged."""
    lines = ["Statement Period: 06/01/2026 - 06/30/2026", "Ending balance as of 06/15/2026 5.00"]
    assert reader.find_period(lines) == (dt.date(2026, 6, 1), dt.date(2026, 6, 30))


def test_checks_side_by_side_two_per_row(tmp_path):
    """'Date Check No. Amount Date Check No. Amount': a header with two Date columns is not a balance table,
    and each check keeps its own date. (Treating it as a balance table dropped 343 dev debit lines.)"""
    spec = pdfgen.make_spec("sections", n=8, seed=26, checks=7, checks_style="side_by_side")
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == expected_rows(spec)


def test_balance_grid_with_amount_words_still_skipped(tmp_path):
    """The daily balance grid ('Date Balance Date Balance ...') is never read as transactions."""
    spec = pdfgen.make_spec("sections", n=12, seed=2)
    st = read(spec, tmp_path)
    assert len(st.transactions) == len(spec.txns)


def _words(row: list[tuple[str, float]], top: float, page: int = 1) -> list[reader.Word]:
    return [reader.Word(t, x - 5 * len(t), x, top, page) for t, x in row]


def _statement(rows: list[list[tuple[str, float]]]) -> reader.Statement:
    head = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
            [("Beginning", 80), ("Balance", 120), ("1,000.00", 300)],
            [("Ending", 80), ("Balance", 120), ("1,100.00", 300)]]
    words = [w for i, r in enumerate(head + rows) for w in _words(r, 100 + 14 * i)]
    return reader.read_lines(reader.group_lines(words), 1)


def test_date_inside_a_row_does_not_split_it():
    """'06/05 TRANSFER 100.00 posted on 06/06 1,100.00': one transaction with its running balance, not two.
    (Splitting every row at a later date made fake transactions on dev.)"""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Deposits", 380), ("Withdrawals", 460), ("Balance", 550)],
        [("06/05", 60), ("TRANSFER", 160), ("100.00", 380), ("posted", 410), ("on", 420), ("06/06", 440),
         ("1,100.00", 550)],
    ])
    assert st.status == "passed", st.problems
    assert len(st.transactions) == 1 and st.transactions[0].balance == Decimal("1100.00")


def test_date_amount_grid_without_heading_is_skipped():
    """'Date Amount Date Amount Date Amount' with no 'daily balance' heading above it is a balance grid."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/05", 60), ("DEPOSIT", 160), ("100.00", 550)],
        [("Date", 60), ("Amount", 170), ("Date", 240), ("Amount", 350), ("Date", 420), ("Amount", 540)],
        [("06/01", 60), ("1,000.00", 170), ("06/05", 240), ("1,100.00", 350), ("06/30", 420), ("1,100.00", 540)],
    ])
    assert st.status == "passed", st.problems
    assert len(st.transactions) == 1


def test_daily_balance_list_with_date_amount_header_is_skipped():
    """'Daily Balance' heading, then a 'Date Amount' header (no description column): still a balance list.
    (Ending the ignored section on that header read 32 dev balance lines as credits.)"""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/05", 60), ("DEPOSIT", 160), ("100.00", 550)],
        [("Daily", 60), ("Balance", 100)],
        [("Date", 60), ("Amount", 300)],
        [("06/05", 60), ("1,100.00", 300)],
        [("06/30", 60), ("1,100.00", 300)],
    ])
    assert st.status == "passed", st.problems
    assert len(st.transactions) == 1


def test_checks_number_first_three_per_row_are_debits():
    """'1040 6/5 20.00  1041 6/12 30.00  1042 6/19 50.00' under 'Number Date Amount' x3, with no Checks
    heading: three debits, each with its own date (not one credit)."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/02", 60), ("DEPOSIT", 160), ("200.00", 550)],
        [("Number", 60), ("Date", 120), ("Amount", 210), ("Number", 260), ("Date", 310), ("Amount", 380),
         ("Number", 430), ("Date", 490), ("Amount", 560)],
        [("1040", 60), ("6/5", 120), ("20.00", 210), ("1041", 260), ("6/12", 310), ("30.00", 380),
         ("1042", 430), ("6/19", 490), ("50.00", 560)],
    ])
    assert st.status == "passed", st.problems
    checks = [t for t in st.transactions if t.direction == "debit"]
    assert [(t.date.day, t.amount, t.description) for t in checks] == [
        (5, Decimal("20.00"), "1040"), (12, Decimal("30.00"), "1041"), (19, Decimal("50.00"), "1042")]


def test_checks_table_header_sets_debit_after_a_deposits_heading():
    """A 'Number Date Amount' checks table right after a deposits section, with no Checks heading:
    the header itself makes it a debit section. (Before, the old section stayed 'credit'; an older
    reader got it right only when fine print happened to say 'checks' just above.)"""
    st = _statement([
        [("Deposits", 80), ("and", 100), ("Additions", 140)],
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/02", 60), ("DEPOSIT", 160), ("200.00", 550)],
        [("Number", 60), ("Date", 120), ("Amount", 210), ("Number", 260), ("Date", 310), ("Amount", 380),
         ("Number", 430), ("Date", 490), ("Amount", 560)],
        [("1040", 60), ("6/5", 120), ("20.00", 210), ("1041", 260), ("6/12", 310), ("30.00", 380),
         ("1042", 430), ("6/19", 490), ("50.00", 560)],
    ])
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "debit", "debit", "debit"]


def test_register_with_check_column_keeps_signed_directions():
    """'Date Check# Description Amount Balance' is a register, not a checks table: deposits stay credits."""
    st = _statement([
        [("Date", 60), ("Check#", 110), ("Description", 200), ("Amount", 460), ("Balance", 550)],
        [("06/02", 60), ("DEPOSIT", 200), ("200.00", 460), ("1,200.00", 550)],
        [("06/05", 60), ("1040", 110), ("CHECK", 200), ("-100.00", 460), ("1,100.00", 550)],
    ])
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "debit"]


def test_checks_summary_table_that_repeats_the_register_is_not_counted_twice():
    """Checks listed in the register, then again in a 'Number Date Amount' x3 summary: count them once."""
    st = _statement([
        [("Date", 60), ("Check#", 110), ("Description", 200), ("Amount", 460), ("Balance", 550)],
        [("06/02", 60), ("DEPOSIT", 200), ("200.00", 460), ("1,200.00", 550)],
        [("06/05", 60), ("1040", 110), ("CHECK", 200), ("-20.00", 460), ("1,180.00", 550)],
        [("06/12", 60), ("1041", 110), ("CHECK", 200), ("-30.00", 460), ("1,150.00", 550)],
        [("06/19", 60), ("1042", 110), ("CHECK", 200), ("-50.00", 460), ("1,100.00", 550)],
        [("Number", 60), ("Date", 120), ("Amount", 210), ("Number", 260), ("Date", 310), ("Amount", 380),
         ("Number", 430), ("Date", 490), ("Amount", 560)],
        [("1040", 60), ("6/5", 120), ("20.00", 210), ("1041", 260), ("6/12", 310), ("30.00", 380),
         ("1042", 430), ("6/19", 490), ("50.00", 560)],
    ])
    assert st.status == "passed", st.problems
    assert len(st.transactions) == 4
    assert "duplicate_table_skipped" in st.warnings


def test_two_real_checks_with_same_date_and_amount_both_count():
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 460), ("Balance", 550)],
        [("06/02", 60), ("DEPOSIT", 160), ("200.00", 460), ("1,200.00", 550)],
        [("06/05", 60), ("CHECK", 160), ("-50.00", 460), ("1,150.00", 550)],
        [("06/05", 60), ("CHECK", 160), ("-50.00", 460), ("1,100.00", 550)],
    ])
    assert st.status == "passed", st.problems
    assert len(st.transactions) == 3 and "duplicate_table_skipped" not in st.warnings


@pytest.mark.parametrize("heading, direction", [
    (["Items", "Returned", "Unpaid"], "debit"),
    (["Deposited", "Items", "Returned"], "debit"),
    (["Online", "Transfers", "to", "Other", "Accounts"], "debit"),
    (["Online", "Transfers", "from", "Other", "Accounts"], "credit"),
])
def test_headings_without_usual_direction_words(heading, direction):
    """Found on dev: 'items returned unpaid' and '... to ... accounts' sections stayed 'credit' from the deposits
    above (an older reader was right only because a fine-print sentence said 'fees' just before)."""
    first, second = ("200.00", "-50.00") if direction == "debit" else ("200.00", "50.00")
    closing = "1,150.00" if direction == "debit" else "1,250.00"
    words = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
             [("Beginning", 80), ("Balance", 120), ("1,000.00", 300)],
             [("Ending", 80), ("Balance", 120), (closing, 300)],
             [("Deposits", 80), ("and", 100), ("Additions", 140)],
             [("Date", 60), ("Description", 160), ("Amount", 550)],
             [("06/02", 60), ("DEPOSIT", 160), (first, 550)],
             [(w, 60 + 60 * i) for i, w in enumerate(heading)],
             [("Date", 60), ("Description", 160), ("Amount", 550)],
             [("06/05", 60), ("WIRE", 160), ("REFERENCE", 220), ("50.00", 550)]]
    ws = [w for i, r in enumerate(words) for w in _words(r, 100 + 14 * i)]
    st = reader.read_lines(reader.group_lines(ws), 1)
    assert st.status == "passed", st.problems
    assert st.transactions[-1].direction == direction


def test_application_form_is_not_a_statement():
    """A one-page form (application, signature, no balances) is labelled not_statement, not no_layout."""
    rows = [[("FUNDING", 80), ("APPLICATION", 160)], [("Business", 80), ("Name", 120)],
            [("Tax", 80), ("ID", 100)], [("Owner", 80), ("Signature", 140)], [("Date", 80)]]
    ws = [w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]
    st = reader.read_lines(reader.group_lines(ws), 1)
    assert st.status == "not_read" and st.problems == ["not_statement"]


def test_statement_with_unknown_layout_stays_no_layout():
    rows = [[("Account", 80), ("Statement", 140)], [("Balance", 80), ("on", 100), ("file", 120)]]
    ws = [w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]
    st = reader.read_lines(reader.group_lines(ws), 1)
    assert st.status == "not_read" and st.problems == ["no_layout"]


def _returned_statement(closing: str, register_has_return: bool) -> reader.Statement:
    rows = [[("Date", 60), ("Description", 160), ("Amount", 550)],
            [("06/02", 60), ("DEPOSIT", 160), ("200.00", 550)]]
    if register_has_return:
        rows.append([("06/09", 60), ("RETURNED", 160), ("ITEM", 220), ("-40.00", 550)])
    rows += [[("Items", 60), ("Returned", 120), ("Unpaid", 180)],
             [("Date", 60), ("Description", 160), ("Amount", 550)],
             [("06/08", 60), ("DEPOSITED", 160), ("ITEM", 220), ("40.00", 550)]]
    words = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
             [("Beginning", 80), ("Balance", 120), ("1,000.00", 300)],
             [("Ending", 80), ("Balance", 120), (closing, 300)]] + rows
    ws = [w for i, r in enumerate(words) for w in _words(r, 100 + 14 * i)]
    return reader.read_lines(reader.group_lines(ws), 1)


def test_returned_items_listing_that_repeats_the_register_is_skipped():
    """Found on dev: an 'items returned unpaid' section lists returns already in the register (other dates);
    MoneyThumb does not count it. Skipped only because the statement then balances to the cent."""
    st = _returned_statement("1,160.00", register_has_return=True)
    assert st.status == "passed", st.problems
    assert "returned_items_listing_skipped" in st.warnings
    assert st.debits == Decimal("40.00")


def test_returned_items_only_in_their_section_are_debits():
    st = _returned_statement("1,160.00", register_has_return=False)
    assert st.status == "passed", st.problems
    assert "returned_items_listing_skipped" not in st.warnings
    assert st.debits == Decimal("40.00")



def test_returned_section_that_adds_money_back_is_credits():
    """Found on dev: a 'returned checks' section whose rows the bank adds back. They stay debits unless the
    statement balances to the cent only with them as credits (then a warning). 5 dev statements failed."""
    st = _returned_statement("1,240.00", register_has_return=False)
    assert st.status == "passed", st.problems
    assert "returned_items_listing_as_credits" in st.warnings
    assert (st.credits, st.debits) == (Decimal("240.00"), Decimal("0"))


def test_returned_section_stays_debits_when_flipping_does_not_balance():
    st = _returned_statement("1,300.00", register_has_return=False)
    assert st.status == "failed"
    assert "returned_items_listing_as_credits" not in st.warnings
    assert st.debits == Decimal("40.00")

# ---------------------------------------------------------------- several accounts in one PDF


def _two_specs(n: int = 10):
    a = pdfgen.make_spec("columns", n=n, seed=31)
    b = pdfgen.make_spec("columns", n=n, seed=32)
    b.account_digits = a.account_digits[:-4] + str((int(a.account_digits[-4:]) + 1111) % 10000).zfill(4)
    return a, b


def test_combined_pdf_is_split_per_account(tmp_path):
    a, b = _two_specs()
    sts = reader.read_pdf_all(pdfgen.write_combined_pdf([a, b], tmp_path / "comb.pdf"))
    assert len(sts) == 2
    for st, spec in zip(sts, (a, b)):
        assert st.status == "passed", st.problems
        assert st.account == "xxxx" + spec.account_digits[-4:]
        assert (st.period_start, st.period_end) == (spec.start, spec.end)
        assert st.opening == spec.opening and st.closing == spec.closing
        assert as_rows(st.transactions) == expected_rows(spec)


def test_combined_pdf_over_several_pages(tmp_path):
    a, b = _two_specs(n=60)
    sts = reader.read_pdf_all(pdfgen.write_combined_pdf([a, b], tmp_path / "comb.pdf"))
    assert [st.status for st in sts] == ["passed", "passed"]
    assert sts[0].pages >= 2


def test_other_account_mentioned_without_balances_is_not_a_statement(tmp_path):
    a, b = _two_specs()
    sts = reader.read_pdf_all(pdfgen.write_combined_pdf([a], tmp_path / "one.pdf", mention_other_account=True))
    assert len(sts) == 1 and sts[0].status == "passed"


def test_single_account_pdf_gives_one_statement(tmp_path):
    spec = pdfgen.make_spec("columns", n=10, seed=33)
    sts = reader.read_pdf_all(pdfgen.write_pdf(spec, tmp_path / "s.pdf"))
    assert len(sts) == 1 and sts[0].status == "passed"


# ---------------------------------------------------------------- invisible text


def test_tiny_white_text_over_the_date_is_ignored(tmp_path):
    """Some PDFs carry tiny white text (invisible on the page) right on the date column; glued to the date it
    hid the date, so the rows were skipped and the statement did not balance."""
    spec = pdfgen.make_spec("columns", n=14, seed=71, hidden_marks=True)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert len(st.transactions) == len(spec.txns)
    assert st.credits == spec.credits and st.debits == spec.debits


def test_only_tiny_white_chars_are_invisible():
    white_tiny = {"object_type": "char", "non_stroking_color": (1.0,), "x0": 10.0, "x1": 10.5}
    assert reader._invisible(white_tiny)
    assert reader._invisible({**white_tiny, "non_stroking_color": (1, 1, 1)})
    assert reader._invisible({**white_tiny, "non_stroking_color": (0, 0, 0, 0)})
    # white text of normal width (a heading on a coloured bar) is visible: kept
    assert not reader._invisible({**white_tiny, "x1": 16.0})
    # tiny but dark text is kept (it is not hidden by colour); so is text with no colour information
    assert not reader._invisible({**white_tiny, "non_stroking_color": (0.0,)})
    assert not reader._invisible({**white_tiny, "non_stroking_color": None})
    assert not reader._invisible({**white_tiny, "object_type": "rect"})


# ---------------------------------------------------------------- amount on the second line of a row


def test_amount_on_the_line_under_the_date_is_one_transaction(tmp_path):
    """Some statements print the date and the start of the description on one line and the rest of the
    description with the amount and the running balance on the next: that is one transaction."""
    spec = pdfgen.make_spec("columns", n=16, seed=73, wrap_every=1, amount_on_second_line=True)
    st = read(spec, tmp_path)
    assert st.status == "passed", st.problems
    assert as_rows(st.transactions) == Counter((t.date, t.amount, " ".join(t.lines)) for t in spec.txns)


def test_amount_line_without_a_balance_is_not_joined_to_the_date_line():
    """Only an amount line WITH a running balance is joined to the dated line above it, so the running-balance
    check verifies every joined row; otherwise nothing is made up and the statement fails."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Deposits", 380), ("Withdrawals", 460), ("Balance", 550)],
        [("06/02", 60), ("SALES", 160)],
        [("REF", 145), ("100.00", 380)],
    ])
    assert st.status == "failed" and not st.transactions


def test_column_names_with_a_unit_in_brackets():
    """'Amount($)' and 'Balance($)' are the Amount and Balance columns: the running balance is read and checked,
    and an amount on the line under the date is joined to it."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount($)", 400), ("Balance($)", 550)],
        [("06/02", 60), ("CARD", 125), ("PURCHASE", 175)],
        [("SHOP", 145), ("-25.00", 400), ("975.00", 550)],
        [("06/03", 60), ("SALES", 160), ("125.00", 400), ("1,100.00", 550)],
    ])
    assert st.status == "passed", st.problems
    assert [(t.direction, t.balance) for t in st.transactions] == [("debit", Decimal("975.00")),
                                                                  ("credit", Decimal("1100.00"))]
    assert st.transactions[0].description == "CARD PURCHASE SHOP"


def test_items_paid_heading_is_a_debit_section():
    """'Items Paid' lists debits (two per row here) that repeat the register: read as debits, they are found to
    repeat it and left out. Read as credits (the old reading) they were added and the statement did not balance."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 400), ("Balance", 550)],
        [("06/02", 60), ("SALES", 160), ("200.00", 400), ("1,200.00", 550)],
        [("06/03", 60), ("ACH", 145), ("-50.00", 400), ("1,150.00", 550)],
        [("06/04", 60), ("POS", 145), ("-50.00", 400), ("1,100.00", 550)],
        [("Items", 85), ("Paid", 110)],
        [("Date", 60), ("Item", 120), ("Amount", 200), ("Date", 300), ("Item", 360), ("Amount", 440)],
        [("06/03", 60), ("ACH", 120), ("50.00", 200), ("06/04", 300), ("POS", 360), ("50.00", 440)],
    ])
    assert st.status == "passed", st.problems
    assert len(st.transactions) == 3
    assert reader._heading_direction(reader.Line(_words([("Interest", 90), ("Paid", 115)], 100), 1, 100)) is None


def test_direction_from_the_running_balance_beats_the_last_heading():
    """A single Amount column with a running balance: the balance shows whether a row added or took money, even
    when the last heading was a debit section (here a list of items paid on the page before)."""
    st = _statement([
        [("Items", 85), ("Paid", 110)],
        [("Date", 60), ("Description", 160), ("Amount", 400), ("Balance", 550)],
        [("06/02", 60), ("TRANSFER", 160), ("150.00", 400), ("1,150.00", 550)],
        [("06/03", 60), ("ATM", 145), ("50.00-", 400), ("1,100.00", 550)],
    ])
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "debit"]


def test_balance_that_fits_neither_way_does_not_decide_the_direction():
    """If the balance fits neither previous + amount nor previous - amount (a misread row), the old rules decide
    and the running-balance check flags the statement: nothing is forced to fit."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 400), ("Balance", 550)],
        [("06/02", 60), ("TRANSFER", 160), ("150.00", 400), ("1,175.00", 550)],
        [("06/03", 60), ("ATM", 145), ("-50.00", 400), ("1,100.00", 550)],
    ])
    assert "running_balance" in st.problems


def test_run_together_fine_print_is_not_a_heading():
    """Fine print whose words run together ('Incaseoferrors...electronicdebits') is not a section heading, even
    with few 'words' and a direction word inside: it must not flip the rows of the section it sits in."""
    st = _statement([
        [("Deposits", 90), ("and", 110), ("Credits", 150)],
        [("Date", 60), ("Description", 160), ("Amount", 400)],
        [("06/02", 60), ("SALES", 160), ("60.00", 400)],
        [("Incaseoferrorsorquestionsaboutyourelectronicdebitswriteus", 400)],
        [("06/03", 60), ("SALES", 160), ("40.00", 400)],
    ])
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "credit"]
    long_line = reader.Line(_words([("Deposit", 90), ("items", 120), ("returned", 160), ("unpaid", 200),
                                    ("for", 220), ("insufficient", 290), ("collected", 350),
                                    ("fundsandotherreasons", 450)], 100), 1, 100)
    assert len(long_line.text) > 60 and reader._heading_direction(long_line) is None


def test_section_total_decides_rows_printed_with_a_minus():
    """A deposits section that prints a transfer in with a minus: the section's own printed total counts it as a
    deposit, so it is one."""
    st = _statement([
        [("Deposits", 90), ("and", 110), ("Credits", 150)],
        [("Date", 60), ("Description", 160), ("Amount", 400)],
        [("06/02", 60), ("SALES", 160), ("80.00", 400)],
        [("06/03", 60), ("TRANSFER", 160), ("FROM", 190), ("-20.00", 400)],
        [("Total", 80), ("Deposits", 120), ("100.00", 400)],
    ])
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "credit"]


def test_section_total_keeps_a_real_reversal_as_a_debit():
    """If the printed total equals the signed sum, the minus row is a real reversal and stays a debit."""
    st = _statement([
        [("Deposits", 90), ("and", 110), ("Credits", 150)],
        [("Date", 60), ("Description", 160), ("Amount", 400)],
        [("06/02", 60), ("SALES", 160), ("120.00", 400)],
        [("06/03", 60), ("CORRECTION", 160), ("-20.00", 400)],
        [("Total", 80), ("Deposits", 120), ("100.00", 400)],
    ])
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "debit"]


# ---------------------------------------------------------------- activity printouts (no period, no opening)


def _history_spec(seed: int, start=dt.date(2026, 5, 1), end=dt.date(2026, 7, 31), n: int = 45):
    return pdfgen.make_spec("columns", n=n, seed=seed, start=start, end=end)


def _expected_months(spec):
    """Per calendar month after the first: (first row date, last row date, opening, closing, credits, debits)."""
    months: dict = {}
    bal = spec.opening
    closing_of: dict = {}
    for t in spec.txns:
        bal += t.amount
        months.setdefault((t.date.year, t.date.month), []).append(t)
        closing_of[(t.date.year, t.date.month)] = bal
    keys = sorted(months)
    out = []
    for prev, k in zip(keys, keys[1:]):
        rows = months[k]
        out.append((rows[0].date, rows[-1].date, closing_of[prev], closing_of[k],
                    sum((t.amount for t in rows if t.amount > 0), Decimal(0)),
                    -sum((t.amount for t in rows if t.amount < 0), Decimal(0))))
    return out


def _got_months(sts):
    return [(st.period_start, st.period_end, st.opening, st.closing, st.credits, st.debits) for st in sts]


def test_inflow_and_outflow_columns_are_credits_and_debits(tmp_path):
    spec = _history_spec(41)
    sts = reader.read_pdf_all(pdfgen.write_activity_pdf([spec], tmp_path / "a.pdf"))
    rows = [(t.date, t.amount, t.direction) for st in sts for t in st.transactions]
    assert rows, "rows under an Inflow / Outflow header were skipped"
    want = {(t.date, abs(t.amount), "credit" if t.amount > 0 else "debit") for t in spec.txns}
    assert set(rows) <= want


def test_activity_printout_is_split_into_calendar_months(tmp_path):
    spec = _history_spec(42)
    sts = reader.read_pdf_all(pdfgen.write_activity_pdf([spec], tmp_path / "a.pdf"))
    assert [st.status for st in sts] == ["passed", "passed"], [st.problems for st in sts]
    assert _got_months(sts) == _expected_months(spec)  # the first month (no balance before it) is left out
    assert all("split_from_history" in st.warnings for st in sts)


def test_activity_printout_with_two_accounts(tmp_path):
    a, b = _history_spec(43), _history_spec(44)
    sts = reader.read_pdf_all(pdfgen.write_activity_pdf([a, b], tmp_path / "a.pdf"))
    assert [st.status for st in sts] == ["passed"] * 4, [st.problems for st in sts]
    assert _got_months(sts) == _expected_months(a) + _expected_months(b)


def test_activity_printout_newest_first_is_not_split(tmp_path):
    """The last row of a day is not the day's last transaction when rows run newest first: no split."""
    spec = _history_spec(45)
    sts = reader.read_pdf_all(pdfgen.write_activity_pdf([spec], tmp_path / "a.pdf", newest_first=True))
    assert len(sts) == 1 and sts[0].status == "failed" and "no_period" in sts[0].problems


def test_activity_printout_of_one_month_gives_no_statement(tmp_path):
    spec = _history_spec(46, start=dt.date(2026, 6, 1), end=dt.date(2026, 6, 30), n=15)
    sts = reader.read_pdf_all(pdfgen.write_activity_pdf([spec], tmp_path / "a.pdf"))
    assert len(sts) == 1 and sts[0].status == "failed" and "no_opening_balance" in sts[0].problems


def test_statement_with_a_period_is_never_split_by_month(tmp_path):
    spec = pdfgen.make_spec("columns", n=20, seed=47, start=dt.date(2026, 6, 15), end=dt.date(2026, 7, 14))
    sts = reader.read_pdf_all(pdfgen.write_pdf(spec, tmp_path / "s.pdf"))
    assert len(sts) == 1 and sts[0].status == "passed"
    assert (sts[0].period_start, sts[0].period_end) == (spec.start, spec.end)


def test_trailing_minus_printed_apart_stays_with_its_amount():
    """Found on dev: a debit printed '50.00-' where the '-' comes out as a word of its own, touching the amount.
    It was glued to the balance after it instead ('-950.00'): the debit read as a credit, the balance negative."""
    rows = [[("Date", 60), ("Description", 160), ("Amount", 470), ("Balance", 590)],
            [("06/05", 60), ("CARD", 160), ("PURCHASE", 220), ("50.00", 470), ("-", 474), ("950.00", 590)],
            [("06/09", 60), ("DEPOSIT", 160), ("150.00", 470), ("1,100.00", 590)]]
    st = _statement(rows)  # opening 1,000.00, closing 1,100.00
    assert st.status == "passed", st.problems
    assert [(t.direction, t.amount, t.balance) for t in st.transactions] == [
        ("debit", Decimal("50.00"), Decimal("950.00")), ("credit", Decimal("150.00"), Decimal("1100.00"))]


def test_sign_printed_apart_before_its_number_is_still_joined():
    """'$' or '-' standing before its number (not touching an amount on its left) still joins that number."""
    ws = _words([("TOTAL", 100), ("$", 300), ("1,234.56", 400), ("FEE", 450), ("-", 470), ("5.00", 520)], 100)
    (line,) = reader.group_lines(ws)
    assert [w.text for w in line.words] == ["TOTAL", "$1,234.56", "FEE", "-5.00"]


FIRST_NUMBER = "12345" + "67890"  # made up; split so the source holds no account-like number
SECOND_NUMBER = "98765" + "04321"


def _two_account_lines(second_number: str = SECOND_NUMBER) -> list[reader.Line]:
    """Made up: a summary of two accounts, then each account's section: a name line ending in the bare account
    number, the column header, and its beginning balance as the table's first row."""
    rows = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
            [("Summary", 60), ("of", 90), ("Accounts", 130)],
            [(FIRST_NUMBER, 100), ("1,000.00", 300), ("950.00", 400)],
            [(second_number, 100), ("500.00", 300), ("600.00", 400)],
            [("CHECKING", 60)], [("FAKE", 60), ("BUSINESS", 110), (FIRST_NUMBER, 200)],
            [("Date", 60), ("Description", 160), ("Amount", 470), ("Balance", 590)],
            [("06/01", 60), ("Beginning", 110), ("Balance", 160), ("1,000.00", 590)],
            [("06/05", 60), ("CARD", 160), ("50.00-", 474), ("950.00", 590)],
            [("06/30", 60), ("Ending", 110), ("Balance", 160), ("950.00", 590)],
            [("SAVINGS", 60)], [("FAKE", 60), ("RESERVE", 110), (second_number, 200)],
            [("Date", 60), ("Description", 160), ("Amount", 470), ("Balance", 590)],
            [("06/01", 60), ("Beginning", 110), ("Balance", 160), ("500.00", 590)],
            [("06/09", 60), ("DEPOSIT", 160), ("100.00", 470), ("600.00", 590)],
            [("06/30", 60), ("Ending", 110), ("Balance", 160), ("600.00", 590)]]
    return reader.group_lines([w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)])


def test_accounts_named_by_a_bare_number_before_their_table_are_split():
    """Found on dev: two accounts in one PDF, each section starting with a name line that ends in the bare
    account number (no word 'account'), then the column header, then its beginning balance."""
    lines = _two_account_lines()
    blocks = reader.split_accounts(lines)
    assert [acct for acct, _ in blocks] == ["xxxx7890", "xxxx4321"]
    period = reader.document_period([ln.text for ln in lines])  # as read_pdf_all does
    sts = [reader.read_lines(b, 1, period=period, account=a) for a, b in blocks]
    assert [(s.status, s.opening, s.closing, len(s.transactions)) for s in sts] == [
        ("passed", Decimal("1000.00"), Decimal("950.00"), 1), ("passed", Decimal("500.00"), Decimal("600.00"), 1)]


def test_one_account_named_by_a_bare_number_is_not_split():
    blocks = reader.split_accounts(_two_account_lines(second_number=FIRST_NUMBER))
    assert len(blocks) == 1


def _ending_row_statement(extra: list | None = None) -> reader.Statement:
    rows = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
            [("Date", 60), ("Description", 160), ("Amount", 470), ("Balance", 590)],
            [("06/01", 60), ("Beginning", 110), ("Balance", 160), ("1,000.00", 590)],
            [("06/05", 60), ("CARD", 160), ("50.00-", 474), ("950.00", 590)],
            [("06/09", 60), ("DEPOSIT", 160), ("150.00", 470), ("1,100.00", 590)],
            [("06/30", 60), ("Ending", 110), ("Bal.", 150), ("Fwd", 180), ("1,100.00", 590)]] + (extra or [])
    return reader.read_lines(reader.group_lines([w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]), 1)


def test_a_dated_ending_row_with_only_a_balance_is_the_closing():
    """Found on dev: the register ends with '06/30 Ending <words> 1,100.00' (only the Balance column filled),
    and no other closing line. It is the closing balance, but only when nothing else gave one."""
    st = _ending_row_statement()
    assert st.status == "passed", st.problems
    assert st.closing == Decimal("1100.00") and len(st.transactions) == 2


def test_a_closing_line_wins_over_an_ending_row():
    st = _ending_row_statement([[("Ending", 80), ("Balance", 120), ("1,200.00", 300)]])
    assert st.closing == Decimal("1200.00") and st.status == "failed"


def test_an_indented_continuation_under_a_row_is_not_a_heading():
    """Found on dev: in a deposits section a row's description goes on, further indented, on the next line
    ('ATM Withdrawal 1234 ...' as part of the text). Read as a heading it turned the next deposits into debits."""
    rows = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
            [("Beginning", 80), ("Balance", 120), ("1,000.00", 300)],
            [("Ending", 80), ("Balance", 120), ("1,300.00", 300)],
            [("Deposits", 80)],
            [("Date", 60), ("Description", 160), ("Amount", 550)],
            [("06/02", 60), ("ELECTRONIC", 160), ("DEPOSIT", 210), ("200.00", 550)],
            [("ATM", 150), ("Withdrawal", 210), ("1234", 240)],  # 25 points right of the description
            [("06/03", 60), ("DEPOSIT", 160), ("100.00", 550)]]
    st = reader.read_lines(reader.group_lines([w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]), 1)
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "credit"]
    assert st.transactions[0].description.endswith("ATM Withdrawal 1234")


def test_a_centred_heading_right_under_a_row_is_still_a_heading():
    """Found on dev: 'Withdrawals' printed centred, right under the last deposit, starts a debits section."""
    rows = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
            [("Beginning", 80), ("Balance", 120), ("1,000.00", 300)],
            [("Ending", 80), ("Balance", 120), ("1,150.00", 300)],
            [("Deposits", 80)],
            [("Date", 60), ("Description", 160), ("Amount", 550)],
            [("06/02", 60), ("DEPOSIT", 160), ("200.00", 550)],
            [("Withdrawals", 330)],
            [("06/03", 60), ("CARD", 160), ("50.00", 550)]]
    st = reader.read_lines(reader.group_lines([w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]), 1)
    assert st.status == "passed", st.problems
    assert [t.direction for t in st.transactions] == ["credit", "debit"]


def test_section_word_before_date_in_a_header_is_not_an_amount_column():
    """'Deposits Date Item Text' with the amounts at the far right under no column word: 'Deposits' is the
    section's name, left of the Date column, not an amount column. (Taking it for one dropped every amount
    of the section: 5 dev statements of one layout failed.)"""
    st = _statement([
        [("Deposits", 110), ("Date", 150), ("Item", 260), ("Text", 300)],
        [("06/05", 150), ("CUSTOMER", 260), ("PAYMENT", 300), ("150.00", 580)],
        [("Withdrawals", 110), ("Date", 150), ("Item", 260), ("Text", 300)],
        [("06/09", 150), ("STORE", 260), ("PURCHASE", 300), ("50.00", 580)],
    ])
    assert st.status == "passed", st.problems
    assert [(t.direction, t.amount) for t in st.transactions] == [
        ("credit", Decimal("150.00")), ("debit", Decimal("50.00"))]


def test_check_number_column_left_of_date_still_a_header():
    """'Check Date Amount': a column word left of Date stays a column when an amount column follows Date."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/02", 60), ("DEPOSIT", 160), ("150.00", 550)],
        [("Checks", 60), ("Paid", 90)],
        [("Check", 60), ("Date", 120), ("Amount", 200)],
        [("1040", 60), ("6/5", 120), ("50.00", 200)],
    ])
    assert st.status == "passed", st.problems
    assert [(t.direction, t.amount) for t in st.transactions] == [
        ("credit", Decimal("150.00")), ("debit", Decimal("50.00"))]


def test_titled_header_section_has_no_balance_column():
    """Under 'Fees Date Item Text', '06/20 ITEM FEE 2 15.00 30.00' (count, price each, total): the amount is the
    right-most one, 30.00, not a running balance. (Reading 30.00 as a balance failed 4 dev statements.)"""
    st = _statement([
        [("Deposits", 110), ("Date", 150), ("Item", 260), ("Text", 300)],
        [("06/05", 150), ("CUSTOMER", 260), ("PAYMENT", 300), ("130.00", 580)],
        [("Fees", 110), ("Date", 150), ("Item", 260), ("Text", 300)],
        [("06/20", 150), ("ITEM", 260), ("FEE", 300), ("2", 400), ("15.00", 510), ("30.00", 580)],
    ])
    assert st.status == "passed", st.problems
    assert [(t.direction, t.amount, t.balance) for t in st.transactions] == [
        ("credit", Decimal("130.00"), None), ("debit", Decimal("30.00"), None)]


def test_summary_previous_and_current_balance_columns():
    """'Account Number Previous Balance Current Balance', amounts on the next row: opening and closing.
    (4 dev statements had right credits and debits but no opening or closing.)"""
    rows = [[("Statement", 80), ("Period:", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250)],
            [("Account", 60), ("Account", 160), ("Number", 200), ("Previous", 420), ("Balance", 450),
             ("Current", 550), ("Balance", 580)],
            [("CHECKING", 60), ("1234", 200), ("1,000.00", 450), ("1,100.00", 580)],
            [("Date", 60), ("Description", 160), ("Amount", 550)],
            [("06/05", 60), ("DEPOSIT", 160), ("100.00", 550)]]
    words = [w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]
    st = reader.read_lines(reader.group_lines(words), 1)
    assert st.status == "passed", st.problems
    assert (st.opening, st.closing) == (Decimal("1000.00"), Decimal("1100.00"))


def test_number_date_table_right_under_a_deposits_heading_stays_credit():
    """'Branch Deposits', then at once 'Number Date Ref Number Amount' twice across: the heading names the
    table, so its rows are deposits. (Taking every 'Number Date' table for checks made 24 dev deposits
    withdrawals.) A checks table after deposit rows, with no heading, is still checks (test above)."""
    st = _statement([
        [("Branch", 60), ("Deposits", 110)],
        [("Number", 60), ("Date", 120), ("Ref", 160), ("Number", 200), ("Amount", 260), ("Number", 330),
         ("Date", 390), ("Ref", 430), ("Number", 470), ("Amount", 540)],
        [("101", 60), ("6/5", 120), ("5555", 200), ("60.00", 260), ("102", 330), ("6/12", 390), ("5556", 470),
         ("40.00", 540)],
    ])
    assert st.status == "passed", st.problems
    assert [(t.direction, t.amount) for t in st.transactions] == [
        ("credit", Decimal("60.00")), ("credit", Decimal("40.00"))]


def _check_summary_statement(deposit: str = "150.00") -> reader.Statement:
    return _statement([
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/02", 60), ("DEPOSIT", 160), (deposit, 550)],
        [("06/05", 60), ("1040", 100), ("CHECK", 160), ("-50.00", 550)],
        [("Summary", 60), ("of", 80), ("Checks", 120)],
        [("Number", 60), ("Date", 130), ("Amount", 210)],
        [("1040", 60), ("6/5", 130), ("50.00", 210)],
    ])


def test_one_row_checks_summary_repeating_the_register_is_dropped():
    """A one-row 'summary of checks' table repeats a check already in the register: counted once, because
    the statement balances to the cent only without it. (2 dev statements failed.)"""
    st = _check_summary_statement()
    assert st.status == "passed", st.problems
    assert st.debits == Decimal("50.00")
    assert "duplicate_table_skipped" in st.warnings


def test_one_row_table_kept_when_the_statement_balances_with_it():
    """Two real checks with the same date and amount: the statement balances with both, so both stay."""
    st = _check_summary_statement(deposit="200.00")
    assert st.status == "passed", st.problems
    assert st.debits == Decimal("100.00")
    assert "duplicate_table_skipped" not in st.warnings


def test_history_date_without_year_takes_the_year_of_nearby_rows():
    """An activity printout (no period) prints most dates with a year and some without ('06/05'): such a row
    was dropped with its amount, breaking the running balance (dev). Its year is the one nearest the row
    before it; the amount is copied as printed."""
    rows = [[("Date", 60), ("Description", 160), ("Amount", 460), ("Balance", 550)],
            [("06/02/2026", 60), ("DEPOSIT", 160), ("100.00", 460), ("1,100.00", 550)],
            [("06/05", 60), ("STORE", 160), ("-40.00", 460), ("1,060.00", 550)],
            [("07/01/2026", 60), ("DEPOSIT", 160), ("10.00", 460), ("1,070.00", 550)]]
    words = [w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]
    st = reader.read_lines(reader.group_lines(words), 1)
    assert [(t.date, t.amount, t.direction) for t in st.transactions] == [
        (dt.date(2026, 6, 2), Decimal("100.00"), "credit"), (dt.date(2026, 6, 5), Decimal("40.00"), "debit"),
        (dt.date(2026, 7, 1), Decimal("10.00"), "credit")]


def test_year_from_nearby_rows_crosses_new_year():
    rows = [[("Date", 60), ("Description", 160), ("Amount", 460), ("Balance", 550)],
            [("12/30/2025", 60), ("DEPOSIT", 160), ("100.00", 460), ("1,100.00", 550)],
            [("01/02", 60), ("STORE", 160), ("-40.00", 460), ("1,060.00", 550)]]
    words = [w for i, r in enumerate(rows) for w in _words(r, 100 + 14 * i)]
    st = reader.read_lines(reader.group_lines(words), 1)
    assert [t.date for t in st.transactions] == [dt.date(2025, 12, 30), dt.date(2026, 1, 2)]


def test_one_row_interest_table_with_another_date_is_dropped_when_that_balances():
    """A one-row detail table repeats a register row under another date (1 dev statement failed). Same amount
    and direction is enough, but only because the statement then balances to the cent."""
    st = _statement([
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/02", 60), ("DEPOSIT", 160), ("99.50", 550)],
        [("06/30", 60), ("INTEREST", 160), ("0.50", 550)],
        [("Interest", 60)],
        [("Date", 60), ("Description", 160), ("Amount", 550)],
        [("06/29", 60), ("INTEREST", 160), ("PAID", 200), ("0.50", 550)],
    ])
    assert st.status == "passed", st.problems
    assert st.credits == Decimal("100.00")
    assert "duplicate_table_skipped" in st.warnings
