"""Hybrid retrieval over the document corpus (M4 Phase 2).

Pipeline for one question::

    asset detection (registry) ─┬─► BM25 over chunks.jsonl (in memory) ─┐
                                └─► dense: CorpusIndex.search() (M3) ────┴─► RRF fusion ─► asset boost ─► Evidence

* **Lexical.** A deterministic, dependency-free BM25 (Okapi, Lucene IDF) over the same chunks the vector index holds,
  read with ``load_corpus_chunks`` (SHA-256 checked against the ingestion report). The tokenizer keeps identifiers
  whole (``vpw-p-00030``, ``m16``, ``10.9``, ``vpw-hyd-press-02``) and also indexes their parts, so a tag written with
  or without the plant prefix still matches.
* **Dense.** The existing M3 ``CorpusIndex.search()`` is called as it is; this module never builds, writes or deletes
  a collection.
* **Asset detection.** Full tags, tags without the plant prefix, class codes and class names come from the asset
  registry. Detection adds a score boost; it restricts the search only in ``filter`` mode and only when exactly one class
  is detected with strong evidence. Every match is returned as evidence.
* **Fusion.** Reciprocal Rank Fusion keeps every method's original rank and score. Repeated chunks and Markdown/PDF
  copies (``pdf:`` references, see ``evaluation/metrics.py``) collapse onto one canonical chunk key.

No reranking, answer generation or memory access happens here (later phases). Settings: ``configs/retrieval.yaml``.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from capstone.rag.index import (CorpusIndex, IndexConfig, SearchHit, VectorIndexError, load_corpus_chunks,
                                load_index_config)
from capstone.schemas.corpus import CorpusChunk

PDF_PREFIX = "pdf:"  # same convention as evaluation/metrics.py (PDF-experiment references)
DENSE, LEXICAL = "dense", "lexical"

STOPWORDS = frozenset("""
a about after all also an and any are as at be been before being both but by can could did do does doing during each
for from had has have having how i if in into is it its just may me might must my no nor not of off on once only or
other our out over own same shall should so some such than that the their them then there these they this those
through to too under until up very was we were what when where which while who whom why will with would you your
""".split())

# A token is a run of letters/digits, optionally joined by ".", "-" or "/" to more runs: "10.9", "m16",
# "vpw-p-00030", "mm/s". A trailing "." (sentence end) is never part of a token.
_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-/][a-z0-9]+)*")
_SPLIT = re.compile(r"[-/]")


class RetrievalError(RuntimeError):
    """Retrieval cannot run safely (bad input, missing index, corpus and index out of sync)."""


class RetrievalConfigError(RetrievalError):
    """configs/retrieval.yaml is missing, malformed or out of range."""


# ====================================================================== configuration


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise RetrievalConfigError(message)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass(frozen=True)
class LexicalConfig:
    enabled: bool = True
    top_k: int = 20
    k1: float = 1.2
    b: float = 0.75
    title_weight: int = 1
    heading_weight: int = 1
    text_weight: int = 1
    stopwords: bool = True
    fold_plurals: bool = True
    strip_prefixes: tuple[str, ...] = ("vpw-",)

    def __post_init__(self) -> None:
        _check(isinstance(self.enabled, bool), "lexical.enabled must be true or false")
        _check(_is_int(self.top_k) and 1 <= self.top_k <= 200, "lexical.top_k must be an integer from 1 to 200")
        _check(_is_number(self.k1) and 0 <= self.k1 <= 10, "lexical.k1 must be a number from 0 to 10")
        _check(_is_number(self.b) and 0 <= self.b <= 1, "lexical.b must be a number from 0 to 1")
        for name in ("title_weight", "heading_weight", "text_weight"):
            value = getattr(self, name)
            _check(_is_int(value) and 0 <= value <= 10, f"lexical.{name} must be an integer from 0 to 10")
        _check(self.title_weight + self.heading_weight + self.text_weight > 0,
               "lexical: at least one field weight must be positive")
        _check(isinstance(self.stopwords, bool), "lexical.stopwords must be true or false")
        _check(isinstance(self.fold_plurals, bool), "lexical.fold_plurals must be true or false")
        _check(isinstance(self.strip_prefixes, tuple) and all(
            isinstance(p, str) and re.fullmatch(r"[a-z0-9]+-", p) for p in self.strip_prefixes),
            "lexical.strip_prefixes must be a list of lowercase prefixes ending in '-', e.g. 'vpw-'")


@dataclass(frozen=True)
class DenseConfig:
    enabled: bool = True
    top_k: int = 20

    def __post_init__(self) -> None:
        _check(isinstance(self.enabled, bool), "dense.enabled must be true or false")
        _check(_is_int(self.top_k) and 1 <= self.top_k <= 100, "dense.top_k must be an integer from 1 to 100")


@dataclass(frozen=True)
class FusionConfig:
    k: float = 60
    dense_weight: float = 1.0
    lexical_weight: float = 1.0

    def __post_init__(self) -> None:
        _check(_is_number(self.k) and 0 <= self.k <= 1000, "fusion.k must be a number from 0 to 1000")
        for name in ("dense_weight", "lexical_weight"):
            value = getattr(self, name)
            _check(_is_number(value) and 0 <= value <= 10, f"fusion.{name} must be a number from 0 to 10")

    def weights(self) -> dict[str, float]:
        return {DENSE: float(self.dense_weight), LEXICAL: float(self.lexical_weight)}


@dataclass(frozen=True)
class AssetDetectionConfig:
    enabled: bool = True
    mode: Literal["boost", "filter"] = "boost"
    boost: float = 0.01
    boost_max_chunks: int = 2
    weak_factor: float = 0.5
    registry_path: Path = Path("data/plantguard/mock_api/assets.json")

    def __post_init__(self) -> None:
        _check(isinstance(self.enabled, bool), "asset_detection.enabled must be true or false")
        _check(self.mode in ("boost", "filter"), "asset_detection.mode must be 'boost' or 'filter'")
        _check(_is_number(self.boost) and 0 <= self.boost <= 1, "asset_detection.boost must be a number from 0 to 1")
        _check(_is_int(self.boost_max_chunks) and 0 <= self.boost_max_chunks <= 100,
               "asset_detection.boost_max_chunks must be an integer from 0 (no limit) to 100")
        _check(_is_number(self.weak_factor) and 0 <= self.weak_factor <= 1,
               "asset_detection.weak_factor must be a number from 0 to 1")
        _check(isinstance(self.registry_path, Path), "asset_detection.registry_path must be a path")


@dataclass(frozen=True)
class RetrievalConfig:
    top_k: int = 8
    max_top_k: int = 20
    lexical: LexicalConfig = field(default_factory=LexicalConfig)
    dense: DenseConfig = field(default_factory=DenseConfig)
    fusion: FusionConfig = field(default_factory=FusionConfig)
    asset_detection: AssetDetectionConfig = field(default_factory=AssetDetectionConfig)

    def __post_init__(self) -> None:
        _check(_is_int(self.max_top_k) and 1 <= self.max_top_k <= 100,
               "retrieval.max_top_k must be an integer from 1 to 100")
        _check(_is_int(self.top_k) and 1 <= self.top_k <= self.max_top_k,
               "retrieval.top_k must be an integer from 1 to retrieval.max_top_k")
        _check(self.lexical.enabled or self.dense.enabled, "at least one of lexical/dense must be enabled")


# Sections of the same file owned and validated by later phases (rag/rerank.py); retrieval ignores them.
LATER_SECTIONS = frozenset({"rerank", "answer", "pdf"})
_SECTIONS: dict[str, type] = {"lexical": LexicalConfig, "dense": DenseConfig, "fusion": FusionConfig,
                              "asset_detection": AssetDetectionConfig}


def _section(data: Mapping[str, Any], name: str, cls: type) -> dict[str, Any]:
    values = data.get(name)
    if values is None:
        return {}
    _check(isinstance(values, dict), f"section '{name}' must be a mapping")
    allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
    unknown = sorted(set(values) - allowed)
    _check(not unknown, f"unknown keys in section '{name}': {unknown}")
    return dict(values)


def parse_retrieval_config(data: Mapping[str, Any] | None, *, root: Path | None = None) -> RetrievalConfig:
    """Validate a configuration mapping. Missing sections and keys take their defaults."""
    data = {} if data is None else data
    _check(isinstance(data, dict), "configuration must be a mapping of sections")
    unknown = sorted(set(data) - {"retrieval", *_SECTIONS, *LATER_SECTIONS})
    _check(not unknown, f"unknown sections: {unknown}")
    top = _section(data, "retrieval", RetrievalConfig)
    nested = sorted(set(top) & set(_SECTIONS))
    _check(not nested, f"section 'retrieval' must not contain {nested}")
    parts: dict[str, Any] = {}
    for name, cls in _SECTIONS.items():
        values = _section(data, name, cls)
        if name == "lexical" and "strip_prefixes" in values:
            prefixes = values["strip_prefixes"]
            _check(isinstance(prefixes, list), "lexical.strip_prefixes must be a list")
            values["strip_prefixes"] = tuple(prefixes)
        if name == "asset_detection":
            raw = values.get("registry_path", str(AssetDetectionConfig.registry_path))
            _check(isinstance(raw, str) and raw.strip() != "", "asset_detection.registry_path must be a path")
            path = Path(raw)
            values["registry_path"] = path if path.is_absolute() or root is None else root / path
        try:
            parts[name] = cls(**values)
        except TypeError as error:  # e.g. a value of the wrong shape reaching a comparison
            raise RetrievalConfigError(f"invalid section '{name}': {error}") from None
    try:
        return RetrievalConfig(**top, **parts)
    except TypeError as error:
        raise RetrievalConfigError(f"invalid section 'retrieval': {error}") from None


def load_retrieval_config(path: Path | str = Path("configs/retrieval.yaml"), root: Path | None = None) -> RetrievalConfig:
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise RetrievalConfigError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    except yaml.YAMLError as error:
        raise RetrievalConfigError(f"configuration {config_path.name} is not valid YAML") from error
    return parse_retrieval_config(data, root=root)


# ====================================================================== tokenizer and BM25


def _is_identifier(token: str) -> bool:
    """Tokens with a digit or a separator are identifiers/numbers: never stop-worded or folded."""
    return not token.isalpha()


def _fold(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


def tokenize(text: str, config: LexicalConfig | None = None) -> list[str]:
    """Lower-cased tokens. Identifiers stay whole and their parts are added after them:
    ``"VPW-HYD-PRESS-02"`` -> ``vpw-hyd-press-02, hyd-press-02, vpw, hyd, press, 02``. Decimals (``10.9``) are not
    split. Deterministic: the same text always gives the same list."""
    config = config or LexicalConfig()
    out: list[str] = []

    def add(token: str) -> None:
        if not _is_identifier(token):
            if config.stopwords and token in STOPWORDS:
                return
            if config.fold_plurals:
                token = _fold(token)
        out.append(token)

    for match in _TOKEN.finditer(text.lower()):
        token = match.group()
        add(token)
        if not _SPLIT.search(token):
            continue
        for prefix in config.strip_prefixes:
            if token.startswith(prefix) and len(token) > len(prefix):
                add(token[len(prefix):])
        for part in _SPLIT.split(token):
            if part:
                add(part)
    return out


def chunk_tokens(chunk: CorpusChunk, config: LexicalConfig | None = None) -> list[str]:
    """What BM25 indexes for a chunk: title, heading path and text, each repeated by its field weight."""
    config = config or LexicalConfig()
    return (tokenize(chunk.title, config) * config.title_weight
            + tokenize(" ".join(chunk.heading_path), config) * config.heading_weight
            + tokenize(chunk.text, config) * config.text_weight)


@dataclass(frozen=True)
class LexicalHit:
    chunk_id: str
    source_id: str
    doc_ref: str | None
    rank: int
    score: float
    matched_terms: tuple[str, ...]


class BM25Index:
    """Okapi BM25 with the Lucene IDF ``ln(1 + (N - df + 0.5) / (df + 0.5))`` (never negative).

    ``score(q, d) = Σ_{t ∈ unique(q)} IDF(t) · tf(t,d)·(k1+1) / (tf(t,d) + k1·(1 − b + b·|d|/avgdl))``.
    Terms are summed in sorted order and ties are broken by corpus order, so results are reproducible.
    """

    def __init__(self, chunks: Sequence[CorpusChunk], config: LexicalConfig | None = None):
        if not chunks:
            raise RetrievalError("BM25 needs at least one chunk")
        ids = [c.chunk_id for c in chunks]
        if len(set(ids)) != len(ids):
            raise RetrievalError("BM25: duplicate chunk IDs in the corpus")
        self.config = config or LexicalConfig()
        self.chunks = tuple(chunks)
        self._position = {c.chunk_id: i for i, c in enumerate(self.chunks)}
        self._tf = [Counter(chunk_tokens(c, self.config)) for c in self.chunks]
        self._length = [sum(tf.values()) for tf in self._tf]
        self.document_count = len(self.chunks)
        self.average_length = sum(self._length) / self.document_count
        self._df: Counter[str] = Counter()
        self._postings: dict[str, list[int]] = {}
        for i, tf in enumerate(self._tf):
            for term in tf:
                self._df[term] += 1
                self._postings.setdefault(term, []).append(i)

    def idf(self, term: str) -> float:
        df = self._df.get(term, 0)
        return math.log(1.0 + (self.document_count - df + 0.5) / (df + 0.5))

    def query_terms(self, query: str) -> list[str]:
        return sorted(set(tokenize(query, self.config)))

    def term_score(self, term: str, position: int) -> float:
        tf = self._tf[position].get(term, 0)
        if not tf:
            return 0.0
        k1, b = self.config.k1, self.config.b
        norm = 1.0 - b + b * self._length[position] / self.average_length if self.average_length else 1.0
        return self.idf(term) * tf * (k1 + 1.0) / (tf + k1 * norm)

    def search(self, query: str, *, top_k: int | None = None,
               allow: Callable[[CorpusChunk], bool] | None = None) -> list[LexicalHit]:
        """Chunks with a positive score, best first; ``allow`` (optional) restricts which chunks may match."""
        if not isinstance(query, str):
            raise RetrievalError("query must be a string")
        limit = self.config.top_k if top_k is None else top_k
        if not _is_int(limit) or limit < 1:
            raise RetrievalError("top_k must be a positive integer")
        scores: dict[int, float] = {}
        matched: dict[int, list[str]] = {}
        for term in self.query_terms(query):
            for position in self._postings.get(term, ()):
                if allow is not None and not allow(self.chunks[position]):
                    continue
                scores[position] = scores.get(position, 0.0) + self.term_score(term, position)
                matched.setdefault(position, []).append(term)
        ordered = sorted((p for p, s in scores.items() if s > 0), key=lambda p: (-scores[p], p))[:limit]
        return [LexicalHit(chunk_id=self.chunks[p].chunk_id, source_id=self.chunks[p].source_id,
                           doc_ref=self.chunks[p].doc_ref, rank=rank, score=scores[p],
                           matched_terms=tuple(matched[p]))
                for rank, p in enumerate(ordered, start=1)]


# ====================================================================== asset detection

MatchKind = Literal["full_tag", "tag_without_prefix", "unknown_tag", "class_code", "class_name",
                    "partial_class_name", "class_noun"]
STRONG_KINDS = frozenset({"full_tag", "tag_without_prefix", "class_code", "class_name", "partial_class_name"})


@dataclass(frozen=True)
class AssetRegistry:
    """Tag -> class code, class code -> class name, and the plant tag prefix (e.g. ``VPW-``)."""

    tags: Mapping[str, str]
    class_names: Mapping[str, str]
    prefix: str

    def __post_init__(self) -> None:
        if not self.tags:
            raise RetrievalError("the asset registry is empty")
        missing = sorted(set(self.tags.values()) - set(self.class_names))
        if missing:
            raise RetrievalError(f"asset registry: no class name for {missing}")


def load_asset_registry(path: Path | str) -> AssetRegistry:
    """Read the plant asset registry (``assets.json``: asset_tag, asset_code, description). Read-only."""
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise RetrievalError(f"cannot read the asset registry {Path(path).name}: {error.strerror}") from error
    except json.JSONDecodeError as error:
        raise RetrievalError(f"the asset registry {Path(path).name} is not valid JSON") from error
    if not isinstance(rows, list):
        raise RetrievalError("the asset registry must be a list of assets")
    return registry_from_rows(rows)


def registry_from_rows(rows: Sequence[Mapping[str, Any]]) -> AssetRegistry:
    tags: dict[str, str] = {}
    names: dict[str, str] = {}
    prefixes: set[str] = set()
    for row in rows:
        try:
            tag, code, name = str(row["asset_tag"]), str(row["asset_code"]), str(row["description"])
        except (KeyError, TypeError):
            raise RetrievalError("every registry row needs asset_tag, asset_code and description") from None
        match = re.fullmatch(rf"(.*?){re.escape(code)}-(\d+)", tag)
        if not match:
            raise RetrievalError(f"asset tag {tag} does not end with its class code {code} and a number")
        prefixes.add(match.group(1))
        tags[tag] = code
        if names.setdefault(code, name) != name:
            raise RetrievalError(f"class {code} has two different names in the registry")
    if len(prefixes) != 1:
        raise RetrievalError(f"asset tags use more than one plant prefix: {sorted(prefixes)}")
    return AssetRegistry(tags=tags, class_names=names, prefix=prefixes.pop())


@dataclass(frozen=True)
class AssetMatch:
    kind: MatchKind
    text: str  # the matched words as written in the question
    asset_code: str
    asset_tag: str | None  # registry tag for full_tag / tag_without_prefix; the written tag for unknown_tag
    start: int
    end: int

    @property
    def strong(self) -> bool:
        return self.kind in STRONG_KINDS


@dataclass(frozen=True)
class AssetDetection:
    """Everything detected in one question. ``filter_code`` is set only when filtering would be safe: exactly one
    class, strong evidence, no unknown tag."""

    matches: tuple[AssetMatch, ...] = ()

    @property
    def codes(self) -> tuple[str, ...]:
        """Detected classes: strong evidence first, then by first position in the question."""
        first: dict[str, tuple[int, int]] = {}
        for m in self.matches:
            rank = (0 if m.strong else 1, m.start)
            first[m.asset_code] = min(first.get(m.asset_code, rank), rank)
        return tuple(sorted(first, key=lambda c: (first[c], c)))

    @property
    def strong_codes(self) -> tuple[str, ...]:
        strong = {m.asset_code for m in self.matches if m.strong}
        return tuple(c for c in self.codes if c in strong)

    @property
    def tags(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(m.asset_tag for m in self.matches
                                   if m.asset_tag and m.kind in ("full_tag", "tag_without_prefix")))

    @property
    def unknown_tags(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(m.asset_tag for m in self.matches if m.kind == "unknown_tag" and m.asset_tag))

    @property
    def ambiguous(self) -> bool:
        return len(self.codes) > 1

    @property
    def filter_code(self) -> str | None:
        if len(self.codes) == 1 and self.strong_codes and not self.unknown_tags:
            return self.codes[0]
        return None

    def weight(self, asset_code: str | None, weak_factor: float) -> float:
        """1.0 for a class with strong evidence, ``weak_factor`` for weak-only evidence, 0.0 if not detected."""
        if asset_code is None or asset_code not in self.codes:
            return 0.0
        return 1.0 if asset_code in self.strong_codes else float(weak_factor)

    def as_dict(self) -> dict[str, Any]:
        return {"codes": list(self.codes), "strong_codes": list(self.strong_codes), "tags": list(self.tags),
                "unknown_tags": list(self.unknown_tags), "ambiguous": self.ambiguous,
                "filter_code": self.filter_code,
                "matches": [{"kind": m.kind, "text": m.text, "asset_code": m.asset_code, "asset_tag": m.asset_tag,
                             "start": m.start, "end": m.end, "strong": m.strong} for m in self.matches]}


def _name_words(name: str) -> list[str]:
    """Class-name words without numbers: "400-Tonne Hydraulic Press" -> ["hydraulic", "press"]."""
    words = (w.strip(".,;:()") for w in name.lower().split())
    return [w for w in words if re.fullmatch(r"[a-z]+(?:-[a-z]+)*", w)]


def _words_with_spans(text: str) -> list[tuple[str, int, int]]:
    return [(m.group().lower(), m.start(), m.end()) for m in re.finditer(r"[A-Za-z]+(?:-[A-Za-z]+)*", text)]


def detect_assets(question: str, registry: AssetRegistry) -> AssetDetection:
    """Find asset tags, class codes and class names in a question. Evidence is returned, nothing is filtered here.

    Order of precedence (an earlier match consumes its characters): tags (with or without the plant prefix; tags
    absent from the registry are ``unknown_tag``), upper-case class codes, full class names, partial class names (the
    class noun plus at least one other name word), then a bare class noun (weak evidence).
    """
    if not isinstance(question, str):
        raise RetrievalError("question must be a string")
    matches: list[AssetMatch] = []
    taken = [False] * len(question)

    def free(start: int, end: int) -> bool:
        return not any(taken[start:end])

    def take(match: AssetMatch) -> None:
        matches.append(match)
        for i in range(match.start, match.end):
            taken[i] = True

    codes = sorted(registry.class_names, key=lambda c: (-len(c), c))
    alternation = "|".join(re.escape(c) for c in codes)
    prefix = re.escape(registry.prefix)
    tag_pattern = re.compile(rf"(?<![A-Za-z0-9-])({prefix})?({alternation})-(\d{{1,4}})(?![A-Za-z0-9-])", re.I)
    for m in tag_pattern.finditer(question):
        code = next(c for c in codes if c.lower() == m.group(2).lower())
        bare = f"{code}-{m.group(3)}"
        full = f"{registry.prefix}{bare}"
        if full in registry.tags:
            kind: MatchKind = "full_tag" if m.group(1) else "tag_without_prefix"
            tag = full
        else:
            kind, tag = "unknown_tag", m.group().upper()
        take(AssetMatch(kind, m.group(), code, tag, m.start(), m.end()))

    # Class codes: hyphenated codes in any case; single-word codes (CHILLER) only in upper case, because the
    # lower-case word is ordinary English and is handled as a class name below.
    for code in codes:
        flags = re.I if "-" in code else 0
        for m in re.finditer(rf"(?<![A-Za-z0-9-]){re.escape(code)}(?![A-Za-z0-9]|-[A-Za-z0-9])", question, flags):
            if free(m.start(), m.end()):
                take(AssetMatch("class_code", m.group(), code, None, m.start(), m.end()))

    words = _words_with_spans(question)
    folded = [(_fold(w), s, e) for w, s, e in words]
    name_words = {code: [_fold(w) for w in _name_words(name)] for code, name in registry.class_names.items()}
    nouns = Counter(ws[-1] for ws in name_words.values() if ws)

    for code in sorted(name_words, key=lambda c: (-len(name_words[c]), c)):  # full names, longest first
        target = name_words[code]
        if not target:
            continue
        for i in range(len(folded) - len(target) + 1):
            window = folded[i:i + len(target)]
            if [w for w, _, _ in window] == target and free(window[0][1], window[-1][2]):
                take(AssetMatch("class_name", question[window[0][1]:window[-1][2]], code, None,
                                window[0][1], window[-1][2]))

    for code in sorted(name_words):  # class noun plus another name word: "centrifugal pump", "screw compressor"
        target = name_words[code]
        if len(target) < 2 or nouns[target[-1]] != 1:
            continue
        noun_at = [(s, e) for w, s, e in folded if w == target[-1] and free(s, e)]
        others = [(s, e) for w, s, e in folded if w in target[:-1] and free(s, e)]
        for s, e in noun_at:
            near = [(os, oe) for os, oe in others if oe <= s and len(question[oe:s].split()) <= 3]
            if near:
                start = min(os for os, _ in near)
                take(AssetMatch("partial_class_name", question[start:e], code, None, start, e))

    for code in sorted(name_words):  # a bare class noun: "the pump", "the oven" (weak)
        target = name_words[code]
        if not target or nouns[target[-1]] != 1:
            continue
        for w, s, e in folded:
            if w == target[-1] and free(s, e):
                take(AssetMatch("class_noun", question[s:e], code, None, s, e))

    return AssetDetection(tuple(sorted(matches, key=lambda m: (m.start, m.end, m.asset_code))))


# ====================================================================== fusion


def doc_slug(reference: str) -> str:
    """The document slug of a slug, chunk ID or ``pdf:`` reference (same rule as ``evaluation/metrics.py``)."""
    ref = str(reference).strip()
    if ref.startswith(PDF_PREFIX):
        ref = ref[len(PDF_PREFIX):]
    return ref.split("#", 1)[0]


def canonical_chunk_key(chunk_id: str) -> str:
    """One key for a chunk and its PDF copy: ``pdf:manual-x#s4-01`` and ``manual-x#s4-01`` -> ``manual-x#s4-01``."""
    ref = str(chunk_id).strip()
    if ref.startswith(PDF_PREFIX):
        ref = ref[len(PDF_PREFIX):]
    return ref


@dataclass(frozen=True)
class FusedItem:
    key: str  # canonical chunk key
    chunk_id: str  # the reference kept (a Markdown chunk is preferred over its PDF copy)
    score: float
    ranks: Mapping[str, int]  # method -> original rank (1 = best) as the method returned it
    scores: Mapping[str, float]  # method -> original score
    duplicates: tuple[str, ...] = ()  # other references merged into this item (repeats, PDF copies)

    @property
    def best_rank(self) -> int:
        return min(self.ranks.values())


def rrf_fuse(rankings: Mapping[str, Sequence[tuple[str, float]]], *, k: float = 60,
             weights: Mapping[str, float] | None = None,
             key: Callable[[str], str] = canonical_chunk_key) -> list[FusedItem]:
    """Reciprocal Rank Fusion: ``score(d) = Σ_m weight_m / (k + rank_m(d))``.

    ``rankings`` maps a method name to its results, best first, as ``(reference, score)``; the position in the list
    is the method's original rank. Within one method only the first (best) occurrence of a canonical key counts;
    later repeats and PDF copies are recorded as ``duplicates``. A method with no results, or a single method, is
    fine. Order: fused score, then best original rank, then key; identical input always gives identical output.
    """
    if not _is_number(k) or k < 0:
        raise RetrievalError("RRF k must be a non-negative number")
    weights = dict(weights or {})
    for method, weight in weights.items():
        if not _is_number(weight) or weight < 0:
            raise RetrievalError(f"RRF weight for {method} must be a non-negative number")
    ranks: dict[str, dict[str, int]] = {}
    scores: dict[str, dict[str, float]] = {}
    refs: dict[str, list[str]] = {}
    for method in sorted(rankings):
        results = rankings[method]
        seen: set[str] = set()
        for position, item in enumerate(results, start=1):
            try:
                reference, score = item
            except (TypeError, ValueError):
                raise RetrievalError(f"{method}: each result must be (reference, score)") from None
            if not isinstance(reference, str) or not reference.strip():
                raise RetrievalError(f"{method}: result {position} has no reference")
            canonical = key(reference)
            refs.setdefault(canonical, [])
            if reference not in refs[canonical]:
                refs[canonical].append(reference)
            if canonical in seen:
                continue
            seen.add(canonical)
            ranks.setdefault(canonical, {})[method] = position
            scores.setdefault(canonical, {})[method] = float(score)
    fused = []
    for canonical, by_method in ranks.items():
        total = 0.0
        for method in sorted(by_method):
            total += float(weights.get(method, 1.0)) / (k + by_method[method])
        candidates = refs[canonical]
        chosen = next((r for r in candidates if not r.startswith(PDF_PREFIX)), candidates[0])
        fused.append(FusedItem(key=canonical, chunk_id=chosen, score=total, ranks=dict(by_method),
                               scores=dict(scores[canonical]),
                               duplicates=tuple(r for r in candidates if r != chosen)))
    fused.sort(key=lambda f: (-f.score, f.best_rank, f.key))
    return fused


# ====================================================================== evidence and the retriever


@dataclass(frozen=True)
class Evidence:
    """One retrieved chunk, ready for reranking (P3) and grounded answers (P4)."""

    rank: int
    chunk_id: str
    source_id: str
    doc_slug: str
    title: str
    doc_ref: str | None
    category: str
    section_heading: str | None
    heading_path: tuple[str, ...]
    asset_code: str | None
    applies_to: str
    page_start: int | None
    page_end: int | None
    source_path: str
    pdf_path: str | None
    text: str
    score: float  # fused score + asset boost (the ranking score)
    fused_score: float
    asset_boost: float
    dense_rank: int | None
    dense_score: float | None
    lexical_rank: int | None
    lexical_score: float | None
    matched_terms: tuple[str, ...]
    duplicates: tuple[str, ...] = ()

    @property
    def citation(self) -> str:
        """The citation key an answer must use (decision D6): ``[manual-pump-cent#s4-01]``."""
        return f"[{self.chunk_id}]"

    @property
    def source_reference(self) -> str:
        """Human-readable reference: "Title (DOC-REF), heading > path, p. 4"."""
        parts = [f"{self.title} ({self.doc_ref})" if self.doc_ref else self.title]
        if self.heading_path:
            parts.append(" > ".join(self.heading_path))
        if self.page_start is not None:
            parts.append(f"p. {self.page_start}" if self.page_start == self.page_end
                         else f"pp. {self.page_start}-{self.page_end}")
        return ", ".join(parts)

    @property
    def methods(self) -> tuple[str, ...]:
        return tuple(m for m, r in ((DENSE, self.dense_rank), (LEXICAL, self.lexical_rank)) if r is not None)


@dataclass(frozen=True)
class RetrievalResult:
    question: str
    evidence: tuple[Evidence, ...]
    detection: AssetDetection
    methods: tuple[str, ...]  # methods that ran
    asset_filter: str | None  # class the searches were restricted to (filter mode only), else None
    candidates: Mapping[str, int]  # result counts: dense, lexical, fused


class HybridRetriever:
    """Asset detection -> BM25 + dense -> RRF -> asset boost -> ``Evidence``.

    ``index`` is an open ``CorpusIndex`` (any embedder; tests use ``FakeEmbedder``). With ``dense.enabled`` an index
    is required; to run lexical-only, disable dense in the configuration. The retriever never writes to the index.
    """

    def __init__(self, chunks: Sequence[CorpusChunk], *, config: RetrievalConfig | None = None,
                 registry: AssetRegistry | None = None, index: CorpusIndex | None = None):
        self.config = config or RetrievalConfig()
        self.chunks = {c.chunk_id: c for c in chunks}
        if len(self.chunks) != len(chunks):
            raise RetrievalError("duplicate chunk IDs in the corpus")
        if self.config.asset_detection.enabled and registry is None:
            raise RetrievalError("asset detection is enabled but no asset registry was given")
        self.registry = registry
        if self.config.dense.enabled:
            if index is None:
                raise RetrievalError("dense retrieval is enabled but no CorpusIndex was given "
                                     "(pass one, or set dense.enabled: false for lexical-only retrieval)")
            if self.config.dense.top_k > index.config.max_top_k:
                raise RetrievalError(f"dense.top_k {self.config.dense.top_k} exceeds the index max_top_k "
                                     f"{index.config.max_top_k} (configs/rag.yaml)")
        self.index = index if self.config.dense.enabled else None
        self.bm25 = BM25Index(list(chunks), self.config.lexical) if self.config.lexical.enabled else None

    @classmethod
    def from_config(cls, *, index: CorpusIndex | None = None, config: RetrievalConfig | None = None,
                    index_config: IndexConfig | None = None, root: Path | None = None) -> HybridRetriever:
        """Chunks from chunks.jsonl (checked against the ingestion report) and the registry from the configuration."""
        config = config or load_retrieval_config(root=root)
        index_config = index_config or (index.config if index is not None else load_index_config(root=root))
        try:
            chunks, _ = load_corpus_chunks(index_config)
        except VectorIndexError as error:
            raise RetrievalError(str(error)) from error
        registry = None
        if config.asset_detection.enabled:
            from capstone.rag.ingestion import PROJECT_ROOT

            path = config.asset_detection.registry_path
            registry = load_asset_registry(path if path.is_absolute() else Path(root or PROJECT_ROOT) / path)
        return cls(chunks, config=config, registry=registry, index=index)

    # ------------------------------------------------------------------ steps

    def _lookup(self, key: str, chunk_id: str) -> CorpusChunk | None:
        """The corpus chunk for a fused item: by canonical key (a PDF copy maps onto its Markdown chunk), else by its
        own ID (M4 P5: an index of PDF chunks, whose ``pdf:`` IDs have no Markdown counterpart)."""
        return self.chunks.get(key) or self.chunks.get(chunk_id)

    def detect(self, question: str) -> AssetDetection:
        if not self.config.asset_detection.enabled or self.registry is None:
            return AssetDetection()
        return detect_assets(question, self.registry)

    def lexical(self, question: str, *, asset_filter: str | None = None) -> list[LexicalHit]:
        if self.bm25 is None:
            return []
        allow = None
        if asset_filter is not None:
            def allow(chunk: CorpusChunk) -> bool:
                return chunk.asset_code == asset_filter or chunk.applies_to == "general"
        return self.bm25.search(question, top_k=self.config.lexical.top_k, allow=allow)

    def dense(self, question: str, *, asset_filter: str | None = None) -> list[SearchHit]:
        if self.index is None:
            return []
        try:
            return self.index.search(question, top_k=self.config.dense.top_k, asset_code=asset_filter)
        except VectorIndexError as error:
            raise RetrievalError(f"dense retrieval failed: {error}") from error

    # ------------------------------------------------------------------ public API

    def search(self, question: str, *, top_k: int | None = None) -> RetrievalResult:
        if not isinstance(question, str) or not question.strip():
            raise RetrievalError("question is empty")
        limit = self.config.top_k if top_k is None else top_k
        if not _is_int(limit) or not 1 <= limit <= self.config.max_top_k:
            raise RetrievalError(f"top_k must be an integer from 1 to {self.config.max_top_k}")

        detection = self.detect(question)
        assets = self.config.asset_detection
        asset_filter = detection.filter_code if assets.enabled and assets.mode == "filter" else None

        lexical = self.lexical(question, asset_filter=asset_filter)
        dense = self.dense(question, asset_filter=asset_filter)
        unknown = sorted({h.chunk_id for h in dense if self._lookup(canonical_chunk_key(h.chunk_id), h.chunk_id) is None})
        if unknown:
            raise RetrievalError(f"the vector index returned chunks missing from chunks.jsonl {unknown[:3]}: "
                                 "the index and the corpus are out of sync (rebuild with scripts/build_index.py)")

        methods = tuple(m for m, on in ((DENSE, self.index is not None), (LEXICAL, self.bm25 is not None)) if on)
        rankings: dict[str, list[tuple[str, float]]] = {}
        if DENSE in methods:
            rankings[DENSE] = [(h.chunk_id, h.score) for h in dense]
        if LEXICAL in methods:
            rankings[LEXICAL] = [(h.chunk_id, h.score) for h in lexical]
        fused = rrf_fuse(rankings, k=self.config.fusion.k, weights=self.config.fusion.weights())

        matched = {h.chunk_id: h.matched_terms for h in lexical}
        scored = []
        boosted: Counter[str] = Counter()  # chunks boosted so far per class, in fused order
        for item in fused:
            chunk = self._lookup(item.key, item.chunk_id)
            boost = 0.0
            if assets.enabled and chunk.asset_code is not None:
                weight = detection.weight(chunk.asset_code, assets.weak_factor)
                limit_reached = assets.boost_max_chunks and boosted[chunk.asset_code] >= assets.boost_max_chunks
                if weight and not limit_reached:
                    boost = assets.boost * weight
                    boosted[chunk.asset_code] += 1
            scored.append((item.score + boost, boost, item, chunk))
        scored.sort(key=lambda s: (-s[0], s[2].best_rank, s[2].key))

        evidence = tuple(
            Evidence(rank=rank, chunk_id=chunk.chunk_id, source_id=chunk.source_id, doc_slug=doc_slug(chunk.chunk_id),
                     title=chunk.title, doc_ref=chunk.doc_ref, category=chunk.category,
                     section_heading=chunk.section_heading, heading_path=tuple(chunk.heading_path),
                     asset_code=chunk.asset_code, applies_to=chunk.applies_to, page_start=chunk.page_start,
                     page_end=chunk.page_end, source_path=chunk.source_path, pdf_path=chunk.pdf_path,
                     text=chunk.text, score=total, fused_score=item.score, asset_boost=boost,
                     dense_rank=item.ranks.get(DENSE), dense_score=item.scores.get(DENSE),
                     lexical_rank=item.ranks.get(LEXICAL), lexical_score=item.scores.get(LEXICAL),
                     matched_terms=matched.get(item.chunk_id, ()), duplicates=item.duplicates)
            for rank, (total, boost, item, chunk) in enumerate(scored[:limit], start=1))
        return RetrievalResult(question=question, evidence=evidence, detection=detection, methods=methods,
                               asset_filter=asset_filter,
                               candidates={DENSE: len(dense), LEXICAL: len(lexical), "fused": len(fused)})

    def retrieve(self, question: str, top_k: int | None = None) -> list[Evidence]:
        """The planned P0 interface: evidence only, best first."""
        return list(self.search(question, top_k=top_k).evidence)
