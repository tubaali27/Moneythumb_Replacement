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
| 6 | Day and month tables, 27 metrics, MoneyThumb-shaped JSON | next |
| 7 | One command to run everything, RUNNING.md | to do |
| - | Final run on the test set (Aug-Sep 2026), totals compared | at the end |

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

- Every statement the reader passes equals MoneyThumb; failures are flagged, never passed.
- Every reader change is compared statement by statement with the previous commit: 0 statements got worse.

Known gaps:
- About 159 statements fail the balance check (some transactions read wrong).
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

## Safety

- Real data stays in `MT_DATA` on the work laptop: never in the code, tests, docs, commits or any online service.
- Tests use made-up data only. Tools print totals only, and every output is screened for amounts and account labels.
- Models are saved as plain arrays (no pickle) under `MT_DATA`, never in the repository.
