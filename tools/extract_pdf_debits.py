"""Collect ordinary debits from the dev PDFs as extra training rows (see mt/pdf_labels.py). Counts only.

    .venv\\Scripts\\python.exe -I tools\\extract_pdf_debits.py

Needs %MT_DATA%\\work\\reader_out\\statements.tsv (tools\\reader_eval.py). Writes
%MT_DATA%\\work\\labels\\pdf_ordinary_debits.tsv.gz; tools\\train_categories.py adds it to training.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.guard import TestSetRefused, refuse_test_set  # noqa: E402
from mt.pdf_labels import ordinary_debits, write_rows  # noqa: E402
from mt.reader_eval import quiet  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    quiet()
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Ordinary debits from dev PDFs (counts only).")
    p.add_argument("--data", type=Path, default=data)
    p.add_argument("--out", type=Path, default=None, help="default: <data>\\work\\labels\\pdf_ordinary_debits.tsv.gz")
    args = p.parse_args(argv)
    out = args.out or args.data / "work" / "labels" / "pdf_ordinary_debits.tsv.gz"
    try:
        refuse_test_set(args.data, out)
    except TestSetRefused:
        say("Refused: that path is part of the test set (used only by the final run).")
        return 2
    if REPO.resolve() in out.resolve().parents:
        say("The output must not be inside the repository.")
        return 2
    tsv = args.data / "work" / "reader_out" / "statements.tsv"
    if not tsv.is_file():
        say("Run tools\\reader_eval.py first (statements.tsv not found).")
        return 2
    try:
        rows, counts = ordinary_debits(args.data, tsv)
        write_rows(rows, out)
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for k, v in sorted(counts.items()):
        say(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
