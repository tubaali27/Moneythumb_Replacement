"""Train the category model on the export's training months and measure it on July 2026. Counts only.

Run from the repository folder, isolated (CLAUDE.md, data rule 3):

    .venv\\Scripts\\python.exe -I tools\\train_categories.py [--credit-every 4]

Reads %MT_DATA%\\work\\labels\\transactions.tsv.gz; writes the model to %MT_DATA%\\work\\models.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))  # -I leaves the repository off sys.path; add it explicitly

from mt import categories as cat  # noqa: E402
from mt.category_eval import load, measure, report  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Train and measure the category model (counts only).")
    p.add_argument("--labels", type=Path, default=data / "work" / "labels" / "transactions.tsv.gz")
    p.add_argument("--models", type=Path, default=data / "work" / "models")
    p.add_argument("--credit-every", type=int, default=1, help="keep 1 in N training credits")
    p.add_argument("--debit-every", type=int, default=1, help="keep 1 in N training debits")
    p.add_argument("--max-rows", type=int, default=None, help="read only the first N rows (quick tries)")
    args = p.parse_args(argv)
    repo_r = REPO.resolve()
    if args.models.resolve() == repo_r or repo_r in args.models.resolve().parents:
        say("The model folder must not be inside the repository.")
        return 2
    if not args.labels.is_file():
        say("Labels file not found; run tools\\extract_labels.py first.")
        return 2
    start = time.monotonic()
    try:
        tc, td, vc, vd = load(args.labels, args.credit_every, args.debit_every, args.max_rows)
        say(f"Loaded in {time.monotonic() - start:.0f} s.")
        prec = cat.rule_precision(td)
        for kind, (n, ok) in prec.items():
            say(f"Rule '{kind}' on training debits: fires {n}, MoneyThumb agrees {ok}")
        model = cat.train(tc, td)
        say(f"Rules kept: {', '.join(model.rules) or 'none'}   lender keys learned: {len(model.lenders)}")
        model.save(args.models)
        scores = measure(cat.Model.load(args.models), vc, vd)  # measure the saved arrays, not the live object
    except Exception as exc:  # never print a message or traceback: they can hold data
        say(f"Failed: {type(exc).__name__}")
        return 1
    for line in report(scores, {"tc": len(tc), "td": len(td), "vc": len(vc), "vd": len(vd)}):
        say(line)
    say(f"Done in {time.monotonic() - start:.0f} s.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
