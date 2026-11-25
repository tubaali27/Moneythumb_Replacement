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

## Building the category model (version 2)

`final-v1` used the model in `C:\mt-data\work\models`; leave it there unchanged. Version 2 adds ordinary debits
read from the dev PDFs (the export lists only special debits, so the first model called too many debits MCA
payments or transfers out) and is saved to its own folder:

```
cd C:\mt\moneythumb
.venv\Scripts\python.exe -I toolseader_eval.py
.venv\Scripts\python.exe -I tools\extract_pdf_debits.py
.venv\Scripts\python.exe -I tools	rain_categories.py --measure val --models C:\mt-data\work\models_v2
```

Then run the pipeline with `--models C:\mt-data\work\models_v2`. Only dev folders are used (never the held-out
part or the test set).

## The final run on the test set (this laptop, once)

The test set is used once. The code is frozen at tag `final-v1` (reader, classifier and tables never change
after it). Only the two commands below read the test set; every development tool refuses it (`mt\guard.py`).

Where things are (all under `C:\mt-data`, never in the repository):

| What | Folder |
|---|---|
| The 297 test applications' PDFs (downloaded from R2) | `raw\test` |
| The list of the 297 folders and the scoring rule | `work\test_list\unpacked` |
| MoneyThumb's answer key (Aug-Sep 2026 export for the 297) | `work\mt_test_297\mt_test_297.zip` |
| Our results (JSON per application) and the run's printed totals | `work\final_test` |

1. Check out the frozen version and check that the tests pass:

```
git checkout final-v1
.venv\Scripts\python.exe -m pytest -q
```

2. Make the JSON files from the test PDFs, once, and keep the printed totals:

```
.venv\Scripts\python.exe -I tools\run_pipeline.py C:\mt-data\raw\test C:\mt-data\work\final_test\json > C:\mt-data\work\final_test\pipeline_totals.txt
```

3. Score them (counts only), with the grader from `main` (it does not change our results):

```
git checkout main
.venv\Scripts\python.exe -I tools\score_final.py --ours C:\mt-data\work\final_test\json --zip C:\mt-data\work\mt_test_297\mt_test_297.zip --list C:\mt-data\work\test_list\unpacked\batch_heldout.txt --pipeline-log C:\mt-data\work\final_test\pipeline_totals.txt
```

4. If the grader has a bug: fix only the grader (with a test on made-up data), run step 3 again on the same
   JSON files, and add `--note "<what was fixed>"`. Never run step 2 again.
5. Send only the report's counts to Farwa and the manager.

The scoring rule (`SCORING_RULE_FOR_FINAL_RUN.md`, the same as Farwa's): per section and per application, our
rows and MoneyThumb's latest record's rows must be the same multiset; out of all 297 (no output = not equal).
The report also gives each section out of the fully read applications (every statement passed the balance
check), and the balance-check counts. Row keys and number/date handling are listed in `mt\score_final.py`.

## Data rules

- The JSON files contain real merchants' data. Keep them on this laptop. Do not open them in tools that upload
  data, and do not send them by email, chat or cloud.
- Do not copy PDFs, JSON files or the model into the repository. The commit check refuses them anyway.
- If anything might have gone where it should not: tell Tuba at once; she tells Farwa at once, and Farwa tells
  Chris (the data contact) the same day.
