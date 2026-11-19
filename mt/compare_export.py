"""Field-by-field comparison of our tables and metrics with MoneyThumb's, on export records. Counts only.

Each record's own statements and labelled transactions are the input (so this measures the table and metric
rules, not the reader or the categories). The export has no full list of debits: the unlabelled ("other")
debits of each business-day window are the part of MoneyThumb's daily cash flow not explained by the listed
transactions. Months 2026-08 and later are never opened.
"""

from __future__ import annotations

import datetime as dt
import gzip
import json
import re
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from mt.analysis import Stmt, Txn, build
from mt.export_index import FIRST_TEST_MONTH

ACCT_FIELD = re.compile(r"^.+?_(balance|true_balance|cash_flow|true_cash_flow|total_count|true_total_count|"
                        r"weekdays_with_negative_balance|weekdays_with_true_negative_balance)$")
ACCOUNT_FIELDS = ["start_date", "ending_date", "starting_balance", "ending_balance", "total_credits", "total_debits",
                  "#_credits", "#_debits", "true_credits", "#_true_credits", "non-true_credits", "#_non-true_credits",
                  "incoming_transfers_total", "#_incoming_transfers", "outgoing_transfers_total",
                  "#_outgoing_transfers", "mca_credits", "mca_debits", "#_mca's", "#_mca_loan_payments",
                  "total_nsf's", "#_nsf's", "total_overdraft_amount", "#_od's", "total_returns", "#_of_returns",
                  "net_cashflow", "days_neg", "low_days", "days_w/_returns", "avg_balance", "avg_true_balance",
                  "min_balance", "statement_month_name_and_year"]


KNOWN_FIELDS = {"combined_total_count", "combined_weekdays_with_negative_balance"}


def field_kind(field: str) -> str:
    """A report name for a table column. Column names hold the account label (e.g. '<label>_balance', or the
    bare label): only the fixed suffix, or a fixed word, is ever reported, never the label."""
    m = ACCT_FIELD.match(field)
    if m:
        return m.group(1)
    if field in KNOWN_FIELDS:
        return field
    return "other column (named after an account)"


def D(v) -> Decimal | None:
    if v is None:
        return None
    s = str(v).replace("$", "").replace(",", "").replace("%", "").strip()
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def same(a, b) -> bool:
    """Equal as numbers when both are numbers, as sets of tokens when they are lists, else as text."""
    sa, sb = "" if a is None else str(a).strip(), "" if b is None else str(b).strip()
    if sa == sb:
        return True
    da, db = D(sa), D(sb)
    if da is not None and db is not None:
        return da == db
    if "," in sa or "," in sb:
        return {x.strip() for x in sa.split(",") if x.strip()} == {x.strip() for x in sb.split(",") if x.strip()}
    return False


def _rows(d: dict, s: str) -> list[dict]:
    sec = d.get(s)
    rows = sec.get("data") if isinstance(sec, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _short(s: str) -> dt.date | None:
    try:
        return dt.datetime.strptime(s, "%b %d, %Y").date()
    except (TypeError, ValueError):
        return None


def statements_from_record(d: dict) -> list[Stmt]:
    """The record's statements with its labelled transactions; the unlisted rest of each calendar day's cash flow
    (MoneyThumb's dailycashflow) is added as one "other" transaction that day."""
    stmts: list[Stmt] = []
    for a in _rows(d, "accountslist"):
        s, e = _short(a.get("start_date")), _short(a.get("ending_date"))
        if not (s and e) or D(a.get("starting_balance")) is None or D(a.get("ending_balance")) is None:
            continue
        try:
            idx = int(str(a.get("accountidx")))
        except ValueError:
            continue
        stmts.append(Stmt(str(a.get("account")), idx, s, e, D(a.get("starting_balance")), D(a.get("ending_balance"))))
    if not stmts:
        return []
    true_ids = {r.get("id") for r in _rows(d, "truecredittrans")}
    kind_of, lender_of = {}, {}
    for sec, kind in (("xferitrans", "xfer_in"), ("mcatrans", "mca_in"), ("returnedtrans", "returned")):
        for r in _rows(d, sec):
            if (D(r.get("amount")) or 0) > 0:
                kind_of.setdefault(r.get("id"), kind)
                if sec == "mcatrans":
                    lender_of[r.get("id")] = r.get("lender") or ""

    def place(r: dict, txn: Txn) -> None:
        for s in stmts:
            if str(s.idx) == str(r.get("accountidx")) and s.start <= txn.date <= s.end:
                s.txns.append(txn)
                return

    def date(r):
        try:
            return dt.date.fromisoformat(str(r.get("date")))
        except ValueError:
            return None

    for r in _rows(d, "credittrans"):
        if date(r) is None or D(r.get("amount")) is None:
            continue
        place(r, Txn(date(r), D(r["amount"]), r.get("description") or "", kind_of.get(r.get("id"), "other"),
                     r.get("id") in true_ids, lender_of.get(r.get("id"), ""), id=str(r.get("id") or "")))
    for sec, kind in (("xferotrans", "xfer_out"), ("mcatrans", "mca_out"), ("nsftrans", "nsf"), ("overtrans", "overdraft")):
        for r in _rows(d, sec):
            a = D(r.get("amount"))
            if date(r) is None or a is None or a > 0:
                continue
            place(r, Txn(date(r), a, r.get("description") or "", kind, False, r.get("lender") or "" if sec == "mcatrans" else ""))
    # unlabelled debits: MoneyThumb's cash flow of each row window minus the listed transactions in that window
    flows = {}
    for r in _rows(d, "dailycashflow"):
        try:
            flows[dt.date.fromisoformat(str(r.get("date")))] = r
        except ValueError:
            pass
    for s in stmts:
        for i in range((s.end - s.start).days + 1):
            day = s.start + dt.timedelta(i)
            mt = D((flows.get(day) or {}).get(f"{s.label}_cash_flow"))
            if mt is not None:
                rest = mt - sum((t.amount for t in s.txns if t.date == day), Decimal(0))
                if rest:
                    s.txns.append(Txn(day, rest, "", "other"))
    return stmts


def compare_record(d: dict, c: Counter) -> None:
    stmts = statements_from_record(d)
    if not stmts:
        c[("record", "skipped (no usable statements)", False)] += 1
        return
    ours = build(stmts)
    c[("record", "compared", True)] += 1
    for sec, key in (("dailybalance", "date"), ("dailycashflow", "date"), ("monthlycashflow", "month"),
                     ("monthlynegativedays", "month")):
        theirs = {r.get(key): r for r in _rows(d, sec)}
        mine = {r.get(key): r for r in _rows(ours, sec)}
        c[(sec, "same set of rows", set(theirs) == set(mine))] += 1
        for k in theirs.keys() & mine.keys():
            for f, v in theirs[k].items():
                if f in ("DT_RowId", "date", "month"):
                    continue
                c[(sec, field_kind(f), same(v, mine[k].get(f)))] += 1
    theirs = {(r.get("account"), (r.get("lender") or "").strip().lower(), r.get("month")): r for r in _rows(d, "monthlymca")}
    mine = {(r.get("account"), (r.get("lender") or "").strip().lower(), r.get("month")): r for r in _rows(ours, "monthlymca")}
    c[("monthlymca", "same set of rows", set(theirs) == set(mine))] += 1
    for k in theirs.keys() & mine.keys():
        for f in ("deposit_dates", "deposit_total", "latest_withdrawal_amount", "withdrawal_count", "withdrawal_total",
                  "work_days"):
            c[("monthlymca", f, same(theirs[k].get(f), mine[k].get(f)))] += 1
    theirs = {(str(r.get("accountidx")), r.get("start_date")): r for r in _rows(d, "accountslist")}
    mine = {(str(r.get("accountidx")), r.get("start_date")): r for r in _rows(ours, "accountslist")}
    for k in theirs.keys() & mine.keys():
        for f in ACCOUNT_FIELDS:
            c[("accountslist", f, same(theirs[k].get(f), mine[k].get(f)))] += 1
    tm = {r[0]: r for r in (d.get("metrics") or {}).get("metricdata") or [] if isinstance(r, list) and r}
    om = {r[0]: r for r in ours["metrics"]["metricdata"]}
    for name, r in tm.items():
        if name not in om:  # only the 27 known names are ever reported
            c[("metrics", "other metric name", False)] += 1
            continue
        for pos, label in ((1, "value"), (2, "second")):
            if len(r) > pos:
                c[("metrics", f"{name} [{label}]", same(r[pos], om[name][pos]))] += 1


def run(zip_path, month: str, limit: int | None = None, progress=None) -> Counter:
    if month >= FIRST_TEST_MONTH:
        raise ValueError("test months are never opened")
    c: Counter = Counter()
    with zipfile.ZipFile(zip_path) as zf:
        names = [n for n in zf.namelist() if n.startswith(f"statementdata/statementdata_{month}")]
        for name in names:
            with zf.open(name) as raw, gzip.GzipFile(fileobj=raw) as gz:
                for n, line in enumerate(gz, start=1):
                    if limit and n > limit:
                        break
                    try:
                        d = json.loads(json.loads(line).get("data") or "null")
                    except Exception as exc:  # count by type only
                        c[("record", f"unreadable ({type(exc).__name__})", False)] += 1
                        continue
                    if not isinstance(d, dict):
                        c[("record", "no data", False)] += 1
                        continue
                    try:
                        compare_record(d, c)
                    except Exception as exc:  # count by type only: messages may hold data
                        c[("record", f"failed ({type(exc).__name__})", False)] += 1
                    if progress and n % 500 == 0:
                        progress(n)
    return c


def report(c: Counter) -> list[str]:
    out = []
    for sec in dict.fromkeys(k[0] for k in sorted(c, key=lambda k: (k[0] != "record", k[0]))):
        out.append(f"{sec}:")
        for name in sorted({k[1] for k in c if k[0] == sec}):
            a, b = c[(sec, name, True)], c[(sec, name, False)]
            if a + b:
                out.append(f"    {name}: agree {a} of {a + b} ({100 * a / (a + b):.1f}%)")
    return out
