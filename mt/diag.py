"""See why statements fail without reading their text: line masks and counts only.

A line mask keeps only:
- ``D`` for a date the reader understands at the start of a line, ``A`` for an amount (with its column,
  ``A@460``: x of its right edge, rounded to 10 points);
- shapes of other numbers (``99/99``, ``9999``);
- words from a fixed list of general statement words (``VOCAB``: balance, deposits, period, month names...),
  lower-cased, with their column for header-like words;
- ``W`` for every other word (names, descriptions, anything private), runs of them as ``W*``.

Only dev folders are used; held-out folders are refused, so the reader is never tuned on them.
"""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

from mt import reader
from mt.guard import refuse_test_set
from mt.mt_csv import load_accountslist
from mt.reader_eval import is_held_out, quiet

VOCAB = {
    # balances and totals
    "balance", "balances", "beginning", "opening", "previous", "starting", "ending", "closing", "new", "forward",
    "brought", "carried", "total", "totals", "summary", "daily", "ledger", "available", "average", "minimum",
    # directions and columns
    "deposits", "deposit", "credits", "credit", "additions", "addition", "withdrawals", "withdrawal", "debits",
    "debit", "subtractions", "checks", "check", "paid", "payments", "payment", "fees", "fee", "charges", "service",
    "other", "electronic", "card", "atm", "transfers", "transfer", "interest", "amount", "description", "date",
    "posted", "posting", "effective", "transaction", "transactions", "activity", "details", "detail", "number",
    "no", "ref", "reference", "items", "item", "and", "or", "of", "for", "in", "on", "the", "this", "your",
    # period
    "statement", "period", "from", "to", "through", "thru", "account", "page", "continued", "cr", "dr",
    # months
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "january",
    "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
}
HEADER_WORDS = {"date", "description", "amount", "balance", "deposits", "credits", "withdrawals", "debits",
                "additions", "subtractions", "checks", "deposit", "credit", "withdrawal", "debit", "payments"}


def _num_shape(text: str) -> str:
    return re.sub(r"\d", "9", text)


def mask_line(line: reader.Line, start=None, end=None, with_x: bool = True) -> str:
    words = [w.text for w in line.words]
    date, used = reader.leading_date(words, start, end)
    out: list[str] = []
    if used:
        out.append("D" if date else "d?")  # d? = looks like a date the reader could not place
    for w in line.words[used:]:
        t = w.text
        bucket = f"@{round(w.x1 / 10) * 10}" if with_x else ""
        if reader.parse_amount(t) is not None:
            out.append("A" + bucket)
        elif re.fullmatch(r"[\W\d_]+", t) and any(ch.isdigit() for ch in t):
            out.append(_num_shape(t))
        elif t.lower().strip(".,:;()$#*") in VOCAB:
            word = t.lower().strip(".,:;()$#*")
            out.append(word + (bucket if word in HEADER_WORDS else ""))
        elif out and out[-1] in ("W", "W*"):
            out[-1] = "W*"
        else:
            out.append("W")
    return " ".join(out)


def dev_groups(data: Path, statements_tsv: Path) -> dict[str, list[tuple[str, str, str, str]]]:
    """Bank name -> [(folder, pdf, status, problems)] for dev PDFs; bank = the folder's most common MoneyThumb bank."""
    mt_dir = data / "work" / "mt_csv"
    bank_of: dict[str, str] = {}
    groups: dict[str, list] = defaultdict(list)
    with open(statements_tsv, encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            folder = r["folder"]
            if is_held_out(folder):
                continue
            if folder not in bank_of:
                p = mt_dir / folder / f"{folder}_accountslist.csv"
                banks = Counter(row.bank for row in load_accountslist(p).rows) if p.is_file() else Counter()
                bank_of[folder] = banks.most_common(1)[0][0] if banks else ""
            groups[bank_of[folder]].append((folder, r["pdf"], r["status"], r["problems"]))
    return groups


def ranked(groups: dict) -> list[tuple[int, str, list]]:
    """Groups numbered by size (bank 1 = most PDFs). The names never leave this module's callers' files."""
    order = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return [(n, name, items) for n, (name, items) in enumerate(order, 1)]


def summary_lines(groups: dict) -> list[str]:
    lines = ["Dev PDFs by bank group (most PDFs first): PDFs / passed / failed / not read / top problems"]
    for n, _name, items in ranked(groups):
        st = Counter(i[2] for i in items)
        probs = Counter(p for i in items for p in i[3].split())
        top = ", ".join(f"{k} {v}" for k, v in probs.most_common(3))
        lines.append(f"  group {n:<3} {len(items):>4} {st['passed']:>4} {st['failed']:>4} {st['not_read']:>4}   {top}")
    return lines


def group_masks(data: Path, items: list, statuses=("failed", "not_read"), top: int = 40,
                with_x: bool = True) -> list[str]:
    """Most common line masks over the group's PDFs with the given statuses (each mask counted once per PDF)."""
    quiet()
    raw = data / "raw" / "r2_dev"
    per_pdf = Counter()
    n_pdfs = 0
    for folder, pdf, status, _ in items:
        if status not in statuses or is_held_out(folder):
            continue
        refuse_test_set(raw / folder)
        try:
            lines, _ = reader.pdf_lines(raw / folder / pdf)
        except Exception:
            continue
        n_pdfs += 1
        start, end = reader.find_period([ln.text for ln in lines])
        per_pdf.update({mask_line(ln, start, end, with_x) for ln in lines})
    out = [f"PDFs looked at: {n_pdfs}   distinct line masks: {len(per_pdf)}",
           "Most common line masks (PDFs that have the line):"]
    out += [f"  {c:>4}  {m}" for m, c in per_pdf.most_common(top)]
    return out


def decision_masks(data: Path, items: list, statuses=("failed",), top: int = 8, with_x: bool = True,
                   only: tuple[str, ...] = ()) -> list[str]:
    """For each reader decision (header, heading_debit, txn_credit, skipped_amount_no_date...): how many lines,
    in how many PDFs, and the most common masks of those lines."""
    quiet()
    raw = data / "raw" / "r2_dev"
    lines_per: Counter = Counter()
    pdfs_per: Counter = Counter()
    masks: dict[str, Counter] = defaultdict(Counter)
    n_pdfs = 0
    for folder, pdf, status, _ in items:
        if status not in statuses or is_held_out(folder):
            continue
        refuse_test_set(raw / folder)
        try:
            lines, n_pages = reader.pdf_lines(raw / folder / pdf)
        except Exception:
            continue
        n_pdfs += 1
        trace: list = []
        st = reader.read_lines(lines, n_pages, trace)
        seen = set()
        for decision, ln in trace:
            if only and decision not in only:
                continue
            lines_per[decision] += 1
            seen.add(decision)
            masks[decision][mask_line(ln, st.period_start, st.period_end, with_x)] += 1
        pdfs_per.update(seen)
    out = [f"PDFs looked at: {n_pdfs}", "Decision: lines / PDFs, then the most common masks (lines)"]
    for decision, n in lines_per.most_common():
        out.append(f"{decision}: {n} / {pdfs_per[decision]}")
        out += [f"    {c:>5}  {m}" for m, c in masks[decision].most_common(top)]
    return out
