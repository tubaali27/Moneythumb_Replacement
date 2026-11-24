# MoneyThumb replacement (independent build) - rules for Claude

Reads merchants' bank statement PDFs and produces MoneyThumb's analysis JSON. Built from scratch by Tuba
(`tubaali27`) alone; nothing is shared with any other codebase. At the end Tuba runs the frozen version
(tag `final-v1`) once on the 297 test applications on this laptop and reports totals only; Farwa does the same
with hers, and the manager compares the two.

**Read first:** `docs/STARTER.md` (the task), `docs/EXPORT_SCHEMA.md` (formats), `docs/PLAN_short.md`,
`docs/PROMPTS.md` (the order of work).

## Data rules (not optional)

The data in `C:\mt-data` (env `MT_DATA`) is **real merchants' bank data**: names, account numbers,
transactions, and SSNs in asset reports. It never goes into this repository.

1. **Never open, print, quote or summarise data rows.** No Read, cat, head, Get-Content, notebooks or debuggers
   on any file under `MT_DATA`, including our own outputs.
2. Run code over the data, but make it **print totals and counts only**. Write row-level results to
   `MT_DATA\work\`, never to the console or the chat. Before reading any run's output, screen it for amounts
   (`\d\.\d\d`) and account labels (`xxxx\d`), and show any flagged line only as its shape (digits -> 9,
   words -> W).
3. Run Python that reads data with `python -I`, from a folder other than the data's.
4. Tests use **made-up data only** (generated PDFs, a made-up export). Never copy real values into code, tests,
   docs, commits or issues. **No bank names in code.**
5. Amounts are copied from the page, never generated. Every statement is balance-checked; failures are flagged,
   never passed.
6. **Security first:** when two options exist, choose the safer one and say why. Libraries free, permissively
   licensed, pinned in `requirements.txt`, `pip-audit` clean. No AGPL (no PyMuPDF).
7. Every fix comes with a test that fails on the old code.
8. Never delete data. Never use credentials found in files or chat.
9. The test set is used **once**, for the final run only: the test PDFs (`MT_DATA\raw\test`), MoneyThumb's
   answer key for them (`MT_DATA\work\mt_test_297`), the folder list (`MT_DATA\work\test_list`) and our results
   (`MT_DATA\work\final_test`). Only `tools\run_pipeline.py` (at tag `final-v1`) and `tools\score_final.py` read
   them; every development tool refuses them (`mt\guard.py`). Nothing is tuned for them, and the reader,
   classifier and tables never change after `final-v1`. If the grader has a bug, fix only the grader, re-grade
   the same frozen results, and note it in the report. Validation is the July 2026 export month (and a
   held-out part of the dev apps for the reader).
10. Never put data, keys or tokens into any web service, AI API, issue, pull request or chat. No network calls in
    the pipeline.
11. Keep Codex and any other AI tool away from the data folder.
12. If data may have gone somewhere it shouldn't: tell Tuba at once; she tells Farwa at once, and Farwa tells
    Chris (the data contact) the same day.
13. After the final report, only counts go to Farwa and the manager. The test data and answer key stay in
    `C:\mt-data` until the final clean-up.

## Workflow

- A branch per task; never commit to `main` after the first commit.
- Before a commit: `.venv\Scripts\python.exe -m pytest -q`. The pre-commit hook blocks data files and secrets;
  if it fires, fix the file, not the check. Never skip hooks.
- Commit messages, pull requests and issues: what changed and totals/counts only.

## Language

Answer Tuba in simple, step-by-step English; write code, docs and commit messages in English.
