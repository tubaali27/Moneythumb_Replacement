"""Build a small, made-up MoneyThumb export zip that follows docs/EXPORT_SCHEMA.md.

Everything here is invented: account labels (``xxxx1234``...), descriptions, lenders, owners, amounts and ids
come from a seeded random generator. Nothing is copied from the real export. Tests build the zip in
``tmp_path`` each time; no fixture file is committed.

What follows the schema exactly:
- zip members ``statementdata/MANIFEST.tsv``, ``statementdata/statementdata_YYYY-MM.jsonl.gz`` and a last
  part month ``statementdata/statementdata_YYYY-MM_upto_YYYY-MM-DD.jsonl.gz``;
- MANIFEST.tsv: no header, one line per monthly member, 4 tab-separated columns
  (month, record count, byte size, sha256);
- one JSON record per line with the 9 top-level keys; ``data`` is JSON stored as a string, and
  ``application_id`` comes after ``data`` on the line;
- ``data`` has the 21 sections, each table with ``columns``, ``data``, ``labels``, ``total``;
- numbers as plain decimal strings (no ``$``, no commas, leading zero dropped, debits negative),
  counts as integer strings, percentages ``"12%"`` or ``""``;
- dates: ISO in transaction and daily sections, ``Jun 1, 2026`` in accountslist, ``June 2026`` in monthly ones;
- ``accountslist`` has the 110 row fields, 109 visible columns.

Not stated in the schema, so chosen here (see ``UNVERIFIED``): the byte size and sha256 in MANIFEST.tsv are of
the ``.jsonl.gz`` member as stored; zero is written ``.00``; ``total_debits`` is positive (so
opening + credits - debits = closing); the types of ``error``, ``id``, ``appid``; values of free-text
accountslist fields; the exact key order on the line apart from ``application_id`` after ``data``.

The made-up data is internally consistent: every statement balances, statements of one account chain
(each opening = previous closing), and daily balances follow the transactions. It is a format fixture,
not an answer key for MoneyThumb's rules (metrics and category totals are only roughly computed).
"""

from __future__ import annotations

import calendar
import datetime as dt
import gzip
import hashlib
import io
import json
import random
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

UNVERIFIED = (
    "manifest byte size / sha256 are of the stored .jsonl.gz member",
    "zero amount is written '.00'",
    "accountslist total_debits is positive",
    "types of error, error_message, id, appid, appnumber, owner",
    "values of free-text accountslist fields and transaction 'type'",
    "top-level key order except application_id after data",
)

ROOT = "statementdata/"
CENTS = Decimal("0.01")

MONTH_NAMES = list(calendar.month_name)[1:]  # English names, not locale dependent
MONTH_ABBR = [m[:3] for m in MONTH_NAMES]

TOP_LEVEL_KEYS = ["_id", "appid", "application_id", "appnumber", "data", "error", "error_message", "id", "owner"]

TRANS_FIELDS = ["DT_RowId", "accountidx", "amount", "date", "description", "id", "memo", "number", "type"]
TRANS_SECTIONS = {
    "credittrans": TRANS_FIELDS,
    "truecredittrans": TRANS_FIELDS,
    "untruecredittrans": TRANS_FIELDS,
    "nsftrans": TRANS_FIELDS,
    "overtrans": TRANS_FIELDS,
    "reptrans": TRANS_FIELDS,
    "returnedtrans": TRANS_FIELDS,
    "xferitrans": TRANS_FIELDS + ["matches"],
    "xferotrans": TRANS_FIELDS + ["matches"],
    "mcatrans": TRANS_FIELDS + ["lender"],
}
LARGETRANS_FIELDS = ["DT_RowId", "account", "amount", "checkNumber", "date", "description", "memo", "type"]
MONTHLYMCA_FIELDS = [
    "DT_RowId", "account", "deposit_dates", "deposit_total", "latest_withdrawal_amount", "lender", "month",
    "withdrawal_count", "withdrawal_total", "work_days",
]
MONTHLYRECOVERY_FIELDS = [
    "DT_RowId", "account", "company", "deposit_dates", "deposit_total", "month", "withdrawal_count",
    "withdrawal_total", "work_days",
]
THUMBPRINT_FIELDS = ["DT_RowId", "account", "contributing_factors", "end_date", "thumbprint_score"]
METADATA_KEYS = [
    "missingBalanceData", "numFileConversionsInProgress", "someTransactionsExcludedDueToValidationFailures",
    "warnings",
]

ACCOUNTSLIST_FIELDS = [
    "#_atm_withdrawals", "#_construction_debits", "#_credits", "#_debits", "#_debt_collector", "#_factoring",
    "#_healthcare_claims", "#_incoming_transfers", "#_insurance", "#_investments", "#_mca's",
    "#_mca_loan_payments", "#_mobile_payment_debit", "#_mobile_payments", "#_nefarious_transactions",
    "#_nefarious_withdrawals", "#_non-true_credits", "#_non-true_debits", "#_nondescript_revenue_transactions",
    "#_nsf's", "#_od's", "#_of_mca_positions", "#_of_other_debits", "#_of_returns", "#_other_credits",
    "#_other_financing_transactions", "#_outgoing_transfers", "#_payment_processor_transactions", "#_payroll",
    "#_stops", "#_tolls", "#_transfers", "#_true_credits", "#_true_debits", "DT_RowId", "account",
    "account_owner", "accountidx", "avg_balance", "avg_true_balance", "balance_match", "bank_address",
    "bank_city", "bank_name", "bank_state", "bank_zipcode", "days_neg", "days_w/_returns", "ending_balance",
    "ending_date", "factoring_total", "fdic_bank_name", "file_previously_seen", "fraud_score",
    "healthcare_claims_total", "incoming_transfers_total", "investments_total", "low_days", "mca_credits",
    "mca_credits_net_returns", "mca_debits", "mca_deposit_dates", "mca_withhold_percent", "mcas_with_deposits",
    "min_balance", "mobile_payments_total", "month_gap", "nefarious_transactions_total", "net_cashflow",
    "non-true_credits", "non-true_debits", "number_of_non-mca_loan_transactions", "other_credits",
    "other_financing_transactions_total", "outgoing_transfers_total", "payroll_total", "reconciled",
    "recovery_credits", "recovery_debits", "start_date", "starting_balance", "statement_id", "statement_month",
    "statement_month_#", "statement_month_#_and_name", "statement_month_name_and_year", "statement_year",
    "thumbprint_score", "tolls_total", "total_atm_withdrawals", "total_construction_debits", "total_credits",
    "total_debits", "total_debt_collector", "total_insurance", "total_mca_loan_payments",
    "total_mobile_payment_debit", "total_nefarious_withdrawal", "total_non-mca_loans", "total_nondescript_revenue",
    "total_nsf's", "total_other_debits", "total_overdraft_amount", "total_payment_processor_transactions",
    "total_returns", "transfers_total", "true_credits", "true_debits", "true_expenses", "true_profit",
]
# Kinds of accountslist fields (for formats). Everything not listed here is money.
ACCOUNTSLIST_COUNT_FIELDS = {f for f in ACCOUNTSLIST_FIELDS if f.startswith("#_")} | {
    "accountidx", "days_neg", "days_w/_returns", "low_days", "month_gap", "number_of_non-mca_loan_transactions",
    "mcas_with_deposits", "statement_month_#", "statement_year",
}
ACCOUNTSLIST_TEXT_FIELDS = {
    "DT_RowId", "account", "account_owner", "bank_address", "bank_city", "bank_name", "bank_state",
    "bank_zipcode", "fdic_bank_name", "balance_match", "reconciled", "file_previously_seen", "fraud_score",
    "thumbprint_score", "statement_id", "statement_month", "statement_month_#_and_name",
    "statement_month_name_and_year", "mca_deposit_dates",
}
ACCOUNTSLIST_DATE_FIELDS = {"start_date", "ending_date"}
ACCOUNTSLIST_PERCENT_FIELDS = {"mca_withhold_percent"}
ACCOUNTSLIST_MONEY_FIELDS = [
    f for f in ACCOUNTSLIST_FIELDS
    if f not in ACCOUNTSLIST_COUNT_FIELDS | ACCOUNTSLIST_TEXT_FIELDS | ACCOUNTSLIST_DATE_FIELDS
    | ACCOUNTSLIST_PERCENT_FIELDS
]

METRIC_NAMES = [
    "Revenue", "True Revenue", "Non-True Revenue", "Expenses", "Profit", "Total Revenue", "Total Expenses",
    "Total True Expenses", "Total True Profit", "Average Monthly Net Revenue", "Minimum Monthly True Revenue",
    "Average True Revenue (Recent)", "Average Monthly Factoring Revenue", "Average Monthly Credit Card Revenue",
    "Average Monthly Deposit Count",
    "Balance/Days Negative", "Combined Days Negative", "Low Days", "True Balance",
    "Months Since Last Negative Balance", "Average Daily Cash Flow", "Days with Returns", "Total Days Parsed",
    "MCA Withhold Percent", "Total Debt Withdrawals", "DTI Percent", "Debt Service Coverage Ratio",
]

SECTION_ORDER = [
    "metrics", "accountslist", "credittrans", "truecredittrans", "untruecredittrans", "xferitrans", "xferotrans",
    "mcatrans", "nsftrans", "overtrans", "returnedtrans", "reptrans", "largetrans", "dailybalance",
    "dailycashflow", "monthlycashflow", "monthlynegativedays", "monthlymca", "monthlyrecovery", "thumbprints",
    "_metadata",
]

# Made-up words only. No real bank, lender or merchant names.
ACCOUNT_LABELS = ["xxxx1234", "xxxx5678", "xxxx2468"]
REVENUE_DESCRIPTIONS = ["CARD SETTLEMENT BATCH", "MOBILE CHECK DEPOSIT", "COUNTER DEPOSIT", "ACH CREDIT CUSTOMER"]
EXPENSE_DESCRIPTIONS = ["CARD PURCHASE SUPPLIES", "ACH DEBIT UTILITY", "CHECK PAID", "ONLINE PAYMENT VENDOR"]
LENDERS = ["Fakelender One", "Fakelender Two"]
LARGE = Decimal("2500.00")


# ---------------------------------------------------------------- formats


def fmt_amount(value: Decimal) -> str:
    """Plain decimal string: no $, no commas, leading zero dropped (``.45``, ``-.45``)."""
    s = f"{value.quantize(CENTS):f}"
    if s.startswith("0."):
        s = s[1:]
    elif s.startswith("-0."):
        s = "-" + s[2:]
    return s


def fmt_display(value: Decimal) -> str:
    """Display style used by section totals: ``$1,234.00`` / ``-$1,234.00``."""
    v = value.quantize(CENTS)
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.2f}"


def fmt_iso(d: dt.date) -> str:
    return d.isoformat()


def fmt_short(d: dt.date) -> str:
    """``Jun 1, 2026``: 3-letter month, no leading zero on the day."""
    return f"{MONTH_ABBR[d.month - 1]} {d.day}, {d.year}"


def fmt_month(year: int, month: int) -> str:
    """``June 2026``."""
    return f"{MONTH_NAMES[month - 1]} {year}"


# ---------------------------------------------------------------- model


@dataclass
class Txn:
    account: int  # account index
    date: dt.date
    amount: Decimal  # signed: credit > 0, debit < 0
    description: str
    kind: str  # revenue, xfer_in, mca_in, expense, xfer_out, mca_out, nsf, overdraft, returned
    lender: str = ""
    id: int = 0

    @property
    def is_credit(self) -> bool:
        return self.amount > 0

    @property
    def is_true_credit(self) -> bool:
        return self.kind == "revenue"


@dataclass
class Statement:
    account: int
    year: int
    month: int
    opening: Decimal
    txns: list[Txn] = field(default_factory=list)

    @property
    def start(self) -> dt.date:
        return dt.date(self.year, self.month, 1)

    @property
    def end(self) -> dt.date:
        return dt.date(self.year, self.month, calendar.monthrange(self.year, self.month)[1])

    @property
    def credits(self) -> Decimal:
        return sum((t.amount for t in self.txns if t.is_credit), Decimal(0))

    @property
    def debits(self) -> Decimal:  # positive
        return -sum((t.amount for t in self.txns if not t.is_credit), Decimal(0))

    @property
    def closing(self) -> Decimal:
        return self.opening + self.credits - self.debits


def _add_months(year: int, month: int, n: int) -> tuple[int, int]:
    k = year * 12 + (month - 1) + n
    return k // 12, k % 12 + 1


def _money(rng: random.Random, low: int, high: int) -> Decimal:
    """Random amount between low and high dollars, in cents."""
    return Decimal(rng.randint(low * 100, high * 100)) / 100


def _days(year: int, month: int) -> list[dt.date]:
    return [dt.date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)]


def _make_statement(rng: random.Random, account: int, year: int, month: int, opening: Decimal,
                    with_mca_funding: bool, lender: str) -> Statement:
    st = Statement(account, year, month, opening)
    days = _days(year, month)
    weekdays = [d for d in days if d.weekday() < 5]
    add = st.txns.append
    for _ in range(rng.randint(4, 6)):
        add(Txn(account, rng.choice(weekdays), _money(rng, 150, 4000), rng.choice(REVENUE_DESCRIPTIONS), "revenue"))
    add(Txn(account, rng.choice(days), _money(rng, 200, 1500), "ONLINE TRANSFER FROM SAVINGS", "xfer_in"))
    if with_mca_funding:
        add(Txn(account, weekdays[0], _money(rng, 5000, 9000), f"{lender.upper()} FUNDING", "mca_in", lender))
    for d in weekdays[::5]:  # weekly payment
        add(Txn(account, d, -Decimal("245.50"), f"{lender.upper()} DAILY ACH", "mca_out", lender))
    for _ in range(rng.randint(5, 8)):
        add(Txn(account, rng.choice(days), -_money(rng, 20, 3000), rng.choice(EXPENSE_DESCRIPTIONS), "expense"))
    add(Txn(account, rng.choice(days), -_money(rng, 100, 900), "ONLINE TRANSFER TO SAVINGS", "xfer_out"))
    if rng.random() < 0.5:
        add(Txn(account, rng.choice(weekdays), -Decimal("35.00"), "NSF FEE", "nsf"))
    if rng.random() < 0.3:
        add(Txn(account, rng.choice(weekdays), -Decimal("36.00"), "OVERDRAFT FEE", "overdraft"))
    if rng.random() < 0.3:
        # as in the real export: a returned item is a credit (back into the account), counted as non-true
        add(Txn(account, rng.choice(weekdays), _money(rng, 50, 400), "RETURNED ITEM CREDIT", "returned"))
    add(Txn(account, rng.choice(days), Decimal("0.45"), "INTEREST PAID", "revenue"))  # exercises ".45"
    st.txns.sort(key=lambda t: t.date)
    return st


# ---------------------------------------------------------------- sections


def _label(name: str) -> str:
    return name.replace("_", " ").strip().title()


def _table(fields: list[str], rows: list[dict], total: str, visible: list[str] | None = None) -> dict:
    visible = visible if visible is not None else [f for f in fields if f != "DT_RowId"]
    return {
        "columns": [{"data": f, "name": f} for f in visible],
        "data": rows,
        "labels": [{"label": _label(f), "name": f} for f in visible],
        "total": total,
    }


def _empty_data() -> dict:
    """All 21 sections present, no rows (an application with no accounts)."""
    data: dict = {"metrics": {"metricdata": [[n, ".00", ""] for n in METRIC_NAMES]}}
    for name in SECTION_ORDER[1:-1]:
        fields = {
            **TRANS_SECTIONS, "largetrans": LARGETRANS_FIELDS, "monthlymca": MONTHLYMCA_FIELDS,
            "monthlyrecovery": MONTHLYRECOVERY_FIELDS, "thumbprints": THUMBPRINT_FIELDS,
            "accountslist": ACCOUNTSLIST_FIELDS,
        }.get(name, ["DT_RowId", "month" if name.startswith("monthly") else "date"])
        total = "0.00" if name in ("dailybalance", "dailycashflow", "monthlycashflow") else "$0.00"
        data[name] = _table(fields, [], total)
    data["_metadata"] = _metadata(missing=True)
    return data


def _metadata(missing: bool = False) -> dict:
    return {
        "missingBalanceData": missing,
        "numFileConversionsInProgress": 0,
        "someTransactionsExcludedDueToValidationFailures": False,
        "warnings": [],
    }


def _trans_row(t: Txn, n: int, section: str) -> dict:
    row = {
        "DT_RowId": f"row_{n}",
        "accountidx": str(t.account),
        "amount": fmt_amount(t.amount),
        "date": fmt_iso(t.date),
        "description": t.description,
        "id": str(t.id),
        "memo": "",
        "number": "",
        "type": "credit" if t.is_credit else "debit",
    }
    if section in ("xferitrans", "xferotrans"):
        row["matches"] = ""
    if section == "mcatrans":
        row["lender"] = t.lender
    return row


def _build_data(rng: random.Random, statements: list[Statement], labels: list[str]) -> dict:
    data: dict = {}
    all_txns = sorted((t for s in statements for t in s.txns), key=lambda t: (t.date, t.account))
    for i, t in enumerate(all_txns, start=1):
        t.id = i

    # Transaction sections: membership decides the category.
    picks = {
        "credittrans": lambda t: t.is_credit,
        "truecredittrans": lambda t: t.is_true_credit,
        "untruecredittrans": lambda t: t.is_credit and not t.is_true_credit,
        "xferitrans": lambda t: t.kind == "xfer_in",
        "xferotrans": lambda t: t.kind == "xfer_out",
        "mcatrans": lambda t: t.kind in ("mca_in", "mca_out"),
        "nsftrans": lambda t: t.kind == "nsf",
        "overtrans": lambda t: t.kind == "overdraft",
        "returnedtrans": lambda t: t.kind == "returned",
        "reptrans": lambda t: t.kind == "mca_out",
    }
    for section, pick in picks.items():
        chosen = [t for t in all_txns if pick(t)]
        rows = [_trans_row(t, n, section) for n, t in enumerate(chosen, start=1)]
        total = sum((t.amount for t in chosen), Decimal(0))
        data[section] = _table(TRANS_SECTIONS[section], rows, fmt_display(total))

    large = [t for t in all_txns if abs(t.amount) >= LARGE]
    data["largetrans"] = _table(
        LARGETRANS_FIELDS,
        [
            {
                "DT_RowId": f"row_{n}", "account": labels[t.account], "amount": fmt_amount(t.amount),
                "checkNumber": "", "date": fmt_iso(t.date), "description": t.description, "memo": "",
                "type": "credit" if t.is_credit else "debit",
            }
            for n, t in enumerate(large, start=1)
        ],
        fmt_display(sum((t.amount for t in large), Decimal(0))),
    )

    # Daily balances per account (end of day), over the union of statement days.
    first = min(s.start for s in statements)
    last = max(s.end for s in statements)
    days = [first + dt.timedelta(n) for n in range((last - first).days + 1)]
    accounts = sorted({s.account for s in statements})
    bal: dict[tuple[int, dt.date], Decimal] = {}
    true_bal: dict[tuple[int, dt.date], Decimal] = {}
    flow: dict[tuple[int, dt.date], Decimal] = {}
    true_flow: dict[tuple[int, dt.date], Decimal] = {}
    for a in accounts:
        sts = sorted((s for s in statements if s.account == a), key=lambda s: s.start)
        running = sts[0].opening
        untrue = Decimal(0)
        for s in sts:
            for d in _days(s.year, s.month):
                day = [t for t in s.txns if t.date == d]
                f = sum((t.amount for t in day), Decimal(0))
                u = sum((t.amount for t in day if t.is_credit and not t.is_true_credit), Decimal(0))
                running += f
                untrue += u
                bal[a, d], true_bal[a, d] = running, running - untrue
                flow[a, d], true_flow[a, d] = f, f - u

    def cell(m: dict, a: int, d: dt.date, n: int) -> str | None:
        if (a, d) in m:
            return fmt_amount(m[a, d])
        return None if n % 2 else ""  # outside the account's statements: "" or null

    db_rows, dc_rows = [], []
    for n, d in enumerate(days, start=1):
        r = {"date": fmt_iso(d), "DT_RowId": f"row_{n}"}
        c = {"date": fmt_iso(d), "DT_RowId": f"row_{n}"}
        for a in accounts:
            lab = labels[a]
            r[f"{lab}_balance"] = cell(bal, a, d, n)
            r[f"{lab}_true_balance"] = cell(true_bal, a, d, n)
            c[f"{lab}_cash_flow"] = cell(flow, a, d, n) or ""
            c[f"{lab}_true_cash_flow"] = cell(true_flow, a, d, n) or ""
        db_rows.append(r)
        dc_rows.append(c)
    per_acct_bal = [f"{labels[a]}_{k}" for a in accounts for k in ("balance", "true_balance")]
    per_acct_flow = [f"{labels[a]}_{k}" for a in accounts for k in ("cash_flow", "true_cash_flow")]
    data["dailybalance"] = _table(["date", "DT_RowId"] + per_acct_bal, db_rows, "0.00", ["date"] + per_acct_bal)
    data["dailycashflow"] = _table(["date", "DT_RowId"] + per_acct_flow, dc_rows, "0.00", ["date"] + per_acct_flow)

    # Monthly tables.
    months = sorted({(s.year, s.month) for s in statements})
    mc_rows, mn_rows, mm_rows = [], [], []
    for n, (y, m) in enumerate(months, start=1):
        mdays = _days(y, m)
        r = {"DT_RowId": f"row_{n}", "month": fmt_month(y, m)}  # no "date" key in the rows
        neg = {"month": fmt_month(y, m), "DT_RowId": f"row_{n}"}
        comb_all = comb_wk = 0
        for d in mdays:
            have = [a for a in accounts if (a, d) in bal]
            if have and sum(bal[a, d] for a in have) < 0:
                comb_all += 1
                comb_wk += d.weekday() < 5
        neg["combined_total_count"] = str(comb_all)
        neg["combined_weekdays_with_negative_balance"] = str(comb_wk)
        for a in accounts:
            lab = labels[a]
            have = [d for d in mdays if (a, d) in bal]
            r[f"{lab}_cash_flow"] = fmt_amount(sum((flow[a, d] for d in have), Decimal(0))) if have else ""
            r[f"{lab}_true_cash_flow"] = fmt_amount(sum((true_flow[a, d] for d in have), Decimal(0))) if have else ""
            neg[f"{lab}_total_count"] = str(sum(bal[a, d] < 0 for d in have))
            neg[f"{lab}_true_total_count"] = str(sum(true_bal[a, d] < 0 for d in have))
            neg[f"{lab}_weekdays_with_negative_balance"] = str(
                sum(bal[a, d] < 0 and d.weekday() < 5 for d in have))
            neg[f"{lab}_weekdays_with_true_negative_balance"] = str(
                sum(true_bal[a, d] < 0 and d.weekday() < 5 for d in have))
            for lender in sorted({t.lender for t in all_txns if t.lender and t.account == a}):
                mt = [t for t in all_txns if t.account == a and t.lender == lender and (t.date.year, t.date.month) == (y, m)]
                if not mt:
                    continue
                dep = [t for t in mt if t.is_credit]
                wd = [t for t in mt if not t.is_credit]
                mm_rows.append({
                    "DT_RowId": f"row_{len(mm_rows) + 1}",
                    "account": lab,
                    "deposit_dates": ", ".join(fmt_iso(t.date) for t in dep),
                    "deposit_total": fmt_amount(sum((t.amount for t in dep), Decimal(0))),
                    "latest_withdrawal_amount": fmt_amount(wd[-1].amount) if wd else "",
                    "lender": lender,
                    "month": fmt_month(y, m),
                    "withdrawal_count": str(len(wd)),
                    "withdrawal_total": fmt_amount(sum((t.amount for t in wd), Decimal(0))),
                    "work_days": str(sum(d.weekday() < 5 for d in mdays)),
                })
        mc_rows.append(r)
        mn_rows.append(neg)
    data["monthlycashflow"] = _table(
        ["date", "DT_RowId", "month"] + per_acct_flow, mc_rows, "0.00", ["month"] + per_acct_flow)
    per_acct_neg = [
        f"{labels[a]}_{k}" for a in accounts
        for k in ("total_count", "true_total_count", "weekdays_with_negative_balance",
                  "weekdays_with_true_negative_balance")
    ]
    data["monthlynegativedays"] = _table(
        ["month", "DT_RowId", "combined_total_count", "combined_weekdays_with_negative_balance"] + per_acct_neg,
        mn_rows, "")
    data["monthlymca"] = _table(MONTHLYMCA_FIELDS, mm_rows, "")
    data["monthlyrecovery"] = _table(MONTHLYRECOVERY_FIELDS, [], "")  # empty section: no rows, only a total

    data["thumbprints"] = _table(
        THUMBPRINT_FIELDS,
        [
            {
                "DT_RowId": f"row_{n}", "account": labels[a], "contributing_factors": "",
                "end_date": fmt_iso(max(s.end for s in statements if s.account == a)),
                "thumbprint_score": str(rng.randint(300, 900)),
            }
            for n, a in enumerate(accounts, start=1)
        ],
        "",
    )

    data["accountslist"] = _table(
        ACCOUNTSLIST_FIELDS,
        [_accountslist_row(rng, s, n, labels, bal, true_bal) for n, s in enumerate(statements, start=1)],
        "",
    )
    data["metrics"] = {"metricdata": _metrics(statements)}
    data["_metadata"] = _metadata()
    return {k: data[k] for k in SECTION_ORDER}


def _accountslist_row(rng: random.Random, s: Statement, n: int, labels: list[str],
                      bal: dict, true_bal: dict) -> dict:
    row: dict[str, str] = {}
    for f in ACCOUNTSLIST_FIELDS:
        if f in ACCOUNTSLIST_COUNT_FIELDS:
            row[f] = "0"
        elif f in ACCOUNTSLIST_PERCENT_FIELDS:
            row[f] = ""
        elif f in ACCOUNTSLIST_DATE_FIELDS or f in ACCOUNTSLIST_TEXT_FIELDS:
            row[f] = ""
        else:
            row[f] = fmt_amount(Decimal(0))

    def total(pred) -> Decimal:
        return sum((t.amount for t in s.txns if pred(t)), Decimal(0))

    def count(pred) -> str:
        return str(sum(1 for t in s.txns if pred(t)))

    days = _days(s.year, s.month)
    balances = [bal[s.account, d] for d in days]
    trues = [true_bal[s.account, d] for d in days]
    true_cr = total(lambda t: t.is_true_credit)
    mca_in = total(lambda t: t.kind == "mca_in")
    mca_out = -total(lambda t: t.kind == "mca_out")
    row.update({
        "DT_RowId": f"row_{n}",
        "account": labels[s.account],
        "account_owner": "MADE UP TRADING LLC",
        "accountidx": str(s.account),
        "bank_name": "TEST BANK",
        "fdic_bank_name": "TEST BANK",
        "balance_match": "Yes",
        "reconciled": "Yes",
        "file_previously_seen": "No",
        "statement_id": f"st{rng.randrange(16**8):08x}",
        "start_date": fmt_short(s.start),
        "ending_date": fmt_short(s.end),
        "statement_month": MONTH_NAMES[s.month - 1],
        "statement_month_#": str(s.month),
        "statement_month_#_and_name": f"{s.month} - {MONTH_NAMES[s.month - 1]}",
        "statement_month_name_and_year": fmt_month(s.year, s.month),
        "statement_year": str(s.year),
        "thumbprint_score": str(rng.randint(300, 900)),
        "starting_balance": fmt_amount(s.opening),
        "ending_balance": fmt_amount(s.closing),
        "total_credits": fmt_amount(s.credits),
        "total_debits": fmt_amount(s.debits),
        "#_credits": count(lambda t: t.is_credit),
        "#_debits": count(lambda t: not t.is_credit),
        "true_credits": fmt_amount(true_cr),
        "#_true_credits": count(lambda t: t.is_true_credit),
        "non-true_credits": fmt_amount(s.credits - true_cr),
        "#_non-true_credits": count(lambda t: t.is_credit and not t.is_true_credit),
        "incoming_transfers_total": fmt_amount(total(lambda t: t.kind == "xfer_in")),
        "#_incoming_transfers": count(lambda t: t.kind == "xfer_in"),
        "outgoing_transfers_total": fmt_amount(total(lambda t: t.kind == "xfer_out")),
        "#_outgoing_transfers": count(lambda t: t.kind == "xfer_out"),
        "mca_credits": fmt_amount(mca_in),
        "mca_debits": fmt_amount(mca_out),
        "#_mca's": count(lambda t: t.kind == "mca_in"),
        "#_mca_loan_payments": count(lambda t: t.kind == "mca_out"),
        "total_mca_loan_payments": fmt_amount(mca_out),
        "#_of_mca_positions": str(len({t.lender for t in s.txns if t.lender})),
        "mca_withhold_percent": f"{round(100 * mca_out / true_cr)}%" if true_cr else "",
        "total_nsf's": fmt_amount(-total(lambda t: t.kind == "nsf")),
        "#_nsf's": count(lambda t: t.kind == "nsf"),
        "total_overdraft_amount": fmt_amount(-total(lambda t: t.kind == "overdraft")),
        "#_od's": count(lambda t: t.kind == "overdraft"),
        "total_returns": fmt_amount(total(lambda t: t.kind == "returned")),
        "#_of_returns": count(lambda t: t.kind == "returned"),
        "net_cashflow": fmt_amount(s.credits - s.debits),
        "min_balance": fmt_amount(min(balances)),
        "avg_balance": fmt_amount(sum(balances, Decimal(0)) / len(balances)),
        "avg_true_balance": fmt_amount(sum(trues, Decimal(0)) / len(trues)),
        "days_neg": str(sum(b < 0 for b in balances)),
    })
    return row


def _metrics(statements: list[Statement]) -> list[list[str]]:
    credits = sum((s.credits for s in statements), Decimal(0))
    debits = sum((s.debits for s in statements), Decimal(0))
    true_cr = sum((t.amount for s in statements for t in s.txns if t.is_true_credit), Decimal(0))
    n_months = len({(s.year, s.month) for s in statements})
    values = {
        "Revenue": fmt_amount(credits),
        "True Revenue": fmt_amount(true_cr),
        "Non-True Revenue": fmt_amount(credits - true_cr),
        "Expenses": fmt_amount(debits),
        "Profit": fmt_amount(credits - debits),
        "Average Monthly Net Revenue": fmt_amount((credits - debits) / n_months),
        "MCA Withhold Percent": "0%",
        "DTI Percent": "0%",
    }
    return [[name, values.get(name, ".00"), ""] for name in METRIC_NAMES]


# ---------------------------------------------------------------- records and zip


def _record(rng: random.Random, n: int, data: dict, error: bool = False) -> dict:
    """Top-level keys; application_id is placed after data on the line."""
    return {
        "_id": f"{rng.randrange(16**24):024x}",
        "appid": 1000 + n,
        "appnumber": f"A{n:05d}",
        "error": error,
        "error_message": "made-up error for tests" if error else "",
        "id": 50000 + n,
        "owner": f"owner{rng.randint(1, 9)}",
        "data": json.dumps(data, separators=(",", ":")),
        "application_id": f"{rng.randrange(16**32):032x}",
    }


def _application(rng: random.Random, export_year: int, export_month: int, n_statements: int) -> dict:
    n_accounts = rng.choice([1, 2])
    labels = rng.sample(ACCOUNT_LABELS, n_accounts)
    statements: list[Statement] = []
    for a in range(n_accounts):
        lender = rng.choice(LENDERS)
        # The second account starts one month later, so its first month of daily cells is "" / null.
        start = 1 if a else 0
        opening = _money(rng, 500, 8000)
        for k in range(start, n_statements):
            y, m = _add_months(export_year, export_month, k - n_statements)
            st = _make_statement(rng, a, y, m, opening, with_mca_funding=(k == start), lender=lender)
            statements.append(st)
            opening = st.closing
    return _build_data(rng, statements, labels)


@dataclass
class FakeExport:
    path: Path
    members: list[str]
    manifest: list[list[str]]
    records: dict[str, list[dict]]  # member name -> records as written (data still a JSON string)


def build_fake_export(
    path: Path | str,
    months: tuple[str, ...] = ("2026-05", "2026-06"),
    part_month: tuple[str, str] | None = ("2026-07", "2026-07-22"),
    records_per_month: int = 2,
    statements_per_app: int = 3,
    with_odd_records: bool = True,
    seed: int = 0,
) -> FakeExport:
    """Write a made-up ``statementdata.zip`` to ``path`` and return what was written.

    ``months`` are the full export months; ``part_month`` is (month, last day) for the last, part month
    (``statementdata_2026-07_upto_2026-07-22.jsonl.gz``) or None. ``with_odd_records`` adds one record with
    an error and one with no accounts to the first month. The output is the same for the same arguments.
    """
    rng = random.Random(seed)
    path = Path(path)
    plan = [(m, m) for m in months]
    if part_month:
        plan.append((part_month[0], f"{part_month[0]}_upto_{part_month[1]}"))

    months_records: list[tuple[str, list[dict]]] = []
    n = 0
    for i, (month, tag) in enumerate(plan):
        year, mon = (int(x) for x in month.split("-"))
        recs = []
        for _ in range(records_per_month):
            n += 1
            recs.append(_record(rng, n, _application(rng, year, mon, statements_per_app)))
        if with_odd_records and i == 0:
            n += 1
            recs.append(_record(rng, n, _empty_data(), error=True))
            n += 1
            recs.append(_record(rng, n, _empty_data()))
        months_records.append((tag, recs))
    return write_export_zip(path, months_records)


def write_export_zip(path: Path | str, months_records: list[tuple[str, list[dict]]]) -> FakeExport:
    """Write records as an export zip: one ``.jsonl.gz`` member per (month tag, records), plus MANIFEST.tsv.

    Tests use it to write made-up records they have changed (a bad number, a missing section...).
    """
    path = Path(path)
    members: list[str] = []
    manifest: list[list[str]] = []
    records: dict[str, list[dict]] = {}
    blobs: list[tuple[str, bytes]] = []
    for tag, recs in months_records:
        raw = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in recs).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=6, mtime=0)
        name = f"{ROOT}statementdata_{tag}.jsonl.gz"
        blobs.append((name, gz))
        members.append(name)
        records[name] = recs
        manifest.append([tag, str(len(recs)), str(len(gz)), hashlib.sha256(gz).hexdigest()])

    manifest_bytes = "".join("\t".join(row) + "\n" for row in manifest).encode("utf-8")
    fixed_time = (2026, 1, 1, 0, 0, 0)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo(f"{ROOT}MANIFEST.tsv", fixed_time), manifest_bytes, zipfile.ZIP_DEFLATED)
        for name, gz in blobs:
            zf.writestr(zipfile.ZipInfo(name, fixed_time), gz, zipfile.ZIP_STORED)
    path.write_bytes(buf.getvalue())
    return FakeExport(path, [f"{ROOT}MANIFEST.tsv"] + members, manifest, records)
