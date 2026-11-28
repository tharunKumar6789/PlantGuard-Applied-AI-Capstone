"""The local Qdrant vector index over the document corpus (M3 Phase 3).

Only ``chunks.jsonl`` written by ingestion is indexed, and only after its SHA-256 matches the
``ingestion_report.json`` written with it. Records are typed ``CorpusChunk``s (extra fields are rejected),
so memory records, evaluation labels or other data cannot be indexed by mistake.

Point IDs are ``uuid5(POINT_NAMESPACE, chunk_id)``: rebuilding gives the same IDs. A rebuild re-embeds
only chunks whose content hash or embedding model changed, and removes points for chunks that no longer
exist. The collection records the embedding model and dimension; a mismatch stops the build instead of
mixing vectors from different models.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from capstone.rag.embeddings import Embedder, EmbeddingError
from capstone.schemas.corpus import CorpusChunk

POINT_NAMESPACE = uuid.UUID("6f1d3a52-3c2e-5b8e-9a41-2d7c0e5b9f10")
PAYLOAD_VERSION = 1
EMBEDDING_TEXT_VERSION = 1
ASSET_CODE = re.compile(r"^[A-Z][A-Z0-9-]*[A-Z0-9]$")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Payload = every CorpusChunk field plus index provenance. Nothing else is stored.
INDEX_FIELDS = ("embedding_model", "embedding_dim", "payload_version", "embedding_text_version",
                "embedding_text_sha256", "corpus_sha256")


class VectorIndexError(RuntimeError):
    """The index cannot be built, opened or queried safely."""


class BuildInterrupted(VectorIndexError):
    """A build stopped part-way. Stored points are complete and valid; the collection stays marked
    "building" (search refuses it) until a re-run embeds the rest. ``cause`` is the underlying error."""

    def __init__(self, message: str, *, stored: int, remaining: int, cause: Exception):
        super().__init__(message)
        self.stored, self.remaining, self.cause = stored, remaining, cause


@dataclass(frozen=True)
class IndexConfig:
    path: Path
    collection: str
    chunks_path: Path
    documents_path: Path
    report_path: Path
    top_k: int = 5
    max_top_k: int = 20
    score_threshold: float | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9_]{1,64}", self.collection or ""):
            raise ValueError("collection must be 1-64 lowercase letters, digits or underscores")
        if not (isinstance(self.max_top_k, int) and 1 <= self.max_top_k <= 100):
            raise ValueError("max_top_k must be an integer between 1 and 100")
        if not (isinstance(self.top_k, int) and 1 <= self.top_k <= self.max_top_k):
            raise ValueError("top_k must be an integer between 1 and max_top_k")
        if self.score_threshold is not None and not (
                isinstance(self.score_threshold, (int, float)) and -1.0 <= self.score_threshold <= 1.0):
            raise ValueError("score_threshold must be null or between -1 and 1")


def load_index_config(path: Path | str = Path("configs/rag.yaml"), root: Path | None = None) -> IndexConfig:
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        index, retrieval = data["index"], data.get("retrieval") or {}
        unknown = (set(index) - {"path", "collection", "chunks_path", "documents_path", "report_path"}) | (
            set(retrieval) - {"top_k", "max_top_k", "score_threshold"})
        if unknown:
            raise VectorIndexError(f"unknown index/retrieval keys: {sorted(unknown)}")
        return IndexConfig(path=root / index["path"], collection=index["collection"],
                           chunks_path=root / index["chunks_path"], documents_path=root / index["documents_path"],
                           report_path=root / index["report_path"], **retrieval)
    except OSError as error:
        raise VectorIndexError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    except (KeyError, TypeError) as error:
        raise VectorIndexError(f"configuration section 'index' is missing or incomplete ({error})") from error
    except ValueError as error:
        raise VectorIndexError(f"invalid index configuration: {error}") from error


def point_id(chunk_id: str) -> str:
    return str(uuid.uuid5(POINT_NAMESPACE, chunk_id))


def embedding_text(chunk: CorpusChunk) -> str:
    """What is embedded: document title and heading path for context, then the chunk text."""
    path = " > ".join(chunk.heading_path)
    return f"{chunk.title}\n{path}\n\n{chunk.text}" if path else f"{chunk.title}\n\n{chunk.text}"


def load_corpus_chunks(config: IndexConfig) -> tuple[list[CorpusChunk], str]:
    """Typed chunks plus the SHA-256 of chunks.jsonl, after checking it against the ingestion report."""
    try:
        raw = config.chunks_path.read_bytes()
        report = json.loads(config.report_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise VectorIndexError(f"corpus files missing; run scripts/ingest_corpus.py first ({error.strerror})") from error
    except json.JSONDecodeError as error:
        raise VectorIndexError("ingestion_report.json is not valid JSON") from error
    digest = hashlib.sha256(raw).hexdigest()
    expected = (report.get("outputs") or {}).get("chunks.jsonl") if isinstance(report, dict) else None
    if digest != expected:
        raise VectorIndexError("chunks.jsonl does not match ingestion_report.json; re-run scripts/ingest_corpus.py "
                               "(only ingestion output is indexed)")
    chunks: list[CorpusChunk] = []
    for number, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            chunks.append(CorpusChunk.model_validate_json(line))
        except ValidationError as error:
            fields = sorted({".".join(str(p) for p in e["loc"]) or "record" for e in error.errors()})
            raise VectorIndexError(f"chunks.jsonl line {number} is not a corpus chunk (fields: {fields})") from None
    check_chunks(chunks)
    return chunks, digest


def check_chunks(chunks: Sequence[CorpusChunk]) -> None:
    if not chunks:
        raise VectorIndexError("no chunks to index")
    ids = [c.chunk_id for c in chunks]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise VectorIndexError(f"duplicate chunk IDs: {repeated[:5]}")
    points = {point_id(i) for i in ids}
    if len(points) != len(ids):  # uuid5 collision: practically impossible, but never overwrite silently
        raise VectorIndexError("two chunk IDs map to the same point ID")


def payload(chunk: CorpusChunk, embedder: Embedder, corpus_sha256: str) -> dict[str, Any]:
    data = chunk.model_dump(mode="json")
    data.update({"embedding_model": embedder.model, "embedding_dim": embedder.dimension,
                 "payload_version": PAYLOAD_VERSION, "embedding_text_version": EMBEDDING_TEXT_VERSION,
                 "embedding_text_sha256": hashlib.sha256(embedding_text(chunk).encode("utf-8")).hexdigest(),
                 "corpus_sha256": corpus_sha256})
    return data


@dataclass(frozen=True)
class BuildResult:
    collection: str
    created: bool
    points: int
    embedded: int
    reused: int
    removed: int
    requests: int
    input_tokens: int
    cost_usd: float | None


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    source_id: str
    title: str
    doc_ref: str | None
    section_heading: str | None
    heading_path: tuple[str, ...]
    asset_code: str | None
    applies_to: str
    page_start: int | None
    page_end: int | None
    score: float
    text: str

    @property
    def citation(self) -> str:
        """Human-readable source reference, e.g. "Title (VPW-SOP-ME-014), 3.0 THE SIX-STEP ..., p. 4"."""
        parts = [f"{self.title} ({self.doc_ref})" if self.doc_ref else self.title]
        if self.heading_path:
            parts.append(" > ".join(self.heading_path))
        if self.page_start is not None:
            parts.append(f"p. {self.page_start}" if self.page_start == self.page_end
                         else f"pp. {self.page_start}-{self.page_end}")
        return ", ".join(parts)


def _batches(embedder: Embedder, texts: Sequence[str]) -> list[list[int]]:
    """The embedder's own batching (count and token limits), or one batch if it has none."""
    plan = getattr(embedder, "batches", None)
    return plan(texts) if callable(plan) else [list(range(len(texts)))]


@contextmanager
def open_client(path: Path) -> Iterator[Any]:
    """A local (on-disk) Qdrant client that is always closed (local mode allows one process at a time)."""
    from qdrant_client import QdrantClient

    try:
        client = QdrantClient(path=str(path))
    except RuntimeError as error:
        raise VectorIndexError(f"cannot open the index folder (another process may be using it): "
                               f"{str(error).splitlines()[0][:160]}") from None
    try:
        yield client
    finally:
        client.close()


class CorpusIndex:
    def __init__(self, client: Any, config: IndexConfig, embedder: Embedder):
        from qdrant_client import models

        self.client, self.config, self.embedder, self.models = client, config, embedder, models

    # ---------------------------------------------------------------- collection

    def exists(self) -> bool:
        return bool(self.client.collection_exists(self.config.collection))

    def _expected_metadata(self) -> dict[str, Any]:
        return {"embedding_model": self.embedder.model, "embedding_dim": self.embedder.dimension,
                "distance": "cosine", "payload_version": PAYLOAD_VERSION,
                "embedding_text_version": EMBEDDING_TEXT_VERSION}

    def validate_collection(self) -> None:
        """Stop if the existing collection was built with another model, dimension or distance."""
        info = self.client.get_collection(self.config.collection)
        vectors = info.config.params.vectors
        problems = []
        if getattr(vectors, "size", None) != self.embedder.dimension:
            problems.append(f"vector size {getattr(vectors, 'size', None)} != {self.embedder.dimension}")
        if getattr(vectors, "distance", None) != self.models.Distance.COSINE:
            problems.append(f"distance {getattr(vectors, 'distance', None)} != Cosine")
        metadata = info.config.metadata or {}
        for key, value in self._expected_metadata().items():
            if metadata.get(key) != value:
                problems.append(f"{key} {metadata.get(key)!r} != {value!r}")
        if problems:
            raise VectorIndexError(f"collection '{self.config.collection}' does not match the configuration: "
                                   f"{'; '.join(problems)}. Rebuild with --recreate.")

    def create_collection(self) -> None:
        self.client.create_collection(
            self.config.collection,
            vectors_config=self.models.VectorParams(size=self.embedder.dimension, distance=self.models.Distance.COSINE),
            metadata=self._expected_metadata())

    def delete_collection(self) -> bool:
        """Delete the collection. Points are removed first: on Windows, qdrant-client local mode cannot remove
        the still-open storage file (``rmtree(..., ignore_errors=True)``), and a recreated collection with the
        same name would otherwise reload the old points."""
        if not self.exists():
            return False
        self.client.delete(self.config.collection, points_selector=self.models.FilterSelector(
            filter=self.models.Filter()), wait=True)
        return bool(self.client.delete_collection(self.config.collection))

    def _existing_payloads(self) -> dict[str, dict[str, Any]]:
        found: dict[str, dict[str, Any]] = {}
        offset = None
        while True:
            points, offset = self.client.scroll(self.config.collection, limit=256, offset=offset,
                                                with_payload=True, with_vectors=False)
            for point in points:
                found[str(point.id)] = point.payload or {}
            if offset is None:
                return found

    # ---------------------------------------------------------------- build

    def plan(self, chunks: Sequence[CorpusChunk], corpus_sha256: str, *, recreate: bool = False) -> dict[str, Any]:
        """What build() would do, without embedding or writing anything."""
        check_chunks(chunks)
        existing = {} if recreate or not self.exists() else self._existing_payloads()
        if existing:
            self.validate_collection()
        wanted = {point_id(c.chunk_id): payload(c, self.embedder, corpus_sha256) for c in chunks}
        embed = [pid for pid, new in wanted.items() if not all(
            (existing.get(pid) or {}).get(k) == new[k] for k in ("embedding_text_sha256", "embedding_model",
                                                                "embedding_dim"))]
        texts = [embedding_text(c) for c in chunks if point_id(c.chunk_id) in set(embed)]
        return {"to_embed": len(embed), "reused": len(wanted) - len(embed),
                "to_remove": len([pid for pid in existing if pid not in wanted]), "texts": texts,
                "requests": len(_batches(self.embedder, texts)) if texts else 0}

    def _set_status(self, status: str, corpus_sha256: str, expected: int) -> None:
        self.client.update_collection(self.config.collection, metadata={
            "build_status": status, "build_corpus_sha256": corpus_sha256, "build_expected_points": expected})

    def build_status(self) -> str | None:
        if not self.exists():
            return None
        return (self.client.get_collection(self.config.collection).config.metadata or {}).get("build_status")

    def build(self, chunks: Sequence[CorpusChunk], corpus_sha256: str, *, recreate: bool = False) -> BuildResult:
        """Embed and store the chunks batch by batch; resumable.

        Each batch is written as soon as its vectors arrive, so an interrupted build keeps the finished
        batches and a re-run embeds only the rest (same point IDs: no duplicates). The collection is marked
        "building" until every chunk is stored and stale points are removed, then "complete".
        """
        check_chunks(chunks)
        created = False
        if recreate and self.exists():
            self.delete_collection()
        if self.exists():
            self.validate_collection()
        else:
            self.create_collection()
            created = True
        self._set_status("building", corpus_sha256, len(chunks))
        existing = {} if created else self._existing_payloads()
        wanted = {point_id(c.chunk_id): c for c in chunks}

        to_embed, reused = [], []
        for pid, chunk in wanted.items():
            new = payload(chunk, self.embedder, corpus_sha256)
            old = existing.get(pid) or {}
            same_vector = all(old.get(k) == new[k] for k in ("embedding_text_sha256", "embedding_model", "embedding_dim"))
            (reused if same_vector else to_embed).append((pid, new))

        for pid, data in reused:  # same embedded text and model: keep the vector, refresh the metadata
            if existing[pid] != data:
                self.client.overwrite_payload(self.config.collection, payload=data, points=[pid], wait=True)

        requests_before = self.embedder.usage.requests
        tokens_before = self.embedder.usage.input_tokens
        cost_before = self.embedder.usage.cost_usd
        texts = [embedding_text(wanted[pid]) for pid, _ in to_embed]
        stored = 0
        for group in _batches(self.embedder, texts) if texts else []:
            try:
                vectors = self.embedder.embed_documents([texts[i] for i in group])
            except EmbeddingError as error:
                raise BuildInterrupted(
                    f"build interrupted after storing {stored} of {len(to_embed)} new vectors "
                    f"({len(to_embed) - stored} remaining; re-run to resume): {error}",
                    stored=stored, remaining=len(to_embed) - stored, cause=error) from error
            if len(vectors) != len(group) or any(len(v) != self.embedder.dimension for v in vectors):
                raise VectorIndexError("embedder returned vectors of the wrong count or dimension")
            points = [self.models.PointStruct(id=to_embed[i][0], vector=vector, payload=to_embed[i][1])
                      for i, vector in zip(group, vectors)]
            self.client.upsert(self.config.collection, points=points, wait=True)
            stored += len(points)

        stale = [pid for pid in existing if pid not in wanted]
        if stale:
            self.client.delete(self.config.collection,
                               points_selector=self.models.PointIdsList(points=stale), wait=True)
        count = self.client.count(self.config.collection, exact=True).count
        if count != len(chunks):
            raise VectorIndexError(f"index holds {count} points after the build, expected {len(chunks)}")
        self._set_status("complete", corpus_sha256, len(chunks))
        cost = self.embedder.usage.cost_usd
        return BuildResult(self.config.collection, created, count, len(to_embed), len(reused), len(stale),
                           self.embedder.usage.requests - requests_before,
                           self.embedder.usage.input_tokens - tokens_before,
                           None if cost is None or cost_before is None else round(cost - cost_before, 8))

    # ---------------------------------------------------------------- search

    def search(self, query: str, *, top_k: int | None = None, asset_code: str | None = None,
               include_general: bool = True, source_ids: Sequence[str] | None = None,
               score_threshold: float | None = None) -> list[SearchHit]:
        """Semantic search. ``asset_code`` restricts hits to that class (plus general SOPs by default)."""
        if not isinstance(query, str) or not query.strip():
            raise VectorIndexError("query is empty")
        limit = self.config.top_k if top_k is None else top_k
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= self.config.max_top_k:
            raise VectorIndexError(f"top_k must be between 1 and {self.config.max_top_k}")
        if asset_code is not None and not ASSET_CODE.fullmatch(asset_code):
            raise VectorIndexError("asset_code must look like PUMP-CENT")
        if source_ids is not None and (not source_ids or not all(isinstance(s, str) and SLUG.fullmatch(s)
                                                                  for s in source_ids)):
            raise VectorIndexError("source_ids must be a non-empty list of document slugs")
        if not self.exists():
            raise VectorIndexError(f"collection '{self.config.collection}' does not exist; run scripts/build_index.py")
        self.validate_collection()
        if self.build_status() != "complete":
            raise VectorIndexError(f"collection '{self.config.collection}' is incomplete (a build was interrupted); "
                                   "re-run scripts/build_index.py to finish it")
        try:
            vector = self.embedder.embed_query(query)
        except EmbeddingError as error:
            raise VectorIndexError(f"query embedding failed: {error}") from None
        threshold = self.config.score_threshold if score_threshold is None else score_threshold
        response = self.client.query_points(self.config.collection, query=vector, query_filter=self._filter(
            asset_code, include_general, source_ids), limit=limit, with_payload=True, score_threshold=threshold)
        return [self._hit(point) for point in response.points]

    def _filter(self, asset_code: str | None, include_general: bool, source_ids: Sequence[str] | None) -> Any:
        m = self.models
        must: list[Any] = []
        if source_ids:
            must.append(m.FieldCondition(key="source_id", match=m.MatchAny(any=list(source_ids))))
        if asset_code is not None:
            own = m.FieldCondition(key="asset_code", match=m.MatchValue(value=asset_code))
            if include_general:
                general = m.FieldCondition(key="applies_to", match=m.MatchValue(value="general"))
                must.append(m.Filter(should=[own, general]))
            else:
                must.append(own)
        return m.Filter(must=must) if must else None

    @staticmethod
    def _hit(point: Any) -> SearchHit:
        p = point.payload or {}
        return SearchHit(chunk_id=p["chunk_id"], source_id=p["source_id"], title=p["title"], doc_ref=p.get("doc_ref"),
                         section_heading=p.get("section_heading"), heading_path=tuple(p.get("heading_path") or ()),
                         asset_code=p.get("asset_code"), applies_to=p["applies_to"], page_start=p.get("page_start"),
                         page_end=p.get("page_end"), score=float(point.score), text=p["text"])

    # ---------------------------------------------------------------- inspection

    def describe(self) -> dict[str, Any]:
        if not self.exists():
            return {"collection": self.config.collection, "exists": False}
        info = self.client.get_collection(self.config.collection)
        payloads = list(self._existing_payloads().values())
        return {
            "collection": self.config.collection, "exists": True, "points": info.points_count,
            "build_status": (info.config.metadata or {}).get("build_status"),
            "expected_points": (info.config.metadata or {}).get("build_expected_points"),
            "vector_size": info.config.params.vectors.size, "distance": str(info.config.params.vectors.distance.value),
            "metadata": info.config.metadata or {},
            "documents": len({p.get("source_id") for p in payloads}),
            "asset_codes": sorted({p["asset_code"] for p in payloads if p.get("asset_code")}),
            "general_chunks": sum(p.get("applies_to") == "general" for p in payloads),
            "chunks_with_pages": sum(p.get("page_start") is not None for p in payloads),
            "corpus_sha256": sorted({p.get("corpus_sha256") for p in payloads}),
        }
