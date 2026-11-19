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
    args = p.parse_args(argv)
    for path in (args.our_folder, args.zip, args.index):
        if not path.exists():
            say("A required file or folder was not found (our folder, export zip or index).")
            return 2
    try:
        c = run(args.our_folder, args.zip, args.index, args.mt_csv if args.mt_csv.is_dir() else None)
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(c):
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
