"""End-to-end check: our JSON files (from PDFs) against MoneyThumb's record for the same application. Counts only.

For each of our files, MoneyThumb's record is found by application_id in the export index (the latest export
month before the test months). Applications not in the export (the dev folders) are compared with their
MoneyThumb accountslist CSV instead: statement totals only (opening, closing, credits, debits), no metrics.
Statements are matched by account (last 4) and start date (+-3 days). A statement of ours with no account number
(an activity printout prints none) is matched by period (start and end +-3 days) when it is the only one of ours
and MoneyThumb's is the only one with that period. Each statement's totals are compared exactly.
The test months are read only with final_run (the one final run on the test laptop, STARTER.md section 4). The 27 metrics are compared only for applications where every
MoneyThumb statement has a matching statement of ours (otherwise the periods differ and so must the metrics).
"""

from __future__ import annotations

import csv
import datetime as dt
import gzip
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from mt.analysis import METRIC_ORDER
from mt.compare_export import D, same
from mt.export_index import FIRST_TEST_MONTH
from mt.mt_csv import load_accountslist

STATEMENT_FIELDS = ["starting_balance", "ending_balance", "total_credits", "total_debits", "true_credits",
                    "non-true_credits", "mca_debits", "total_nsf's", "total_returns"]


def _short(s) -> dt.date | None:
    try:
        return dt.datetime.strptime(str(s), "%b %d, %Y").date()
    except ValueError:
        return None


def _last4(label) -> str:
    digits = "".join(ch for ch in str(label or "") if ch.isdigit())
    return digits[-4:]


def _pick(mine: list[dict], used: set[int], last4: str, start, end, theirs: list[tuple]) -> int | None:
    """Our statement for one MoneyThumb statement (see the module notes). theirs: (start, end) of every
    MoneyThumb statement of the application."""
    for i, o in enumerate(mine):
        so = _short(o.get("start_date"))
        if i not in used and start and so and _last4(o.get("account")) == last4 and abs((so - start).days) <= 3:
            return i
    if not (start and end):
        return None

    def near(s, e) -> bool:
        return bool(s and e and abs((s - start).days) <= 3 and abs((e - end).days) <= 3)

    if sum(near(s, e) for s, e in theirs) != 1:
        return None
    cands = [i for i, o in enumerate(mine) if i not in used and not _last4(o.get("account"))
             and near(_short(o.get("start_date")), _short(o.get("ending_date")))]
    return cands[0] if len(cands) == 1 else None


def locate(index_tsv: Path, app_ids: set[str], final_run: bool = False) -> dict[str, tuple[str, int]]:
    """application_id -> (member tag, line) of its latest record before the test months (any month with
    final_run)."""
    best: dict[str, tuple[str, int]] = {}
    with open(index_tsv, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            a = r["application_id"]
            if a in app_ids and (final_run or r["export_month"] < FIRST_TEST_MONTH) and r["data_ok"] == "1":
                key = (r["member_month"], int(r["line"]))
                if a not in best or key > best[a]:
                    best[a] = key
    return best


def load_records(zip_path: Path, where: dict[str, tuple[str, int]], final_run: bool = False) -> dict[str, dict]:
    want = defaultdict(dict)  # member tag -> line -> application_id
    for a, (tag, line) in where.items():
        want[tag][line] = a
    out = {}
    with zipfile.ZipFile(zip_path) as zf:
        for tag, lines in want.items():
            if tag[:7] >= FIRST_TEST_MONTH and not final_run:
                continue
            with zf.open(f"statementdata/statementdata_{tag}.jsonl.gz") as raw, gzip.GzipFile(fileobj=raw) as gz:
                for n, line in enumerate(gz, start=1):
                    if n in lines:
                        out[lines[n]] = json.loads(json.loads(line).get("data") or "null")
                    if n >= max(lines):
                        break
    return out


def compare(ours: dict, theirs: dict, c: Counter) -> None:
    mine = (ours.get("accountslist") or {}).get("data") or []
    mt = (theirs.get("accountslist") or {}).get("data") or []
    c[("applications", "compared")] += 1
    used = set()
    matched = 0
    periods = [(_short(r.get("start_date")), _short(r.get("ending_date"))) for r in mt]
    for r, (s, e) in zip(mt, periods):
        hit = _pick(mine, used, _last4(r.get("account")), s, e, periods)
        if hit is None:
            c[("statements", "MoneyThumb statement with no statement of ours")] += 1
            continue
        used.add(hit)
        matched += 1
        c[("statements", "matched")] += 1
        o = mine[hit]
        all_equal = True
        for f in STATEMENT_FIELDS:
            eq = (abs(D(o.get(f)) or 0) == abs(D(r.get(f)) or 0)) if f == "total_debits" else same(o.get(f), r.get(f))
            c[("statement fields", f"{f} equal" if eq else f"{f} differs")] += 1
            all_equal &= eq
        c[("statements", "all fields equal" if all_equal else "some field differs")] += 1
    c[("statements", "ours with no MoneyThumb statement")] += len(mine) - len(used)
    if mt and matched == len(mt):
        c[("applications", "every MoneyThumb statement matched")] += 1
        tm = {r[0]: r for r in (theirs.get("metrics") or {}).get("metricdata") or [] if isinstance(r, list) and r}
        om = {r[0]: r for r in (ours.get("metrics") or {}).get("metricdata") or []}
        for name in METRIC_ORDER:
            if name in tm and name in om:
                for pos, label in ((1, "value"), (2, "second")):
                    if len(tm[name]) > pos and tm[name][pos] is not None:
                        eq = same(tm[name][pos], om[name][pos])
                        c[("metrics", f"{name} [{label}] " + ("equal" if eq else "differs"))] += 1


def compare_csv(ours: dict, csv_path: Path, c: Counter) -> None:
    """Statement totals against MoneyThumb's accountslist CSV (via mt_csv: the needed columns only)."""
    mine = (ours.get("accountslist") or {}).get("data") or []
    rows = load_accountslist(csv_path).rows
    c[("applications", "compared with MoneyThumb's CSV")] += 1
    used = set()
    periods = [(r.start, r.end) for r in rows]
    for r in rows:
        hit = _pick(mine, used, r.last4 or "", r.start, r.end, periods)
        if hit is None:
            c[("statements", "MoneyThumb statement with no statement of ours")] += 1
            continue
        used.add(hit)
        c[("statements", "matched")] += 1
        o = mine[hit]
        pairs = (("starting_balance", r.opening), ("ending_balance", r.closing), ("total_credits", r.credits),
                 ("total_debits", r.debits))
        all_equal = True
        for f, want in pairs:
            got = D(o.get(f))
            eq = got is not None and want is not None and abs(got) == abs(want) if f == "total_debits"                 else got is not None and got == want
            c[("statement fields", f"{f} equal" if eq else f"{f} differs")] += 1
            all_equal &= eq
        c[("statements", "all fields equal" if all_equal else "some field differs")] += 1
    c[("statements", "ours with no MoneyThumb statement")] += len(mine) - len(used)


def run(our_folder: Path, zip_path: Path | None, index_tsv: Path | None, csv_root: Path | None = None,
        final_run: bool = False) -> Counter:
    """zip_path / index_tsv None: MoneyThumb's results are per-folder CSVs only (csv_root)."""
    c: Counter = Counter()
    files = sorted(our_folder.glob("*.json"))
    ours, folder_of = {}, {}
    for p in files:
        rec = json.loads(p.read_text(encoding="utf-8"))
        ours[rec.get("application_id")] = rec.get("data") or {}
        folder_of[rec.get("application_id")] = rec.get("folder") or ""
    c[("applications", "our JSON files")] = len(files)
    where = locate(index_tsv, set(ours), final_run) if zip_path and index_tsv else {}
    c[("applications", "found in the export")] = len(where)
    theirs = load_records(zip_path, where, final_run) if where else {}
    for a, data in ours.items():
        if a in theirs and isinstance(theirs[a], dict):
            compare(data, theirs[a], c)
        elif csv_root is not None:
            f = folder_of[a]
            path = csv_root / f / f"{f}_accountslist.csv"
            if f and path.is_file():
                compare_csv(data, path, c)
            else:
                c[("applications", "no MoneyThumb result found")] += 1
    return c


def report(c: Counter) -> list[str]:
    out = []
    for group in ("applications", "statements", "statement fields", "metrics"):
        keys = sorted(k for k in c if k[0] == group)
        if keys:
            out.append(f"{group}:")
            out += [f"    {k[1]}: {c[k]}" for k in keys]
    return out
