"""The whole pipeline (PROMPTS.md, Prompt 7): bank statement PDFs -> one MoneyThumb-shaped JSON per application.

For each application (a folder of PDFs, named like ``<number>_<application_id>``):
1. read every PDF (mt/reader.py); every statement is balance-checked;
2. keep the statements that pass; failed or unread ones are left out and flagged in ``_metadata`` (never passed
   silently: ``someTransactionsExcludedDueToValidationFailures`` and warning codes);
3. label each transaction with the category model (mt/categories.py), loaded from plain arrays;
4. build the tables, metrics and sections (mt/analysis.py) and write ``<output>/<folder>.json``.

No network access anywhere. The console gets totals only; files go to the output folder only.
"""

from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from mt import categories as cat
from mt.analysis import Stmt, Txn, build
from mt.fake_export import fmt_amount
from mt.reader import Statement
from mt.reader_eval import quiet, read_one


@dataclass
class Totals:
    applications: int = 0
    pdfs: int = 0
    statements: Counter = field(default_factory=Counter)  # passed / failed / not_read
    pdf_errors: Counter = field(default_factory=Counter)  # exception type -> PDFs
    json_written: int = 0
    applications_without_a_passed_statement: int = 0
    passed_without_transactions: int = 0  # an account with no activity: passed, but not listed (as MoneyThumb)
    transactions: Counter = field(default_factory=Counter)  # credit / debit


def application_id(folder: str) -> str:
    """``<number>_<application_id>`` -> application_id; any other name is kept as it is."""
    head, sep, tail = folder.partition("_")
    return tail if sep and head.isdigit() and tail else folder


def find_applications(root: Path) -> list[tuple[str, list[Path]]]:
    """Each sub-folder with PDFs is one application; a PDF directly in the root is an application of its own."""
    apps = []
    for p in sorted(root.iterdir()):
        if p.is_dir():
            pdfs = sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() == ".pdf")
            if pdfs:
                apps.append((p.name, pdfs))
        elif p.is_file() and p.suffix.lower() == ".pdf":
            apps.append((p.stem, [p]))
    return apps


def check_out_dir(out: Path, repo: Path) -> None:
    out_r, repo_r = out.resolve(), repo.resolve()
    if out_r == repo_r or repo_r in out_r.parents:
        raise ValueError("output folder is inside the repository")


def to_stmts(statements: list[Statement], model: cat.Model, t: Totals | None = None) -> list[Stmt]:
    """Passed reader statements -> labelled analysis statements (one account index per account label)."""
    idx: dict[str, int] = {}
    out = []
    for st in statements:
        label = st.account or "unknown"
        i = idx.setdefault(label, len(idx))
        credits = [x for x in st.transactions if x.direction == "credit"]
        debits = [x for x in st.transactions if x.direction == "debit"]
        rows = lambda xs, sign: [{"description": x.description, "amount": fmt_amount(sign * x.amount), "memo": "",
                                  "type": ""} for x in xs]
        txns = []
        for x, (true, kind, lender) in zip(credits, model.credits(rows(credits, 1))):
            txns.append(Txn(x.date, x.amount, x.description, kind, true, lender))
        for x, (kind, lender) in zip(debits, model.debits(rows(debits, -1))):
            txns.append(Txn(x.date, -x.amount, x.description, kind, False, lender))
        if t is not None:
            t.transactions["credit"] += len(credits)
            t.transactions["debit"] += len(debits)
        out.append(Stmt(label, i, st.period_start, st.period_end, st.opening, st.closing, txns))
    return out


def application_record(folder: str, results: list[tuple[list[Statement] | None, str | None]], model: cat.Model,
                       t: Totals) -> dict:
    passed: list[Statement] = []
    warnings: list[str] = []
    for sts, err in results:
        if sts is None:
            t.statements["not_read"] += 1
            t.pdf_errors[err] += 1
            warnings.append("pdf_not_read")
            continue
        for st in sts:
            t.statements[st.status] += 1
            if st.status == "passed":
                passed.append(st)
            else:
                warnings.append("statement_not_used_" + (st.problems[0] if st.problems else st.status))
    excluded = len(warnings) > 0
    # MoneyThumb lists no statement without transactions; keep them only if nothing else passed
    active = [st for st in passed if st.transactions]
    if active:
        t.passed_without_transactions += len(passed) - len(active)
        passed = active
    if passed:
        data = build(to_stmts(passed, model, t))
    else:
        t.applications_without_a_passed_statement += 1
        warnings.append("no_statement_passed_the_balance_check")
        data = {}
    data["_metadata"] = {"someTransactionsExcludedDueToValidationFailures": excluded,
                         "missingBalanceData": not passed, "numFileConversionsInProgress": 0,
                         "warnings": sorted(set(warnings))}
    return {"application_id": application_id(folder), "folder": folder, "data": data}


def run(pdf_root: Path, out_root: Path, model_dir: Path, repo: Path, workers: int = 4, progress=None) -> Totals:
    check_out_dir(out_root, repo)
    model = cat.Model.load(model_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    t = Totals()
    apps = find_applications(pdf_root)
    t.applications = len(apps)
    jobs = [str(p) for _, pdfs in apps for p in pdfs]
    t.pdfs = len(jobs)
    if workers > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=workers, initializer=quiet) as ex:
            results = dict(zip(jobs, ex.map(read_one, jobs, chunksize=4)))
    else:
        quiet()
        results = {j: read_one(j) for j in jobs}
    for n, (folder, pdfs) in enumerate(apps, start=1):
        record = application_record(folder, [results[str(p)] for p in pdfs], model, t)
        (out_root / f"{folder}.json").write_text(json.dumps(record, separators=(",", ":")), encoding="utf-8")
        t.json_written += 1
        if progress and n % 25 == 0:
            progress(n, len(apps))
    return t


def report(t: Totals, seconds: float) -> list[str]:
    s = t.statements
    out = [f"Applications: {t.applications}   PDFs: {t.pdfs}   JSON files written: {t.json_written}",
           f"Statements: passed {s['passed']}, failed the balance check {s['failed']}, not read {s['not_read']}",
           f"Applications with no statement that passed: {t.applications_without_a_passed_statement}",
           f"Passed statements with no transactions (not listed): {t.passed_without_transactions}",
           f"Transactions labelled: credits {t.transactions['credit']}, debits {t.transactions['debit']}"]
    if t.pdf_errors:
        out.append("PDFs not read (error type): " + ", ".join(f"{k} {v}" for k, v in sorted(t.pdf_errors.items())))
    out.append(f"Done in {seconds:.0f} s.")
    return out
