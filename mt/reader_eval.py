"""Measure the reader on the dev applications against MoneyThumb's accountslist figures. Totals only.

For every PDF in ``raw\\r2_dev\\<folder>``: read it, then match each statement to a MoneyThumb row of the same
folder (same account last 4 digits, period start and end within 3 days; or the only row with that period when
the account was not found). Compare opening, closing, credits and debits to the cent.

Console: counts only (the caller prints them through ``mt.screen``). Banks are shown as "bank 1", "bank 2"...;
their names, the folder and file names and every per-statement result go to ``<out>`` only, which must be
outside the repository (normally ``MT_DATA\\work\\reader_out``).

A held-out part of the folders (about 1 in 5, fixed by a hash of the folder name) is reported apart, so the
reader can be tuned on the rest and measured on unseen applications.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import logging
import warnings
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from mt.guard import refuse_test_set
from mt.mt_csv import MtRow, load_accountslist
from mt.reader import Statement, read_pdf_all

PARTS = ("dev", "held_out")
FIELDS = ("opening", "closing", "credits", "debits")
DAYS = 3


def is_held_out(folder: str) -> bool:
    return int(hashlib.sha256(folder.encode("utf-8")).hexdigest()[:8], 16) % 5 == 0


def quiet() -> None:
    """PDF libraries can log text from the file; switch their logging and warnings off.

    The level is set on the parent logger so child loggers (``pdfminer.pdffont``...) are silenced too, and a
    NullHandler is added: a record that finds no handler at all is printed by Python's last-resort handler.
    """
    for name in ("pdfminer", "pdfplumber", "PIL", "pypdfium2"):
        lg = logging.getLogger(name)
        lg.setLevel(logging.CRITICAL + 1)
        lg.addHandler(logging.NullHandler())
        lg.propagate = False
    warnings.filterwarnings("ignore")


def read_one(path: str) -> tuple[list[Statement] | None, str | None]:
    """(statements, None): one, or one per account of a combined statement; or (None, error type name).
    Never the error message: it may hold text from the PDF."""
    quiet()
    try:
        return read_pdf_all(path), None
    except Exception as exc:
        return None, type(exc).__name__


def check_out_dir(out: Path, repo: Path) -> None:
    out_r, repo_r = out.resolve(), repo.resolve()
    if out_r == repo_r or repo_r in out_r.parents:
        raise ValueError("output folder is inside the repository; use MT_DATA\\work\\reader_out")


def match(st: Statement, rows: list[MtRow], used: set[int]) -> int | None:
    if st.period_start is None or st.period_end is None:
        return None

    def near(r: MtRow) -> bool:
        return (r.start is not None and r.end is not None
                and abs((r.start - st.period_start).days) <= DAYS and abs((r.end - st.period_end).days) <= DAYS)

    acct = st.account[-4:] if st.account else None
    cands = [i for i, r in enumerate(rows) if i not in used and near(r) and acct and r.last4 == acct]
    if not cands and acct is None:
        same_period = [i for i, r in enumerate(rows) if i not in used and near(r)]
        if len(same_period) == 1:
            cands = same_period
    return cands[0] if cands else None


def compare(st: Statement, r: MtRow) -> dict[str, bool]:
    return {
        "opening": st.opening is not None and st.opening == r.opening,
        "closing": st.closing is not None and st.closing == r.closing,
        "credits": r.credits is not None and st.credits == r.credits,
        "debits": r.debits is not None and st.debits == abs(r.debits),
    }


@dataclass
class Totals:
    folders_listed: int = 0
    folders_missing: int = 0
    folders_no_mt_csv: int = 0
    mt_csv_missing_columns: Counter = field(default_factory=Counter)  # expected column name -> files
    pdfs: Counter = field(default_factory=Counter)  # part -> PDFs
    statements: Counter = field(default_factory=Counter)  # part -> statements read from them
    split_pdfs: Counter = field(default_factory=Counter)  # part -> PDFs with several accounts
    errors: Counter = field(default_factory=Counter)  # exception type -> PDFs
    status: dict = field(default_factory=lambda: {p: Counter() for p in PARTS})
    problems: Counter = field(default_factory=Counter)
    warnings: Counter = field(default_factory=Counter)
    mt_rows: Counter = field(default_factory=Counter)  # part -> MoneyThumb rows
    matched: Counter = field(default_factory=Counter)  # part -> statements matched to a row
    equal: dict = field(default_factory=lambda: {p: Counter() for p in PARTS})  # part -> field -> count
    equal_passed: dict = field(default_factory=lambda: {p: Counter() for p in PARTS})
    matched_passed: Counter = field(default_factory=Counter)
    mt_debits_sign: Counter = field(default_factory=Counter)  # negative / positive / zero / blank
    banks: dict = field(default_factory=lambda: defaultdict(Counter))  # bank name -> counts (never printed)


def evaluate(data: Path, out: Path, repo: Path, workers: int = 4, progress=None) -> Totals:
    check_out_dir(out, repo)
    out.mkdir(parents=True, exist_ok=True)
    raw = data / "raw" / "r2_dev"
    mt_dir = data / "work" / "mt_csv"
    batch = data / "work" / "index" / "batch_dev.txt"
    if batch.is_file():
        # Lines may end in "/" (folder notation); the folder name is without it.
        folders = [ln.strip().rstrip("/\\") for ln in batch.read_text(encoding="utf-8-sig").splitlines()
                   if ln.strip().rstrip("/\\")]
    else:
        folders = sorted(p.name for p in raw.iterdir() if p.is_dir())
    t = Totals(folders_listed=len(folders))

    jobs: list[tuple[str, str, Path]] = []  # (folder, part, pdf)
    for folder in folders:
        fdir = raw / folder
        refuse_test_set(fdir)
        if not fdir.is_dir():
            t.folders_missing += 1
            continue
        part = "held_out" if is_held_out(folder) else "dev"
        for pdf in sorted(fdir.iterdir()):
            if pdf.is_file() and pdf.suffix.lower() == ".pdf":
                jobs.append((folder, part, pdf))

    results: dict[Path, tuple[list[Statement] | None, str | None]] = {}
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers, initializer=quiet) as ex:
            for n, (job, res) in enumerate(zip(jobs, ex.map(read_one, [str(j[2]) for j in jobs], chunksize=4)), 1):
                results[job[2]] = res
                if progress and n % 50 == 0:
                    progress(n, len(jobs))
    else:
        for n, job in enumerate(jobs, 1):
            results[job[2]] = read_one(str(job[2]))
            if progress and n % 50 == 0:
                progress(n, len(jobs))

    by_folder: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    for folder, part, pdf in jobs:
        by_folder[folder].append((part, pdf))

    with open(out / "statements.tsv", "w", newline="", encoding="utf-8") as fs, \
            open(out / "transactions.tsv", "w", newline="", encoding="utf-8") as ft:
        ws = csv.writer(fs, delimiter="\t", lineterminator="\n")
        wt = csv.writer(ft, delimiter="\t", lineterminator="\n")
        ws.writerow(["folder", "part", "pdf", "statement", "status", "problems", "warnings", "error", "pages", "account",
                     "period_start", "period_end", "opening", "closing", "credits", "debits", "transactions",
                     "mt_row", "bank", *[f"{f}_equal" for f in FIELDS]])
        wt.writerow(["folder", "pdf", "statement", "page", "date", "description", "amount", "direction", "balance"])

        for folder in folders:
            if folder not in by_folder and not (raw / folder).is_dir():
                continue
            part = "held_out" if is_held_out(folder) else "dev"
            csv_path = mt_dir / folder / f"{folder}_accountslist.csv"
            rows: list[MtRow] = []
            if csv_path.is_file():
                mt = load_accountslist(csv_path)
                rows = mt.rows
                for c in mt.missing_columns:
                    t.mt_csv_missing_columns[c] += 1
            else:
                t.folders_no_mt_csv += 1
            t.mt_rows[part] += len(rows)
            for r in rows:
                t.mt_debits_sign["blank" if r.debits is None else
                                 "negative" if r.debits < 0 else "positive" if r.debits > 0 else "zero"] += 1
            used: set[int] = set()
            for _, pdf in by_folder.get(folder, []):
                t.pdfs[part] += 1
                sts, err = results[pdf]
                if sts is None:
                    t.statements[part] += 1
                    t.status[part]["not_read"] += 1
                    t.errors[err] += 1
                    ws.writerow([folder, part, pdf.name, 0, "not_read", "", "", err, *[""] * 11,
                                 *[""] * len(FIELDS)])
                    continue
                t.split_pdfs[part] += len(sts) > 1
                for k, st in enumerate(sts):  # one, or one per account of a combined statement
                    t.statements[part] += 1
                    t.status[part][st.status] += 1
                    t.problems.update(st.problems)
                    t.warnings.update(st.warnings)
                    i = match(st, rows, used)
                    eq = {}
                    bank = ""
                    if i is not None:
                        used.add(i)
                        bank = rows[i].bank
                        eq = compare(st, rows[i])
                        t.matched[part] += 1
                        t.equal[part].update(f for f, ok in eq.items() if ok)
                        all4 = all(eq.values())
                        t.equal[part]["all four"] += all4
                        if st.status == "passed":
                            t.matched_passed[part] += 1
                            t.equal_passed[part].update(f for f, ok in eq.items() if ok)
                            t.equal_passed[part]["all four"] += all4
                    b = t.banks[bank or "(not matched)"]
                    b["statements"] += 1
                    b["passed"] += st.status == "passed"
                    b["all four"] += bool(eq) and all(eq.values())
                    ws.writerow([
                        folder, part, pdf.name, k, st.status, " ".join(st.problems), " ".join(st.warnings), "",
                        st.pages, st.account or "", st.period_start or "", st.period_end or "", st.opening,
                        st.closing, st.credits, st.debits, len(st.transactions), "" if i is None else i, bank,
                        *[int(eq[f]) if eq else "" for f in FIELDS],
                    ])
                    for tx in st.transactions:
                        wt.writerow([folder, pdf.name, k, tx.page, tx.date, tx.description, tx.amount,
                                     tx.direction, "" if tx.balance is None else tx.balance])

    # Bank names stay in the output folder; the console gets "bank N" only.
    ranked = sorted(t.banks.items(), key=lambda kv: (-kv[1]["statements"], kv[0]))
    with open(out / "banks.tsv", "w", newline="", encoding="utf-8") as fb:
        wb = csv.writer(fb, delimiter="\t", lineterminator="\n")
        wb.writerow(["bank_no", "bank_name", "statements", "passed", "all_four_equal"])
        for n, (name, c) in enumerate(ranked, 1):
            wb.writerow([n, name, c["statements"], c["passed"], c["all four"]])
    return t


def report(t: Totals, seconds: float) -> list[str]:
    lines = [
        f"Folders listed: {t.folders_listed}   missing: {t.folders_missing}   without MoneyThumb CSV: "
        f"{t.folders_no_mt_csv}",
    ]
    if t.mt_csv_missing_columns:
        lines.append("Expected MoneyThumb columns missing (files): "
                     + ", ".join(f"{c} {n}" for c, n in t.mt_csv_missing_columns.most_common()))
    for part in PARTS:
        s, eq, eqp = t.status[part], t.equal[part], t.equal_passed[part]
        lines += [
            "",
            f"== {part.replace('_', '-')} ==",
            f"PDFs: {t.pdfs[part]}   statements: {t.statements[part]}   PDFs with several accounts: "
            f"{t.split_pdfs[part]}",
            f"Statements passed: {s['passed']}   failed: {s['failed']}   not read: {s['not_read']}",
            f"MoneyThumb statements: {t.mt_rows[part]}   matched to a PDF statement: {t.matched[part]}",
            "Equal to MoneyThumb (of matched): " + "   ".join(f"{f} {eq[f]}" for f in (*FIELDS, "all four")),
            f"Passed and matched: {t.matched_passed[part]}   equal: "
            + "   ".join(f"{f} {eqp[f]}" for f in (*FIELDS, "all four")),
        ]
    lines += ["", "Problems (statements): " + (", ".join(f"{k} {v}" for k, v in t.problems.most_common()) or "none"),
              "Warnings (statements): " + (", ".join(f"{k} {v}" for k, v in t.warnings.most_common()) or "none"),
              "Not read because of an error (PDFs): "
              + (", ".join(f"{k} {v}" for k, v in t.errors.most_common()) or "none"),
              "MoneyThumb total_debits sign (rows): "
              + ", ".join(f"{k} {t.mt_debits_sign[k]}" for k in ("positive", "negative", "zero", "blank")),
              "", "Per bank (names in reader_out\\banks.tsv): statements / passed / all four equal"]
    ranked = sorted(t.banks.items(), key=lambda kv: (-kv[1]["statements"], kv[0]))
    for n, (name, c) in enumerate(ranked[:20], 1):
        label = "not matched" if name == "(not matched)" else f"bank {n}"
        lines.append(f"  {label:<12} {c['statements']:>5} {c['passed']:>5} {c['all four']:>5}")
    if len(ranked) > 20:
        lines.append(f"  ... {len(ranked) - 20} more banks")
    lines += ["", f"Done in {round(seconds)} s."]
    return lines
