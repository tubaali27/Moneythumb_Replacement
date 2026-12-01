# Progress

Totals and percentages only. No data, names or account numbers. Updated with each step.

## Steps (docs/PROMPTS.md)

| Step | What | Status |
|---|---|---|
| 1 | Repo setup: pinned libraries, tests, commit check, CI | done |
| 2 | Index the MoneyThumb export | done |
| 3 | PDF reader with a balance check on every statement | done |
| 4 | Measure and improve the reader on the dev applications | done (more possible later) |
| 5 | Transaction categories | done (more possible later) |
| 6 | Day and month tables, 27 metrics, MoneyThumb-shaped JSON | first version done; metrics being improved |
| 7 | One command to run everything, RUNNING.md | done |
| - | Final run on the test set (Aug-Sep 2026), totals compared | done 24 Nov 2026 (tag `final-v1`); see below |

## Step 2: export index

- 87,995 records, May 2024 - July 2026 (July: 5,599). 0 records with errors flagged.
- Test months (2026-08 and later) are never opened by any tool.

## Steps 3-4: PDF reader

Statements equal to MoneyThumb on all four totals (opening, closing, credits, debits).
Dev = 141 applications (502 PDFs, 508 MoneyThumb statements); held-out = 1 in 5 folders, never looked at or tuned on.

| Version | Dev exact | Held-out exact |
|---|---|---|
| First reader | 121 | 44 |
| Layout fixes, combined PDFs (7707ba7, saved baseline) | 188 | 56 |
| Period from dated balance lines (786463e) | 192 | 63 |
| Account numbers masked with @ or in digit groups (fb50a2f) | 206 | 88 |
| Invisible text (tiny white letters over the date column) ignored | 239 | 100 |
| Run-together fine print is not a heading; section totals decide minus-printed deposits | 248 | 100 |
| Activity printouts: Inflow / Outflow columns; history split into calendar months | 288 | 111 |

- Every statement the reader passes equals MoneyThumb, except 2 months split from activity printouts (dev). Those
  are matched to MoneyThumb by period only (the printouts print no account number): one MoneyThumb statement is
  of another account, the other uses a slightly different window. Failures are flagged, never passed.
- Every reader change is compared statement by statement with the previous commit: 0 statements got worse.

Known gaps:
- About 72 statements fail the balance check (59 dev, 13 held-out; was 159 before the invisible-text fix; 11 are
  months split from activity printouts). The largest group (21) has balance changes that no row we read explains.
- Activity printouts (online transaction history, no period or opening balance): MoneyThumb cuts them into
  calendar months, each from its first to its last row date (69 of 74 matched months). We do the same; a month's
  opening and closing are balances printed on the page. The first month has no balance printed before it and is
  left out; 22 dev months have no balance printed on their last day and fail.
- Scanned PDFs need OCR (not built yet).
- 29 combined PDFs (several accounts in one PDF) parked: at most about 5 statements to gain.
- About 113 MoneyThumb statements have no matching PDF in the dev folders.

## Step 5: categories

Trained on export months May 2024 - June 2026; measured on July 2026 (5,599 records, 0 applications seen in
training). Tuning used a slice of the training months, never July.

| Measure (July 2026) | First model (d886c20) | Now (a78aaf3) |
|---|---|---|
| True / non-true revenue, per credit | 97.8% | 97.9% |
| Credit kind (transfer in, MCA, returned, other) | 98.8% | 99.0% |
| Debit kind (transfer out, MCA, NSF, overdraft, other) | 98.3% | 98.2% |
| MCA fundings found | 57.3% | 81.7% |
| MCA payments found | 92.9% | 95.1% |
| MCA lender name agrees | 47.0% | 83.3% |
| True revenue per application-month within 1% | 85.7% | 88.1% |

Findings:
- Credits: every credit is in exactly one of true / non-true; section totals match MoneyThumb's statement
  totals in 99%+ of statements.
- MoneyThumb changed its rules: returned items stopped counting as true revenue in 2026-02, transfers in
  during 2026-06. The model follows the current rule.
- The export has no full list of debits, so "other" debits can only be checked on large and recurring ones.

## Step 6: tables, metrics, JSON

Rules were checked against the export first (training month 2026-06), then measured once on July 2026
(5,313 records). Input = each record's own statements and labelled transactions, so this measures the table and
metric logic, not the reader. (The export has no full debit list: unlisted debits are rebuilt from MoneyThumb's
daily cash flow.)

| Field (July 2026) | Agreement |
|---|---|
| Daily balance / true balance | 98.9% / 94.6% |
| Daily cash flow | 85.6% |
| Monthly cash flow | 94.6% |
| Negative-day date lists | 98.4% |
| Monthly MCA totals, counts, deposit dates | 99.8-100% |
| Statement totals (credits, true credits, MCA, NSF, returns) | 99-100% |
| Revenue / True Revenue / Non-True Revenue (monthly averages) | 97.2% / 97.6% / 98.4% |
| Expenses / Profit (limited by rebuilt debits) | 88.5% / 88.2% |
| Total Days Parsed, Low Days, Days with Returns, MCA Withhold % | 99.8-100% |
| Debt Service Coverage Ratio | 48% (rule not found yet) |

Findings: daily balance rows are business days (weekdays minus US bank holidays), daily cash flow rows are every
calendar day; "monthly" metrics are totals / months rounded to whole dollars, second value x 12, where
months = calendar days of the whole period / 30, rounded.

## Step 7: one command, end to end

`tools/run_pipeline.py <pdf folder> <output folder>` runs everything and writes one JSON per application (see
RUNNING.md). Only statements that pass the balance check are used; the others are left out and flagged in
`_metadata`. Code checks (tests): no network modules anywhere; only the screen prints.

Dev applications (141 folders, 670 PDFs), PDFs -> JSON -> compared with MoneyThumb's statement totals:

| | First run | Invisible-text fix | Fine print, section totals | Activity printouts |
|---|---|---|---|---|
| Statements that passed the balance check | 318 | 394 | 416 | 498 |
| ... failed / not read | 185 / 173 | 109 / 173 | 87 / 173 | 107 / 168 |
| Applications with no statement that passed | 57 | 40 | 39 | 20 |
| Matched to a MoneyThumb statement (account + start date) | 258 | 273 | 276 | 276 |
| ... equal on opening, closing, credits and debits | **258 of 258** | **273 of 273** | **276 of 276** | **276 of 276** |
| Passed but not matched (mostly no account number found) | 60 | 121 | 140 | 222 |

The months split from activity printouts have no account number, so this comparison (account + start date)
could not match them. Now a statement with no account number is matched by its period when it is the only one
and MoneyThumb has only one statement with that period. Same dev run, compared again: **397 matched, 395 equal on
all four** (the 2 that differ are the 2 printout months noted under Steps 3-4); ours with no MoneyThumb
statement 101.

Ready for the final run (RUNNING.md): a fresh clone installs with hashes and passes all tests; `pip-audit` finds no
known vulnerabilities; the index and comparison read the test months only with `--final-test-run`; the comparison
also works with MoneyThumb's per-folder CSVs alone.

"Not read" is mostly not a bank statement (application forms and the like: 142); 11 are scanned PDFs.
Dev PDFs run to October 2026 (the dev applications are from October 2026, see STARTER.md); the test-months
rule covers the export months and the 297 test applications.

The dev applications are not in the export, so their 27 metrics cannot be compared; the metric logic is measured
on July 2026 (Step 6).

## Final run on the test set (24 November 2026)

Run once, on this laptop, as RUNNING.md says. Code frozen at tag `final-v1` (`3a7d3be`) before the run; reader,
classifier and tables unchanged since. 297 test applications (1,234 PDFs, downloaded from R2; 0 differences on
check), against MoneyThumb's Aug-Sep 2026 answer key (297 records, 0 with an error). Graded once with
`tools/score_final.py` (SCORING_RULE_FOR_FINAL_RUN.md, the same rule as Farwa's); no grader fix after the run.
Before the tag the answer key was indexed once (counts only); no code changed because of it.

Pipeline: 297 JSON files; statements **passed 906, failed the balance check 305, not checked 320** ("not checked"
includes PDFs that are not statements); 53 applications with no passed statement. **181 of 297 applications
fully read** (every statement passed the balance check).

| Section | Equal / 297 | % | Equal / 181 fully read | % |
|---|---|---|---|---|
| metrics | 3 | 1.0% | 3 | 1.7% |
| accountslist | 74 | 24.9% | 73 | 40.3% |
| credittrans | 161 | 54.2% | 158 | 87.3% |
| truecredittrans | 110 | 37.0% | 108 | 59.7% |
| untruecredittrans | 116 | 39.1% | 109 | 60.2% |
| xferitrans | 184 | 62.0% | 159 | 87.8% |
| xferotrans | 59 | 19.9% | 55 | 30.4% |
| nsftrans | 204 | 68.7% | 155 | 85.6% |
| overtrans | 213 | 71.7% | 169 | 93.4% |
| returnedtrans | 187 | 63.0% | 153 | 84.5% |
| mcatrans | 56 | 18.9% | 47 | 26.0% |
| dailybalance | 56 | 18.9% | 55 | 30.4% |
| dailycashflow | 53 | 17.8% | 52 | 28.7% |
| monthlycashflow | 0 | 0.0% | 0 | 0.0% |
| monthlynegativedays | 79 | 26.6% | 78 | 43.1% |
| monthlymca | 51 | 17.2% | 42 | 23.2% |
| monthlyrecovery | 235 | 79.1% | 175 | 96.7% |

Notes:
- `monthlycashflow` is 0 because our rows carry an extra `date` column that MoneyThumb's rows do not have
  (seen from column-name shapes only), so no row can be equal. Not fixed: the code is frozen. A lesson for a
  next version, not to be tuned on this test set.
- `metrics` needs all 27 values of an application equal at once, so it is rarely equal.
- Choices the rule does not state: null = empty string; other text compared exactly; ISO dates compared as text.

## Version 2

Changes after `final-v1` (PRs 8-17), measured on dev PDFs and July 2026 only: see `docs/REPORT_v2.md`.
Frozen at tag `final-v2` (30 November 2026).

## Version 3 (after `final-v2`; dev and held-out only)

| Change | Dev passed | Dev all four equal | Held-out |
|---|---|---|---|
| Start (= `final-v2`) | 422 | 320 | 120 passed, 113 equal |
| A section name on its table's header line ('Deposits Date ...') is a heading, not an amount column; such a table has no balance column | 426 | 324 | unchanged |
| A summary table 'Previous Balance ... Current Balance' gives the opening and closing | 430 | 328 | unchanged |
| A 'Number Date ... Amount' table right under a deposits heading lists deposits, not checks | 433 | 331 | unchanged |
| A 'returned checks' section is credits only when the statement then balances to the cent | 438 | 336 | 124 passed, 117 equal |
| A one-row table repeating another row is dropped only when the statement then balances to the cent | 440 | 338 | 126 passed, 119 equal |
| In a history with no period, a date printed without a year takes the year nearest the row before it | 442 | 339 | unchanged |
| A one-row table repeating a row under another date (same amount and direction) is dropped when that balances | 443 | 340 | unchanged |

Compared statement by statement with the run before: 0 statements got worse.
Full report: `docs/REPORT_v3.md`. Frozen at tag `final-v3` (1 December 2026).

## Safety

- Real data stays in `MT_DATA` on the work laptop: never in the code, tests, docs, commits or any online service.
- Tests use made-up data only. Tools print totals only, and every output is screened for amounts and account labels.
- Models are saved as plain arrays (no pickle) under `MT_DATA`, never in the repository.
- 2026-11-17: a report printed column names holding bare 4-digit account endings (not caught by the screen);
  fixed so reports print fixed names only, with a test. Reported the same day.
