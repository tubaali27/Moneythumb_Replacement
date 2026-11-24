# MoneyThumb replacement: independent build (starter pack)

**For:** Tuba (`tubaali27`) · **Date:** 10 November 2026 · **From:** Farwa (`farwaharoon195`)

This pack holds **no merchant data**: only the task, the formats, the rules and starting prompts. The real data
comes separately on an encrypted hard drive (§5).

## 1. The decision

The manager decided on 10 Nov that two people build the whole project **independently**, each on their own laptop
and in their own repository: Farwa in hers, and you in yours, **from scratch**. Nothing is shared between the two
codebases. At the end, **both versions run on the same 297 test applications** on Farwa's laptop. Only totals are
compared, and the manager chooses.

## 2. The goal

MoneyThumb takes a merchant's 3-4 monthly **bank statement PDFs** (or one **Plaid asset report** PDF) and returns
an analysis JSON. We build our own system that gives **the same JSON from the same PDFs**, cheaper, plus page
references, a confidence flag and fraud signals.

Two halves:
1. **Reading:** PDFs → transactions per statement (date, description, amount, direction, running balance, page),
   with opening and closing balances. **Every statement must be balance-checked**: opening + credits − debits =
   closing, to the cent. A statement that does not balance is flagged, never passed. **Amounts are copied from the
   page, never generated** (no AI writes numbers).
2. **Analysis:** transactions → categories (true revenue, untrue, transfers in/out, MCA with lender name, NSF,
   overdraft, returned), day and month tables, 27 metrics, and the final MoneyThumb-shaped JSON.

Some PDFs have broken text or are scanned (about 2%); they need OCR later. Start with text PDFs.

## 3. What MoneyThumb produces (the answer key)

The MoneyThumb export (`statementdata.zip`) has one record per analysis, about 98,000 since May 2024. The record's
`data` field is the full MoneyThumb JSON **stored as a string**:

```
{
  "metrics":   { "metricdata": [ [name, value, second value], ... 27 rows ] },
  "<section>": { "columns": [...], "labels": [...], "data": [ {row}, ... ], "total": "..." },   <- 19 sections
  "_metadata": { "someTransactionsExcludedDueToValidationFailures", "missingBalanceData",
                 "numFileConversionsInProgress", "warnings" }
}
```

The zip structure, every section's field names, and the number and date formats are in `EXPORT_SCHEMA.md` (in
this pack). Formats follow that file.

**The 27 metrics:**
- **Revenue and expenses:** Revenue; True Revenue; Non-True Revenue; Expenses; Profit; Total Revenue; Total
  Expenses; Total True Expenses; Total True Profit; Average Monthly Net Revenue; Minimum Monthly True Revenue;
  Average True Revenue (Recent); Average Monthly Factoring Revenue; Average Monthly Credit Card Revenue; Average
  Monthly Deposit Count.
- **Balances and cash flow:** Balance/Days Negative; Combined Days Negative; Low Days; True Balance; Months Since
  Last Negative Balance; Average Daily Cash Flow; Days with Returns; Total Days Parsed.
- **Debt:** MCA Withhold Percent; Total Debt Withdrawals; DTI Percent; Debt Service Coverage Ratio.

**Key sections:**

| Section | One row per | Use |
|---|---|---|
| `accountslist` | account per statement | each statement's `starting_balance`, `ending_balance`, `total_credits`, `total_debits`, `#_credits`, `#_debits`, plus 100+ category totals: the answer key for the reader and for categories |
| `credittrans` | every deposit | the list of credits. **Debits have no complete list**; check them through `accountslist` totals and `dailybalance` |
| `truecredittrans`, `untruecredittrans` | deposit | true / non-true revenue labels |
| `xferitrans`, `xferotrans` | transfer | transfers in / out (+ `matches`) |
| `mcatrans` | MCA funding (+) or payment (−) | MCA label and `lender` |
| `nsftrans`, `overtrans`, `returnedtrans` | fee / item | NSF, overdraft, returned |
| `largetrans`, `reptrans` | transaction | large and repeating flags |
| `dailybalance`, `dailycashflow` | day | per account `<acct>_balance` / `_true_balance`, `<acct>_cash_flow` / `_true_cash_flow` |
| `monthlycashflow`, `monthlynegativedays`, `monthlymca`, `monthlyrecovery` | month | month tables |
| `thumbprints` | account | MoneyThumb's score |

**Points to know:**
- **"True" means after removing non-true revenue.** The true balance is what the balance would be if non-revenue
  deposits, such as owner transfers, had not come in.
- **Column names in the wide tables contain the account label** (`xxxx1234_cash_flow`), so the columns differ per
  application.
- An empty section is exported with no rows and only a total. MoneyThumb writes `0.00` as the total of balance and
  cash-flow tables; it means nothing.
- **Asset reports:** MoneyThumb cuts them into calendar months and leaves out **Pending** transactions. Use
  `accountslist` `start_date` to `ending_date`, not the calendar month.

## 4. Splits (keep them; the final comparison depends on it)

> **Changed on 23-24 November 2026:** the final run is no longer on Farwa's laptop. Tuba downloaded the 297 test
> applications from R2 and received MoneyThumb's Aug-Sep 2026 answer key; both are on her laptop and are used
> once, by the frozen version (tag `final-v1`). Each side scores its own version with the same rule and reports
> counts only. Data incidents: Tuba -> Farwa at once -> Chris (data contact) the same day. See CLAUDE.md
> rules 9, 12 and 13 and RUNNING.md. The rest of this page is the original brief.

| Split | Reading (PDFs) | Analysis (export records) | Use |
|---|---|---|---|
| Development / training | the 141 dev applications (October 2026) on the drive | export months May 2024 - June 2026 | build and fix freely |
| Validation | none yet (Farwa's validation batch is not copied); hold out part of the dev apps if you need one | July 2026 | measure after each change |
| **Test** | **297 applications on Farwa's laptop only** | **Aug-Sep 2026: not on the drive** | run once, at the end, on Farwa's laptop |

You never see the test data. That keeps the final comparison fair for both versions.

## 5. The data on the drive

What the folders hold (Farwa copies them):

```
<drive>\moneythumb-data\
  raw\statementdata_upto_2026-07.zip      the MoneyThumb export, months May 2024 - July 2026 only (~1.5 GB)
  raw\r2_dev\<number>_<application_id>\    the 141 dev applications' PDFs (670 PDFs, ~186 MB)
  work\mt_csv\<number>_<application_id>\   MoneyThumb's figures for each of those 141 (~3 MB)
  work\index\batch_dev.txt                 the list of the 141 dev folders
```

Each `mt_csv` folder holds two CSVs, `<folder>_accountslist.csv` and `<folder>_credittrans.csv` (UTF-8 with
BOM): each statement's balances and totals, and every deposit. That is the answer key for the reader. The dev
applications are from October 2026, which is not in the export copy, so their other sections are not on the drive.
The analysis half learns from the export instead.

**Data rules (the same as on Farwa's side):**
1. This is **real merchants' bank data**: names, account numbers, transactions, and SSNs in asset reports.
2. Copy it into one folder **outside OneDrive** (for example `C:\mt-data`), and point your code at it with an
   environment variable (`MT_DATA`). It never goes into git, email, chat, cloud drives, Colab, or public AI chat
   tools.
3. **Your AI assistant runs code over the data but sees totals and counts only**, never rows, descriptions, names
   or amounts. Write row-level output to files under `MT_DATA\work\`, never to the console.
4. Tests use **made-up data only**: generated PDFs and a made-up export.
5. Keep **Codex and any other AI tool away** from the data folder.
6. Lock the screen when you leave (Win + L). Crew Agent takes screenshots of work sessions, so keep data rows off
   the screen.
7. When the project ends, delete the data and tell Farwa. If data may have gone somewhere it shouldn't, tell
   Farwa the same day.

## 6. Suggested order

1. Set up a new **private** GitHub repo with 2FA, a Python 3.11 venv, pytest, and a pre-commit check that blocks
   data files (PDF, CSV, JSON, zip, gz) and anything over 1 MB.
2. Index the export (counts only): records per month, sections present, records with errors.
3. Reader for text PDFs plus the balance check. Measure against `accountslist` on the 141 dev apps: how many
   statements balance, and how many match MoneyThumb's four figures (opening, closing, credits, debits).
4. Categories (B1): train on May 2024 - June 2026, measure on July 2026, per category.
5. Day and month tables, then the 27 metrics, then the JSON in MoneyThumb's shape.
6. A command that compares your JSON with MoneyThumb's, field by field (totals only). Farwa runs it on the test
   set at the end.

## 7. For the final comparison

Your version must run on Farwa's laptop. Give her:
- a repo she can clone (read access);
- one command: `<your command> <pdf folder> <output folder>` that writes one MoneyThumb-shaped JSON per
  application;
- `requirements.txt` with pinned versions.

Farwa reviews the code before running it next to the data: it must print totals only and send nothing out over
the network.
