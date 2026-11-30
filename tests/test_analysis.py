"""Day/month tables, metrics and the comparison command, on made-up statements (no real data)."""

import datetime as dt
from collections import Counter
from decimal import Decimal as Dec

from mt import bizdays
from mt.analysis import Stmt, Txn, build, statement_month
from mt.compare_export import compare_record, field_kind, report
from mt.screen import FLAG


def stmt(label="xxxx1234", idx=0, start=dt.date(2026, 6, 1), end=dt.date(2026, 6, 30), opening="100.00", txns=()):
    txns = list(txns)
    closing = Dec(opening) + sum((t.amount for t in txns), Dec(0))
    return Stmt(label, idx, start, end, Dec(opening), closing, txns)


def rows(data, section):
    return data[section]["data"]


def test_business_days_skip_weekends_and_bank_holidays():
    days = bizdays.business_days(dt.date(2026, 6, 1), dt.date(2026, 6, 30))
    assert len(days) == 21 and dt.date(2026, 6, 19) not in days  # Juneteenth
    assert dt.date(2026, 7, 3) not in bizdays.business_days(dt.date(2026, 7, 1), dt.date(2026, 7, 31))  # Jul 4 on a Saturday
    assert dt.date(2026, 5, 25) in bizdays.holidays(2026)  # Memorial Day
    assert dt.date(2026, 11, 26) in bizdays.holidays(2026)  # Thanksgiving
    assert not bizdays.is_business_day(dt.date(2021, 12, 31))  # New Year 2022 on a Saturday, observed on Friday


def test_balance_rows_are_business_days_cash_flow_rows_are_calendar_days():
    """Export (counts): dailybalance has business days only; dailycashflow has every calendar day, and a weekend
    transaction shows on its own day there (and in the next business day's balance)."""
    s = stmt(txns=[Txn(dt.date(2026, 6, 6), Dec("50.00"), "SAT DEPOSIT", true=True),  # Saturday
                   Txn(dt.date(2026, 6, 8), Dec("-20.00"), "MON DEBIT")])
    data = build([s])
    db = {r["date"]: r for r in rows(data, "dailybalance")}
    dc = {r["date"]: r for r in rows(data, "dailycashflow")}
    assert "2026-06-06" not in db and "2026-06-19" not in db and len(db) == 21
    assert len(dc) == 30 and "2026-06-06" in dc
    assert db["2026-06-05"]["xxxx1234_balance"] == "100.00"
    assert db["2026-06-08"]["xxxx1234_balance"] == "130.00"
    assert dc["2026-06-06"]["xxxx1234_cash_flow"] == "50.00"
    assert dc["2026-06-08"]["xxxx1234_cash_flow"] == "-20.00"
    assert dc["2026-06-01"]["xxxx1234_cash_flow"] == ".00"


def test_true_balance_and_true_cash_flow_leave_out_non_true_credits():
    s = stmt(txns=[Txn(dt.date(2026, 6, 2), Dec("40.00"), "TRANSFER IN", kind="xfer_in", true=False),
                   Txn(dt.date(2026, 6, 3), Dec("10.00"), "SALES", true=True)])
    data = build([s])
    db = {r["date"]: r for r in rows(data, "dailybalance")}
    dc = {r["date"]: r for r in rows(data, "dailycashflow")}
    assert db["2026-06-03"]["xxxx1234_balance"] == "150.00"
    assert db["2026-06-03"]["xxxx1234_true_balance"] == "110.00"
    assert dc["2026-06-02"]["xxxx1234_true_cash_flow"] == ".00"


def test_two_accounts_cells_blank_outside_a_statement():
    a = stmt("xxxx1234", 0)
    b = stmt("xxxx5678", 1, start=dt.date(2026, 6, 15))
    db = {r["date"]: r for r in rows(build([a, b]), "dailybalance")}
    assert db["2026-06-02"]["xxxx5678_balance"] == "" and db["2026-06-02"]["xxxx1234_balance"] == "100.00"
    assert db["2026-06-16"]["xxxx5678_balance"] == "100.00"


def test_monthly_tables():
    s = stmt(start=dt.date(2026, 5, 12), end=dt.date(2026, 6, 11), opening="10.00",
             txns=[Txn(dt.date(2026, 5, 20), Dec("-30.00"), "FEE"), Txn(dt.date(2026, 6, 2), Dec("25.00"), "SALES", true=True)])
    data = build([s])
    mc = {r["month"]: r for r in rows(data, "monthlycashflow")}
    assert mc["May 2026"]["xxxx1234_cash_flow"] == "-30.00" and mc["June 2026"]["xxxx1234_cash_flow"] == "25.00"
    neg = {r["month"]: r for r in rows(data, "monthlynegativedays")}
    may = neg["May 2026"]
    assert may["xxxx1234_total_count"] == "7"  # May 20, 21, 22, 26, 27, 28, 29 (25th is Memorial Day)
    assert may["xxxx1234_weekdays_with_negative_balance"].startswith("05/20/2026, 05/21/2026")
    assert may["combined_total_count"] == "7"
    assert statement_month(s) == (2026, 5)  # 20 days in May, 11 in June


def test_monthly_cash_flow_rows_have_month_only():
    """MoneyThumb's monthlycashflow rows carry ``month`` and no ``date`` key (a whole-row section, so an extra
    key makes every application unequal)."""
    s = stmt(start=dt.date(2026, 5, 12), end=dt.date(2026, 6, 11),
             txns=[Txn(dt.date(2026, 5, 20), Dec("-30.00"), "FEE")])
    table = build([s])["monthlycashflow"]
    for r in table["data"]:
        assert set(r) == {"month", "DT_RowId", "xxxx1234_cash_flow", "xxxx1234_true_cash_flow"}
    assert [c["name"] for c in table["columns"]] == ["month", "xxxx1234_cash_flow", "xxxx1234_true_cash_flow"]


def test_monthly_mca():
    s = stmt(txns=[Txn(dt.date(2026, 6, 1), Dec("5000.00"), "FUNDING", kind="mca_in", lender="Fakelender One"),
                   Txn(dt.date(2026, 6, 8), Dec("-245.50"), "ACH", kind="mca_out", lender="Fakelender One"),
                   Txn(dt.date(2026, 6, 15), Dec("-245.50"), "ACH", kind="mca_out", lender="Fakelender One")])
    (r,) = rows(build([s]), "monthlymca")
    assert (r["deposit_total"], r["withdrawal_total"], r["withdrawal_count"]) == ("5000.00", "-491.00", "2")
    assert r["latest_withdrawal_amount"] == "-245.50" and r["work_days"] == "21"
    assert r["deposit_dates"] == "2026-06-01"  # export: YYYY-MM-DD, comma-separated


def test_monthly_metrics_round_to_dollars_and_year_is_12_times():
    sts = [stmt(start=dt.date(2026, m, 1), end=dt.date(2026, m, 28), txns=[
        Txn(dt.date(2026, m, 3), Dec("100.40"), "SALES", true=True), Txn(dt.date(2026, m, 4), Dec("-50.00"), "FEE")])
        for m in (4, 5, 6)]
    met = {r[0]: r for r in build(sts)["metrics"]["metricdata"]}
    assert len(met) == 27
    assert met["Revenue"][1:] == ["100.00", "1200.00"]  # 301.20 / 3 = 100.40 -> 100
    assert met["Expenses"][1:] == ["50.00", "600.00"]
    assert met["Profit"][1] == "50.00"
    assert met["Total Revenue"][1] == "151.20"  # net cash flow
    assert met["MCA Withhold Percent"][2] == "0%"
    assert met["Minimum Monthly True Revenue"][1] == "100.40"
    assert met["Average Monthly Net Revenue"][1:] == ["50.00", "600.00"]  # half of True Revenue (100.00)
    assert met["Average True Revenue (Recent)"][1] == "100.40"  # same average, kept in cents
    assert met["DTI Percent"][1] == "0%"  # no debt


def test_compare_with_itself_agrees_everywhere():
    s = stmt(txns=[Txn(dt.date(2026, 6, 2), Dec("40.00"), "SALES", true=True, id="1"),
                   Txn(dt.date(2026, 6, 9), Dec("-200.00"), "RENT")])
    data = build([s])
    c = Counter()
    compare_record(data, c)
    bad = {k: v for k, v in c.items() if not k[2]}
    assert not bad, bad


def test_report_never_names_an_account():
    """Bare 4-digit labels (some banks) are not caught by the amount/label screen: the report must not print
    column names at all. Found on the export: a report listed account-named columns."""
    labels = ["4321", "1xxx8765"]
    sts = [stmt(lab, i, txns=[Txn(dt.date(2026, 6, 2), Dec("40.00"), "SALES", true=True, id=str(i))])
           for i, lab in enumerate(labels)]
    data = build(sts)
    for r in data["dailybalance"]["data"]:
        r["4321"] = "1.00"  # a bare account-named column, as seen in the export
    data["metrics"]["metricdata"].append(["Owner 4321 extra", "1.00", None])
    c = Counter()
    compare_record(data, c)
    out = "\n".join(report(c))
    for lab in labels + ["8765"]:
        assert lab not in out
    assert "other column (named after an account)" in out
    assert not FLAG.search(out)
    assert field_kind("4321_true_cash_flow") == "true_cash_flow"


def test_low_days_are_balance_rows_below_100():
    s = stmt(opening="150.00", txns=[Txn(dt.date(2026, 6, 15), Dec("-60.00"), "FEE")])  # 90.00 from the 15th
    data = build([s])
    (row,) = data["accountslist"]["data"]
    assert row["low_days"] == "11"  # June 15-30 business days, without Juneteenth
    met = {r[0]: r for r in data["metrics"]["metricdata"]}
    assert met["Low Days"][2] == "11"


def test_dti_and_average_daily_cash_flow():
    s = stmt(txns=[Txn(dt.date(2026, 6, 2), Dec("1000.00"), "SALES", true=True),
                   Txn(dt.date(2026, 6, 9), Dec("-100.00"), "ACH", kind="mca_out", lender="Fakelender One")])
    met = {r[0]: r for r in build([s])["metrics"]["metricdata"]}
    assert met["DTI Percent"][1] == "10%"  # 100 debt / 1000 monthly Revenue
    assert met["Average Daily Cash Flow"][1] == "42.86"  # (1000 - 100) / 21 business days


def test_month_count_is_days_of_the_whole_period_over_30():
    """Two accounts with statements in 5 different months, but the period is 126 days: MoneyThumb divides by 4
    (export: 98.6% with days / 30, 90% with distinct statement months)."""
    from mt.analysis import month_count
    a = [stmt("xxxx1234", 0, dt.date(2026, 2, 10), dt.date(2026, 3, 14)),
         stmt("xxxx1234", 0, dt.date(2026, 3, 15), dt.date(2026, 4, 14)),
         stmt("xxxx1234", 0, dt.date(2026, 4, 15), dt.date(2026, 5, 14)),
         stmt("xxxx1234", 0, dt.date(2026, 5, 15), dt.date(2026, 6, 15)),
         stmt("xxxx5678", 1, dt.date(2026, 6, 1), dt.date(2026, 6, 15))]
    assert len({statement_month(s) for s in a}) == 5
    assert month_count(a) == 4  # Feb 10 - Jun 15 = 126 days -> 4.2 -> 4
    assert month_count(a[:1]) == 1


def test_dti_percent_drops_the_fraction():
    """Export (June 2026, records whose debt total is the MCA debits): the percent is cut, not rounded
    (717 of 722 cut, 565 rounded). 165 debt / 1000 monthly Revenue is 16.5% -> 16%."""
    s = stmt(txns=[Txn(dt.date(2026, 6, 2), Dec("1000.00"), "SALES", true=True),
                   Txn(dt.date(2026, 6, 9), Dec("-165.00"), "ACH", kind="mca_out", lender="Fakelender One")])
    met = {r[0]: r for r in build([s])["metrics"]["metricdata"]}
    assert met["DTI Percent"][1] == "16%"


def test_daily_cash_flow_covers_whole_statement_months():
    """Export (June 2026): the daily cash flow rows run from the 1st of the earliest statement month to the last
    day of the latest one (950 of 974 records; the statement period itself: 707). A day outside every statement
    shows .00."""
    s = stmt(start=dt.date(2026, 6, 3), end=dt.date(2026, 7, 2),  # most days in June: the June statement
             txns=[Txn(dt.date(2026, 6, 3), Dec("50.00"), "SALES", true=True),
                   Txn(dt.date(2026, 7, 2), Dec("-20.00"), "FEE")])
    flow = rows(build([s]), "dailycashflow")
    assert [r["date"] for r in flow] == [(dt.date(2026, 6, 1) + dt.timedelta(i)).isoformat() for i in range(30)]
    assert flow[0]["xxxx1234_cash_flow"] == ".00" and flow[0]["xxxx1234_true_cash_flow"] == ".00"
    assert flow[2]["xxxx1234_cash_flow"] == "50.00"


def test_daily_cash_flow_leaves_another_accounts_days_empty():
    a = stmt("xxxx1234", 0, dt.date(2026, 6, 1), dt.date(2026, 6, 30))
    b = stmt("xxxx5678", 1, dt.date(2026, 6, 15), dt.date(2026, 6, 30))
    flow = rows(build([a, b]), "dailycashflow")
    assert flow[0]["xxxx5678_cash_flow"] == "" and flow[0]["xxxx1234_cash_flow"] == ".00"


def test_number_of_mcas_counts_different_lenders():
    """Export (June 2026): #_mca's is the number of different lenders with any MCA row in the statement (4271 of
    4273 account rows), not the number of fundings."""
    s = stmt(txns=[Txn(dt.date(2026, 6, 2), Dec("5000.00"), "FUNDING", kind="mca_in", lender="Fakelender One"),
                   Txn(dt.date(2026, 6, 3), Dec("-100.00"), "ACH", kind="mca_out", lender="Fakelender One"),
                   Txn(dt.date(2026, 6, 4), Dec("-100.00"), "ACH", kind="mca_out", lender="Fakelender One"),
                   Txn(dt.date(2026, 6, 5), Dec("-80.00"), "ACH", kind="mca_out", lender="Fakelender Two")])
    (row,) = rows(build([s]), "accountslist")
    assert row["#_mca's"] == "2"


def test_months_since_last_negative_balance_is_days_over_30():
    """Export (June 2026): days from the last negative day to the last row / 30, rounded (908 of 974 records;
    calendar months between them: 784). Last row June 30: negative on June 1 is 29 days -> 1 (calendar months:
    0); negative on May 1 is 60 days -> 2."""
    def months_since(neg_day):
        s = stmt(start=dt.date(2026, 5, 1), end=dt.date(2026, 6, 30), opening="10.00",
                 txns=[Txn(neg_day, Dec("-20.00"), "FEE"), Txn(neg_day + dt.timedelta(days=1), Dec("30.00"), "SALES", true=True)])
        met = {r[0]: r for r in build([s])["metrics"]["metricdata"]}
        return met["Months Since Last Negative Balance"][1]
    assert months_since(dt.date(2026, 6, 1)) == "1"
    assert months_since(dt.date(2026, 5, 1)) == "2"
