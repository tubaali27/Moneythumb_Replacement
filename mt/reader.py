"""Read a text bank statement PDF: period, account, opening and closing balance, every transaction,
then check that it balances.

Layouts are learned from where words sit on the page, never from bank names:
- a column header line ("Date ... Deposits ... Withdrawals ... Balance", or "Date ... Amount ...") tells
  which column each amount is in, by its x position;
- section headings with no amounts ("Deposits and Other Credits", "Withdrawals ...") give the direction
  when there is a single Amount column; a "daily balance" heading switches transaction reading off;
- otherwise the amount's sign gives the direction (-1.00, (1.00), 1.00-, 1.00 DR).

Amounts are copied from the page as Decimal, never computed or guessed. The statement passes only if
opening + credits - debits == closing to the cent and every printed running balance agrees. Anything else
is "failed"; a PDF with no text, or no layout found, is "not_read". Problems are codes, never values.

The account number is kept only as ``xxxx`` + its last 4 digits.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

MONTH_ABBR = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

# --------------------------------------------------------------------------- amounts and dates

_AMOUNT_CORE = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)?\.\d{2}$")


def parse_amount(text: str) -> Decimal | None:
    """'1,234.56' -> 1234.56; '-1.00', '(1.00)', '1.00-', '-$1.00', '$1.00' are negative / positive.
    Only numbers with exactly two decimals count as amounts (so years, references, counts are not)."""
    s = text.strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    if s.endswith("-"):
        neg, s = True, s[:-1]
    if s.startswith("-"):
        neg, s = True, s[1:]
    s = s.removeprefix("$")
    if s.startswith("-"):  # $-1.00
        neg, s = True, s[1:]
    if not _AMOUNT_CORE.match(s):
        return None
    v = Decimal(s.replace(",", ""))
    return -v if neg else v


_NUM_DATE = re.compile(r"^(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2}|\d{4}))?$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DAY = re.compile(r"^(\d{1,2}),?$")


_MONTH_WORDS = {name: i + 1 for i, names in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
     ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
     ("dec", "december")]) for name in names}


def _month_from_word(w: str) -> int | None:
    return _MONTH_WORDS.get(w.lower().rstrip(".,"))


def _year(y: str) -> int:
    return int(y) + 2000 if len(y) == 2 else int(y)


def _safe_date(y: int, m: int, d: int) -> dt.date | None:
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def infer_year(month: int, start: dt.date | None, end: dt.date | None) -> int | None:
    """A month/day with no year belongs to the statement period (handles Dec -> Jan)."""
    if end is None:
        return None
    if start is not None and start.year != end.year and month > end.month:
        return start.year
    return end.year


def leading_date(words: list[str], start: dt.date | None, end: dt.date | None) -> tuple[dt.date | None, int]:
    """Date at the start of a line: (date, words used). '06/01', '06/01/26', '2026-06-01', 'Jun 01', 'June 1,'."""
    if not words:
        return None, 0
    w = words[0]
    m = _NUM_DATE.match(w)
    if m:
        mon, day = int(m.group(1)), int(m.group(2))
        y = _year(m.group(3)) if m.group(3) else infer_year(mon, start, end)
        return (_safe_date(y, mon, day) if y else None), 1
    m = _ISO_DATE.match(w)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3))), 1
    mon = _month_from_word(w)
    if mon and len(words) > 1 and _DAY.match(words[1]):
        day = int(_DAY.match(words[1]).group(1))
        if len(words) > 2 and re.fullmatch(r"\d{4}", words[2]):
            return _safe_date(int(words[2]), mon, day), 3
        y = infer_year(mon, start, end)
        return (_safe_date(y, mon, day) if y else None), 2
    return None, 0


_D_NUM = r"\d{1,2}/\d{1,2}/\d{2,4}"
_D_LONG = r"[A-Za-z]{3,9}\.? \d{1,2},? \d{4}"
_D_ISO = r"\d{4}-\d{2}-\d{2}"
_D_ANY = rf"(?:{_D_NUM}|{_D_LONG}|{_D_ISO})"
_RANGE = re.compile(rf"({_D_ANY})\s*(?:-|–|to|through|thru)\s*({_D_ANY})", re.IGNORECASE)


def parse_full_date(s: str) -> dt.date | None:
    s = s.strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        return _safe_date(_year(m.group(3)), int(m.group(1)), int(m.group(2)))
    m = _ISO_DATE.match(s)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", s)
    if m and _month_from_word(m.group(1)):
        return _safe_date(int(m.group(3)), _month_from_word(m.group(1)), int(m.group(2)))
    return None


def find_period(lines: list[str]) -> tuple[dt.date | None, dt.date | None]:
    for text in lines:
        for m in _RANGE.finditer(text):
            a, b = parse_full_date(m.group(1)), parse_full_date(m.group(2))
            if a and b and a <= b and (b - a).days <= 62:
                return a, b
    return None, None


_ACCOUNT_TOKEN = re.compile(r"^[#:]?[\dXx*•\-]*\d{4}$")


def find_account(lines: list[str]) -> str | None:
    """'Account Number: XXXXXX1234' / '****1234' / full digits -> 'xxxx1234'. Never keeps more than 4 digits."""
    for text in lines:
        low = text.lower()
        if "account" not in low:
            continue
        for tok in text.split():
            digits = sum(ch.isdigit() for ch in tok)
            masked = any(ch in "Xx*•" for ch in tok)
            if _ACCOUNT_TOKEN.match(tok) and (masked or digits >= 6):
                return "xxxx" + re.sub(r"\D", "", tok)[-4:]
    return None


# --------------------------------------------------------------------------- words and lines


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    page: int

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    words: list[Word]
    page: int
    top: float

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


def group_lines(words: list[Word], tol: float = 3.0) -> list[Line]:
    lines: list[Line] = []
    for w in sorted(words, key=lambda w: (w.page, w.top, w.x0)):
        if lines and lines[-1].page == w.page and abs(lines[-1].top - w.top) <= tol:
            lines[-1].words.append(w)
        else:
            lines.append(Line([w], w.page, w.top))
    for ln in lines:
        ln.words.sort(key=lambda w: w.x0)
        merged: list[Word] = []
        for w in ln.words:  # "$" printed apart from its number
            if merged and merged[-1].text in ("$", "-$", "-") and parse_amount(w.text) is not None:
                prev = merged.pop()
                w = Word(prev.text + w.text, prev.x0, w.x1, w.top, w.page)
            merged.append(w)
        ln.words = merged
    return lines


def pdf_lines(path: Path) -> tuple[list[Line], int]:
    import pdfplumber  # imported here so the parsing helpers work without it

    words: list[Word] = []
    with pdfplumber.open(str(path)) as pdf:
        n_pages = len(pdf.pages)
        for i, page in enumerate(pdf.pages, start=1):
            for w in page.extract_words(x_tolerance=2, y_tolerance=2, keep_blank_chars=False):
                words.append(Word(w["text"], float(w["x0"]), float(w["x1"]), float(w["top"]), i))
    return group_lines(words), n_pages


# --------------------------------------------------------------------------- statement


@dataclass
class Transaction:
    date: dt.date
    description: str
    amount: Decimal  # always > 0
    direction: str  # "credit" | "debit"
    balance: Decimal | None
    page: int


@dataclass
class Statement:
    status: str = "not_read"  # passed | failed | not_read
    problems: list[str] = field(default_factory=list)  # codes only, never values
    warnings: list[str] = field(default_factory=list)
    pages: int = 0
    period_start: dt.date | None = None
    period_end: dt.date | None = None
    account: str | None = None  # "xxxx1234"
    opening: Decimal | None = None
    closing: Decimal | None = None
    transactions: list[Transaction] = field(default_factory=list)
    printed_total_credits: Decimal | None = None
    printed_total_debits: Decimal | None = None

    @property
    def credits(self) -> Decimal:
        return sum((t.amount for t in self.transactions if t.direction == "credit"), Decimal(0))

    @property
    def debits(self) -> Decimal:
        return sum((t.amount for t in self.transactions if t.direction == "debit"), Decimal(0))


CREDIT_HEAD = ("deposit", "credit", "addition")
DEBIT_HEAD = ("withdrawal", "debit", "subtraction", "payments", "checks", "charges", "fees")
OPENING = ("beginning balance", "opening balance", "previous balance", "starting balance", "balance forward",
           "balance brought forward", "beginning ledger balance")
CLOSING = ("ending balance", "closing balance", "new balance", "ending ledger balance")
IGNORE_HEAD = ("daily balance", "balance summary", "daily ending balance", "ending daily balance")
_PAGE_FOOTER = re.compile(r"^page \d+( of \d+)?$", re.IGNORECASE)


def _kind_of_header_word(text: str) -> str | None:
    t = text.lower().strip(":/")
    if t == "balance" or t.endswith("balance"):
        return "balance"
    if t == "amount" or t.startswith("amount"):
        return "amount"
    if any(k in t for k in CREDIT_HEAD):
        return "credit"
    if any(k in t for k in DEBIT_HEAD):
        return "debit"
    return None


def _header_columns(line: Line) -> list[tuple[str, Word]] | None:
    """A column header line: the word 'Date' and at least one amount column word."""
    texts = [w.text.lower() for w in line.words]
    if "date" not in texts or any(parse_amount(w.text) is not None for w in line.words):
        return None
    cols = [(k, w) for w in line.words if (k := _kind_of_header_word(w.text))]
    return cols or None


def _heading_direction(line: Line) -> str | None:
    """A heading with no amounts and no date: sets the direction of the rows under it."""
    low = line.text.lower()
    if any(parse_amount(w.text) is not None for w in line.words) or "total" in low:
        return None
    if any(k in low for k in IGNORE_HEAD):
        return "ignore"
    if any(k in low for k in CREDIT_HEAD):
        return "credit"
    if any(k in low for k in DEBIT_HEAD):
        return "debit"
    return None


def _nearest(cols: list[tuple[str, Word]], w: Word, limit: float = 45.0) -> str | None:
    best, dist = None, limit
    for kind, h in cols:
        d = min(abs(w.x1 - h.x1), abs(w.center - h.center), abs(w.x0 - h.x0))
        if d < dist:
            best, dist = kind, d
    return best


def read_lines(lines: list[Line], n_pages: int) -> Statement:
    st = Statement(pages=n_pages)
    if not lines:
        st.problems.append("no_text")
        return st
    texts = [ln.text for ln in lines]
    st.period_start, st.period_end = find_period(texts)
    st.account = find_account(texts)

    cols: list[tuple[str, Word]] | None = None
    mode: str | None = None  # credit | debit | ignore (from headings)
    last: Transaction | None = None
    last_line: Line | None = None
    desc_x: float | None = None
    for ln in lines:
        low = ln.text.lower()
        header = _header_columns(ln)
        if header:
            cols, last = header, None
            if all(k == "balance" for k, _ in header):
                mode = "ignore"
            continue
        date, used = leading_date([w.text for w in ln.words], st.period_start, st.period_end)
        amounts = [(w, parse_amount(w.text)) for w in ln.words[used:] if parse_amount(w.text) is not None]

        # A wrapped description: no date, no amount, right under a transaction, starting at its description.
        # Checked before headings, so a wrapped line such as "MOBILE DEPOSIT" is not taken for a heading.
        if (last is not None and last_line is not None and date is None and not amounts
                and ln.page == last_line.page and 0 < ln.top - last_line.top < 2.2 * ROW_HINT
                and desc_x is not None and abs(ln.words[0].x0 - desc_x) < 6
                and not _PAGE_FOOTER.match(ln.text)):
            last.description += " " + ln.text
            last_line = ln
            continue

        heading = _heading_direction(ln)
        if heading and date is None:
            mode, last = heading, None
            if heading != "ignore":
                cols = None if cols and all(k == "balance" for k, _ in cols) else cols
            continue

        # Opening / closing balance (summary lines, or rows such as "06/01 Opening Balance 1,000.00").
        if amounts and any(k in low for k in OPENING):
            if st.opening is None:
                st.opening = amounts[-1][1]
            last = None
            continue
        if amounts and any(k in low for k in CLOSING):
            if st.closing is None:
                st.closing = amounts[-1][1]
            last = None
            continue
        if "total" in low and amounts:
            if any(k in low for k in CREDIT_HEAD) and st.printed_total_credits is None:
                st.printed_total_credits = abs(amounts[-1][1])
            elif any(k in low for k in DEBIT_HEAD) and st.printed_total_debits is None:
                st.printed_total_debits = abs(amounts[-1][1])
            last = None
            continue

        if date is not None and amounts and mode != "ignore":
            txn_amounts: list[tuple[str, Decimal, Word]] = []
            balance = None
            for w, v in amounts:
                kind = _nearest(cols, w) if cols else None
                if cols and kind is None:
                    continue  # a number inside the description, not in any amount column
                if kind is None:  # no header seen: last of two amounts is the balance
                    kind = "balance" if len(amounts) > 1 and w is amounts[-1][0] else "amount"
                if kind == "balance":
                    balance = v
                else:
                    txn_amounts.append((kind, v, w))
            if not txn_amounts:
                last = None
                continue
            first_amount_x = min(w.x0 for _, _, w in txn_amounts)
            desc_words = [w.text for w in ln.words[used:] if w.x1 <= first_amount_x and parse_amount(w.text) is None]
            desc_x = ln.words[used].x0 if used < len(ln.words) else None
            for i, (kind, v, w) in enumerate(txn_amounts):
                idx = ln.words.index(w)
                after = ln.words[idx + 1].text.upper() if idx + 1 < len(ln.words) else ""
                if kind == "credit":
                    direction = "credit"
                elif kind == "debit":
                    direction = "debit"
                elif v < 0 or after == "DR":
                    direction = "debit"
                elif after == "CR":
                    direction = "credit"
                elif mode in ("credit", "debit"):
                    direction = mode
                else:
                    direction = "credit"
                t = Transaction(date, " ".join(desc_words), abs(v), direction,
                                balance if i == len(txn_amounts) - 1 else None, ln.page)
                st.transactions.append(t)
                last = t
            last_line = ln
            continue
        last = None

    _check(st)
    return st


ROW_HINT = 14.0  # typical line height in points


def _check(st: Statement) -> None:
    if not st.transactions and st.opening is None and st.closing is None:
        st.problems.append("no_layout")
        st.status = "not_read"
        return
    if st.period_end is None:
        st.problems.append("no_period")
    if st.account is None:
        st.warnings.append("no_account")
    if st.opening is None:
        st.problems.append("no_opening_balance")
    if st.closing is None:
        st.problems.append("no_closing_balance")
    if not st.transactions:
        st.warnings.append("no_transactions")
    if st.opening is not None and st.closing is not None:
        if st.opening + st.credits - st.debits != st.closing:
            st.problems.append("balance_mismatch")
        running = st.opening
        bad = 0
        for t in st.transactions:
            running += t.amount if t.direction == "credit" else -t.amount
            if t.balance is not None:
                if t.balance != running:
                    bad += 1
                running = t.balance  # restart from the printed balance so one error is counted once
        if bad:
            st.problems.append("running_balance")
    if st.period_start and st.period_end:
        lo, hi = st.period_start - dt.timedelta(3), st.period_end + dt.timedelta(3)
        if any(not (lo <= t.date <= hi) for t in st.transactions):
            st.warnings.append("date_outside_period")
    if st.printed_total_credits is not None and st.printed_total_credits != st.credits:
        st.warnings.append("printed_total_credits_differs")
    if st.printed_total_debits is not None and st.printed_total_debits != st.debits:
        st.warnings.append("printed_total_debits_differs")
    st.status = "failed" if st.problems else "passed"


def read_pdf(path: Path | str) -> Statement:
    lines, n_pages = pdf_lines(Path(path))
    return read_lines(lines, n_pages)
