"""Compare our JSON files (from tools/run_pipeline.py) with MoneyThumb's records for the same applications.
Counts only.

    .venv\\Scripts\\python.exe -I tools\\compare_totals.py <our output folder>

Reads the export zip and its index under %MT_DATA% (test months are never opened).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.compare_totals import report, run  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Our JSON vs MoneyThumb's, per statement and metric (counts only).")
    p.add_argument("our_folder", type=Path)
    p.add_argument("--zip", type=Path, default=data / "raw" / "statementdata_upto_2026-07.zip")
    p.add_argument("--index", type=Path, default=data / "work" / "index" / "export_index.tsv")
    p.add_argument("--mt-csv", type=Path, default=data / "work" / "mt_csv",
                   help="MoneyThumb CSVs per folder, for applications not in the export")
    p.add_argument("--final-test-run", action="store_true",
                   help="also read the test months: only for the final run on the test laptop")
    args = p.parse_args(argv)
    csv_root = args.mt_csv if args.mt_csv.is_dir() else None
    have_export = args.zip.is_file() and args.index.is_file()
    if not args.our_folder.is_dir() or not (have_export or csv_root):
        say("A required file or folder was not found (our folder, and the export zip and index or the CSV folder).")
        return 2
    try:
        if args.final_test_run:
            say("Final test run: the test months are read.")
        c = run(args.our_folder, args.zip if have_export else None, args.index if have_export else None, csv_root,
                final_run=args.final_test_run)
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(c):
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
