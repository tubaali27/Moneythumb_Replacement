"""Score the final run against MoneyThumb's answer key (SCORING_RULE_FOR_FINAL_RUN.md). Counts only.

    .venv\\Scripts\\python.exe -I tools\\score_final.py --ours <our JSON folder> --zip <answer key zip>
        --list <batch_heldout.txt> [--pipeline-log <run_pipeline output>] [--note "..."]

Used once, on the frozen final-run results (RUNNING.md). Prints per section: applications equal out of all listed,
and out of the fully read ones, with row counts. Never prints ids, names, accounts or amounts.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt.score_final import report, score  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Score the final run (counts only).")
    p.add_argument("--ours", type=Path, required=True, help="folder with our <folder>.json files")
    p.add_argument("--zip", type=Path, required=True, help="MoneyThumb's export for the test applications")
    p.add_argument("--list", type=Path, required=True, help="the list of test folders (batch_heldout.txt)")
    p.add_argument("--pipeline-log", type=Path, default=None, help="run_pipeline's printed totals, saved to a file")
    p.add_argument("--note", action="append", default=[], help="a note for the report (e.g. a grader fix)")
    args = p.parse_args(argv)
    if not (args.ours.is_dir() and args.zip.is_file() and args.list.is_file()):
        say("A required file or folder was not found (--ours, --zip, --list).")
        return 2
    try:
        s = score(args.ours, args.zip, args.list, args.pipeline_log)
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(s, args.note):
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
