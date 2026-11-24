"""Compare our day/month tables and 27 metrics with MoneyThumb's, field by field. Counts only.

Run from the repository folder, isolated (CLAUDE.md, data rule 3):

    .venv\\Scripts\\python.exe -I tools\\compare_export.py --month 2026-06 --limit 400

Use a training month while building; July 2026 (--month 2026-07) is the measurement. Months 2026-08 and later
are refused.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.compare_export import report, run  # noqa: E402
from mt.export_index import FIRST_TEST_MONTH  # noqa: E402
from mt.guard import TestSetRefused, refuse_test_set  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Field-by-field comparison with MoneyThumb (counts only).")
    p.add_argument("--zip", type=Path, default=data / "raw" / "statementdata_upto_2026-07.zip")
    p.add_argument("--month", default="2026-06", help="export month, e.g. 2026-06 (2026-07 = the measurement)")
    p.add_argument("--limit", type=int, default=None, help="first N records only")
    args = p.parse_args(argv)
    try:
        refuse_test_set(args.zip)
    except TestSetRefused:
        say("Refused: that path is part of the test set (used only by the final run).")
        return 2
    if args.month >= FIRST_TEST_MONTH:
        say("Test months are never opened.")
        return 2
    if not args.zip.is_file():
        say("Export zip not found at the given path.")
        return 2
    start = time.monotonic()
    try:
        c = run(args.zip, args.month, args.limit, progress=lambda n: say(f"  ... {n} records"))
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    say(f"Export month {args.month}" + (f", first {args.limit} records" if args.limit else ""))
    for line in report(c):
        say(line)
    say(f"Done in {time.monotonic() - start:.0f} s.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
