# Running the MoneyThumb replacement

This turns a folder of bank statement PDFs into one MoneyThumb-shaped JSON file per application. The screen shows
totals only. Nothing is sent over the network.

## What you need

1. **Windows** with **Python 3.11** (`py -3.11 --version` shows `Python 3.11.x`).
2. **This repository** (the code), e.g. in `C:\mt\moneythumb`.
3. **The category model**: two files, `categories.npz` and `categories.json`. They are learned from real data, so
   they are **not** in the repository. Get them from Tuba's laptop (`C:\mt-data\work\models`) on a USB stick,
   never by email, chat or cloud storage. Put them in `C:\mt-data\work\models` on your laptop.
4. **The PDFs**: one sub-folder per application, named like `<number>_<application_id>`, for example:

```
C:\mt-data\raw\test\
    10001_abc123\   statement1.pdf  statement2.pdf ...
    10002_def456\   ...
```

## Set up (once)

Open **PowerShell** and run these lines one by one:

```
cd C:\mt\moneythumb
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.txt
.venv\Scripts\python.exe -m pytest -q
```

The last line runs the tests on made-up data only. It must end with `passed` and no `failed`.

## Run

```
cd C:\mt\moneythumb
.venv\Scripts\python.exe -I tools\run_pipeline.py C:\mt-data\raw\test C:\mt-data\work\pipeline_test
```

- The first folder is the PDFs; the second is where the JSON files go. The output folder must be **outside**
  `C:\mt\moneythumb` (the command refuses otherwise).
- Keep `-I` in the command: it makes Python ignore files in the current folder.
- If the model is somewhere else, add `--models <folder>`.
- About 1 second per PDF on a normal laptop.

The screen shows totals only, for example:

```
Applications: 141   PDFs: 502   JSON files written: 141
Statements: passed ..., failed the balance check ..., not read ...
```

## What is in each JSON file

`<output folder>\<application folder>.json` holds `application_id`, `folder` and `data`. `data` has MoneyThumb's
sections (`accountslist`, `credittrans`, `dailybalance`, `metrics` with the 27 metrics, ...).

- **Every statement is balance-checked** (opening + credits - debits = closing). Only statements that pass are
  used. If any statement was left out, `data._metadata.someTransactionsExcludedDueToValidationFailures` is `true`
  and `data._metadata.warnings` says why (codes only, for example `statement_not_used_balance_mismatch`,
  `pdf_not_read`).
- Amounts are copied from the PDFs, never made up.
- Scanned PDFs (pictures, no text) cannot be read yet; they show as `statement_not_used_no_text`.

## Comparing with MoneyThumb (totals only)

If MoneyThumb's results for the same applications are on the laptop (the export zip and its index under
`C:\mt-data`, or per-folder CSVs in `C:\mt-data\work\mt_csv`):

```
.venv\Scripts\python.exe -I tools\compare_totals.py C:\mt-data\work\pipeline_test
```

It prints counts only: statements matched, how many have equal totals, and how many of the 27 metrics are equal.

## Data rules

- The JSON files contain real merchants' data. Keep them on this laptop. Do not open them in tools that upload
  data, and do not send them by email, chat or cloud.
- Do not copy PDFs, JSON files or the model into the repository. The commit check refuses them anyway.
- If anything might have gone where it should not: tell Tuba the same day.
