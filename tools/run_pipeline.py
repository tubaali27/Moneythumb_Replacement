"""One command: bank statement PDFs -> one MoneyThumb-shaped JSON per application. Totals only on screen.

    .venv\\Scripts\\python.exe -I tools\\run_pipeline.py <pdf folder> <output folder>

<pdf folder>: one sub-folder of PDFs per application (named like <number>_<application_id>).
<output folder>: gets <sub-folder name>.json for each application. Must be outside this repository.
The category model is read from %MT_DATA%\\work\\models (or --models). See RUNNING.md.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.pipeline import report, run  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="PDFs -> MoneyThumb-shaped JSON per application (totals only).")
    p.add_argument("pdf_folder", type=Path)
    p.add_argument("output_folder", type=Path)
    p.add_argument("--models", type=Path, default=data / "work" / "models", help="folder with categories.npz/.json")
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args(argv)
    if not args.pdf_folder.is_dir():
        say("PDF folder not found.")
        return 2
    if not (args.models / "categories.npz").is_file() or not (args.models / "categories.json").is_file():
        say("Category model not found (categories.npz and categories.json). See RUNNING.md.")
        return 2
    start = time.monotonic()
    try:
        totals = run(args.pdf_folder, args.output_folder, args.models, REPO, args.workers,
                     progress=lambda n, total: say(f"  ... {n} of {total} applications"))
    except ValueError as exc:
        say("Stopped: the output folder must be outside the repository." if "repository" in str(exc)
            else f"Failed: {type(exc).__name__}")
        return 2
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(totals, time.monotonic() - start):
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
