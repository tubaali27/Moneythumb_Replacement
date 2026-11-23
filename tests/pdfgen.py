"""Make made-up bank statement PDFs for the reader's tests (reportlab, BSD).

Everything is invented: no real bank names, people or numbers. Each layout is a common way statements are
printed, described only by where things sit on the page:

- "columns":  Date | Description | Deposits | Withdrawals | Balance
- "sections": "Deposits and Other Credits" / "Withdrawals and Other Debits" headings, one Amount column,
              and a daily balance table at the end that must not be read as transactions
- "signed":   Date | Description | Amount | Balance, debits negative (minus, parentheses or trailing minus),
              opening and closing balance printed as rows

Long statements run over several pages, with the column header repeated and a page footer.
"""

from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
CREDIT_WORDS = ["CARD SETTLEMENT BATCH", "MOBILE CHECK DEPOSIT", "COUNTER DEPOSIT", "ACH CREDIT CUSTOMER"]
DEBIT_WORDS = ["CARD PURCHASE SUPPLIES", "ACH DEBIT UTILITY", "CHECK PAID", "ONLINE PAYMENT VENDOR", "NSF FEE"]
TOP, BOTTOM, ROW = 740, 70, 14


@dataclass
class Txn:
    date: dt.date
    lines: list[str]  # description; more than one line = wrapped description
    amount: Decimal  # signed: credit > 0, debit < 0
    check: str | None = None  # check number: printed in a "Checks Paid" table (sections layout)
    star: bool = False  # check printed with a '*' mark (gap in the check numbers)

    @property
    def description(self) -> str:
        return " ".join(self.lines)


@dataclass
class Spec:
    layout: str
    start: dt.date
    end: dt.date
    account_digits: str  # made up, built at run time
    opening: Decimal
    txns: list[Txn]
    neg_style: str = "minus"  # signed layout: minus | parens | trailing
    fine_print: bool = False  # sections layout: a long sentence with direction words under a heading
    checks_style: str = "list"  # sections layout: list | side_by_side (two checks per row, header repeated)
    # columns layout only:
    summary_style: str = "lines"  # lines | table (stacked header, amounts row below) | average (2 amounts a line)
    period_style: str = "one_line"  # one_line | stacked (start date, "through", end date on 3 lines, address left)
    #   | as_of (no period; "Your new balance as of 06/30/2026 is $X") | balance_dates ("Ending balance 6-30-26 $X")
    account_style: str = "masked"  # masked (XXXXXX1234) | at_masked (@XXXXXX@1234) | groups (123 456 7890)
    closing_printed: Decimal | None = None  # None = the correct closing
    bad_balance_row: int | None = None  # print a wrong running balance on this row
    hidden_marks: bool = False  # columns layout: tiny white text drawn over the date of every row (invisible)
    amount_on_second_line: bool = False  # columns layout: date + first description line, amounts on the next line

    @property
    def closing(self) -> Decimal:
        return self.opening + sum((t.amount for t in self.txns), Decimal(0))

    @property
    def credits(self) -> Decimal:
        return sum((t.amount for t in self.txns if t.amount > 0), Decimal(0))

    @property
    def debits(self) -> Decimal:
        return -sum((t.amount for t in self.txns if t.amount < 0), Decimal(0))


def made_up_account(rng: random.Random) -> str:
    return "".join(str(rng.randint(0, 9)) for _ in range(10))


def make_spec(layout: str, n: int = 12, seed: int = 0, start: dt.date = dt.date(2026, 6, 1),
              end: dt.date = dt.date(2026, 6, 30), wrap_every: int = 0, checks: int = 0,
              total_word: bool = False, **kw) -> Spec:
    """A made-up statement with n transactions between start and end."""
    rng = random.Random(seed)
    days = (end - start).days
    txns = []
    for i in range(n):
        d = start + dt.timedelta(rng.randint(0, days))
        if rng.random() < 0.45:
            amount = Decimal(rng.randint(5000, 400000)) / 100
            words = rng.choice(CREDIT_WORDS)
        else:
            amount = -Decimal(rng.randint(500, 250000)) / 100
            words = rng.choice(DEBIT_WORDS)
        lines = [f"{words} REF {rng.randint(1000, 9999)}"]
        if wrap_every and i % wrap_every == 0:
            lines.append(f"MEMO ORDER {rng.randint(100, 999)} ITEMS")
        txns.append(Txn(d, lines, amount))
    txns.append(Txn(start + dt.timedelta(days // 2), ["INTEREST PAID"], Decimal("0.45")))
    if total_word:  # a description that contains the word TOTAL is still a transaction
        txns.append(Txn(start + dt.timedelta(3), ["TOTAL CARE SUPPLY REF 4321"], Decimal("321.09")))
    for i in range(checks):
        no = str(1040 + i * (2 if i % 3 == 2 else 1))
        txns.append(Txn(start + dt.timedelta(rng.randint(0, days)), [no], -Decimal(rng.randint(2000, 90000)) / 100,
                        check=no, star=i % 3 == 2))
    txns.sort(key=lambda t: t.date)
    opening = Decimal(rng.randint(10000, 900000)) / 100
    return Spec(layout, start, end, made_up_account(rng), opening, txns, **kw)


def money(v: Decimal) -> str:
    return f"{abs(v):,.2f}"


def signed(v: Decimal, style: str) -> str:
    if v >= 0:
        return money(v)
    return {"minus": f"-{money(v)}", "parens": f"({money(v)})", "trailing": f"{money(v)}-"}[style]


def long_date(d: dt.date) -> str:
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


class _Pages:
    """Writes rows top to bottom and starts a new page (with the header again) when the page is full."""

    def __init__(self, c: canvas.Canvas, header):
        self.c, self.header, self.y, self.page = c, header, TOP, 1

    def need(self, rows: int = 1) -> None:
        if self.y - rows * ROW < BOTTOM:
            self.c.setFont("Helvetica", 8)
            self.c.drawString(270, 40, f"Page {self.page}")
            self.c.showPage()
            self.page += 1
            self.y = TOP
            self.c.setFont("Helvetica", 9)
            if self.header:
                self.header()

    def text(self, x: float, s: str, right: bool = False, bold: bool = False) -> None:
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", 9)
        (self.c.drawRightString if right else self.c.drawString)(x, self.y, s)

    def down(self, n: float = 1) -> None:
        self.y -= ROW * n

    def finish(self) -> None:
        self.c.setFont("Helvetica", 8)
        self.c.drawString(270, 40, f"Page {self.page}")
        self.c.save()


def _top(p: _Pages, account: str, period: str) -> None:
    p.text(50, "STATEMENT OF ACCOUNT", bold=True)
    p.down()
    p.text(50, "MADE UP TRADING LLC")
    p.down()
    p.text(50, f"Account Number: {account}")
    p.down()
    p.text(50, period)
    p.down(2)


def write_pdf(spec: Spec, path: Path) -> Path:
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle("made-up statement")
    {"columns": _columns, "sections": _sections, "signed": _signed}[spec.layout](spec, c)
    return path


def _columns(s: Spec, c: canvas.Canvas) -> None:
    def header():
        p.text(50, "Date", bold=True)
        p.text(100, "Description", bold=True)
        p.text(380, "Deposits", right=True, bold=True)
        p.text(460, "Withdrawals", right=True, bold=True)
        p.text(550, "Balance", right=True, bold=True)
        p.down()

    p = _Pages(c, header)
    if s.period_style == "stacked":
        p.text(50, "STATEMENT OF ACCOUNT", bold=True)
        p.text(400, "Statement Period", bold=True)
        p.down()
        p.text(50, "MAIN STREET OFFICE")
        p.text(400, long_date(s.start))
        p.down()
        p.text(400, "through")
        p.down()
        p.text(50, "SPRINGFIELD")
        p.text(400, long_date(s.end))
        p.down()
        p.text(50, "Account Number: XXXXXX" + s.account_digits[-4:])
        p.down(2)
    elif s.period_style in ("as_of", "balance_dates"):  # no period line: the dates are on the balance lines
        _top(p, "XXXXXX" + s.account_digits[-4:], "Account Summary")
    else:
        d = s.account_digits
        shown = {"masked": "XXXXXX" + d[-4:], "at_masked": "@XXXXXX@" + d[-4:],
                 "groups": f"{d[:3]} {d[3:6]} {d[6:]}"}[s.account_style]
        _top(p, shown, f"Statement Period: {s.start:%m/%d/%Y} - {s.end:%m/%d/%Y}")
    closing = s.closing_printed if s.closing_printed is not None else s.closing

    def amt(v: Decimal) -> str:
        return f"{'-' if v < 0 else ''}${money(v)}"

    if s.summary_style == "table":  # header on two lines, amounts on the row below
        p.text(50, "Balance Summary", bold=True)
        p.down()
        for x, word in [(110, "Beginning"), (260, "Deposits and"), (410, "Withdrawals and"), (550, "Ending")]:
            p.text(x, word, right=True)
        p.down()
        for x, word in [(110, "Balance"), (260, "Other Credits"), (410, "Other Debits"), (550, "Balance")]:
            p.text(x, word, right=True)
        p.down()
        for x, v in [(110, s.opening), (260, s.credits), (410, s.debits), (550, closing)]:
            p.text(x, amt(v), right=True)
        p.down()
    elif s.period_style == "as_of":
        for label, v in [("Your previous balance was", s.opening),
                         (f"Your new balance as of {s.end:%m/%d/%Y} is", closing)]:
            p.text(50, label)
            p.text(300, amt(v), right=True)
            p.down()
    elif s.period_style == "balance_dates":
        for label, v in [(f"Beginning balance {s.start.month}-{s.start:%d-%y}", s.opening),
                         (f"Ending balance {s.end.month}-{s.end:%d-%y}", closing)]:
            p.text(50, label)
            p.text(300, amt(v), right=True)
            p.down()
    elif s.summary_style == "average":  # two labelled amounts on one line
        p.text(50, "Beginning Balance")
        p.text(200, amt(s.opening), right=True)
        p.text(260, "Average Daily Balance")
        p.text(450, amt(s.opening + Decimal("123.45")), right=True)
        p.down()
        p.text(50, "Ending Balance")
        p.text(200, amt(closing), right=True)
        p.text(260, "Minimum Balance")
        p.text(450, amt(min(s.opening, closing) - Decimal("50.00")), right=True)
        p.down()
    else:
        for label, v in [(f"Beginning Balance on {long_date(s.start)}", s.opening),
                         ("Deposits and Credits", s.credits), ("Withdrawals and Debits", s.debits),
                         (f"Ending Balance on {long_date(s.end)}", closing)]:
            p.text(50, label)
            p.text(300, amt(v), right=True)
            p.down()
    p.down()
    header()
    bal = s.opening
    for i, t in enumerate(s.txns):
        p.need(len(t.lines))
        bal += t.amount
        if s.hidden_marks:  # invisible to a reader of the page, but in the PDF's text, right on the date
            tx = c.beginText(47, p.y)
            tx.setFont("Helvetica", 9)
            tx.setHorizScale(6)  # same height as the row, squeezed to well under 1pt a letter
            tx.setFillColorRGB(1, 1, 1)
            tx.textOut("HIDDENROWMARKER")
            c.drawText(tx)
            c.setFillColorRGB(0, 0, 0)
        p.text(50, f"{t.date:%m/%d}")
        p.text(100, t.lines[0])
        rest = t.lines[1:]
        if s.amount_on_second_line and rest:  # date and first line, then the next line with the amounts
            p.down()
            p.text(100, rest[0])
            rest = rest[1:]
        p.text(380 if t.amount > 0 else 460, money(t.amount), right=True)
        shown = bal + Decimal("10.00") if i == s.bad_balance_row else bal
        p.text(550, money(shown) if shown >= 0 else f"-{money(shown)}", right=True)
        for extra in rest:
            p.down()
            p.text(100, extra)
        p.down()
    p.finish()


def _sections(s: Spec, c: canvas.Canvas) -> None:
    p = _Pages(c, None)
    _top(p, s.account_digits, f"{long_date(s.start)} through {long_date(s.end)}")
    closing = s.closing_printed if s.closing_printed is not None else s.closing
    for label, v in [("Previous Balance", s.opening), ("New Balance", closing)]:
        p.text(50, label)
        p.text(300, signed(v, "minus"), right=True)
        p.down()
    p.down()

    def block(title: str, rows: list[Txn], total_label: str):
        p.need(3)
        p.text(50, title, bold=True)
        p.down()
        if s.fine_print:
            p.text(50, "If you have questions about electronic withdrawals or transfers please call the number "
                       "shown on this statement")
            p.down()
        p.text(50, "Date", bold=True)
        p.text(110, "Description", bold=True)
        p.text(550, "Amount", right=True, bold=True)
        p.down()
        for t in rows:
            p.need(len(t.lines))
            p.text(50, f"{t.date:%b %d}")
            p.text(110, t.lines[0])
            p.text(550, money(t.amount), right=True)
            for extra in t.lines[1:]:
                p.down()
                p.text(110, extra)
            p.down()
        p.text(50, total_label, bold=True)
        p.text(550, money(sum((abs(t.amount) for t in rows), Decimal(0))), right=True)
        p.down(2)

    block("Deposits and Other Credits", [t for t in s.txns if t.amount > 0], "Total Deposits and Other Credits")
    block("Withdrawals and Other Debits", [t for t in s.txns if t.amount < 0 and not t.check],
          "Total Withdrawals and Other Debits")
    checks = [t for t in s.txns if t.check]
    if checks and s.checks_style == "side_by_side":  # Date Check No. Amount | Date Check No. Amount
        p.need(3)
        p.text(50, "Checks Paid", bold=True)
        p.down()
        for x0 in (50, 330):
            p.text(x0, "Date", bold=True)
            p.text(x0 + 50, "Check No.", bold=True)
            p.text(x0 + 220, "Amount", right=True, bold=True)
        p.down()
        for i in range(0, len(checks), 2):
            p.need()
            for t, x0 in zip(checks[i:i + 2], (50, 330)):
                p.text(x0, f"{t.date:%m/%d}")
                p.text(x0 + 50, t.check)
                p.text(x0 + 220, money(t.amount), right=True)
            p.down()
        p.text(50, "Total Checks Paid", bold=True)
        p.text(550, money(sum((abs(t.amount) for t in checks), Decimal(0))), right=True)
        p.down(2)
    elif checks:  # number, marks, date, amount; no column header of its own
        p.need(3)
        p.text(50, "Checks Paid", bold=True)
        p.down()
        for t in checks:
            p.need()
            p.text(50, t.check)
            p.text(90, "* ^" if t.star else "^")
            p.text(120, f"{t.date:%m/%d}")
            p.text(550, money(t.amount), right=True)
            p.down()
        p.text(50, "Total Checks Paid", bold=True)
        p.text(550, money(sum((abs(t.amount) for t in checks), Decimal(0))), right=True)
        p.down(2)

    p.need(3)
    p.text(50, "Daily Balance Summary", bold=True)
    p.down()
    p.text(50, "Date", bold=True)
    p.text(200, "Balance", right=True, bold=True)
    p.down()
    bal = s.opening
    for d in sorted({t.date for t in s.txns}):
        bal += sum((t.amount for t in s.txns if t.date == d), Decimal(0))
        p.need()
        p.text(50, f"{d:%b %d}")
        p.text(200, money(bal), right=True)
        p.down()
    p.finish()


def _signed(s: Spec, c: canvas.Canvas) -> None:
    def header():
        p.text(50, "Date", bold=True)
        p.text(120, "Description", bold=True)
        p.text(460, "Amount", right=True, bold=True)
        p.text(550, "Balance", right=True, bold=True)
        p.down()

    p = _Pages(c, header)
    _top(p, "****" + s.account_digits[-4:], f"For the period {s.start:%m/%d/%y} to {s.end:%m/%d/%y}")
    header()
    p.text(50, f"{s.start:%m/%d/%Y}")
    p.text(120, "Opening Balance")
    p.text(550, money(s.opening), right=True)
    p.down()
    bal = s.opening
    for i, t in enumerate(s.txns):
        p.need(len(t.lines))
        bal += t.amount
        p.text(50, f"{t.date:%m/%d/%Y}")
        p.text(120, t.lines[0])
        p.text(460, signed(t.amount, s.neg_style), right=True)
        shown = bal + Decimal("10.00") if i == s.bad_balance_row else bal
        p.text(550, signed(shown, "minus"), right=True)
        for extra in t.lines[1:]:
            p.down()
            p.text(120, extra)
        p.down()
    closing = s.closing_printed if s.closing_printed is not None else s.closing
    p.need()
    p.text(50, f"{s.end:%m/%d/%Y}")
    p.text(120, "Closing Balance")
    p.text(550, signed(closing, "minus"), right=True)
    p.down()
    p.finish()


def write_blank_pdf(path: Path) -> Path:
    """A page with no text at all (like a scanned statement)."""
    c = canvas.Canvas(str(path), pagesize=letter)
    c.rect(50, 50, 500, 700)
    c.showPage()
    c.save()
    return path


def write_combined_pdf(specs: list[Spec], path: Path, mention_other_account: bool = False) -> Path:
    """Several accounts in one PDF (a combined statement): one period at the top, then for each account an
    'Account Number' line, its own beginning and ending balance, a column header and its rows.
    All specs must share the period. mention_other_account adds a transfer line naming another account
    (without balances), which must not start a new statement."""
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle("made-up combined statement")

    def header():
        p.text(50, "Date", bold=True)
        p.text(100, "Description", bold=True)
        p.text(380, "Deposits", right=True, bold=True)
        p.text(460, "Withdrawals", right=True, bold=True)
        p.text(550, "Balance", right=True, bold=True)
        p.down()

    p = _Pages(c, None)
    s0 = specs[0]
    p.text(50, "COMBINED STATEMENT OF ACCOUNTS", bold=True)
    p.down()
    p.text(50, "MADE UP TRADING LLC")
    p.down()
    p.text(50, f"Statement Period: {s0.start:%m/%d/%Y} - {s0.end:%m/%d/%Y}")
    p.down(2)
    for s in specs:
        p.need(8)
        p.text(50, "Business Checking", bold=True)
        p.down()
        p.text(50, f"Account Number: XXXXXX{s.account_digits[-4:]}")
        p.down()
        p.text(50, "Beginning Balance")
        p.text(300, f"${money(s.opening)}" if s.opening >= 0 else f"-${money(s.opening)}", right=True)
        p.down()
        p.text(50, "Ending Balance")
        p.text(300, f"${money(s.closing)}" if s.closing >= 0 else f"-${money(s.closing)}", right=True)
        p.down(2)
        p.header = header
        header()
        bal = s.opening
        for t in s.txns:
            p.need(len(t.lines))
            bal += t.amount
            p.text(50, f"{t.date:%m/%d}")
            p.text(100, t.lines[0])
            p.text(380 if t.amount > 0 else 460, money(t.amount), right=True)
            p.text(550, money(bal) if bal >= 0 else f"-{money(bal)}", right=True)
            for extra in t.lines[1:]:
                p.down()
                p.text(100, extra)
            p.down()
        if mention_other_account and s is specs[0]:
            other = str((int(s.account_digits[-4:]) + 2222) % 10000).zfill(4)
            p.text(50, f"Note: transfers to Account Number XXXXXX{other} are shown above")
            p.down()
        p.header = None
        p.down()
    p.finish()
    return path


def write_activity_pdf(specs: list[Spec], path: Path, newest_first: bool = False) -> Path:
    """An online account activity printout: no statement period and no opening or closing balance. One section
    per account: 'Account Summary', current and available balance, then Date | Description | Inflow | Outflow |
    Ending Daily Balance, rows oldest first (or newest first), the balance only on the last row of each day
    ('---' on the others). Each spec's rows may span several months."""
    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle("made-up activity printout")

    def header():
        p.text(50, "Date", bold=True)
        p.text(110, "Description", bold=True)
        p.text(340, "Inflow", right=True, bold=True)
        p.text(430, "Outflow", right=True, bold=True)
        p.text(560, "Ending Daily Balance", right=True, bold=True)
        p.down()

    p = _Pages(c, None)
    last_day = max(t.date for s in specs for t in s.txns)
    p.text(50, f"Printed on {long_date(last_day + dt.timedelta(days=3))}")
    p.down(2)
    for s in specs:
        p.need(9)
        p.header = None
        p.text(50, "Account Summary", bold=True)
        p.down()
        p.text(50, "Current balance")
        p.text(300, f"${money(s.closing)}", right=True)
        p.down()
        p.text(50, "Available balance")
        p.text(300, f"${money(s.closing)}", right=True)
        p.down()
        p.text(50, "Account type Checking")
        p.down()
        p.text(50, "Account Details", bold=True)
        p.down()
        p.text(50, "Posted")
        p.down()
        p.header = header
        header()
        bal, rows = s.opening, []
        for i, t in enumerate(s.txns):
            bal += t.amount
            end_of_day = i + 1 == len(s.txns) or s.txns[i + 1].date != t.date
            rows.append((t, bal if end_of_day else None))
        if newest_first:
            rows.reverse()
        for t, b in rows:
            p.need()
            p.text(50, f"{t.date:%m/%d/%Y}")
            p.text(110, t.lines[0])
            p.text(340 if t.amount > 0 else 430, f"${money(t.amount)}", right=True)
            p.text(560, "---" if b is None else f"${money(b)}", right=True)
            p.down()
        p.down()
    p.finish()
    return path
