"""Transaction categories (PROMPTS.md, Prompt 5): true / non-true revenue, transfers, MCA (with lender), NSF,
overdraft, returned.

- Text features: the description, memo and type, upper-cased, digits shown as 9 (so ids and dates fall
  together), plus amount hints (round number, size band). Words and word pairs are hashed into a fixed space
  (HashingVectorizer): no vocabulary from the data is stored.
- Models: linear classifiers (scikit-learn SGD, log loss). Saved as plain arrays (``.npz``, loaded with
  ``allow_pickle=False``) plus a JSON file: never pickle. Model files are learned from real data, so they are
  written under ``MT_DATA\\work\\models`` only, never into the repository.
- Clear rules: a few description rules for debits (NSF, overdraft), kept only where they are right on the
  training data (``rule_precision``); the model decides everything else.
- The MCA lender: the lender most often seen in training for the same normalised description; else none.
- True revenue follows MoneyThumb's current rule (seen in the export by month, counts only): a transfer in,
  an MCA funding or a returned item is never true revenue (returned since 2026-02, transfers since 2026-06;
  earlier months counted some as true). So only an "other" credit can be true, and the true/untrue model
  learns from "other" credits only (TRUE_ONLY_KIND). Since 2026-02 interest and dividend credits are not true
  revenue either (earlier months counted nearly all as true): a clear rule (UNTRUE_RULES), kept only where it is
  right on the training months since that change.
- MCA payments follow MoneyThumb's current rule too: since 2025-08 a fee is never an MCA payment (earlier months
  called a few so). A clear rule (NOT_MCA_RULES), kept only where it is right since that change; such a row gets
  the model's next best kind.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import HashingVectorizer
from sklearn.linear_model import SGDClassifier

N_FEATURES = 2 ** 20
CREDIT_KINDS = ["other", "xfer_in", "mca_in", "returned"]
DEBIT_KINDS = ["other", "xfer_out", "mca_out", "nsf", "overdraft"]
TRUE_LABELS = ["untrue", "true"]
TRUE_ONLY_KIND = "other"  # the only credit kind that can be true revenue

# Clear rules (debits): a description pattern -> kind. Generic words only (no bank or lender names).
DEBIT_RULES = [
    (re.compile(r"\bNSF\b|INSUFFICIENT FUNDS|NON[- ]?SUFFICIENT"), "nsf"),
    (re.compile(r"\bOVERDRAFT\b|\bOD (?:FEE|CHARGE|ITEM)\b"), "overdraft"),
]

# Clear rules (credits): a description pattern -> never true revenue, under MoneyThumb's rule since CURRENT_RULE_FROM.
UNTRUE_RULES = [("interest_or_dividend", re.compile(r"\bINTEREST\b|\bDIVIDENDS?\b"))]
CURRENT_RULE_FROM = "2026-02"
UNTRUE_RULE_MIN_ROWS = 20

# Clear rules (debits): a description pattern -> never an MCA payment, under MoneyThumb's rule since the month given
# (seen in the export by month, counts only). The model's next best kind is used instead.
NOT_MCA_RULES = [("fee", re.compile(r"\bFEES?\b"), "2025-08")]

# The debit model's MCA-payment score is lowered by this much. Trained on the export's rows, the model calls too
# many debits of a full statement MCA payments. On the dev PDFs (not the held-out part, counts only) statements
# whose MCA-payment total equals MoneyThumb's: 240 of 320 with no shift, 268 with 2, 269 with 3.5. 2 is used: it is
# best on statements that have MCA payments, and a larger shift misses more lenders altogether (the safer choice).
MCA_OUT_SHIFT = 2.0

_VEC = HashingVectorizer(n_features=N_FEATURES, alternate_sign=False, ngram_range=(1, 2), lowercase=False,
                         token_pattern=r"[^\s]+", norm="l2")


def to_decimal(text: str) -> Decimal | None:
    try:
        return Decimal(str(text).replace(",", "").replace("$", "").strip())
    except (InvalidOperation, ValueError):
        return None


def norm_text(*parts: str) -> str:
    """Upper case, digits as 9, punctuation (except & and /) as space."""
    t = " ".join(p for p in parts if p).upper()
    t = re.sub(r"\d", "9", t)
    t = re.sub(r"[^A-Z9&/ ]", " ", t)
    return " ".join(t.split())


def amount_tokens(amount: Decimal | None) -> list[str]:
    if amount is None:
        return ["AMT_NONE"]
    a = abs(amount)
    out = [f"AMT_BAND_{min(int(math.log10(float(a) + 1) * 2), 14)}"]
    if a and a == a.to_integral_value():
        out.append("AMT_WHOLE")
        if a % 100 == 0:
            out.append("AMT_ROUND100")
    if a == 0:
        out.append("AMT_ZERO")
    return out


def features_text(description: str, memo: str = "", type_: str = "", amount: Decimal | None = None,
                  mca_phrase: bool = False) -> str:
    words = norm_text(description, memo).split()
    extra = [f"TYPE_{norm_text(type_).replace(' ', '_')}"] if type_ else []
    if mca_phrase:
        extra.append("HAS_MCA_PHRASE")
    return " ".join(words + extra + amount_tokens(amount))


def phrases(description: str, max_n: int = 3) -> set[str]:
    """Word 1- to 3-grams of the lender key (numbers left out)."""
    w = lender_key(description).split()
    return {" ".join(w[i:i + n]) for n in range(1, max_n + 1) for i in range(len(w) - n + 1)}


def lender_key(description: str) -> str:
    """Normalised description without number shapes: the key for the lender lookup."""
    return " ".join(w for w in norm_text(description).split() if not re.fullmatch(r"[9/&]+", w))


def rule_kind(description: str, memo: str = "") -> str | None:
    t = norm_text(description, memo)
    for pat, kind in DEBIT_RULES:
        if pat.search(t):
            return kind
    return None


# ---------------------------------------------------------------------------------------------- models


@dataclass
class Linear:
    """A linear classifier as plain arrays: scores = X @ coef.T + intercept."""
    classes: list[str]
    coef: np.ndarray  # (n_classes or 1, N_FEATURES) float32
    intercept: np.ndarray  # (n_classes or 1,) float32

    @classmethod
    def from_sgd(cls, m: SGDClassifier, classes: list[str]) -> "Linear":
        coef = m.coef_.astype(np.float32)
        icpt = m.intercept_.astype(np.float32)
        if coef.shape[0] == 1:  # binary: a positive score means scikit-learn's second class; keep its order
            return cls([str(c) for c in m.classes_], coef, icpt)
        order = [list(m.classes_).index(c) for c in classes if c in m.classes_]
        return cls([c for c in classes if c in m.classes_], coef[order], icpt[order])

    def predict(self, texts: list[str], never: list[str | None] | None = None) -> list[str]:
        """never: per text, a class it may not get (None: any); the next best class is given instead."""
        if not texts:
            return []
        if len(self.classes) == 1:  # trained on one class only
            return [self.classes[0]] * len(texts)
        x = _VEC.transform(texts)
        s = np.asarray(x @ self.coef.T) + self.intercept
        if s.shape[1] == 1:  # binary: positive score -> second class
            s = np.column_stack([np.zeros(len(texts)), s[:, 0]])
        for row, cls in enumerate(never or []):
            if cls in self.classes:
                s[row, self.classes.index(cls)] = -np.inf
        return [self.classes[i] for i in s.argmax(axis=1)]


def fit_linear(texts: list[str], labels: list[str], classes: list[str], seed: int = 0,
               rates: dict[str, float] | None = None) -> Linear:
    """rates: share of each class's rows that were kept in the training sample. A class kept more often than
    the others looks more common than it is; its score is lowered by log(rate / lowest rate) to undo that."""
    present = [c for c in classes if c in set(labels)]
    if len(present) < 2:  # nothing to learn: always that class (or the first one when there are no rows)
        one = present or classes[:1]
        return Linear(one, np.zeros((1, N_FEATURES), np.float32), np.zeros(1, np.float32))
    m = SGDClassifier(loss="log_loss", alpha=1e-6, max_iter=15, tol=1e-4, random_state=seed,
                      class_weight=None)
    m.fit(_VEC.transform(texts), labels)
    lin = Linear.from_sgd(m, present)
    if rates and lin.coef.shape[0] > 1:
        low = min(rates.get(c, 1.0) for c in lin.classes)
        lin.intercept = (lin.intercept - np.log(np.array([rates.get(c, 1.0) / low for c in lin.classes]))
                         ).astype(np.float32)
    return lin


@dataclass
class Model:
    credit_true: Linear
    credit_kind: Linear
    debit_kind: Linear
    rules: list[str]  # kinds whose rule is kept
    lenders: dict[str, str] = field(default_factory=dict)  # lender_key -> lender
    lender_phrases: dict[str, str] = field(default_factory=dict)  # phrase -> lender
    mca_phrases: list[str] = field(default_factory=list)  # phrases mostly seen on MCA rows
    untrue_rules: list[str] = field(default_factory=list)  # names of UNTRUE_RULES that are kept
    not_mca_rules: list[str] = field(default_factory=list)  # names of NOT_MCA_RULES that are kept

    def lender_of(self, description: str) -> str:
        """The exact description's lender, else the lender of the longest known phrase in it."""
        exact = self.lenders.get(lender_key(description))
        if exact:
            return exact
        hits = [p for p in phrases(description) if p in self.lender_phrases]
        if not hits:
            return ""
        return self.lender_phrases[max(hits, key=lambda p: (len(p.split()), len(p), p))]

    def texts(self, rows: list[dict]) -> list[str]:
        mca = set(self.mca_phrases)
        return [features_text(r["description"], r.get("memo", ""), r.get("type", ""), to_decimal(r["amount"]),
                              bool(mca and phrases(r["description"]) & mca)) for r in rows]

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        arrays, meta = {}, {"n_features": N_FEATURES, "rules": self.rules, "lenders": self.lenders,
                            "lender_phrases": self.lender_phrases, "mca_phrases": self.mca_phrases,
                            "untrue_rules": self.untrue_rules, "not_mca_rules": self.not_mca_rules, "models": {}}
        for name in ("credit_true", "credit_kind", "debit_kind"):
            lin: Linear = getattr(self, name)
            arrays[f"{name}_coef"] = lin.coef
            arrays[f"{name}_intercept"] = lin.intercept
            meta["models"][name] = lin.classes
        np.savez_compressed(folder / "categories.npz", **arrays)
        (folder / "categories.json").write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")

    @classmethod
    def load(cls, folder: Path) -> "Model":
        meta = json.loads((folder / "categories.json").read_text(encoding="utf-8"))
        if meta["n_features"] != N_FEATURES:
            raise ValueError("model was saved with another feature size")
        with np.load(folder / "categories.npz", allow_pickle=False) as z:
            lins = {n: Linear(meta["models"][n], z[f"{n}_coef"], z[f"{n}_intercept"]) for n in meta["models"]}
        return cls(lins["credit_true"], lins["credit_kind"], lins["debit_kind"], meta["rules"], meta["lenders"],
                   meta.get("lender_phrases", {}), meta.get("mca_phrases", []), meta.get("untrue_rules", []),
                   meta.get("not_mca_rules", []))

    # ------------------------------------------------------------------ predict
    def credits(self, rows: list[dict]) -> list[tuple[bool, str, str]]:
        """rows: dicts with description, memo, type, amount -> (true, kind, lender)."""
        texts = self.texts(rows)
        trues = self.credit_true.predict(texts)
        kinds = self.credit_kind.predict(texts)
        return [(t == "true" and k == TRUE_ONLY_KIND and not self.untrue_by_rule(r), k,
                 self.lender_of(r["description"]) if k == "mca_in" else "")
                for r, t, k in zip(rows, trues, kinds)]

    def untrue_by_rule(self, row: dict) -> bool:
        if not self.untrue_rules:
            return False
        t = norm_text(row["description"], row.get("memo", ""))
        return any(name in self.untrue_rules and pat.search(t) for name, pat in UNTRUE_RULES)

    def not_mca_by_rule(self, row: dict) -> bool:
        if not self.not_mca_rules:
            return False
        t = norm_text(row["description"], row.get("memo", ""))
        return any(name in self.not_mca_rules and pat.search(t) for name, pat, _ in NOT_MCA_RULES)

    def debits(self, rows: list[dict]) -> list[tuple[str, str]]:
        kinds = self.debit_kind.predict(self.texts(rows), ["mca_out" if self.not_mca_by_rule(r) else None
                                                           for r in rows])
        out = []
        for r, k in zip(rows, kinds):
            ruled = rule_kind(r["description"], r.get("memo", ""))
            if ruled in self.rules:
                k = ruled
            out.append((k, self.lender_of(r["description"]) if k == "mca_out" else ""))
        return out


def learn_lenders(rows: list[dict], min_share: float = 0.8) -> dict[str, str]:
    """lender_key -> the lender MoneyThumb gave most often, if it gave it at least min_share of the time."""
    seen: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        if r.get("lender"):
            seen[lender_key(r["description"])][r["lender"]] += 1
    out = {}
    for key, c in seen.items():
        lender, n = c.most_common(1)[0]
        if key and n >= min_share * sum(c.values()):
            out[key] = lender
    return out


def learn_phrases(rows: list[dict], min_support: int = 5, min_share: float = 0.9,
                  min_mca_share: float = 0.5) -> tuple[dict[str, str], list[str]]:
    """From training rows (credits and debits with kind and lender):
    - lender phrases: a phrase seen on MCA rows at least min_support times, with one lender min_share of them;
    - MCA phrases: lender phrases that are on MCA rows at least min_mca_share of all the rows they are on."""
    per: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        if r["kind"] in ("mca_in", "mca_out") and r.get("lender"):
            for p in phrases(r["description"]):
                per[p][r["lender"]] += 1
    lender_phrases = {}
    for p, c in per.items():
        lender, n = c.most_common(1)[0]
        total = sum(c.values())
        if total >= min_support and n >= min_share * total and re.search(r"[A-Z]{3}", p):
            lender_phrases[p] = lender
    on_all: Counter = Counter()
    for r in rows:
        for p in phrases(r["description"]) & lender_phrases.keys():
            on_all[p] += 1
    mca_phrases = sorted(p for p in lender_phrases
                         if on_all[p] and sum(per[p].values()) >= min_mca_share * on_all[p])
    return lender_phrases, mca_phrases


def rule_precision(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """For each debit rule: (rows it fires on, of which MoneyThumb gave the same kind)."""
    out: dict[str, list[int]] = {kind: [0, 0] for _, kind in DEBIT_RULES}
    for r in rows:
        k = rule_kind(r["description"], r.get("memo", ""))
        if k:
            out[k][0] += 1
            out[k][1] += r["kind"] == k
    return {k: (v[0], v[1]) for k, v in out.items()}


def not_mca_rule_precision(debit_rows: list[dict]) -> dict[str, tuple[int, int]]:
    """For each NOT_MCA_RULES rule, on debits of the months since its change: (rows it fires on, of which
    MoneyThumb did not call an MCA payment)."""
    out = {name: [0, 0] for name, _, _ in NOT_MCA_RULES}
    for r in debit_rows:
        month = r.get("export_month") or ""
        t = norm_text(r["description"], r.get("memo", ""))
        for name, pat, since in NOT_MCA_RULES:
            if month >= since and pat.search(t):
                out[name][0] += 1
                out[name][1] += r["kind"] != "mca_out"
    return {k: (v[0], v[1]) for k, v in out.items()}


def untrue_rule_precision(credit_rows: list[dict]) -> dict[str, tuple[int, int]]:
    """For each credit rule, on "other" credits of the months since CURRENT_RULE_FROM: (rows it fires on, of which
    MoneyThumb says not true revenue)."""
    out = {name: [0, 0] for name, _ in UNTRUE_RULES}
    for r in credit_rows:
        if r.get("kind") != TRUE_ONLY_KIND or (r.get("export_month") or "") < CURRENT_RULE_FROM:
            continue
        t = norm_text(r["description"], r.get("memo", ""))
        for name, pat in UNTRUE_RULES:
            if pat.search(t):
                out[name][0] += 1
                out[name][1] += r["true"] not in ("1", 1, True)
    return {k: (v[0], v[1]) for k, v in out.items()}


def train(credit_rows: list[dict], debit_rows: list[dict], min_rule_precision: float = 0.99, seed: int = 0,
          rates: dict[tuple[str, str], float] | None = None) -> Model:
    """rates: (side, kind) -> share of those rows kept in the training sample (1.0 when not given)."""
    rates = rates or {}
    mca_rows = [r for r in credit_rows + debit_rows if r["kind"] in ("mca_in", "mca_out")]
    lender_phrases, mca_phrases = learn_phrases(credit_rows + debit_rows)
    model = Model(None, None, None, [], learn_lenders(mca_rows), lender_phrases, mca_phrases)
    ct = model.texts(credit_rows)
    dt_ = model.texts(debit_rows)
    others = [i for i, r in enumerate(credit_rows) if r["kind"] == TRUE_ONLY_KIND]
    credit_true = fit_linear([ct[i] for i in others],
                             ["true" if credit_rows[i]["true"] in ("1", 1, True) else "untrue" for i in others],
                             TRUE_LABELS, seed)
    model.credit_true = credit_true
    model.credit_kind = fit_linear(ct, [r["kind"] for r in credit_rows], CREDIT_KINDS, seed,
                                   {k: rates.get(("credit", k), 1.0) for k in CREDIT_KINDS})
    model.debit_kind = fit_linear(dt_, [r["kind"] for r in debit_rows], DEBIT_KINDS, seed,
                                  {k: rates.get(("debit", k), 1.0) for k in DEBIT_KINDS})
    if "mca_out" in model.debit_kind.classes and model.debit_kind.coef.shape[0] > 1:
        model.debit_kind.intercept[model.debit_kind.classes.index("mca_out")] -= MCA_OUT_SHIFT
    prec = rule_precision(debit_rows)
    model.rules = [k for k, (n, ok) in prec.items() if n and ok / n >= min_rule_precision]
    model.untrue_rules = [k for k, (n, ok) in untrue_rule_precision(credit_rows).items()
                          if n >= UNTRUE_RULE_MIN_ROWS and ok / n >= min_rule_precision]
    model.not_mca_rules = [k for k, (n, ok) in not_mca_rule_precision(debit_rows).items()
                           if n >= UNTRUE_RULE_MIN_ROWS and ok / n >= min_rule_precision]
    return model
