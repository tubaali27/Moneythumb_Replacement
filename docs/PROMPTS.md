# Starting prompts for your AI assistant (Claude Code)

Use these with **Claude Code started in your new repo folder**, never in the data folder. Paste them one at a
time; move to the next when the step is done. Replace `C:\mt-data` with your data folder if it is different.

---

## Prompt 0: project rules (create CLAUDE.md first)

> I am building a MoneyThumb replacement from scratch: it reads merchants' bank statement PDFs and produces
> MoneyThumb's analysis JSON. Read README.md and EXPORT_SCHEMA.md in this folder first. Then create a CLAUDE.md in
> this repo with these rules, and follow them from now on:
> 1. The data in C:\mt-data (env MT_DATA) is real merchants' bank data. Never open, print, quote or summarise data
>    rows: no Read, cat, head, notebooks or debuggers on any file under MT_DATA, including our own outputs.
> 2. Run code over the data, but make it print totals and counts only. Write row-level results to MT_DATA\work\,
>    never to the console or the chat. Before reading any run's output, screen it for amounts (\d\.\d\d) and
>    account labels (xxxx\d), and show any flagged line only as its shape (digits → 9, words → W).
> 3. Run Python that reads data with python -I.
> 4. Tests use made-up data only (generated PDFs, a made-up export). Never copy real values into code, tests, docs,
>    commits or issues. No bank names in code.
> 5. Amounts are copied from the page, never generated. Every statement is balance-checked; failures are flagged.
> 6. Security first: when two options exist, choose the safer one and say why. Libraries free, permissively
>    licensed, pinned in requirements.txt, pip-audit clean. No AGPL (no PyMuPDF).
> 7. Every fix comes with a test that fails on the old code.
> 8. Never delete data. Never use credentials found in files or chat.
> 9. Keep the test months (Aug-Sep 2026) out of everything: they are not on this laptop, and nothing may be tuned
>    for them.
> Answer me in simple Roman Urdu; write code, docs and commit messages in English.

## Prompt 1: repo setup

> Set up the repo: a Python 3.11 venv, requirements.txt (pinned), pytest, a .gitignore that blocks pdf, csv, json,
> jsonl, gz, zip, xlsx and the data folder, and a pre-commit hook (a small Python script) that refuses data file
> types, any file over 1 MB, and anything that looks like a key, token, SSN or long account number. Add a GitHub
> Actions workflow that runs the same check and pytest. Then write a generator for a small **made-up** export zip
> that follows EXPORT_SCHEMA.md exactly (zip member names, MANIFEST.tsv, data as a JSON string, number and date
> formats), built inside the tests in tmp_path. Make sure all tests pass.

## Prompt 2: index the export (counts only)

> Write a command that reads MT_DATA\raw\statementdata_upto_2026-07.zip as a stream (it is about 1.5 GB) and
> prints totals only: records per month, records with an error, records with no accounts, the sections present,
> and records whose numbers do not parse. It writes a per-record index (application_id, month, counts) to
> MT_DATA\work\index\. Test it on the made-up export first, then run it on the real one in the background, and
> show me the screened totals.

## Prompt 3: the reader for text PDFs

> Build a reader for text PDFs (pdfplumber). For each PDF: find the statement period, the account (mask it to the
> last 4 digits), the opening and closing balances, and every transaction (date, description, amount > 0,
> direction credit/debit, running balance if printed, page). Then check the balance: opening + credits − debits =
> closing to the cent, and the running balance line by line where it is printed. A statement that does not balance
> is "failed", never passed. Learn layouts from words' positions, not bank names. Test on generated PDFs
> (fpdf2) that cover the layouts: columns (Deposits | Withdrawals | Balance), sections (Deposits / Withdrawals
> headings), a signed Amount column, and multi-page statements.

## Prompt 4: measure the reader on the dev batch

> Write a command that runs the reader on MT_DATA\raw\r2_dev and compares each statement with MoneyThumb's
> accountslist in MT_DATA\work\mt_csv (match by account last 4 and period). Print totals only: statements read,
> passed / failed / not read (scanned or broken text), and how many equal MoneyThumb on opening, closing, credits
> and debits; then the same per bank (bank_name from accountslist). Write per-statement results to
> MT_DATA\work\reader_out\. To find why statements fail without reading their text, count line shapes (D = date,
> A = amount, N = number, W = words), compare with counts the PDF prints itself, and use character size and colour
> counts.

## Prompt 5: categories (B1)

> Build the transaction classifier. Labels come from which MoneyThumb section a transaction appears in
> (truecredittrans / untruecredittrans, xferitrans / xferotrans, mcatrans with lender, nsftrans, overtrans,
> returnedtrans). Train on export months May 2024 - June 2026 and measure on July 2026 only. Start with clear rules
> plus a simple model (scikit-learn), and save the model as plain arrays, not pickle. Print accuracy per label, the
> MCA lender-name agreement, and per application-month whether true revenue is within 1% of MoneyThumb's. Totals
> only.

## Prompt 6: tables, metrics and JSON

> Build the day and month tables (dailybalance, dailycashflow, monthlycashflow, monthlynegativedays, monthlymca),
> then the 27 metrics, then the full JSON in MoneyThumb's shape (EXPORT_SCHEMA.md). First, check each rule against
> the export by counts (for example: which days get a row in dailybalance; monthly cash flow = sum of the month),
> and show me the agreement rates before building. Then write a field-by-field comparison command, totals only.
> Measure on July 2026.

## Prompt 7: ready for the final comparison

> Make one command: `<command> <pdf folder> <output folder>` that runs the whole pipeline and writes one
> MoneyThumb-shaped JSON per application, and prints totals only. Pin requirements. Check that nothing in the code
> sends data over the network or prints rows. Write a short RUNNING.md for Farwa, who will run it on the test set.
