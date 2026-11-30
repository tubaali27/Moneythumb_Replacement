"""Day and month tables, the 27 metrics and the MoneyThumb-shaped JSON (PROMPTS.md, Prompt 6).

Input: an application's statements (one per account per period) with their transactions, already labelled
(kind, true / non-true, lender). Output: the ``data`` dict of a MoneyThumb record (EXPORT_SCHEMA.md).

Rules were checked against the export by counts before building (training month, 400 records):
- dailybalance rows: business days inside any statement (bizdays.py), 100%. dailycashflow rows: every calendar
  day of the statement months, from the 1st of the earliest to the end of the latest (weekends and holidays
  included; 97.5%); a day outside every statement is .00.
- balance(d) = opening + transactions up to d; cash flow(d) = that calendar day's transactions.
- true cash flow = cash flow - that day's non-true credits (100%); true balance = balance - non-true credits so far.
- monthly cash flow = sum of the month's daily rows (100%).
- negative days per month: rows with a negative balance; lists of MM/DD/YYYY dates (94-100%).
- monthly MCA per (account, lender, month): totals and counts 100%, work days = business days of the month
  inside the statements (97.8%).
- "monthly" metrics: total / months rounded to whole dollars, second value x 12; months = calendar days of the
  whole period / 30, rounded (98.6%).
Metrics marked UNVERIFIED have no rule that agrees well yet; the comparison command reports them on their own.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from mt.bizdays import business_days
from mt.fake_export import (ACCOUNTSLIST_FIELDS, SECTION_ORDER, TRANS_SECTIONS, _table, fmt_amount, fmt_display,
                            fmt_iso, fmt_month, fmt_short)

ZERO = Decimal(0)
LOW_BALANCE = Decimal("100")  # low day: a balance row below this (export: 96.1%)
UNVERIFIED_METRICS = {"Debt Service Coverage Ratio", "True Balance", "Total True Expenses", "Total True Profit",
                      "Average Monthly Credit Card Revenue", "Average Monthly Factoring Revenue"}
METRIC_ORDER = [
    "Revenue", "True Revenue", "Expenses", "Profit", "Balance/Days Negative", "Non-True Revenue", "Low Days",
    "True Balance", "Days with Returns", "MCA Withhold Percent", "Combined Days Negative",
    "Average Monthly Net Revenue", "Average Monthly Factoring Revenue", "Minimum Monthly True Revenue",
    "Average Monthly Credit Card Revenue", "Total Debt Withdrawals", "DTI Percent", "Total True Expenses",
    "Total True Profit", "Debt Service Coverage Ratio", "Total Expenses", "Total Revenue",
    "Average Monthly Deposit Count", "Months Since Last Negative Balance", "Average Daily Cash Flow",
    "Total Days Parsed", "Average True Revenue (Recent)",
]


@dataclass
class Txn:
    date: dt.date
    amount: Decimal  # signed: credit > 0, debit < 0
    description: str = ""
    kind: str = "other"  # credits: other, xfer_in, mca_in, returned; debits: other, xfer_out, mca_out, nsf, overdraft
    true: bool = False  # credits only
    lender: str = ""
    memo: str = ""
    type: str = ""
    number: str = ""
    id: str = ""


@dataclass
class Stmt:
    label: str  # account label, e.g. xxxx1234
    idx: int  # account index
    start: dt.date
    end: dt.date
    opening: Decimal
    closing: Decimal
    txns: list[Txn] = field(default_factory=list)

    @property
    def credits(self) -> list[Txn]:
        return [t for t in self.txns if t.amount > 0]

    @property
    def debits(self) -> list[Txn]:
        return [t for t in self.txns if t.amount <= 0]


def R(x: Decimal) -> Decimal:
    return x.quantize(Decimal(1), ROUND_HALF_UP)


def statement_month(s: Stmt) -> tuple[int, int]:
    """The calendar month holding most of the statement's days (ties: the later month)."""
    days = defaultdict(int)
    for i in range((s.end - s.start).days + 1):
        d = s.start + dt.timedelta(i)
        days[(d.year, d.month)] += 1
    return max(days, key=lambda k: (days[k], k))


# ------------------------------------------------------------------------------------------------- daily


@dataclass
class Day:
    balance: Decimal
    true_balance: Decimal
    cash_flow: Decimal
    true_cash_flow: Decimal


def daily(stmts: list[Stmt]) -> tuple[list[dt.date], dict[str, dict[dt.date, Day]], dict[str, dict[dt.date, Day]]]:
    """(balance row dates, label -> business day -> Day, label -> calendar day -> Day with that day's flows).
    Balance rows: business days inside any statement. Flow days: every calendar day inside the account's
    statements."""
    rows: set[dt.date] = set()
    per: dict[str, dict[dt.date, Day]] = defaultdict(dict)
    flows: dict[str, dict[dt.date, Day]] = defaultdict(dict)
    by_acct: dict[str, list[Stmt]] = defaultdict(list)
    for s in stmts:
        by_acct[s.label].append(s)
    for label, sts in by_acct.items():
        untrue_so_far = ZERO
        for s in sorted(sts, key=lambda s: s.start):
            days = business_days(s.start, s.end)
            rows.update(days)
            by_day: dict[dt.date, list[Txn]] = defaultdict(list)
            for t in s.txns:
                by_day[t.date].append(t)
            run_bal, run_untrue = s.opening, untrue_so_far
            for i_ in range((s.end - s.start).days + 1):
                day = s.start + dt.timedelta(i_)
                cf = sum((t.amount for t in by_day[day]), ZERO)
                un = sum((t.amount for t in by_day[day] if t.amount > 0 and not t.true), ZERO)
                run_bal += cf
                run_untrue += un
                flows[label][day] = Day(run_bal, run_bal - run_untrue, cf, cf - un)
            txns = sorted(s.txns, key=lambda t: t.date)
            i = 0
            bal = s.opening
            for d in days:
                cf = untrue = ZERO
                while i < len(txns) and txns[i].date <= d:
                    t = txns[i]
                    if t.date >= s.start:
                        cf += t.amount
                        if t.amount > 0 and not t.true:
                            untrue += t.amount
                    i += 1
                bal += cf
                untrue_so_far += untrue
                per[label][d] = Day(bal, bal - untrue_so_far, cf, cf - untrue)
    return sorted(rows), per, flows


def cash_flow_days(stmts: list[Stmt]) -> list[dt.date]:
    """Daily cash flow rows: every calendar day from the 1st of the earliest statement month to the last day of
    the latest one (export, June 2026: 950 of 974 records; the statement period itself: 707)."""
    months = [statement_month(s) for s in stmts]
    first = dt.date(*min(months), 1)
    y, m = max(months)
    last = dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(1)
    return [first + dt.timedelta(i) for i in range((last - first).days + 1)]


# ------------------------------------------------------------------------------------------------- build


def _cell(day: Day | None, attr: str) -> str:
    return "" if day is None else fmt_amount(getattr(day, attr))


def build(stmts: list[Stmt]) -> dict:
    """The ``data`` dict of a MoneyThumb record for these statements."""
    stmts = sorted(stmts, key=lambda s: (s.idx, s.start))
    labels = list(dict.fromkeys(s.label for s in stmts))
    dates, per, flows = daily(stmts)
    data: dict = {}

    # --- transaction sections
    all_txns = [(s, t) for s in stmts for t in s.txns]
    picks = {
        "credittrans": lambda t: t.amount > 0,
        "truecredittrans": lambda t: t.amount > 0 and t.true,
        "untruecredittrans": lambda t: t.amount > 0 and not t.true,
        "xferitrans": lambda t: t.amount > 0 and t.kind == "xfer_in",
        "xferotrans": lambda t: t.amount <= 0 and t.kind == "xfer_out",
        "mcatrans": lambda t: t.kind in ("mca_in", "mca_out"),
        "nsftrans": lambda t: t.kind == "nsf",
        "overtrans": lambda t: t.kind == "overdraft",
        "returnedtrans": lambda t: t.amount > 0 and t.kind == "returned",
        "reptrans": lambda t: False,  # not built (recurring payments)
    }
    for section, pick in picks.items():
        chosen = sorted(((s, t) for s, t in all_txns if pick(t)), key=lambda st: (st[1].date, st[0].idx))
        rows = []
        for n, (s, t) in enumerate(chosen, start=1):
            r = {"DT_RowId": f"row_{n}", "accountidx": str(s.idx), "amount": fmt_amount(t.amount),
                 "date": fmt_iso(t.date), "description": t.description, "id": t.id, "memo": t.memo,
                 "number": t.number, "type": t.type or ("credit" if t.amount > 0 else "debit")}
            if section in ("xferitrans", "xferotrans"):
                r["matches"] = ""
            if section == "mcatrans":
                r["lender"] = t.lender
            rows.append(r)
        data[section] = _table(TRANS_SECTIONS[section], rows, fmt_display(sum((t.amount for _, t in chosen), ZERO)))

    # --- daily tables
    db_rows, dc_rows = [], []
    for n, d in enumerate(dates, start=1):
        b = {"date": fmt_iso(d), "DT_RowId": f"row_{n}"}
        for lab in labels:
            day = per[lab].get(d)
            b[f"{lab}_balance"] = _cell(day, "balance")
            b[f"{lab}_true_balance"] = _cell(day, "true_balance")
        db_rows.append(b)
    cal = cash_flow_days(stmts)
    in_any = {d for lab in labels for d in flows[lab]}
    for n, d in enumerate(cal, start=1):
        c = {"date": fmt_iso(d), "DT_RowId": f"row_{n}"}
        for lab in labels:
            day = flows[lab].get(d)
            outside = d not in in_any  # a day outside every statement: .00 (export)
            c[f"{lab}_cash_flow"] = fmt_amount(ZERO) if outside else _cell(day, "cash_flow")
            c[f"{lab}_true_cash_flow"] = fmt_amount(ZERO) if outside else _cell(day, "true_cash_flow")
        dc_rows.append(c)
    wide = lambda suffixes: ["date", "DT_RowId"] + [f"{lab}_{s}" for lab in labels for s in suffixes]
    data["dailybalance"] = _table(wide(["balance", "true_balance"]), db_rows, "")
    data["dailycashflow"] = _table(wide(["cash_flow", "true_cash_flow"]), dc_rows, "")

    # --- monthly tables
    months = list(dict.fromkeys((d.year, d.month) for d in dates))  # months of balance rows (99% vs 85% by calendar)
    in_month = {m: [d for d in dates if (d.year, d.month) == m] for m in months}
    first, last = min(s.start for s in stmts), max(s.end for s in stmts)
    span = [first + dt.timedelta(i) for i in range((last - first).days + 1)]  # monthly sums: the statements' own days
    cal_month = {m: [d for d in span if (d.year, d.month) == m] for m in months}
    mc_rows, neg_rows = [], []
    for n, m in enumerate(months, start=1):
        name = fmt_month(*m)
        r = {"DT_RowId": f"row_{n}", "month": name}  # month only: no "date" key (as the export)
        g = {"month": name, "DT_RowId": f"row_{n}"}
        combined = [d for d in in_month[m] if sum((per[lab][d].balance for lab in labels if d in per[lab]), ZERO) < 0]
        g["combined_total_count"] = str(len(combined))
        g["combined_weekdays_with_negative_balance"] = ", ".join(f"{d:%m/%d/%Y}" for d in combined)
        for lab in labels:
            ds = [d for d in in_month[m] if d in per[lab]]
            fs = [d for d in cal_month[m] if d in flows[lab]]
            r[f"{lab}_cash_flow"] = fmt_amount(sum((flows[lab][d].cash_flow for d in fs), ZERO)) if fs else ""
            r[f"{lab}_true_cash_flow"] = fmt_amount(sum((flows[lab][d].true_cash_flow for d in fs), ZERO)) if fs else ""
            neg = [d for d in ds if per[lab][d].balance < 0]
            tneg = [d for d in ds if per[lab][d].true_balance < 0]
            g[f"{lab}_total_count"] = str(len(neg)) if ds else ""
            g[f"{lab}_true_total_count"] = str(len(tneg)) if ds else ""
            g[f"{lab}_weekdays_with_negative_balance"] = ", ".join(f"{d:%m/%d/%Y}" for d in neg)
            g[f"{lab}_weekdays_with_true_negative_balance"] = ", ".join(f"{d:%m/%d/%Y}" for d in tneg)
        mc_rows.append(r)
        neg_rows.append(g)
    flow_cols = wide(["cash_flow", "true_cash_flow"])[2:]
    data["monthlycashflow"] = _table(["date", "DT_RowId", "month"] + flow_cols, mc_rows, "", ["month"] + flow_cols)
    data["monthlynegativedays"] = _table(
        ["month", "DT_RowId", "combined_total_count", "combined_weekdays_with_negative_balance"]
        + [f"{lab}_{s}" for lab in labels for s in ("total_count", "true_total_count",
                                                     "weekdays_with_negative_balance",
                                                     "weekdays_with_true_negative_balance")], neg_rows, "")

    # --- monthly MCA, per (account, lender, month)
    groups: dict = defaultdict(list)
    for s, t in all_txns:
        if t.kind in ("mca_in", "mca_out"):
            groups[(s.label, t.lender, (t.date.year, t.date.month))].append(t)
    mca_rows = []
    for n, ((lab, lender, m), ts) in enumerate(sorted(groups.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1])), 1):
        w = sorted((t for t in ts if t.amount <= 0), key=lambda t: t.date)
        dep = sorted((t for t in ts if t.amount > 0), key=lambda t: t.date)
        work = [d for d in dates if (d.year, d.month) == m and d in per[lab]]
        mca_rows.append({
            "DT_RowId": f"row_{n}", "account": lab, "lender": lender, "month": fmt_month(*m),
            "deposit_dates": ", ".join(fmt_iso(t.date) for t in dep),  # YYYY-MM-DD (export: 98.9%)
            "deposit_total": fmt_amount(sum((t.amount for t in dep), ZERO)),
            "withdrawal_total": fmt_amount(sum((t.amount for t in w), ZERO)),
            "withdrawal_count": str(len(w)),
            "latest_withdrawal_amount": fmt_amount(w[-1].amount) if w else "",
            "work_days": str(len(work)),
        })
    data["monthlymca"] = _table(["DT_RowId", "account", "deposit_dates", "deposit_total", "latest_withdrawal_amount",
                                 "lender", "month", "withdrawal_count", "withdrawal_total", "work_days"], mca_rows, "")

    # --- accountslist (one row per statement) and metrics
    acct_rows = [_account_row(s, per[s.label], n) for n, s in enumerate(stmts, start=1)]
    data["accountslist"] = _table(ACCOUNTSLIST_FIELDS, acct_rows, "")
    data["metrics"] = {"metricdata": metrics(stmts, dates, per, labels, flows)}
    for section in ("largetrans", "monthlyrecovery", "thumbprints"):
        data[section] = _table([], [], "")
    data["_metadata"] = {"someTransactionsExcludedDueToValidationFailures": False, "missingBalanceData": False,
                         "numFileConversionsInProgress": 0, "warnings": []}
    return {k: data[k] for k in SECTION_ORDER if k in data}


def mca_lenders(s: Stmt) -> int:
    """#_mca's: the different lenders with any MCA row (funding or payment) in the statement (export, June 2026:
    4271 of 4273 account rows; MCA fundings counted: 3079)."""
    return len({t.lender.strip().lower() for t in s.txns if t.kind in ("mca_in", "mca_out")})


def _account_row(s: Stmt, days: dict[dt.date, Day], n: int) -> dict:
    cr, dr = s.credits, s.debits
    total = lambda ts: sum((t.amount for t in ts), ZERO)
    kind = lambda ts, k: [t for t in ts if t.kind == k]
    inside = [days[d] for d in sorted(days) if s.start <= d <= s.end]
    true_cr = [t for t in cr if t.true]
    y, m = statement_month(s)
    row = {f: "" for f in ACCOUNTSLIST_FIELDS}
    row.update({
        "DT_RowId": f"row_{n}", "account": s.label, "accountidx": str(s.idx),
        "start_date": fmt_short(s.start), "ending_date": fmt_short(s.end),
        "starting_balance": fmt_amount(s.opening), "ending_balance": fmt_amount(s.closing),
        "total_credits": fmt_amount(total(cr)), "total_debits": fmt_amount(-total(dr)),
        "#_credits": str(len(cr)), "#_debits": str(len(dr)),
        "true_credits": fmt_amount(total(true_cr)), "#_true_credits": str(len(true_cr)),
        "non-true_credits": fmt_amount(total(cr) - total(true_cr)), "#_non-true_credits": str(len(cr) - len(true_cr)),
        "incoming_transfers_total": fmt_amount(total(kind(cr, "xfer_in"))),
        "#_incoming_transfers": str(len(kind(cr, "xfer_in"))),
        "outgoing_transfers_total": fmt_amount(total(kind(dr, "xfer_out"))),
        "#_outgoing_transfers": str(len(kind(dr, "xfer_out"))),
        "mca_credits": fmt_amount(total(kind(cr, "mca_in"))), "#_mca's": str(mca_lenders(s)),
        "mca_debits": fmt_amount(total(kind(dr, "mca_out"))),
        "total_mca_loan_payments": fmt_amount(total(kind(dr, "mca_out"))),
        "#_mca_loan_payments": str(len(kind(dr, "mca_out"))),
        "total_nsf's": fmt_amount(total(kind(dr, "nsf"))), "#_nsf's": str(len(kind(dr, "nsf"))),
        "total_overdraft_amount": fmt_amount(total(kind(dr, "overdraft"))), "#_od's": str(len(kind(dr, "overdraft"))),
        "total_returns": fmt_amount(total(kind(cr, "returned"))), "#_of_returns": str(len(kind(cr, "returned"))),
        "net_cashflow": fmt_amount(total(cr) + total(dr)),
        "days_neg": str(sum(1 for x in inside if x.balance < 0)),
        "low_days": str(sum(1 for x in inside if x.balance < LOW_BALANCE)),
        "days_w/_returns": str(len({t.date for t in kind(cr, "returned")})),
        "avg_balance": fmt_amount(sum((x.balance for x in inside), ZERO) / len(inside)) if inside else "",
        "avg_true_balance": fmt_amount(sum((x.true_balance for x in inside), ZERO) / len(inside)) if inside else "",
        "min_balance": fmt_amount(min(x.balance for x in inside)) if inside else "",
        "statement_month": str(m), "statement_year": str(y), "statement_month_name_and_year": fmt_month(y, m),
    })
    return row


def month_count(stmts: list[Stmt]) -> int:
    """Months for the "monthly" metrics: calendar days from the first statement start to the last statement end,
    / 30, rounded (export: 98.6% of records; distinct statement months gave 90%)."""
    if not stmts:
        return 1
    days = (max(s.end for s in stmts) - min(s.start for s in stmts)).days + 1
    return max(1, int(R(Decimal(days) / 30)))


def metrics(stmts: list[Stmt], dates: list[dt.date], per: dict, labels: list[str], flows: dict) -> list[list]:
    cr = [t for s in stmts for t in s.credits]
    dr = [t for s in stmts for t in s.debits]
    total = lambda ts: sum((t.amount for t in ts), ZERO)
    rev, true_rev = total(cr), total(t for t in cr if t.true)
    nontrue, exp = rev - true_rev, -total(dr)
    mca_debits = -total(t for t in dr if t.kind == "mca_out")
    xfer_out = -total(t for t in dr if t.kind == "xfer_out")
    month_of = {id(s): statement_month(s) for s in stmts}
    n = month_count(stmts)
    avg = lambda x: R(x / n)
    out: dict[str, list] = {}

    def put(name, value, second=None):
        out[name] = [name, value, second]

    put("Revenue", fmt_amount(avg(rev)), fmt_amount(avg(rev) * 12))
    put("True Revenue", fmt_amount(avg(true_rev)), fmt_amount(avg(true_rev) * 12))
    put("Non-True Revenue", fmt_amount(avg(nontrue)), fmt_amount(avg(nontrue) * 12))
    put("Expenses", fmt_amount(avg(exp)), fmt_amount(avg(exp) * 12))
    profit = avg(rev) - avg(exp)
    put("Profit", fmt_amount(profit), fmt_amount(profit * 12))
    put("Total Revenue", fmt_amount(rev - exp))
    put("Total Expenses", fmt_amount(exp))
    true_exp = exp - xfer_out  # UNVERIFIED
    put("Total True Expenses", fmt_amount(true_exp))
    put("Total True Profit", fmt_amount(true_rev - true_exp))  # UNVERIFIED
    net = (avg(true_rev) / 2).quantize(Decimal("0.01"), ROUND_HALF_UP)  # half of True Revenue (export: 100%)
    put("Average Monthly Net Revenue", fmt_amount(net), fmt_amount(net * 12))
    per_month = defaultdict(lambda: ZERO)
    for s in stmts:
        per_month[month_of[id(s)]] += total(t for t in s.credits if t.true)
    put("Minimum Monthly True Revenue", fmt_amount(min(per_month.values())) if per_month else fmt_amount(ZERO))
    put("Average True Revenue (Recent)", fmt_amount(true_rev / n))  # in cents, not rounded to dollars (85%)
    put("Average Monthly Factoring Revenue", fmt_amount(ZERO), "0%" if true_rev else "")  # no factoring category yet
    put("Average Monthly Credit Card Revenue", fmt_amount(ZERO), "0%" if true_rev else "")  # no card category yet
    put("Average Monthly Deposit Count", str(R(Decimal(len(cr)) / n)))

    summed = [sum((per[lab][d].balance for lab in labels if d in per[lab]), ZERO) for d in dates]
    tsummed = [sum((per[lab][d].true_balance for lab in labels if d in per[lab]), ZERO) for d in dates]
    days_neg = sum(1 for lab in labels for d in per[lab] if per[lab][d].balance < 0)
    put("Balance/Days Negative", fmt_amount(sum(summed, ZERO) / len(summed)) if summed else fmt_amount(ZERO), str(days_neg))
    put("True Balance", fmt_amount(sum(tsummed, ZERO) / len(tsummed)) if tsummed else fmt_amount(ZERO))
    put("Combined Days Negative", str(sum(1 for b in summed if b < 0)))
    low = sum(1 for lab in labels for d in per[lab] if per[lab][d].balance < LOW_BALANCE)
    put("Low Days", None, str(low))
    put("Days with Returns", None, str(sum(len({t.date for t in s.credits if t.kind == "returned"}) for s in stmts)))
    put("MCA Withhold Percent", None, f"{R(mca_debits * 100 / true_rev)}%" if true_rev else "")
    put("Total Debt Withdrawals", fmt_amount(mca_debits))
    # debt / monthly Revenue, the fraction cut (export, records whose debt is the MCA debits: 717 of 722)
    put("DTI Percent", f"{(mca_debits * 100 / avg(rev)).quantize(Decimal(1), ROUND_DOWN)}%" if avg(rev) else "0%")
    dscr = (true_rev / mca_debits).quantize(Decimal("0.01"), ROUND_HALF_UP) if mca_debits else ZERO  # UNVERIFIED
    put("Debt Service Coverage Ratio", fmt_amount(dscr))
    neg_days = [d for d, b in zip(dates, summed) if b < 0]
    any_neg = [d for d in dates if any(d in per[lab] and per[lab][d].balance < 0 for lab in labels)]
    if any_neg and dates:
        last, ln = dates[-1], max(any_neg)
        # days from the last negative day to the last row / 30, rounded (export, June 2026: 908 of 974;
        # calendar months: 784)
        put("Months Since Last Negative Balance", str(R(Decimal((last - ln).days) / 30)))
    else:
        put("Months Since Last Negative Balance", "0")
    put("Average Daily Cash Flow", fmt_amount((rev - exp) / len(dates)) if dates else fmt_amount(ZERO))  # per balance row (92%)
    span = (max(s.end for s in stmts) - min(s.start for s in stmts)).days + 1 if stmts else 0
    put("Total Days Parsed", str(span))
    del neg_days
    return [out[name] for name in METRIC_ORDER]
