"""Train the category model on the export's training months and measure it on July 2026. Counts only.

Reads ``MT_DATA\\work\\labels\\transactions.tsv.gz`` (written by tools/extract_labels.py). Training rows are a
fixed sample (same rows every run); every July row is measured. The model goes to ``MT_DATA\\work\\models``.
"""

from __future__ import annotations

import csv
import gzip
import sys
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from mt import categories as cat

csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))


TUNE_FROM = "2026-01"  # the tuning slice: 1 in TUNE_EVERY records of these training months, never trained on
TUNE_EVERY = 10
# default sample: keep 1 in N training rows of each (side, kind); rare kinds are kept more often
DEFAULT_EVERY = {("credit", "other"): 16, ("credit", "xfer_in"): 4, ("credit", "mca_in"): 1,
                 ("credit", "returned"): 2, ("debit", "other"): 20, ("debit", "xfer_out"): 8,
                 ("debit", "mca_out"): 4, ("debit", "nsf"): 2, ("debit", "overdraft"): 4}


def _keep(r: dict, i: int, every: int) -> bool:
    return every <= 1 or zlib.crc32(f"{r['export_month']}:{r['record']}:{i}".encode()) % every == 0


def is_tune(r: dict) -> bool:
    return (r["split"] == "train" and r["export_month"] >= TUNE_FROM
            and zlib.crc32(f"tune:{r['export_month']}:{r['record']}".encode()) % TUNE_EVERY == 0)


def rates(every: dict) -> dict:
    """(side, kind) -> share of rows kept, for the model's prior correction."""
    return {k: 1 / max(v, 1) for k, v in every.items()}


KEEP = ("split", "export_month", "record", "application_id", "app_in_train", "date", "amount", "side", "kind",
        "true", "lender", "type", "description", "memo")


def load(path: Path, every: dict | None = None, max_rows: int | None = None, split: str = "val"):
    """-> (train credits, train debits, measured credits, measured debits): lists of dicts (KEEP fields).
    every: (side, kind) -> keep 1 in N training rows (default 1). split "val" measures July 2026; "tune"
    measures the tuning slice of the training months (left out of training either way)."""
    every = every or {}
    tc, td, vc, vd = [], [], [], []
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        for i, r in enumerate(csv.DictReader(f, delimiter="\t")):
            if max_rows and i >= max_rows:
                break
            r = {k: r[k] for k in KEEP}
            credit = r["side"] == "credit"
            if r["split"] == "val":
                if split == "val":
                    (vc if credit else vd).append(r)
            elif is_tune(r):
                if split == "tune":
                    (vc if credit else vd).append(r)
            elif _keep(r, i, every.get((r["side"], r["kind"]), 1)):
                (tc if credit else td).append(r)
    return tc, td, vc, vd


@dataclass
class Scores:
    confusion: dict = field(default_factory=lambda: defaultdict(Counter))  # task -> (mt, ours) -> n
    lender: Counter = field(default_factory=Counter)
    lender_any_kind: Counter = field(default_factory=Counter)  # MoneyThumb says MCA: our lender, whatever our kind
    months: Counter = field(default_factory=Counter)  # (group, outcome) -> application-months


def measure(model: cat.Model, vc: list[dict], vd: list[dict]) -> Scores:
    s = Scores()
    pc = model.credits(vc)
    for r, (true, kind, lender) in zip(vc, pc):
        s.confusion["credit true/untrue"][("true" if r["true"] == "1" else "untrue", "true" if true else "untrue")] += 1
        s.confusion["credit kind"][(r["kind"], kind)] += 1
        if r["kind"] == "mca_in" and r["lender"]:
            s.lender["agree" if lender.casefold() == r["lender"].casefold() else "differ" if lender else "none"] += 1
            any_l = model.lender_of(r["description"])
            s.lender_any_kind["agree" if any_l.casefold() == r["lender"].casefold() else "differ" if any_l else "none"] += 1
    pd = model.debits(vd)
    for r, (kind, lender) in zip(vd, pd):
        s.confusion["debit kind"][(r["kind"], kind)] += 1
        if r["kind"] == "mca_out" and r["lender"]:
            s.lender["agree" if lender.casefold() == r["lender"].casefold() else "differ" if lender else "none"] += 1
            any_l = model.lender_of(r["description"])
            s.lender_any_kind["agree" if any_l.casefold() == r["lender"].casefold() else "differ" if any_l else "none"] += 1

    # true revenue per application-month: MoneyThumb's (sum of its true credits) vs ours
    mt_sum: dict = defaultdict(Decimal)
    our_sum: dict = defaultdict(Decimal)
    unseen: dict = {}
    r_split: dict = {}
    for r, (true, _, _) in zip(vc, pc):
        a = cat.to_decimal(r["amount"]) or Decimal(0)
        key = (r["record"], r["application_id"], r["date"][:7])
        unseen[key] = r["app_in_train"] != "1"
        r_split[key] = r["split"]
        if r["true"] == "1":
            mt_sum[key] += a
        if true:
            our_sum[key] += a
    for key in unseen:
        m, o = mt_sum[key], our_sum[key]
        ok = (o == 0) if m == 0 else abs(o - m) <= abs(m) * Decimal("0.01")
        groups = ("all",) if r_split.get(key) != "val" else \
            ("all", "application not in train" if unseen[key] else "application also in train")
        for group in groups:  # the in-train flag exists for July rows only
            s.months[(group, "within 1%" if ok else "off by more than 1%")] += 1
    return s


def _pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "-"


def report(s: Scores, n: dict) -> list[str]:
    out = [f"Training rows: credits {n['tc']}, debits {n['td']}   July rows measured: credits {n['vc']}, debits {n['vd']}"]
    for task, conf in s.confusion.items():
        total = sum(conf.values())
        right = sum(v for (m, o), v in conf.items() if m == o)
        out.append(f"{task}: right {right} of {total} ({_pct(right, total)})")
        labels = sorted({m for m, _ in conf} | {o for _, o in conf})
        for lab in labels:
            mt_n = sum(v for (m, _), v in conf.items() if m == lab)
            our_n = sum(v for (_, o), v in conf.items() if o == lab)
            hit = conf.get((lab, lab), 0)
            out.append(f"    {lab:<10} MoneyThumb {mt_n:>8}  ours {our_n:>8}  "
                       f"found {_pct(hit, mt_n):>6}  correct when we say it {_pct(hit, our_n):>6}")
    tot = sum(s.lender.values())
    out.append(f"MCA lender (rows MoneyThumb gives a lender): agree {s.lender['agree']} of {tot} "
               f"({_pct(s.lender['agree'], tot)}), different {s.lender['differ']}, none found {s.lender['none']}")
    la = s.lender_any_kind
    out.append(f"MCA lender whatever our kind: agree {la['agree']} of {tot} ({_pct(la['agree'], tot)}), "
               f"different {la['differ']}, none found {la['none']}")
    for group in ("all", "application not in train", "application also in train"):
        ok, bad = s.months[(group, "within 1%")], s.months[(group, "off by more than 1%")]
        if ok + bad:
            out.append(f"True revenue per application-month within 1% of MoneyThumb ({group}): "
                       f"{ok} of {ok + bad} ({_pct(ok, ok + bad)})")
    return out
