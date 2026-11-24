"""Measure the PDF reader on the dev applications against MoneyThumb's figures. Totals only.

Run from the repository folder, isolated (CLAUDE.md, data rule 3):

    .venv\\Scripts\\python.exe -I tools\\reader_eval.py

Reads %MT_DATA%\\raw\\r2_dev and %MT_DATA%\\work\\mt_csv (MT_DATA defaults to C:\\mt-data). Prints counts only,
every line screened; per-statement results go to %MT_DATA%\\work\\reader_out.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.reader_eval import evaluate, quiet, report  # noqa: E402
from mt.guard import TestSetRefused, refuse_test_set  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    quiet()
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Measure the reader on the dev PDFs (totals only).")
    p.add_argument("--data", type=Path, default=data)
    p.add_argument("--out", type=Path, default=None, help="default: <data>\\work\\reader_out")
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args(argv)
    out = args.out or args.data / "work" / "reader_out"
    try:
        refuse_test_set(args.data, out)
    except TestSetRefused:
        say("Refused: that path is part of the test set (used only by the final run).")
        return 2
    if not (args.data / "raw" / "r2_dev").is_dir():
        say("Dev PDF folder not found under the data folder.")
        return 2
    start = time.monotonic()
    try:
        totals = evaluate(args.data, out, REPO, workers=args.workers,
                          progress=lambda n, total: say(f"  ... {n} of {total} PDFs"))
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(totals, time.monotonic() - start):
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
