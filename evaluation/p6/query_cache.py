"""Persistent, reproducible query-embedding cache for P6 (one file per dataset and embedding model).

File format (JSON lines): a header ``{"type": "header", "dataset", "model", "task_type", "dimension", "fake"}``
followed by ``{"type": "vector", "key", "query_sha256", "vector"}`` rows. Only a hash of the normalised question is
stored (no question text, and never answers, labels or routes). The key covers the normalised query AND the
embedding model, task type and dimension, so a vector can never be reused for another model or setting.

Development and golden caches are separate files and a cache refuses to be opened for another dataset. A cache
built with fake vectors is marked ``fake`` and is refused in live use. Rows are only appended; a duplicate key must
carry the identical vector. Vectors are validated (dimension, finite floats) on load and on write.
"""

from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

DATASETS = frozenset({"dev", "golden", "synthetic"})


class CacheError(RuntimeError):
    """The cache file is invalid, belongs to another dataset/model, or a vector is malformed."""


class CacheMiss(CacheError):
    """No cached vector and no live embedder to compute it (replay-only use)."""


def normalise_query(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def query_sha256(text: str) -> str:
    return hashlib.sha256(normalise_query(text).encode("utf-8")).hexdigest()


def cache_key(text: str, *, model: str, task_type: str | None, dimension: int) -> str:
    body = json.dumps({"q": normalise_query(text), "model": model, "task": task_type, "dim": dimension},
                      sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _check_vector(vector: Any, dimension: int) -> list[float]:
    if not isinstance(vector, list) or len(vector) != dimension:
        raise CacheError(f"vector must be a list of {dimension} numbers")
    out = []
    for value in vector:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise CacheError("vector values must be finite numbers")
        out.append(float(value))
    if not any(out):
        raise CacheError("vector is all zeros")
    return out


@dataclass
class QueryEmbeddingCache:
    path: Path
    dataset: str
    model: str
    task_type: str | None
    dimension: int
    fake: bool = False
    vectors: dict[str, list[float]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if self.dataset not in DATASETS:
            raise CacheError(f"dataset must be one of {sorted(DATASETS)}")
        if self.path.exists():
            self._load()
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(self.header())

    def header(self) -> dict[str, Any]:
        return {"type": "header", "dataset": self.dataset, "model": self.model, "task_type": self.task_type,
                "dimension": self.dimension, "fake": self.fake}

    def _write(self, row: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    def _load(self) -> None:
        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not lines:
            raise CacheError(f"{self.path.name} is empty")
        try:
            header = json.loads(lines[0])
        except json.JSONDecodeError:
            raise CacheError(f"{self.path.name}: header is not JSON") from None
        if header != self.header():
            raise CacheError(f"{self.path.name} belongs to {header.get('dataset')}/{header.get('model')}/"
                             f"{header.get('task_type')}/{header.get('dimension')}/fake={header.get('fake')}, "
                             f"not {self.dataset}/{self.model}/{self.task_type}/{self.dimension}/fake={self.fake}")
        for number, line in enumerate(lines[1:], start=2):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                raise CacheError(f"{self.path.name} line {number} is not JSON") from None
            if row.get("type") != "vector" or not isinstance(row.get("key"), str):
                raise CacheError(f"{self.path.name} line {number} is not a vector row")
            vector = _check_vector(row.get("vector"), self.dimension)
            if row["key"] in self.vectors and self.vectors[row["key"]] != vector:
                raise CacheError(f"{self.path.name} line {number}: conflicting vectors for one key")
            self.vectors[row["key"]] = vector

    def key(self, text: str) -> str:
        return cache_key(text, model=self.model, task_type=self.task_type, dimension=self.dimension)

    def get(self, text: str) -> list[float] | None:
        return self.vectors.get(self.key(text))

    def put(self, text: str, vector: Sequence[float]) -> list[float]:
        checked = _check_vector(list(vector), self.dimension)
        key = self.key(text)
        if key in self.vectors:
            if self.vectors[key] != checked:
                raise CacheError("a different vector is already cached for this query")
            return checked
        self._write({"type": "vector", "key": key, "query_sha256": query_sha256(text), "vector": checked})
        self.vectors[key] = checked
        return checked

    def __len__(self) -> int:
        return len(self.vectors)


class QueryEmbedder(Protocol):
    model: str
    dimension: int

    def embed_query(self, text: str) -> list[float]: ...


@dataclass
class CachedQueryEmbedder:
    """An ``Embedder`` for ``CorpusIndex.search``: cached vectors first; on a miss, ``compute`` (the guarded live
    or fake embedder) is called once and the result stored. Without ``compute`` a miss raises ``CacheMiss``."""

    cache: QueryEmbeddingCache
    compute: Any = None  # callable(text) -> vector
    hits: int = 0
    misses: int = 0
    usage: Any = None

    def __post_init__(self) -> None:
        self.model = self.cache.model
        self.dimension = self.cache.dimension

    def embed_query(self, text: str) -> list[float]:
        cached = self.cache.get(text)
        if cached is not None:
            self.hits += 1
            return list(cached)
        if self.compute is None:
            raise CacheMiss("query not in the cache and no embedder may be called (replay-only)")
        self.misses += 1
        return list(self.cache.put(text, self.compute(text)))

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise CacheError("the query cache embeds questions only; documents are never re-embedded in P6")
