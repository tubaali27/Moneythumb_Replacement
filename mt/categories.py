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
  learns from "other" credits only (TRUE_ONLY_KIND).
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


def features_text(description: str, memo: str = "", type_: str = "", amount: Decimal | None = None) -> str:
    words = norm_text(description, memo).split()
    extra = [f"TYPE_{norm_text(type_).replace(' ', '_')}"] if type_ else []
    return " ".join(words + extra + amount_tokens(amount))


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

    def predict(self, texts: list[str]) -> list[str]:
        if not texts:
            return []
        if len(self.classes) == 1:  # trained on one class only
            return [self.classes[0]] * len(texts)
        x = _VEC.transform(texts)
        s = np.asarray(x @ self.coef.T) + self.intercept
        if s.shape[1] == 1:  # binary: positive score -> second class
            return [self.classes[1] if v > 0 else self.classes[0] for v in s[:, 0]]
        return [self.classes[i] for i in s.argmax(axis=1)]


def fit_linear(texts: list[str], labels: list[str], classes: list[str], seed: int = 0) -> Linear:
    present = [c for c in classes if c in set(labels)]
    if len(present) < 2:  # nothing to learn: always that class (or the first one when there are no rows)
        one = present or classes[:1]
        return Linear(one, np.zeros((1, N_FEATURES), np.float32), np.zeros(1, np.float32))
    m = SGDClassifier(loss="log_loss", alpha=1e-6, max_iter=15, tol=1e-4, random_state=seed,
                      class_weight=None)
    m.fit(_VEC.transform(texts), labels)
    return Linear.from_sgd(m, present)


@dataclass
class Model:
    credit_true: Linear
    credit_kind: Linear
    debit_kind: Linear
    rules: list[str]  # kinds whose rule is kept
    lenders: dict[str, str] = field(default_factory=dict)  # lender_key -> lender

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        arrays, meta = {}, {"n_features": N_FEATURES, "rules": self.rules, "lenders": self.lenders, "models": {}}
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
        return cls(lins["credit_true"], lins["credit_kind"], lins["debit_kind"], meta["rules"], meta["lenders"])

    # ------------------------------------------------------------------ predict
    def credits(self, rows: list[dict]) -> list[tuple[bool, str, str]]:
        """rows: dicts with description, memo, type, amount -> (true, kind, lender)."""
        texts = [features_text(r["description"], r.get("memo", ""), r.get("type", ""), to_decimal(r["amount"]))
                 for r in rows]
        trues = self.credit_true.predict(texts)
        kinds = self.credit_kind.predict(texts)
        return [(t == "true" and k == TRUE_ONLY_KIND, k,
                 self.lenders.get(lender_key(r["description"]), "") if k == "mca_in" else "")
                for r, t, k in zip(rows, trues, kinds)]

    def debits(self, rows: list[dict]) -> list[tuple[str, str]]:
        texts = [features_text(r["description"], r.get("memo", ""), r.get("type", ""), to_decimal(r["amount"]))
                 for r in rows]
        kinds = self.debit_kind.predict(texts)
        out = []
        for r, k in zip(rows, kinds):
            ruled = rule_kind(r["description"], r.get("memo", ""))
            if ruled in self.rules:
                k = ruled
            out.append((k, self.lenders.get(lender_key(r["description"]), "") if k == "mca_out" else ""))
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


def rule_precision(rows: list[dict]) -> dict[str, tuple[int, int]]:
    """For each debit rule: (rows it fires on, of which MoneyThumb gave the same kind)."""
    out: dict[str, list[int]] = {kind: [0, 0] for _, kind in DEBIT_RULES}
    for r in rows:
        k = rule_kind(r["description"], r.get("memo", ""))
        if k:
            out[k][0] += 1
            out[k][1] += r["kind"] == k
    return {k: (v[0], v[1]) for k, v in out.items()}


def train(credit_rows: list[dict], debit_rows: list[dict], min_rule_precision: float = 0.99, seed: int = 0) -> Model:
    def texts(rows):
        return [features_text(r["description"], r.get("memo", ""), r.get("type", ""), to_decimal(r["amount"]))
                for r in rows]
    ct = texts(credit_rows)
    dt_ = texts(debit_rows)
    others = [i for i, r in enumerate(credit_rows) if r["kind"] == TRUE_ONLY_KIND]
    credit_true = fit_linear([ct[i] for i in others],
                             ["true" if credit_rows[i]["true"] in ("1", 1, True) else "untrue" for i in others],
                             TRUE_LABELS, seed)
    credit_kind = fit_linear(ct, [r["kind"] for r in credit_rows], CREDIT_KINDS, seed)
    debit_kind = fit_linear(dt_, [r["kind"] for r in debit_rows], DEBIT_KINDS, seed)
    prec = rule_precision(debit_rows)
    rules = [k for k, (n, ok) in prec.items() if n and ok / n >= min_rule_precision]
    lenders = learn_lenders([r for r in credit_rows + debit_rows if r["kind"] in ("mca_in", "mca_out")])
    return Model(credit_true, credit_kind, debit_kind, rules, lenders)
