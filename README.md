# MoneyThumb replacement (independent build)

Reads merchants' bank statement PDFs and produces MoneyThumb's analysis JSON, plus a balance check on every
statement.

- The task and the rules: `docs/STARTER.md`, `CLAUDE.md`
- The export's formats: `docs/EXPORT_SCHEMA.md`
- The order of work: `docs/PROMPTS.md`

The data is never in this repository. It lives in the folder named by the `MT_DATA` environment variable.

## Setup (Windows, Python 3.11)

```
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.txt
git config core.hooksPath .githooks
.venv\Scripts\python.exe -m pytest -q
```

The pre-commit hook (`tools/check_commit.py`) refuses data file types, files over 1 MB, and anything that looks
like a key, token, SSN, card or long account number. CI runs the same check, the tests and `pip-audit`.

## Running

See `RUNNING.md` (one command: PDFs -> one MoneyThumb-shaped JSON per application). Progress and
results: `docs/PROGRESS.md`.
