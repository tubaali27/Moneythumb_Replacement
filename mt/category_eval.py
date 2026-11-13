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


def _keep(r: dict, i: int, every: int) -> bool:
    return every <= 1 or zlib.crc32(f"{r['export_month']}:{r['record']}:{i}".encode()) % every == 0


KEEP = ("split", "export_month", "record", "application_id", "app_in_train", "date", "amount", "side", "kind",
        "true", "lender", "type", "description", "memo")


def load(path: Path, credit_every: int = 1, debit_every: int = 1, max_rows: int | None = None):
    """-> (train credits, train debits, val credits, val debits): lists of dicts with the KEEP fields only."""
    tc, td, vc, vd = [], [], [], []
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        for i, r in enumerate(csv.DictReader(f, delimiter="\t")):
            if max_rows and i >= max_rows:
                break
            r = {k: r[k] for k in KEEP}
            credit = r["side"] == "credit"
            if r["split"] == "val":
                (vc if credit else vd).append(r)
            elif _keep(r, i, credit_every if credit else debit_every):
                (tc if credit else td).append(r)
    return tc, td, vc, vd


@dataclass
class Scores:
    confusion: dict = field(default_factory=lambda: defaultdict(Counter))  # task -> (mt, ours) -> n
    lender: Counter = field(default_factory=Counter)
    months: Counter = field(default_factory=Counter)  # (group, outcome) -> application-months


def measure(model: cat.Model, vc: list[dict], vd: list[dict]) -> Scores:
    s = Scores()
    pc = model.credits(vc)
    for r, (true, kind, lender) in zip(vc, pc):
        s.confusion["credit true/untrue"][("true" if r["true"] == "1" else "untrue", "true" if true else "untrue")] += 1
        s.confusion["credit kind"][(r["kind"], kind)] += 1
        if r["kind"] == "mca_in" and r["lender"]:
            s.lender["agree" if lender.casefold() == r["lender"].casefold() else "differ" if lender else "none"] += 1
    pd = model.debits(vd)
    for r, (kind, lender) in zip(vd, pd):
        s.confusion["debit kind"][(r["kind"], kind)] += 1
        if r["kind"] == "mca_out" and r["lender"]:
            s.lender["agree" if lender.casefold() == r["lender"].casefold() else "differ" if lender else "none"] += 1

    # true revenue per application-month: MoneyThumb's (sum of its true credits) vs ours
    mt_sum: dict = defaultdict(Decimal)
    our_sum: dict = defaultdict(Decimal)
    unseen: dict = {}
    for r, (true, _, _) in zip(vc, pc):
        a = cat.to_decimal(r["amount"]) or Decimal(0)
        key = (r["record"], r["application_id"], r["date"][:7])
        unseen[key] = r["app_in_train"] != "1"
        if r["true"] == "1":
            mt_sum[key] += a
        if true:
            our_sum[key] += a
    for key in unseen:
        m, o = mt_sum[key], our_sum[key]
        ok = (o == 0) if m == 0 else abs(o - m) <= abs(m) * Decimal("0.01")
        for group in ("all", "application not in train" if unseen[key] else "application also in train"):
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
    for group in ("all", "application not in train", "application also in train"):
        ok, bad = s.months[(group, "within 1%")], s.months[(group, "off by more than 1%")]
        if ok + bad:
            out.append(f"True revenue per application-month within 1% of MoneyThumb ({group}): "
                       f"{ok} of {ok + bad} ({_pct(ok, ok + bad)})")
    return out
