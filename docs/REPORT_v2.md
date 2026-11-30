# Version 2 report (counts only)

Written 30 November 2026. Version 1 is frozen at tag `final-v1` (`3a7d3be`) and was run once on the 297 test
applications (results in PROGRESS.md, "Final run on the test set"). Version 2 is everything merged after it,
pull requests 8 to 17.

**The test set was not used for version 2.** Every number below comes from development data only:

- **Dev PDFs:** 141 applications; 1 in 5 is held out (never looked at while fixing, only measured).
- **The export:** MoneyThumb's answers, June 2026 (where table and metric rules were found) and July 2026
  (the check month, never tuned on).

The version 1 model folder (`MT_DATA\work\models`) is unchanged. The version 2 model is in
`MT_DATA\work\models_v2`.

## Summary

| Area | Version 1 | Version 2 |
|---|---|---|
| Dev statements passing the balance check | 380 | **422** |
| Dev statements passed and equal to MoneyThumb on all four totals | 288 | **320** |
| Held-out statements passed | 118 | **120** |
| Held-out statements equal on all four totals | 111 | **113** |
| Held-out (113 statements): MCA payment total equal | 47 | **84** |
| Held-out: outgoing transfer total equal | 59 | **97** |
| Held-out: true revenue total equal | 93 | **97** |
| Held-out: MCA funding total equal | 108 | 108 |
| July 2026 export: daily cash flow, same set of days | 76.5% | **96.0%** |
| July 2026: daily cash flow cells equal | 86.1% | **89.9%** |
| July 2026: DTI Percent | 67.3% | **77.1%** |
| July 2026: `#_mca's` (accounts list) | 75.6% | **100%** |
| July 2026: Months Since Last Negative Balance | 82.0% | **93.3%** |
| `monthlycashflow` row format (0 of 297 equal in the final run) | extra `date` key | fixed |

No measured count got worse, except the two trade-offs listed under "Classifier".

## What changed

### PDF reader (PRs 9-12)

| PR | Change | Dev | Held-out |
|---|---|---|---|
| 9 | A trailing minus printed apart from its amount stays with that amount | 8 failed -> passed | unchanged |
| 10 | Accounts named by a bare number are split; accounts with no transactions are not listed | passed 388 -> 417 | unchanged |
| 11 | A dated "Ending ..." balance-only row gives the closing, only when no closing line exists | 5 failed -> passed | unchanged |
| 12 | An indented continuation line under a row is not a section heading | unchanged | 2 failed -> passed |

Each fix was checked statement by statement against the commit before it: 0 statements got worse.

### Classifier (PRs 13-15)

- **PR 13, ordinary debits:** the export lists only special debits, so the model had never seen an ordinary debit.
  Now 6,762 ordinary debits from 81 dev statements (not held-out) are added to training.
- **PR 14, interest and dividends:** since 2026-02 MoneyThumb no longer counts interest and dividend credits as
  true revenue (99.7-100% of them since then). A rule follows this; it was right on 559 of 561 training rows.
- **PR 15, fees and the MCA score:**
  - **Fees:** since 2025-08 MoneyThumb never calls a fee an MCA payment (57,844 of 57,844 training rows), and a
    rule now follows that.
  - **MCA score:** the debit model's MCA score is lowered by 2, a value chosen on dev only. A larger shift scored
    the same overall but missed more lenders altogether, so the safer value was kept.

Trade-offs, counted and accepted:
- Held-out outgoing transfers equal: 99 -> 97 (PR 15).
- July 2026 export: we now find 91.8% of MoneyThumb's MCA payment rows (was 94.8%). When we call a row an MCA
  payment, we are right 96.6% of the time (was 94.0%). On full PDF statements, MCA totals are equal far more
  often (held-out 71 -> 84 in that PR).

July 2026 export, overall: true/untrue 97.9% -> 98.3%; debit kind 98.2% (same); true revenue per
application-month within 1% of MoneyThumb 87.9% -> 88.4%.

### Tables and metrics (PRs 8, 16, 17)

Each rule below was found on June 2026 and checked on July 2026 (958 records):

- **Monthly cash flow rows** carry `month` only, with no `date` key (PR 8). This one extra key made all 297 test
  applications unequal in the final run.
- **Daily cash flow rows** run from the 1st of the earliest statement month to the last day of the latest. A day
  outside every statement shows `.00` (PR 16).
- **DTI Percent** cuts the fraction instead of rounding it (PR 16).
- **`#_mca's`** is the number of different lenders with any MCA row in the statement, not the number of
  fundings (PR 17).
- **Months Since Last Negative Balance** is the days from the last negative day to the last row, divided by 30
  and rounded (PR 17).

## Checked and not changed

These were measured and left alone, because no safe fix was found:

- **MCA fundings:** equal in 305 of 320 dev statements and 108 of 113 held-out. Only 8 missed rows could be
  identified, with no common pattern, and shifting the funding score made true revenue worse.
- **True revenue, the remaining errors:**
  - 25 wrongly-true and 17 wrongly-untrue single rows, with no shared words.
  - 44 dev statements more than 10% off, with mixed causes.
  - Matching a credit to a same-amount debit in another account adds little: the model is already right on
    99.2% of those credits (July 2026).
- **Total Debt Withdrawals:** larger than the MCA payments in 252 of 560 June records with debt (112 of them
  have no MCA payment at all). The other metrics agree in those records, so MoneyThumb counts other loan
  payments that the export does not list. Every word rule or column tried broke more records than it fixed.
- **Debt Service Coverage Ratio:** within 2.5% of true revenue / debt in 157 of 212 records, but exact in only
  37. The rule was not found.
- **Average Monthly Credit Card Revenue:** the rule is known (payment-processor deposits / months, rounded:
  859 of 974). But the export does not mark which deposits come from processors. Learning that from
  descriptions got only about 290 of 1,511 statements with processor deposits right, so the metric stays 0.
- **Months listed in the monthly cash flow table:** no rule beat the current one (866 vs at most 860 of 974).

## Tests

333 tests pass, all on made-up data. Every fix came with a test that fails on the old code.

## Safety

- No real values in code, tests, docs, commits or pull requests. Every probe printed counts only and was screened
  for amounts and account labels.
- **27 November 2026:** an error message from a probe printed one MoneyThumb deposit date into the chat (no
  name, amount or account; no other service). It was reported to Tuba the same day. Since then every probe runs
  through a wrapper that prints only the error type, never its message.

## Next steps (decisions for Tuba)

1. **Freeze version 2** as tag `final-v2` (reader, classifier, tables and `models_v2` unchanged after it).
2. **The test set is used once (CLAUDE.md, rule 9).** Running version 2 on the 297 test applications would be a
   second use. It needs approval first, and must be clearly labelled as a second use in any report. Without that
   approval, the version 2 numbers above (dev, held-out and July 2026) are the result.
