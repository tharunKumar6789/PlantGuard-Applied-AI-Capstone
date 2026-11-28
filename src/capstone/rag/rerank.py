"""Deterministic reranking of hybrid-retrieval evidence (M4 Phase 3).

``HybridRetriever.search()`` (P2) returns a candidate pool; ``Reranker.rerank()`` reorders it with transparent features
and returns the final evidence list::

    relevance(e) = Σ_f weight_f · feature_f(e)          (asset mismatch is subtracted)
    MMR step:      pick argmax relevance(e) − diversity_penalty · [e's document already selected]

Features, each in [0, 1] (section type in [−1, 1]):

* ``retrieval``      the P2 fused RRF score divided by the best fused score in the pool (P2's asset boost is excluded:
  asset identity is scored below, once);
* ``asset_match``    1 for a chunk of a class detected with strong evidence, ``weak_asset_factor`` for weak-only evidence;
* ``asset_mismatch`` 1 for a chunk of another class when a class was strongly detected (subtracted);
* ``identifier``     share of the question's identifiers (tags, part numbers, ``M16``, ``10.9``) found as whole tokens
  in the chunk; a similar but different identifier (``VPW-P-00031`` vs ``VPW-P-00030``) does not match;
* ``title`` / ``heading``  share of the question's plain words found in the document title / heading path;
* ``section_type``   the priority of the chunk's section type when it matches the question's intent (safety,
  maintenance, thresholds), plus the (negative) front-matter priority for preamble/purpose/scope sections.

Diversity is MMR at document level: a chunk whose document is already selected pays a fixed penalty. It only reorders
the pool; it never removes a chunk, and the most relevant chunk is always first. Original retrieval ranks and BM25,
dense and RRF scores stay on the wrapped ``Evidence`` unchanged; every feature value and weighted contribution is
returned for debugging and evaluation. No model, API call or memory access is involved.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

from capstone.rag.retrieval import (_TOKEN, AssetDetection, Evidence, HybridRetriever, LexicalConfig, RetrievalError,
                                    tokenize)

FEATURES = ("retrieval", "asset_match", "asset_mismatch", "identifier", "title", "heading", "section_type")
SECTION_TYPES = ("safety", "maintenance", "thresholds", "procurement")

# Section types from heading words (upper case). Grounded in the corpus headings: e.g. "6. TORQUE SPECIFICATIONS",
# "3. HAZARDOUS ENERGY ISOLATION", "4. NORMAL OPERATING RANGES AND ALARM SETPOINTS", "1. PURPOSE AND SCOPE".
SECTION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "safety": ("ISOLATION", "LOCKOUT", "LOTO", "PERMIT", "SAFETY", "STORED-ENERGY", "PROHIBITED", "ENERGY"),
    "maintenance": ("MAINTENANCE", "TORQUE", "SPARE", "CONSUMABLE", "FAULT", "TROUBLESHOOTING", "CORRECTIVE"),
    "thresholds": ("OPERATING RANGES", "SETPOINT", "ALARM", "CONDITION MONITORING", "CONDITION-MONITORING",
                   "OPERATING PARAMETERS", "SENSOR"),
    "procurement": ("PURCHASE", "PROCUREMENT", "SUPPLIER", "SOURCING", "REORDER", "STOCK", "OBSOLESCENCE"),
}
# Document categories (index.json "section") that imply a section type for every chunk of the document.
CATEGORY_TYPES = {"safety": "safety", "supply_chain": "procurement"}
FRONT_MATTER_KEYWORDS = ("PURPOSE", "SCOPE", "APPLICABILITY", "RESPONSIBLE TRADES", "RESPONSIBILITIES", "ROLES")
# Question intent from (stop-worded, plural-folded) question words.
INTENT_WORDS: dict[str, frozenset[str]] = {
    "safety": frozenset("lockout loto tagout isolate isolated isolation permit safe safety skip bypass restart reset "
                        "guard energy voltage residual lock hazardous".split()),
    "maintenance": frozenset("torque tighten tightened replace replaced replacing replacement interval preventive pm "
                             "maintenance service spare seal bearing fault overhaul lubricate inspect inspection "
                             "fastener bolt nut stud".split()),
    "thresholds": frozenset("setpoint trip warning alarm alarming vibration pressure temperature threshold limit range "
                            "reading level rm sensor".split()),
    "procurement": frozenset("purchase po pos order procurement procure supplier vendor buy rupee approval sign-off "
                             "stock reorder obsolete obsolescence".split()),
}


class RerankError(RetrievalError):
    """Reranking cannot run (bad input or configuration)."""


# ====================================================================== configuration


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise RerankError(message)


def _number(value: Any, low: float, high: float) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            and low <= value <= high)


@dataclass(frozen=True)
class RerankWeights:
    retrieval: float = 1.0
    asset_match: float = 0.3
    asset_mismatch: float = 0.2
    identifier: float = 0.3
    title: float = 0.1
    heading: float = 0.15
    section_type: float = 0.1

    def __post_init__(self) -> None:
        for f in fields(self):
            _check(_number(getattr(self, f.name), 0, 5), f"rerank.weights.{f.name} must be a number from 0 to 5")
        _check(self.retrieval > 0, "rerank.weights.retrieval must be positive (retrieval evidence must count)")


@dataclass(frozen=True)
class SectionPriorities:
    safety: float = 1.0
    maintenance: float = 1.0
    thresholds: float = 1.0
    procurement: float = 1.0
    front_matter: float = -0.5

    def __post_init__(self) -> None:
        for f in fields(self):
            _check(_number(getattr(self, f.name), -1, 1),
                   f"rerank.section_priority.{f.name} must be a number from -1 to 1")


@dataclass(frozen=True)
class IdentifierConfig:
    include_decimals: bool = True  # "10.9", "8.8" (bolt grades) count as identifiers

    def __post_init__(self) -> None:
        _check(isinstance(self.include_decimals, bool), "rerank.identifiers.include_decimals must be true or false")


@dataclass(frozen=True)
class DiversityConfig:
    enabled: bool = True
    # Subtracted for EACH chunk of the same document already selected (relevance units): the 2nd chunk of a document
    # pays 1 x penalty, the 3rd 2 x penalty, ... A flat once-per-document penalty cannot stop a manual whose every
    # chunk carries the asset-match bonus from filling the list.
    penalty: float = 0.15

    def __post_init__(self) -> None:
        _check(isinstance(self.enabled, bool), "rerank.diversity.enabled must be true or false")
        _check(_number(self.penalty, 0, 1), "rerank.diversity.penalty must be a number from 0 to 1")


@dataclass(frozen=True)
class RerankConfig:
    enabled: bool = True
    candidates: int = 20  # evidence requested from the retriever before reranking
    top_k: int = 8  # evidence kept after reranking
    weak_asset_factor: float = 0.5
    # Title/heading features = min(1, matched question words / term_saturation): one or two topical words in a
    # title count fully, independent of how long the question is.
    term_saturation: int = 2
    weights: RerankWeights = field(default_factory=RerankWeights)
    section_priority: SectionPriorities = field(default_factory=SectionPriorities)
    identifiers: IdentifierConfig = field(default_factory=IdentifierConfig)
    diversity: DiversityConfig = field(default_factory=DiversityConfig)

    def __post_init__(self) -> None:
        _check(isinstance(self.enabled, bool), "rerank.enabled must be true or false")
        _check(isinstance(self.candidates, int) and not isinstance(self.candidates, bool)
               and 1 <= self.candidates <= 100, "rerank.candidates must be an integer from 1 to 100")
        _check(isinstance(self.top_k, int) and not isinstance(self.top_k, bool) and 1 <= self.top_k <= self.candidates,
               "rerank.top_k must be an integer from 1 to rerank.candidates")
        _check(_number(self.weak_asset_factor, 0, 1), "rerank.weak_asset_factor must be a number from 0 to 1")
        _check(isinstance(self.term_saturation, int) and not isinstance(self.term_saturation, bool)
               and 1 <= self.term_saturation <= 10, "rerank.term_saturation must be an integer from 1 to 10")


_NESTED: dict[str, type] = {"weights": RerankWeights, "section_priority": SectionPriorities,
                            "identifiers": IdentifierConfig, "diversity": DiversityConfig}


def _keys(values: Any, name: str, cls: type) -> dict[str, Any]:
    if values is None:
        return {}
    _check(isinstance(values, dict), f"'{name}' must be a mapping")
    unknown = sorted(set(values) - {f.name for f in fields(cls)})
    _check(not unknown, f"unknown keys in '{name}': {unknown}")
    return dict(values)


def parse_rerank_config(data: Mapping[str, Any] | None) -> RerankConfig:
    """Validate the ``rerank`` section. Missing keys take their defaults; unknown keys are errors."""
    top = _keys(data, "rerank", RerankConfig)
    parts = {}
    for name, cls in _NESTED.items():
        parts[name] = cls(**_keys(top.pop(name, None), f"rerank.{name}", cls))
    try:
        return RerankConfig(**top, **parts)
    except TypeError as error:
        raise RerankError(f"invalid section 'rerank': {error}") from None


def load_rerank_config(path: Path | str = Path("configs/retrieval.yaml"), root: Path | None = None) -> RerankConfig:
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except OSError as error:
        raise RerankError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    except yaml.YAMLError as error:
        raise RerankError(f"configuration {config_path.name} is not valid YAML") from error
    _check(isinstance(data, dict), "configuration must be a mapping of sections")
    return parse_rerank_config(data.get("rerank"))


# ====================================================================== query analysis and features


def question_identifiers(question: str, *, include_decimals: bool = True) -> tuple[str, ...]:
    """Whole identifier tokens of a question, lower case, in order: tags, part numbers, ``m16``, ``10.9``.
    A token is an identifier when it has a digit and a letter, or a digit joined by ``-``/``/`` (and, optionally, a
    decimal point). Plain numbers ("90", "450") are values, not identifiers."""
    found: dict[str, None] = {}
    for match in _TOKEN.finditer(question.lower()):
        token = match.group()
        if not any(ch.isdigit() for ch in token):
            continue
        if any(ch.isalpha() for ch in token) or "-" in token or "/" in token or (include_decimals and "." in token):
            found.setdefault(token, None)
    return tuple(found)


def plain_terms(question: str, lexical: LexicalConfig | None = None) -> frozenset[str]:
    """Plain words of a question (no identifiers or compound tokens), stop-worded and plural-folded like BM25."""
    lexical = lexical or LexicalConfig()
    terms: set[str] = set()
    for match in _TOKEN.finditer(question.lower()):
        token = match.group()
        if token.isalpha():
            terms.update(tokenize(token, lexical))
    return frozenset(terms)


def question_intents(question: str, lexical: LexicalConfig | None = None) -> frozenset[str]:
    words = plain_terms(question, lexical)
    return frozenset(kind for kind, vocabulary in INTENT_WORDS.items() if words & vocabulary)


def section_types(evidence: Evidence) -> frozenset[str]:
    """Section types of a chunk from its heading path (plus the document category: safety SOPs, procurement policy).
    Section 0 (document header) and purpose/scope/roles sections are ``front_matter`` unless they also carry a
    substantive type."""
    heading = " ".join(evidence.heading_path).upper()
    from_heading = {kind for kind, words in SECTION_KEYWORDS.items() if any(w in heading for w in words)}
    kinds = set(from_heading)
    if evidence.category in CATEGORY_TYPES:
        kinds.add(CATEGORY_TYPES[evidence.category])
    if not evidence.heading_path or (not from_heading and any(w in heading for w in FRONT_MATTER_KEYWORDS)):
        kinds.add("front_matter")
    return frozenset(kinds)


@dataclass(frozen=True)
class QueryContext:
    """What the reranker knows about the question (computed once per question)."""

    question: str
    detection: AssetDetection
    identifiers: tuple[str, ...]
    terms: frozenset[str]
    intents: frozenset[str]

    @classmethod
    def build(cls, question: str, detection: AssetDetection | None = None, *, config: RerankConfig | None = None,
              lexical: LexicalConfig | None = None) -> QueryContext:
        if not isinstance(question, str) or not question.strip():
            raise RerankError("question is empty")
        if detection is not None and not isinstance(detection, AssetDetection):
            raise RerankError("detection must be an AssetDetection (from HybridRetriever.search)")
        config = config or RerankConfig()
        return cls(question=question, detection=detection or AssetDetection(),
                   identifiers=question_identifiers(question, include_decimals=config.identifiers.include_decimals),
                   terms=plain_terms(question, lexical), intents=question_intents(question, lexical))


# Section numbering at the start of a line or heading ("6.1 Reorder point", "## 4.0 TORQUE", "3.2.1") is structure,
# not an identifier: without this, a value such as "6.1 mm/s" in a question would match section 6.1 of any document.
_SECTION_NUMBER = re.compile(r"^[\s#*>|-]*\d+(?:\.\d+)*\.?(?=\s)", re.MULTILINE)


def strip_section_numbers(text: str) -> str:
    return _SECTION_NUMBER.sub(" ", text)


def _evidence_tokens(evidence: Evidence, lexical: LexicalConfig) -> tuple[set[str], set[str], set[str]]:
    """(title words, heading words, identifier tokens of title + headings + text without section numbers)."""
    title = set(tokenize(evidence.title, lexical))
    heading = set(tokenize(" ".join(evidence.heading_path), lexical))
    body = "\n".join([evidence.title, *evidence.heading_path, evidence.text])
    return title, heading, set(tokenize(strip_section_numbers(body), lexical))


def _identifier_found(identifier: str, tokens: set[str], prefixes: Sequence[str]) -> bool:
    if identifier in tokens:
        return True
    for prefix in prefixes:  # "pump-cent-02" (question) matches "vpw-pump-cent-02" (indexed with its short form)
        if identifier.startswith(prefix) and identifier[len(prefix):] in tokens:
            return True
    return False


def feature_values(evidence: Evidence, context: QueryContext, *, best_fused: float, config: RerankConfig,
                   lexical: LexicalConfig) -> dict[str, float]:
    """Raw feature values of one chunk (before weights)."""
    title, heading, everything = _evidence_tokens(evidence, lexical)
    detection = context.detection
    asset_match = detection.weight(evidence.asset_code, config.weak_asset_factor)
    mismatch = 1.0 if (evidence.asset_code is not None and detection.strong_codes
                       and evidence.asset_code not in detection.codes) else 0.0
    identifiers = context.identifiers
    identifier = (sum(_identifier_found(i, everything, lexical.strip_prefixes) for i in identifiers) / len(identifiers)
                  if identifiers else 0.0)
    terms = context.terms
    kinds = section_types(evidence)
    priorities = config.section_priority
    matched = [getattr(priorities, k) for k in SECTION_TYPES if k in kinds and k in context.intents]
    section = (max(matched) if matched else 0.0) + (priorities.front_matter if "front_matter" in kinds else 0.0)
    return {
        "retrieval": evidence.fused_score / best_fused if best_fused > 0 else 0.0,
        "asset_match": asset_match,
        "asset_mismatch": mismatch,
        "identifier": identifier,
        "title": min(1.0, len(terms & title) / config.term_saturation),
        "heading": min(1.0, len(terms & heading) / config.term_saturation),
        "section_type": max(-1.0, min(1.0, section)),
    }


def contributions(values: Mapping[str, float], weights: RerankWeights) -> dict[str, float]:
    """Weighted contribution of each feature; asset mismatch counts against the chunk."""
    out = {name: getattr(weights, name) * values[name] for name in FEATURES}
    out["asset_mismatch"] = -out["asset_mismatch"]
    return out


# ====================================================================== reranker


@dataclass(frozen=True)
class RerankedEvidence:
    """A retrieved chunk after reranking. ``evidence`` is the P2 item, unchanged (its ``rank`` is the retrieval rank)."""

    rank: int
    evidence: Evidence
    score: float  # relevance minus the diversity penalty applied when it was selected
    relevance: float
    features: Mapping[str, float]  # raw feature values
    contributions: Mapping[str, float]  # weight · value per feature, plus "diversity" (≤ 0)
    section_types: tuple[str, ...]

    @property
    def retrieval_rank(self) -> int:
        return self.evidence.rank

    @property
    def chunk_id(self) -> str:
        return self.evidence.chunk_id

    @property
    def doc_slug(self) -> str:
        return self.evidence.doc_slug

    @property
    def citation(self) -> str:
        return self.evidence.citation

    @property
    def text(self) -> str:
        return self.evidence.text

    @property
    def source_reference(self) -> str:
        return self.evidence.source_reference

    def explain(self) -> dict[str, Any]:
        """Everything that decided this position, for debugging and evaluation reports."""
        e = self.evidence
        return {"rank": self.rank, "chunk_id": e.chunk_id, "retrieval_rank": e.rank, "score": self.score,
                "relevance": self.relevance, "features": dict(self.features),
                "contributions": dict(self.contributions), "section_types": list(self.section_types),
                "fused_score": e.fused_score, "dense_rank": e.dense_rank, "dense_score": e.dense_score,
                "lexical_rank": e.lexical_rank, "lexical_score": e.lexical_score}


@dataclass(frozen=True)
class RerankResult:
    question: str
    items: tuple[RerankedEvidence, ...]
    context: QueryContext
    candidates: int  # evidence items received
    reranked: bool  # False when reranking is disabled (original order kept)

    @property
    def evidence(self) -> tuple[Evidence, ...]:
        """The original Evidence objects in reranked order (for consumers that only need the chunks)."""
        return tuple(item.evidence for item in self.items)


class Reranker:
    def __init__(self, config: RerankConfig | None = None, *, lexical: LexicalConfig | None = None):
        self.config = config or RerankConfig()
        self.lexical = lexical or LexicalConfig()

    def rerank(self, evidence: Sequence[Evidence], *, question: str, detection: AssetDetection | None = None,
               top_k: int | None = None) -> RerankResult:
        if isinstance(evidence, (str, bytes)) or not isinstance(evidence, Sequence):
            raise RerankError("evidence must be a list of Evidence items")
        items = list(evidence)
        if not all(isinstance(e, Evidence) for e in items):
            raise RerankError("evidence must contain only Evidence items (from HybridRetriever)")
        ids = [e.chunk_id for e in items]
        if len(set(ids)) != len(ids):
            raise RerankError("evidence contains the same chunk twice")
        limit = self.config.top_k if top_k is None else top_k
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise RerankError("top_k must be a positive integer")
        context = QueryContext.build(question, detection, config=self.config, lexical=self.lexical)
        if not items:
            return RerankResult(question, (), context, 0, self.config.enabled)

        best = max(e.fused_score for e in items)
        scored = []
        for e in items:
            values = feature_values(e, context, best_fused=best, config=self.config, lexical=self.lexical)
            parts = contributions(values, self.config.weights)
            scored.append((e, values, parts, sum(parts[name] for name in FEATURES)))

        if not self.config.enabled:  # identity: keep the retrieval order, still report the features
            ordered = sorted(scored, key=lambda s: (s[0].rank, s[0].chunk_id))
            out = tuple(RerankedEvidence(rank=i, evidence=e, score=e.score, relevance=rel, features=values,
                                         contributions={**parts, "diversity": 0.0},
                                         section_types=tuple(sorted(section_types(e))))
                        for i, (e, values, parts, rel) in enumerate(ordered[:limit], start=1))
            return RerankResult(question, out, context, len(items), False)

        diversity = self.config.diversity
        penalty = diversity.penalty if diversity.enabled else 0.0
        remaining = sorted(scored, key=lambda s: (-s[3], s[0].rank, s[0].chunk_id))
        chosen_docs: Counter[str] = Counter()  # selected chunks per document
        out_items: list[RerankedEvidence] = []
        while remaining and len(out_items) < limit:
            def adjusted(s):
                return s[3] - penalty * chosen_docs[s[0].doc_slug]
            best_item = min(remaining, key=lambda s: (-adjusted(s), -s[3], s[0].rank, s[0].chunk_id))
            remaining.remove(best_item)
            e, values, parts, rel = best_item
            applied = rel - adjusted(best_item)
            out_items.append(RerankedEvidence(rank=len(out_items) + 1, evidence=e, score=rel - applied, relevance=rel,
                                              features=values, contributions={**parts, "diversity": -applied},
                                              section_types=tuple(sorted(section_types(e)))))
            chosen_docs[e.doc_slug] += 1
        return RerankResult(question, tuple(out_items), context, len(items), True)


def rerank_search(retriever: HybridRetriever, reranker: Reranker, question: str,
                  top_k: int | None = None) -> RerankResult:
    """Retrieve ``rerank.candidates`` evidence items with P2, then rerank them to ``top_k`` (default rerank.top_k)."""
    candidates = reranker.config.candidates
    if candidates > retriever.config.max_top_k:
        raise RerankError(f"rerank.candidates {candidates} exceeds retrieval.max_top_k {retriever.config.max_top_k}")
    result = retriever.search(question, top_k=candidates)
    return reranker.rerank(result.evidence, question=question, detection=result.detection, top_k=top_k)
