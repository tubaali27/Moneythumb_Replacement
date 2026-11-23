"""Index the MoneyThumb export, totals only.

Run from the repository folder, isolated (CLAUDE.md, data rule 3):

    .venv\\Scripts\\python.exe -I tools\\index_export.py

Defaults: zip = %MT_DATA%\\raw\\statementdata_upto_2026-07.zip, output = %MT_DATA%\\work\\index
(MT_DATA defaults to C:\\mt-data). Prints counts only; the per-record index goes to the output folder.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.export_index import run  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Index the MoneyThumb export (totals only).")
    p.add_argument("--zip", type=Path, default=data / "raw" / "statementdata_upto_2026-07.zip")
    p.add_argument("--out", type=Path, default=data / "work" / "index")
    p.add_argument("--final-test-run", action="store_true",
                   help="also read the test months: only for the final run on the test laptop")
    args = p.parse_args(argv)
    if not args.zip.is_file():
        say("Export zip not found at the given path.")
        return 2
    try:
        run(args.zip, args.out, REPO, say, final_run=args.final_test_run)
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
