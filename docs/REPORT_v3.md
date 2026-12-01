# Version 3 report (counts only)

Written 1 December 2026. Version 2 is frozen at tag `final-v2` (30 November 2026). Version 3 is everything
merged after it, pull requests 19 to 25. Only the **PDF reader** changed: the classifier, the tables and the
model folder (`MT_DATA\work\models_v2`, same sha256 as in the `final-v2` tag) are unchanged.

**The test set was not used for version 3.** Every number below comes from the dev PDFs: 141 applications,
1 in 5 held out (never looked at while fixing, only measured).

## Summary

| | Version 2 | Version 3 |
|---|---|---|
| Dev statements passing the balance check | 422 | **443** |
| Dev statements passed and equal to MoneyThumb on all four totals | 320 | **340** |
| Dev statements failing the balance check | 67 | **46** |
| Held-out statements passed | 120 | **126** |
| Held-out statements equal on all four totals | 113 | **119** |
| Statements that got worse | | **0** |

Every change was compared statement by statement with the run before it, on dev and held-out: no statement
went from passed to failed, and no total went from equal to unequal.

## What changed

| PR | Change | Dev passed | Dev all four equal | Held-out passed / equal |
|---|---|---|---|---|
| 19 | A section name on its table's header line (`Deposits Date ...`) is a heading, not an amount column; such a table has no balance column | 422 -> 426 | 320 -> 324 | unchanged |
| 20 | A summary `Previous Balance ... Current Balance` gives the opening and closing | 426 -> 430 | 324 -> 328 | unchanged |
| 21 | A `Number Date ... Amount` table right under a deposits heading lists deposits, not checks | 430 -> 433 | 328 -> 331 | unchanged |
| 22 | A "returned checks" section is credits, only when the statement then balances to the cent | 433 -> 438 | 331 -> 336 | 120 / 113 -> 124 / 117 |
| 23 | A one-row table repeating another row is dropped, only when the statement then balances to the cent | 438 -> 440 | 336 -> 338 | 124 / 117 -> 126 / 119 |
| 24 | In a history with no period, a date without a year takes the year nearest the row before it | 440 -> 442 | 338 -> 339 | unchanged |
| 25 | A one-row repeat may carry another date (same amount and direction), still only when that balances | 442 -> 443 | 339 -> 340 | unchanged |

Three of the changes (22, 23, 25) act only when the statement does not balance as read and balances to the
cent after the change. Amounts are always copied from the page; no change works out an amount.

## Checked and not changed

- **History months with no closing balance (21 on dev):** in every one, no row on the month's last date has
  a balance printed (the printout ends, or the page turns, before it). A closing could only be worked out from
  the rows, which data rule 5 forbids, so these months stay flagged.
- **History running-balance breaks (one layout, 4 statements):** about 1 in 9 balance checks break; in 13 of
  21 breaks, flipping one row would fix it, but those rows sit in the right column. The cause was not found.
- **One layout with dotted dates (`06.05.26`):** reading the dates gets every row, but the period, opening and
  closing lines use words outside the fixed word list the probes may count. No statement would pass, so the
  change was not kept.
- **Partial pages** (continuation pages, or deposits only): no opening or closing printed; left flagged.
- **Scanned PDFs** (4 dev, 7 held-out): need OCR, not built.

## Tests

345 tests pass, all on made-up data. Every fix came with a test that fails on the old code.

## Safety

- No real values in code, tests, docs, commits or pull requests. Probes printed counts and line shapes only
  (digits as 9, other words as W), and every output was screened for amounts and account labels.
- **1 December 2026:** one command tried to print the column names of a MoneyThumb CSV under `MT_DATA`
  (against data rule 1). The permission check blocked it; nothing was printed or sent. Reported to Tuba the
  same day.

## Next steps (decisions for Tuba)

1. **Freeze version 3** as tag `final-v3`. Run it with `--models C:\mt-data\work\models_v2`.
2. **The test set is used once (CLAUDE.md, rule 9).** Running version 2 or 3 on the 297 test applications would
   be a second use: it needs approval first and must be labelled as a second use in any report.
