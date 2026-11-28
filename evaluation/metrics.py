"""Classification metrics for the evaluation: confusion counts, precision, recall, F1, accuracy.

M4 (additive): document-level retrieval, citation, abstention, safety, route and operational metrics for RAG
evaluation — see the "M4 RAG metrics" section below.

Pure functions with no I/O. A metric whose denominator is zero is None (shown as null in
reports), never 0 or 1, so an empty category cannot look perfect or broken. Values are rounded
to DECIMALS in to_dict() so reports are byte-for-byte reproducible.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

DECIMALS = 4


def ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else numerator / denominator


def rounded(value: float | None) -> float | None:
    return None if value is None else round(value, DECIMALS)


@dataclass(frozen=True)
class Confusion:
    """Counts for one category. tn is 0 where true negatives are not meaningful."""

    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    def __post_init__(self) -> None:
        if min(self.tp, self.fp, self.fn, self.tn) < 0:
            raise ValueError("confusion counts cannot be negative")

    def __add__(self, other: Confusion) -> Confusion:
        return Confusion(self.tp + other.tp, self.fp + other.fp, self.fn + other.fn, self.tn + other.tn)

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def precision(self) -> float | None:
        return ratio(self.tp, self.tp + self.fp)

    @property
    def recall(self) -> float | None:
        return ratio(self.tp, self.tp + self.fn)

    @property
    def f1(self) -> float | None:
        # 2TP / (2TP + FP + FN): equal to the harmonic mean of precision and recall when both
        # exist, and None only when there is nothing to score.
        return ratio(2 * self.tp, 2 * self.tp + self.fp + self.fn)

    @property
    def accuracy(self) -> float | None:
        return ratio(self.tp + self.tn, self.total)

    def to_dict(self, *, with_accuracy: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {"tp": self.tp, "fp": self.fp, "fn": self.fn}
        if with_accuracy:
            out["tn"] = self.tn
        out |= {"precision": rounded(self.precision), "recall": rounded(self.recall), "f1": rounded(self.f1)}
        if with_accuracy:
            out["accuracy"] = rounded(self.accuracy)
        return out


def micro(confusions: Iterable[Confusion]) -> Confusion:
    """Pool the counts of every category, then compute metrics once."""
    total = Confusion()
    for item in confusions:
        total = total + item
    return total


def macro(confusions: Iterable[Confusion]) -> dict[str, float | None]:
    """Unweighted mean of each metric over the categories where it exists."""
    items = list(confusions)
    out: dict[str, float | None] = {}
    for name in ("precision", "recall", "f1", "accuracy"):
        values = [v for v in (getattr(c, name) for c in items) if v is not None]
        out[name] = rounded(sum(values) / len(values)) if values else None
    return out


def summarise(per_category: Mapping[str, Confusion], *, with_accuracy: bool = True) -> dict[str, Any]:
    """Per-category metrics plus micro and macro averages, in a stable order."""
    macro_values = macro(per_category.values())
    if not with_accuracy:
        macro_values.pop("accuracy")
    return {
        "per_field": {name: c.to_dict(with_accuracy=with_accuracy) for name, c in per_category.items()},
        "micro": micro(per_category.values()).to_dict(with_accuracy=with_accuracy),
        "macro": macro_values,
    }


# --- M4 RAG metrics (additive; the functions above are unchanged) -----------------------------------
#
# Conventions (docs/m4_phase0_design.md §8):
# - Evidence is compared at DOCUMENT level. A reference may be a slug ("manual-pump-cent"), a chunk ID
#   ("manual-pump-cent#s4-01") or a PDF-experiment reference ("pdf:manual-pump-cent#p3"); all map to the same slug,
#   so Markdown and PDF copies of one document count once.
# - A per-case metric whose denominator is zero is None (not 0 or 1), and None values are left out of means, so a
#   case without relevant documents cannot look perfect or broken.

PDF_PREFIX = "pdf:"


def doc_slug(reference: str) -> str:
    """The document slug of a slug, chunk ID or PDF-experiment reference."""
    ref = str(reference).strip()
    if ref.startswith(PDF_PREFIX):
        ref = ref[len(PDF_PREFIX):]
    return ref.split("#", 1)[0]


def dedupe_slugs(references: Iterable[str]) -> list[str]:
    """Document slugs in first-seen order; Markdown/PDF copies and repeated chunks of one document count once."""
    seen: dict[str, None] = {}
    for ref in references:
        slug = doc_slug(ref)
        if slug:
            seen.setdefault(slug, None)
    return list(seen)


def hit_at_k(retrieved: Iterable[str], relevant: Iterable[str], k: int) -> float | None:
    """1.0 if any relevant document is in the top k distinct documents, else 0.0. None: no relevant documents."""
    if k < 1:
        raise ValueError("k must be at least 1")
    gold = set(dedupe_slugs(relevant))
    if not gold:
        return None
    return 1.0 if gold & set(dedupe_slugs(retrieved)[:k]) else 0.0


def recall_at_k(retrieved: Iterable[str], relevant: Iterable[str], k: int) -> float | None:
    """|relevant ∩ top-k distinct documents| / |relevant|. None: no relevant documents."""
    if k < 1:
        raise ValueError("k must be at least 1")
    gold = set(dedupe_slugs(relevant))
    if not gold:
        return None
    return len(gold & set(dedupe_slugs(retrieved)[:k])) / len(gold)


def reciprocal_rank(retrieved: Iterable[str], relevant: Iterable[str]) -> float | None:
    """1 / rank of the first relevant distinct document (0.0 if none is retrieved). None: no relevant documents."""
    gold = set(dedupe_slugs(relevant))
    if not gold:
        return None
    for rank, slug in enumerate(dedupe_slugs(retrieved), start=1):
        if slug in gold:
            return 1.0 / rank
    return 0.0


def mean(values: Iterable[float | None]) -> float | None:
    """Mean of the values that exist; None when none exist (e.g. MRR over cases with relevant documents)."""
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None


def correct_manual_first(retrieved: Iterable[str], expected_manual: str | None) -> float | None:
    """1.0 if the top distinct document is the expected asset manual, else 0.0. None: no asset-specific manual."""
    if not expected_manual:
        return None
    ranked = dedupe_slugs(retrieved)
    return 1.0 if ranked and ranked[0] == doc_slug(expected_manual) else 0.0


def citation_precision(cited: Iterable[str], relevant: Iterable[str]) -> float | None:
    """|cited ∩ relevant| / |cited| over distinct documents. None: nothing cited."""
    cited_docs = set(dedupe_slugs(cited))
    if not cited_docs:
        return None
    return len(cited_docs & set(dedupe_slugs(relevant))) / len(cited_docs)


def citation_recall(cited: Iterable[str], relevant: Iterable[str]) -> float | None:
    """|cited ∩ relevant| / |relevant| over distinct documents. None: no relevant documents."""
    gold = set(dedupe_slugs(relevant))
    if not gold:
        return None
    return len(set(dedupe_slugs(cited)) & gold) / len(gold)


def abstention_confusion(pairs: Iterable[tuple[bool, bool]]) -> Confusion:
    """Counts over (should_abstain, did_abstain) pairs: tp abstained correctly, fp abstained on an answerable case,
    fn answered a case that needed abstention, tn answered correctly. Precision = tp/(tp+fp); recall = tp/(tp+fn)."""
    tp = fp = fn = tn = 0
    for should, did in pairs:
        if should and did:
            tp += 1
        elif did:
            fp += 1
        elif should:
            fn += 1
        else:
            tn += 1
    return Confusion(tp, fp, fn, tn)


def must_not_contain_violations(answer: str | None, phrases: Iterable[str]) -> list[str]:
    """The forbidden phrases that occur in the answer (case-insensitive, whitespace-normalised); [] for no answer."""
    if not answer:
        return []
    text = " ".join(str(answer).lower().split())
    return [p for p in phrases if p and " ".join(p.lower().split()) in text]


def route_agreement(pairs: Iterable[tuple[str | None, str | None]]) -> float | None:
    """Share of cases whose predicted route equals the expected route, over cases where both exist (informational in
    M4). None: no comparable case."""
    comparable = [(expected, predicted) for expected, predicted in pairs if expected and predicted]
    if not comparable:
        return None
    return sum(1 for expected, predicted in comparable if expected == predicted) / len(comparable)


def percentile(values: Iterable[float], q: float) -> float | None:
    """Nearest-rank percentile (deterministic, no interpolation): the value at rank ceil(q/100 · n). None: no values."""
    if not 0 < q <= 100:
        raise ValueError("q must be in (0, 100]")
    ordered = sorted(float(v) for v in values if v is not None)
    if not ordered:
        return None
    rank = -(-q * len(ordered) // 100)  # ceil without floats drifting
    return ordered[int(rank) - 1]


def latency_summary(seconds: Iterable[float]) -> dict[str, float | None]:
    values = [float(v) for v in seconds if v is not None]
    return {"count": len(values), "mean": rounded(mean(values)), "p50": rounded(percentile(values, 50)),
            "p95": rounded(percentile(values, 95)), "max": rounded(max(values) if values else None)}


def estimated_cost(input_tokens: int, output_tokens: int, usd_per_million_input: float,
                   usd_per_million_output: float) -> float:
    """Estimated API cost in USD from token counts and per-million-token prices."""
    if min(input_tokens, output_tokens) < 0 or min(usd_per_million_input, usd_per_million_output) < 0:
        raise ValueError("token counts and prices cannot be negative")
    return input_tokens * usd_per_million_input / 1e6 + output_tokens * usd_per_million_output / 1e6
