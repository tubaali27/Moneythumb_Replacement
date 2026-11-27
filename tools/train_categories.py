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
from mt.category_eval import DEFAULT_EVERY, load, measure, rates, report  # noqa: E402
from mt.guard import TestSetRefused, refuse_test_set  # noqa: E402
from mt.pdf_labels import load_rows  # noqa: E402
from mt.screen import say  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    data = Path(os.environ.get("MT_DATA", r"C:\mt-data"))
    p = argparse.ArgumentParser(description="Train and measure the category model (counts only).")
    p.add_argument("--labels", type=Path, default=data / "work" / "labels" / "transactions.tsv.gz")
    p.add_argument("--models", type=Path, default=data / "work" / "models")
    p.add_argument("--measure", choices=["tune", "val"], default="tune",
                   help="tune: the tuning slice of the training months (default); val: July 2026")
    p.add_argument("--scale", type=float, default=1.0, help="multiply the default 1-in-N sample sizes")
    p.add_argument("--max-rows", type=int, default=None, help="read only the first N rows (quick tries)")
    p.add_argument("--extra-debits", type=Path, default=data / "work" / "labels" / "pdf_ordinary_debits.tsv.gz",
                   help="ordinary debits from dev PDFs (tools/extract_pdf_debits.py); used if the file exists")
    args = p.parse_args(argv)
    try:
        refuse_test_set(args.labels, args.models, args.extra_debits)
    except TestSetRefused:
        say("Refused: that path is part of the test set (used only by the final run).")
        return 2
    repo_r = REPO.resolve()
    if args.models.resolve() == repo_r or repo_r in args.models.resolve().parents:
        say("The model folder must not be inside the repository.")
        return 2
    if not args.labels.is_file():
        say("Labels file not found; run tools\\extract_labels.py first.")
        return 2
    start = time.monotonic()
    try:
        every = {k: max(1, round(v * args.scale)) for k, v in DEFAULT_EVERY.items()}
        tc, td, vc, vd = load(args.labels, every, args.max_rows, args.measure)
        say(f"Measuring on: {'July 2026' if args.measure == 'val' else 'tuning slice of the training months'}")
        say(f"Loaded in {time.monotonic() - start:.0f} s.")
        prec = cat.rule_precision(td)
        for kind, (n, ok) in prec.items():
            say(f"Rule '{kind}' on training debits: fires {n}, MoneyThumb agrees {ok}")
        for name, (n, ok) in cat.untrue_rule_precision(tc).items():
            say(f"Rule '{name}' (not true revenue) on training credits since {cat.CURRENT_RULE_FROM}: fires {n}, "
                f"MoneyThumb agrees {ok}")
        for name, (n, ok) in cat.not_mca_rule_precision(td).items():
            say(f"Rule '{name}' (not an MCA payment) on training debits since its change: fires {n}, "
                f"MoneyThumb agrees {ok}")
        extra = load_rows(args.extra_debits) if args.extra_debits.is_file() else []
        say(f"Ordinary debits from dev PDFs added to training: {len(extra)}")
        model = cat.train(tc, td + extra, rates=rates(every))
        say(f"Rules kept: {', '.join(model.rules) or 'none'}   lender keys learned: {len(model.lenders)}   "
            f"lender phrases: {len(model.lender_phrases)}   MCA phrases: {len(model.mca_phrases)}")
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
