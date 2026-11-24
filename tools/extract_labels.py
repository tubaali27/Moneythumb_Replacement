"""Write labelled transactions from the MoneyThumb export for learning categories. Counts only on screen.

Run from the repository folder, isolated (CLAUDE.md, data rule 3):

    .venv\\Scripts\\python.exe -I tools\\extract_labels.py

Defaults: zip = %MT_DATA%\\raw\\statementdata_upto_2026-07.zip, output = %MT_DATA%\\work\\labels
(MT_DATA defaults to C:\\mt-data). Test months (2026-08 and later) are never opened.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.labels import extract, report  # noqa: E402
from mt.guard import TestSetRefused, refuse_test_set  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Labelled transactions from the export (counts only on screen).")
    p.add_argument("--zip", type=Path, default=data / "raw" / "statementdata_upto_2026-07.zip")
    p.add_argument("--out", type=Path, default=data / "work" / "labels")
    args = p.parse_args(argv)
    try:
        refuse_test_set(args.zip, args.out)
    except TestSetRefused:
        say("Refused: that path is part of the test set (used only by the final run).")
        return 2
    if not args.zip.is_file():
        say("Export zip not found at the given path.")
        return 2
    start = time.monotonic()
    try:
        totals = extract(args.zip, args.out, REPO, progress=lambda n: say(f"  ... {n} records"))
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(totals, time.monotonic() - start):
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
