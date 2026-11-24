"""Why do dev statements fail? Line masks and counts only (see mt/diag.py). Dev folders only.

    .venv\\Scripts\\python.exe -I tools\\reader_diag.py                 # groups by bank, with counts
    .venv\\Scripts\\python.exe -I tools\\reader_diag.py --group 3       # line masks of group 3's failures

Needs %MT_DATA%\\work\\reader_out\\statements.tsv from tools\\reader_eval.py. Every printed line is screened.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from mt.diag import decision_masks, dev_groups, group_masks, ranked, summary_lines  # noqa: E402
from mt.reader_eval import quiet  # noqa: E402
from mt.guard import TestSetRefused, refuse_test_set  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    quiet()
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, default=data)
    p.add_argument("--group", type=int, default=None)
    p.add_argument("--status", default="failed,not_read", help="statuses to look at, comma-separated")
    p.add_argument("--top", type=int, default=40)
    p.add_argument("--no-x", action="store_true", help="masks without column positions")
    p.add_argument("--decisions", action="store_true", help="masks per reader decision")
    p.add_argument("--only", default="", help="decisions to show, comma-separated")
    args = p.parse_args(argv)
    try:
        refuse_test_set(args.data)
    except TestSetRefused:
        say("Refused: that path is part of the test set (used only by the final run).")
        return 2
    tsv = args.data / "work" / "reader_out" / "statements.tsv"
    if not tsv.is_file():
        say("Run tools\\reader_eval.py first (statements.tsv not found).")
        return 2
    try:
        groups = dev_groups(args.data, tsv)
        if args.group is None:
            lines = summary_lines(groups)
        else:
            items = next((it for n, _, it in ranked(groups) if n == args.group), None)
            if items is None:
                say("No such group.")
                return 2
            statuses = tuple(args.status.split(","))
            if args.decisions:
                only = tuple(x for x in args.only.split(",") if x)
                lines = decision_masks(args.data, items, statuses, args.top, not args.no_x, only)
            else:
                lines = group_masks(args.data, items, statuses, args.top, not args.no_x)
    except Exception as exc:
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in lines:
        say(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
