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
from collections import Counter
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


_CHECK_PREFIX = re.compile(r"^[\d#*^\-]+$")


def _date_near_rows(words: list[str], st: "Statement") -> tuple[dt.date | None, int]:
    """leading_date, and for a history with no statement period: a date printed without a year ('06/05',
    'Sep 5') takes the year that puts it nearest the row read just before it. Amounts are untouched; the
    date only decides the row's month."""
    date, used = leading_date(words, st.period_start, st.period_end)
    if date is not None or not used or st.period_end is not None or not st.transactions:
        return date, used
    ref = st.transactions[-1].date
    guess, used = leading_date(words, ref, ref)
    if guess is None:
        return None, used
    best = min((_safe_date(y, guess.month, guess.day) for y in (ref.year - 1, ref.year, ref.year + 1)),
               key=lambda d: abs((d - ref).days) if d else 10 ** 6)
    return best, used


def date_after_number(words: list[str], start: dt.date | None, end: dt.date | None) -> tuple[dt.date | None, int, int]:
    """'1040 ^ 06/05 ...', '1043 * ^ 06/09 ...': a check number (and marks such as * or ^) before the date.
    Returns (date, words before the date, words the date uses)."""
    if not words or not any(ch.isdigit() for ch in words[0]):
        return None, 0, 0
    for i in range(1, min(4, len(words))):
        if not _CHECK_PREFIX.match(words[i - 1]):
            break
        date, used = leading_date(words[i:], start, end)
        if date is not None:
            return date, i, used
    return None, 0, 0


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
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})-(\d{2}|\d{4})", s)  # 7-31-26
    if m:
        return _safe_date(_year(m.group(3)), int(m.group(1)), int(m.group(2)))
    m = re.fullmatch(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", s)
    if m and _month_from_word(m.group(1)):
        return _safe_date(int(m.group(3)), _month_from_word(m.group(1)), int(m.group(2)))
    return None


def _valid_period(a: dt.date | None, b: dt.date | None) -> bool:
    return bool(a and b and a <= b and (b - a).days <= 62)


_CONNECTOR = re.compile(r"(?<!\S)(?:-|–|to|through|thru)(?!\S)", re.IGNORECASE)


def find_period(lines: list[str]) -> tuple[dt.date | None, dt.date | None]:
    for text in lines:
        for m in _RANGE.finditer(text):
            a, b = parse_full_date(m.group(1)), parse_full_date(m.group(2))
            if _valid_period(a, b):
                return a, b
    return find_period_stacked(lines)


def find_period_stacked(lines: list[str], span: int = 5) -> tuple[dt.date | None, dt.date | None]:
    """'Statement Period' / 'Jul 9, 2026' / 'through' / 'Aug 7, 2026' on separate lines, with other words
    (an address column) beside them: date, connector, date in that order, near a line with 'period'."""
    for i, text in enumerate(lines):
        if "period" not in text.lower():
            continue
        items: list[tuple[str, str]] = []
        for t in lines[i:i + span]:
            found = [(m.start(), "date", m.group(0)) for m in re.finditer(_D_ANY, t)]
            found += [(m.start(), "conn", m.group(0)) for m in _CONNECTOR.finditer(t)]
            items += [(kind, val) for _, kind, val in sorted(found)]
        for k in range(len(items) - 2):
            if [x[0] for x in items[k:k + 3]] == ["date", "conn", "date"]:
                a, b = parse_full_date(items[k][1]), parse_full_date(items[k + 2][1])
                if _valid_period(a, b):
                    return a, b
    return None, None


_BAL_DATE = re.compile(
    rf"\b(beginning|opening|previous|starting|ending|closing|new)(?:\s+\S+){{0,2}}?\s+balance\b"
    rf"(?:\s+(?:as\s+of|on|at|for))?\s*:?\s*({_D_NUM}|\d{{1,2}}-\d{{1,2}}-(?:\d{{4}}|\d{{2}})|{_D_LONG})(?!\S)(.*)$",
    re.IGNORECASE)


def _estimated_start(end: dt.date) -> dt.date:
    """MoneyThumb's periods are calendar months (06/01-06/30) or run from a day after the same day a month
    back (05/12-06/11): the start for a statement that prints only its end date."""
    if (end + dt.timedelta(days=1)).day == 1:
        return end.replace(day=1)
    prev_last = end.replace(day=1) - dt.timedelta(days=1)
    return prev_last.replace(day=min(end.day, prev_last.day)) + dt.timedelta(days=1)


def period_from_balance_lines(lines: list[str]) -> tuple[dt.date | None, dt.date | None, bool]:
    """No period line: 'Beginning balance 7-01-26 $X' / 'Your new balance as of 07/31/2026 is $X'.
    -> (start, end, start_estimated). A line counts only with an amount after the date; several different
    ending dates (a daily balance list) give nothing. With no printed start, the start is estimated."""
    opens: set[dt.date] = set()
    closes: set[dt.date] = set()
    for text in lines:
        for m in _BAL_DATE.finditer(text):
            d = parse_full_date(m.group(2))
            if d is None or not any(parse_amount(t) is not None for t in m.group(3).split()):
                continue
            (opens if m.group(1).lower() in OPEN_WORDS else closes).add(d)
    if len(closes) != 1:
        return None, None, False
    end = next(iter(closes))
    if len(opens) == 1 and _valid_period(next(iter(opens)), end):
        return next(iter(opens)), end, False
    return _estimated_start(end), end, True


def document_period(texts: list[str]) -> tuple[dt.date | None, dt.date | None, bool]:
    """The printed period, else one from the balance lines: (start, end, start_estimated)."""
    a, b = find_period(texts)
    if b is not None:
        return a, b, False
    return period_from_balance_lines(texts)


_MASK_CHARS = "Xx*•@"
_ACCOUNT_TOKEN = re.compile(r"^[#:]?[\dXx*•@\-]*\d{4}$")
# 'Account number: 1234 5678' / 'Acct No. 123 456 7890': the number printed in groups after its label
_ACCOUNT_GROUPS = re.compile(r"\b(?:account|acct)\.?\s*(?:number|no\.?|#)\s*:?\s*((?:\d{3,4} ){1,5}\d{3,4})(?![\d.,/])",
                             re.IGNORECASE)
_TXN_ROW = re.compile(r"^\s*\d{1,2}/\d{1,2}(?:/\d{2,4})?\s")


def find_account(lines: list[str]) -> str | None:
    """'Account Number: XXXXXX1234' / '****1234' / '@XXXX@1234' / full digits / digits in groups -> 'xxxx1234'.
    Never keeps more than 4 digits. A transaction row (a date and an amount) that names an account is skipped:
    that is a transfer to another account, not this statement's account."""
    for text in lines:
        low = text.lower()
        if "account" not in low and "acct" not in low:
            continue
        if _TXN_ROW.match(text) and any(parse_amount(t) is not None for t in text.split()):
            continue
        m = _ACCOUNT_GROUPS.search(text)
        if m and len(re.sub(r"\D", "", m.group(1))) >= 8:
            return "xxxx" + re.sub(r"\D", "", m.group(1))[-4:]
        if "account" not in low:
            continue
        for tok in text.split():
            digits = sum(ch.isdigit() for ch in tok)
            masked = any(ch in _MASK_CHARS for ch in tok)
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


TOUCH = 2.0  # points: a sign this close to a number is part of it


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
        for i, w in enumerate(ln.words):
            # '50.00' '-' with the '-' touching the amount and apart from what follows: a trailing minus
            if (w.text == "-" and merged and parse_amount(merged[-1].text) is not None
                    and w.x0 - merged[-1].x1 <= TOUCH
                    and (i + 1 == len(ln.words) or ln.words[i + 1].x0 - w.x1 > TOUCH)):
                prev = merged.pop()
                merged.append(Word(prev.text + "-", prev.x0, w.x1, prev.top, prev.page))
                continue
            # "$" printed apart from its number
            if merged and merged[-1].text in ("$", "-$", "-") and parse_amount(w.text) is not None:
                prev = merged.pop()
                w = Word(prev.text + w.text, prev.x0, w.x1, w.top, w.page)
            merged.append(w)
        ln.words = merged
    return lines


INVISIBLE_WIDTH = 1.0  # points: no letter a person can read is this narrow


def _is_white(color) -> bool:
    if not isinstance(color, (tuple, list)) or not color:
        return False
    try:
        vals = [float(v) for v in color]
    except (TypeError, ValueError):
        return False
    if len(vals) == 4:  # CMYK: no ink
        return all(v == 0 for v in vals)
    return all(v == 1 for v in vals)  # gray or RGB


def _invisible(obj: dict) -> bool:
    """A character that cannot be seen on the page: white AND narrower than 1pt. Some PDFs carry such text right
    on top of the date column; glued to the date it hides it. Both conditions are needed: white text of
    normal size (a heading on a coloured bar) is visible, and so is small dark text."""
    return (obj.get("object_type") == "char" and _is_white(obj.get("non_stroking_color"))
            and float(obj.get("x1", 0)) - float(obj.get("x0", 0)) < INVISIBLE_WIDTH)


def pdf_lines(path: Path) -> tuple[list[Line], int]:
    import pdfplumber  # imported here so the parsing helpers work without it

    words: list[Word] = []
    with pdfplumber.open(str(path)) as pdf:
        n_pages = len(pdf.pages)
        for i, page in enumerate(pdf.pages, start=1):
            seen = page.filter(lambda obj: not _invisible(obj))
            for w in seen.extract_words(x_tolerance=2, y_tolerance=2, keep_blank_chars=False):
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
    table: int = 0  # which column header it was read under (to find a table that repeats another)
    returned_listing: bool = False  # read under a 'returned / unpaid items' heading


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
HEADING_MAX_WORDS = 8
HEADING_MAX_CHARS = 60  # 'Other Withdrawals, Debits and Service Charges' is 45
HEADING_MAX_WORD_CHARS = 25
_PAGE_FOOTER = re.compile(r"^page \d+( of \d+)?$", re.IGNORECASE)


def _kind_of_header_word(text: str) -> str | None:
    t = re.sub(r"\([^)]{0,5}\)$", "", text.lower()).strip(":/")  # 'Balance($)': a unit in brackets at the end
    if t == "balance" or t.endswith("balance"):
        return "balance"
    if t == "amount" or t.startswith("amount"):
        return "amount"
    if t in ("inflow", "inflows"):  # activity printouts: 'Inflow' / 'Outflow' columns
        return "credit"
    if t in ("outflow", "outflows"):
        return "debit"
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
    # 'Deposits Date Item Text': a credit/debit word left of the Date column, and no amount column word after
    # Date, is the section's name (the amounts sit under no column word). Then the line is a heading.
    date_x0 = min(w.x0 for w in line.words if w.text.lower() == "date")
    if cols and all(w.x1 <= date_x0 and k in ("credit", "debit") for k, w in cols):
        return None
    return cols or None


RETURNED_WORDS = {"returned", "unpaid", "chargeback", "chargebacks"}


def _heading_direction(line: Line) -> str | None:
    """A heading with no amounts and no date: sets the direction of the rows under it."""
    low = line.text.lower()
    if len(line.words) > HEADING_MAX_WORDS:  # a sentence of fine print, not a heading
        return None
    # fine print whose words run together has few 'words' but is long, or has one very long 'word'
    if len(line.text) > HEADING_MAX_CHARS or max(len(w.text) for w in line.words) > HEADING_MAX_WORD_CHARS:
        return None
    if any(parse_amount(w.text) is not None for w in line.words) or "total" in low:
        return None
    if any(k in low for k in IGNORE_HEAD):
        return "ignore"
    toks = {re.sub(r"[^a-z]", "", w.text.lower()) for w in line.words}
    # returned / unpaid items are taken back out, even 'Deposited Items Returned': checked before credit words
    if toks & RETURNED_WORDS:
        return "debit"
    if any(k in low for k in CREDIT_HEAD):
        return "credit"
    if any(k in low for k in DEBIT_HEAD):
        return "debit"
    if "paid" in toks and toks & {"item", "items"}:  # 'Items Paid' (not 'paid' alone: 'Interest Paid' is a credit)
        return "debit"
    if toks & {"account", "accounts"}:  # 'Transfers to Other Accounts' / 'Transfers from Other Accounts'
        if "to" in toks and "from" not in toks:
            return "debit"
        if "from" in toks and "to" not in toks:
            return "credit"
    return None


def _amount_after_label(ln: Line, amounts: list[tuple[Word, Decimal]], phrases: tuple[str, ...]) -> Decimal:
    """'Beginning Balance 1,000.00  Average Balance 1,234.00': the first amount after the label, not the last."""
    toks = [w.text.lower().strip(":,.$") for w in ln.words]
    for phrase in phrases:
        pw = phrase.split()
        for i in range(len(toks) - len(pw) + 1):
            if toks[i:i + len(pw)] == pw:
                end_x = ln.words[i + len(pw) - 1].x1
                after = [v for w, v in amounts if w.x0 >= end_x]
                if after:
                    return after[0]
    return amounts[-1][1]


OPEN_WORDS = {"beginning", "previous", "opening", "starting"}
CLOSE_WORDS = {"ending", "closing", "new", "current"}  # current: only in a summary header after an opening word


def _summary_header(line: Line) -> tuple[float, float] | None:
    """A summary table header ('Beginning ... Ending', 'Previous ... New') with no amounts: x of both words."""
    if len(line.words) > 12 or any(parse_amount(w.text) is not None for w in line.words):
        return None
    toks = [w.text.lower().strip(":,.") for w in line.words]
    o = next((i for i, t in enumerate(toks) if t in OPEN_WORDS), None)
    c = next((i for i, t in enumerate(toks) if t in CLOSE_WORDS), None)
    if o is None or c is None or c <= o:
        return None
    return line.words[o].center, line.words[c].center


def _split_side_by_side(ln: Line, start: dt.date | None, end: dt.date | None) -> list[Line]:
    """'06/05 1040 120.00   06/09 1041 75.00': two transactions on one row. Split the row before each date
    that comes after an amount, so every transaction keeps its own date. Only rows that start with a date."""
    texts = [w.text for w in ln.words]

    def starts_txn(ws: list[str]) -> bool:  # '06/05 ...' or '1040 06/05 ...'
        return leading_date(ws, start, end)[0] is not None or date_after_number(ws, start, end)[0] is not None

    if not starts_txn(texts):
        return [ln]
    cuts: list[int] = []
    seen_amount = False
    for i in range(1, len(texts)):
        if seen_amount and starts_txn(texts[i:]):
            cuts.append(i)
            seen_amount = False
            continue
        if parse_amount(texts[i]) is not None:
            seen_amount = True
    if not cuts:
        return [ln]
    bounds = [0, *cuts, len(texts)]
    return [Line(ln.words[a:b], ln.page, ln.top) for a, b in zip(bounds, bounds[1:])]


def _nearest(cols: list[tuple[str, Word]], w: Word, limit: float = 45.0) -> str | None:
    best, dist = None, limit
    for kind, h in cols:
        d = min(abs(w.x1 - h.x1), abs(w.center - h.center), abs(w.x0 - h.x0))
        if d < dist:
            best, dist = kind, d
    return best


def _settle_section(rows: list[Transaction], total: Decimal, mode: str | None) -> None:
    """A deposits (or withdrawals) section with some rows printed with the other sign: if the section's printed
    total equals the sum of all its rows as deposits, and NOT the signed sum, those rows are deposits too. The
    bank's own total decides; a real reversal (total = signed sum) keeps its direction."""
    if mode not in ("credit", "debit") or not rows or all(t.direction == mode for t in rows):
        return
    signed = sum((t.amount if t.direction == mode else -t.amount for t in rows), Decimal(0))
    plain = sum((t.amount for t in rows), Decimal(0))
    if plain == total and signed != total:
        for t in rows:
            t.direction = mode


def _direction_from_balance(st: Statement, txn_amounts: list, balance: Decimal | None) -> str | None:
    """One unsigned amount with a running balance: 'credit' if previous balance + amount = balance, 'debit' if
    previous balance - amount = balance. None when the row has no balance, or exactly one does not fit (a misread
    row then keeps the old rules and the running-balance check flags it)."""
    if balance is None or len(txn_amounts) != 1 or txn_amounts[0][0] != "amount":
        return None
    prev = next((t.balance for t in reversed(st.transactions) if t.balance is not None), st.opening)
    if prev is None:
        return None
    v = abs(txn_amounts[0][1])
    up, down = prev + v == balance, prev - v == balance
    if up == down:
        return None
    return "credit" if up else "debit"


def _amount_line_of(dated: Line, ln: Line, amounts: list, cols, mode) -> bool:
    """Is ``ln`` (no date) the amount line of the dated line just above it? Only in a table with a Balance column,
    and only when ``ln`` has an amount AND the running balance, so the running-balance check verifies the row."""
    if not cols or mode == "ignore" or not amounts or not any(k == "balance" for k, _ in cols):
        return False
    if ln.page != dated.page or not 0 < ln.top - dated.top < 2.2 * ROW_HINT or ln.words[0].x0 <= dated.words[0].x1:
        return False
    low = ln.text.lower()
    if "total" in low or any(k in low for k in OPENING + CLOSING):
        return False
    kinds = [_nearest(cols, w) for w, _ in amounts]
    return kinds.count("balance") == 1 and kinds[-1] == "balance" and any(k not in (None, "balance") for k in kinds)


def read_lines(lines: list[Line], n_pages: int, trace: list | None = None,
               period: tuple[dt.date | None, dt.date | None] | None = None,
               account: str | None = None) -> Statement:
    """Read a statement from its lines. ``trace``, if given, gets (decision, line) for every line: for
    diagnostics only (mt/diag.py shows them as masks, never as text)."""
    st = Statement(pages=n_pages)
    if not lines:
        st.problems.append("no_text")
        return st
    texts = [ln.text for ln in lines]
    # one account of a combined statement: the period comes from the whole document
    if period and period[1]:
        st.period_start, st.period_end = period[0], period[1]
        estimated = len(period) > 2 and period[2]
    else:
        st.period_start, st.period_end, estimated = document_period(texts)
    if estimated:
        st.warnings.append("period_start_estimated")
    st.account = account or find_account(texts)

    cols: list[tuple[str, Word]] | None = None
    mode: str | None = None  # credit | debit | ignore (from headings)
    last: Transaction | None = None
    last_line: Line | None = None
    desc_x: float | None = None
    summary: list | None = None  # [x of opening word, x of closing word, header lines left]

    def note(decision: str) -> None:
        if trace is not None:
            trace.append((decision, ln))

    table = 0
    returned_section = False  # under a 'returned / unpaid items' heading
    queue = list(lines)
    side_by_side = False  # a header with several Date columns and other columns (Check No.) is active
    qi = 0  # queue position (not 'i': the transaction loop below uses i)
    held: Line | None = None  # a dated line with no amount: its amounts may be on the next line
    fresh_heading = False  # a heading was just read: no row or total since
    titled = False  # under a 'Deposits Date Item Text' line: no balance column, the right-most amount is the row's
    ending_row: Decimal | None = None  # '06/30 Ending ... 1,100.00' with only the Balance column filled
    section: list[Transaction] = []  # transactions since the last heading (checked against its total line)
    while qi < len(queue):
        ln = queue[qi]
        qi += 1
        waiting, held = held, None
        header = _header_columns(ln)
        if header:
            note("header")
            table += 1
            cols, last, titled = header, None, False
            n_dates = sum(w.text.lower() == "date" for w in ln.words)
            # only Date and Amount/Balance words, several dates: 'Date Amount Date Amount ...' is a balance grid
            grid = n_dates > 1 and len(ln.words) == n_dates + len(header)
            if all(k == "balance" for k, _ in header) or grid:
                mode = "ignore"  # a balance table ('Date Balance', 'Date Amount Date Amount ...')
            elif n_dates == 1 and mode == "ignore" and any(
                    _kind_of_header_word(w.text) is None and w.text.lower() != "date" for w in ln.words):
                mode = None  # a transaction table (it has a Description-like column) ends a balance section
            # 'Date Check No. Amount Date Check No. Amount': rows hold two transactions; split them
            side_by_side = n_dates > 1 and not grid
            # a check-number column, and no credit, balance or description column: a checks paid table,
            # whatever section came before (a register 'Date Check# Description Amount Balance' is not one)
            header_words = {w.text.lower().strip(".:#") for w in ln.words}
            # ...unless a deposits heading right above it (no row in between) names the table: 'Branch Deposits'
            # then 'Number Date Ref Number Amount' lists deposits, and no check word says otherwise.
            named_credit = mode == "credit" and fresh_heading and not header_words & {"check", "checks", "check#"}
            if (header_words & {"number", "no", "check", "checks", "check#"}
                    and not any(k in ("credit", "balance") for k, _ in header)
                    and not header_words & {"description", "transaction", "details", "detail", "memo"}
                    and not named_credit):
                mode = "debit"
            continue
        if side_by_side:
            parts = _split_side_by_side(ln, st.period_start, st.period_end)
            if len(parts) > 1:
                queue[qi:qi] = parts[1:]
                ln = parts[0]
        low = ln.text.lower()
        date, used = _date_near_rows([w.text for w in ln.words], st)
        prefix: list[str] = []  # check number before the date, kept in the description
        if date is None and mode != "ignore":
            d2, pre, used2 = date_after_number([w.text for w in ln.words], st.period_start, st.period_end)
            if d2 is not None and any(parse_amount(w.text) is not None for w in ln.words[pre + used2:]):
                date, used = d2, pre + used2
                prefix = [w.text for w in ln.words[:pre] if any(ch.isdigit() for ch in w.text)]
        amounts = [(w, parse_amount(w.text)) for w in ln.words[used:] if parse_amount(w.text) is not None]

        # 'date + description' on one line, 'more description + amount + balance' on the next: one transaction.
        if waiting is not None and date is None and _amount_line_of(waiting, ln, amounts, cols, mode):
            ln = Line(waiting.words + ln.words, ln.page, ln.top)
            low = ln.text.lower()
            date, used = _date_near_rows([w.text for w in ln.words], st)
            amounts = [(w, parse_amount(w.text)) for w in ln.words[used:] if parse_amount(w.text) is not None]

        # A wrapped description: no date, no amount, right under a transaction, starting at its description.
        # Checked before headings, so a wrapped line such as "MOBILE DEPOSIT" is not taken for a heading.
        if (last is not None and last_line is not None and date is None and not amounts
                and ln.page == last_line.page and 0 < ln.top - last_line.top < 2.2 * ROW_HINT
                and desc_x is not None and abs(ln.words[0].x0 - desc_x) < 6
                and not _PAGE_FOOTER.match(ln.text)):
            note("wrapped")
            last.description += " " + ln.text
            last_line = ln
            continue

        # Summary table: 'Beginning ... Ending' header (maybe 2 lines), then a row of amounts below.
        if date is None:
            sh = _summary_header(ln) if summary is None else None
            if sh:
                note("summary_header")
                summary, last = [sh[0], sh[1], 3], None
                continue
            if summary is not None:
                if len(amounts) >= 2:
                    note("summary_amounts")
                    near = lambda x: min(amounts, key=lambda a: abs(a[0].center - x))[1]  # noqa: E731
                    if st.opening is None:
                        st.opening = near(summary[0])
                    if st.closing is None:
                        st.closing = near(summary[1])
                    summary = None
                    continue
                if not amounts and summary[2] > 0:
                    note("summary_header")
                    summary[2] -= 1
                    continue
                summary = None

        heading = _heading_direction(ln)
        # A row's description going on, a little further indented, right under it ('ATM Withdrawal ...' inside a
        # deposit's text) is not a heading: real headings start at or left of the description, or are centred.
        if (heading and date is None and last is not None and last_line is not None and desc_x is not None
                and ln.page == last_line.page and 0 < ln.top - last_line.top < 2.2 * ROW_HINT
                and desc_x + 6 < ln.words[0].x0 < desc_x + CONTINUATION_INDENT):
            note("wrapped")
            last.description += " " + ln.text
            last_line = ln
            continue
        if heading and date is None:
            note(f"heading_{heading}")
            mode, last, fresh_heading = heading, None, True
            section = []
            returned_section = bool({re.sub(r"[^a-z]", "", w.text.lower()) for w in ln.words} & RETURNED_WORDS)
            if heading != "ignore":
                cols = None if cols and all(k == "balance" for k, _ in cols) else cols
            titled = any(w.text.lower() == "date" for w in ln.words)
            if titled:
                cols = None  # a section name on its table's header line: that table's columns are not named
            continue

        # Opening / closing balance (summary lines, or rows such as "06/01 Opening Balance 1,000.00").
        if amounts and any(k in low for k in OPENING):
            note("opening")
            if st.opening is None:
                st.opening = _amount_after_label(ln, amounts, OPENING)
            last = None
            continue
        if amounts and any(k in low for k in CLOSING):
            note("closing")
            if st.closing is None:
                st.closing = _amount_after_label(ln, amounts, CLOSING)
            last = None
            continue
        if date is None and "total" in low and amounts:
            note("total")
            fresh_heading = False
            _settle_section(section, abs(amounts[-1][1]), mode)
            section = []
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
                if kind is None and titled:  # no balance column: other amounts are part of the text
                    if w is not amounts[-1][0]:
                        continue
                    kind = "amount"
                if kind is None:  # no header seen: last of two amounts is the balance
                    kind = "balance" if len(amounts) > 1 and w is amounts[-1][0] else "amount"
                if kind == "balance":
                    balance = v
                else:
                    txn_amounts.append((kind, v, w))
            if not txn_amounts:
                note("date_balance_only")
                words = [w.text.lower() for w in ln.words[used:] if parse_amount(w.text) is None]
                if balance is not None and words and words[0] == "ending":
                    ending_row = balance  # the last one counts; used only if no closing line is found
                last = None
                continue
            first_amount_x = min(w.x0 for _, _, w in txn_amounts)
            desc_words = prefix + [w.text for w in ln.words[used:]
                                   if w.x1 <= first_amount_x and parse_amount(w.text) is None]
            desc_x = ln.words[used].x0 if used < len(ln.words) else None
            by_balance = _direction_from_balance(st, txn_amounts, balance)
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
                elif by_balance:
                    direction = by_balance
                elif mode in ("credit", "debit"):
                    direction = mode
                else:
                    direction = "debit" if prefix else "credit"  # a check number first: a check paid
                t = Transaction(date, " ".join(desc_words), abs(v), direction,
                                balance if i == len(txn_amounts) - 1 else None, ln.page, table,
                                returned_section)
                st.transactions.append(t)
                fresh_heading = False
                section.append(t)
                note(f"txn_{direction}")
                last = t
            last_line = ln
            continue
        if date is not None and amounts:
            note("skipped_date_amount_in_ignore")
        elif date is None and amounts:
            note("skipped_amount_no_date")
        else:
            note("other")
            if date is not None and mode != "ignore":
                held = ln
        last = None

    if st.closing is None and ending_row is not None:
        st.closing = ending_row
        st.warnings.append("closing_from_ending_row")
    _drop_repeated_tables(st)
    _skip_returned_listing(st)
    _returned_listing_as_credits(st)
    _drop_one_row_repeats(st)
    if not st.transactions and st.opening is None and st.closing is None and _looks_like_form(texts):
        st.problems.append("not_statement")  # e.g. a funding application form in the same folder
        st.status = "not_read"
        return st
    _check(st)
    return st


FORM_WORDS = {"application", "signature", "applicant"}
STATEMENT_WORDS = {"balance", "statement", "deposits", "withdrawals", "debits", "credits"}


def _looks_like_form(texts: list[str]) -> bool:
    """A document with form words (application, signature) and no statement words: not a bank statement."""
    toks = {re.sub(r"[^a-z]", "", t) for line in texts for t in line.lower().split()}
    return bool(toks & FORM_WORDS) and not toks & STATEMENT_WORDS


ROW_HINT = 14.0  # typical line height in points
CONTINUATION_INDENT = 60.0  # points right of the description start; a centred heading is further


def _drop_repeated_tables(st: Statement, share: float = 0.9) -> None:
    """A table whose rows (nearly all) repeat transactions read from other tables is a second listing, such as
    a 'checks in number order' summary after the register: drop it and warn. Whole tables only, so two real
    transactions with the same date and amount in one table are both kept. Later tables are tested first."""
    tables = sorted({t.table for t in st.transactions}, reverse=True)
    dropped: set[int] = set()
    for tb in tables:
        mine = [t for t in st.transactions if t.table == tb]
        if len(mine) < 2:
            continue
        others = Counter((t.date, t.amount, t.direction) for t in st.transactions
                         if t.table != tb and t.table not in dropped)
        hit = 0
        for t in mine:
            k = (t.date, t.amount, t.direction)
            if others[k] > 0:
                others[k] -= 1
                hit += 1
        if hit >= share * len(mine):
            dropped.add(tb)
    if dropped:
        st.transactions = [t for t in st.transactions if t.table not in dropped]
        st.warnings.append("duplicate_table_skipped")


def _drop_one_row_repeats(st: Statement) -> None:
    """A one-row table (a 'summary of checks' with one check) that repeats a row of another table: drop such
    tables only if the statement does not balance with them and balances to the cent without them. Two real
    transactions with the same date and amount stay, because the statement balances with both."""
    if st.opening is None or st.closing is None or st.opening + st.credits - st.debits == st.closing:
        return
    by_table: dict[int, list[Transaction]] = {}
    for t in st.transactions:
        by_table.setdefault(t.table, []).append(t)
    single = [rows[0] for tb, rows in by_table.items() if len(rows) == 1]
    # first the same date, amount and direction; then (an 'Interest' detail table dated another day) the same
    # amount and direction. Either way only if the statement then balances to the cent.
    for key in (lambda t: (t.date, t.amount, t.direction), lambda t: (t.amount, t.direction)):
        repeats = [t for t in single
                   if any(o is not t and o.table != t.table and key(o) == key(t) for o in st.transactions)]
        if not repeats:
            continue
        rest = [t for t in st.transactions if not any(t is r for r in repeats)]
        cr = sum((t.amount for t in rest if t.direction == "credit"), Decimal(0))
        dr = sum((t.amount for t in rest if t.direction == "debit"), Decimal(0))
        if st.opening + cr - dr == st.closing:
            st.transactions = rest
            if "duplicate_table_skipped" not in st.warnings:
                st.warnings.append("duplicate_table_skipped")
            return


def _skip_returned_listing(st: Statement) -> None:
    """A 'returned / unpaid items' section can list returns already in the register (with other dates);
    MoneyThumb does not count it then. Leave it out only if the statement does not balance with it and
    balances to the cent without it; otherwise its rows stay debits."""
    listed = [t for t in st.transactions if t.returned_listing]
    if not listed or st.opening is None or st.closing is None:
        return
    if st.opening + st.credits - st.debits == st.closing:
        return
    rest = [t for t in st.transactions if not t.returned_listing]
    cr = sum((t.amount for t in rest if t.direction == "credit"), Decimal(0))
    dr = sum((t.amount for t in rest if t.direction == "debit"), Decimal(0))
    if st.opening + cr - dr == st.closing:
        st.transactions = rest
        st.warnings.append("returned_items_listing_skipped")


def _returned_listing_as_credits(st: Statement) -> None:
    """Some banks list 'returned checks' that they add back to the account. Such a section is read as debits;
    make its rows credits only if the statement does not balance as read and balances to the cent with them
    as credits. Otherwise they stay debits (and the statement fails, flagged)."""
    listed = [t for t in st.transactions if t.returned_listing and t.direction == "debit"]
    if not listed or st.opening is None or st.closing is None:
        return
    if st.opening + st.credits - st.debits == st.closing:
        return
    moved = sum((t.amount for t in listed), Decimal(0))
    if st.opening + st.credits + moved - (st.debits - moved) == st.closing:
        for t in listed:
            t.direction = "credit"
        st.warnings.append("returned_items_listing_as_credits")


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


def _account_of_line(text: str) -> str | None:
    return find_account([text])


_BARE_NUMBER = re.compile(r"^\d{8,17}$")


def _bare_account_of_line(ln: Line) -> str | None:
    """'FAKE BUSINESS <10 digits>': words, then a bare account number, no amount and no date. Only a candidate:
    split_accounts keeps it when the account's own beginning balance starts the table right below."""
    toks = ln.text.split()
    if len(toks) < 2 or not _BARE_NUMBER.match(toks[-1]) or any(parse_amount(t) is not None for t in toks):
        return None
    if leading_date(toks, None, None)[1]:
        return None
    return "xxxx" + toks[-1][-4:]


def _opening_line(ln: Line) -> bool:
    low = ln.text.lower()
    return any(k in low for k in OPENING) and any(parse_amount(w.text) is not None for w in ln.words)


def split_accounts(lines: list[Line], look: int = 15) -> list[tuple[str | None, list[Line]]]:
    """A combined statement: an account number line followed (before any column header, within `look` lines)
    by that account's own beginning-balance line starts a new statement. Split only if 2+ different accounts
    have one; an account merely mentioned (a transfer to it) has no balance of its own and does not split."""
    starts: list[tuple[int, str]] = []
    for i, ln in enumerate(lines):
        acct = _account_of_line(ln.text)
        if acct is not None:
            if any(a == acct for _, a in starts):
                continue
            for j in range(i + 1, min(i + 1 + look, len(lines))):
                if _header_columns(lines[j]):
                    break
                if _opening_line(lines[j]):
                    starts.append((i, acct))
                    break
            continue
        # A bare account number ('FAKE BUSINESS <10 digits>') counts only right above its table: the very next
        # line is the column header and the one after it the beginning balance.
        acct = _bare_account_of_line(ln)
        if (acct is not None and not any(a == acct for _, a in starts) and i + 2 < len(lines)
                and _header_columns(lines[i + 1]) and _opening_line(lines[i + 2])):
            starts.append((i, acct))
    if len(starts) < 2:
        return [(None, lines)]
    bounds = [0] + [i for i, _ in starts[1:]] + [len(lines)]
    return [(acct, lines[a:b]) for (_, acct), a, b in zip(starts, bounds, bounds[1:])]


def _month_statement(st: Statement, rows: list[Transaction], opening: Decimal | None) -> Statement:
    m = Statement(pages=st.pages, period_start=rows[0].date, period_end=rows[-1].date, account=st.account,
                  opening=opening, closing=rows[-1].balance, transactions=rows)
    m.warnings.append("split_from_history")
    _check(m)
    return m


def split_history(st: Statement) -> list[Statement]:
    """A transaction history (an online activity printout) prints no statement period and no opening or
    closing balance, only rows with a running or daily balance, often over several months and accounts.
    MoneyThumb cuts such a history into calendar months, each running from its first to its last row date;
    this does the same. A month's closing is the balance printed on its last row and its opening the balance
    printed on the last row before it: both copied from the page, never worked out. The first month has no
    balance printed before it and is left out. Every month gets the usual balance checks.
    Only for rows oldest first (newest first, a day's last row is not its closing balance); a table whose
    dates start before the previous table's last date is another account. Anything else: unchanged."""
    if (st.period_end is not None or st.opening is not None or st.closing is not None
            or not any(t.balance is not None for t in st.transactions)):
        return [st]
    runs: list[list[Transaction]] = []
    for t in st.transactions:
        if runs and t.table == runs[-1][-1].table:
            if t.date < runs[-1][-1].date:
                return [st]  # not oldest first
            runs[-1].append(t)
        elif runs and t.date >= runs[-1][-1].date:
            runs[-1].append(t)  # the same history goes on under a repeated header
        else:
            runs.append([t])
    out: list[Statement] = []
    for run in runs:
        months: dict[tuple[int, int], list[Transaction]] = {}
        for t in run:
            months.setdefault((t.date.year, t.date.month), []).append(t)
        keys = sorted(months)
        for prev, key in zip(keys, keys[1:]):
            out.append(_month_statement(st, months[key], months[prev][-1].balance))
    return out or [st]


def read_pdf_all(path: Path | str) -> list[Statement]:
    """Every statement in a PDF: one, one per account of a combined statement, or one per month of a
    transaction history."""
    lines, n_pages = pdf_lines(Path(path))
    blocks = split_accounts(lines)
    if len(blocks) == 1:
        return split_history(read_lines(lines, n_pages))
    period = document_period([ln.text for ln in lines])
    return [m for acct, block in blocks
            for m in split_history(read_lines(block, n_pages, period=period, account=acct))]


def read_pdf(path: Path | str) -> Statement:
    lines, n_pages = pdf_lines(Path(path))
    return read_lines(lines, n_pages)
