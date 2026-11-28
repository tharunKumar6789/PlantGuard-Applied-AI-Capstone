"""M3 Phase 3: the local Qdrant index (offline: temporary folders, deterministic fake embeddings)."""

import dataclasses
import hashlib
import json
import uuid
from pathlib import Path

import pytest

from capstone.rag.embeddings import EmbeddingError, EmbeddingUsage, FakeEmbedder
from capstone.rag.index import (
    INDEX_FIELDS,
    BuildInterrupted,
    POINT_NAMESPACE,
    CorpusIndex,
    IndexConfig,
    VectorIndexError,
    check_chunks,
    embedding_text,
    load_corpus_chunks,
    load_index_config,
    open_client,
    point_id,
)
from capstone.rag.ingestion import build_corpus, serialise, write_outputs
from capstone.schemas.corpus import CorpusChunk
from corpus_helpers import LOTO_SOP, PUMP_MANUAL, make_corpus

ROOT = Path(__file__).resolve().parents[2]
DIM = 32
CHUNK_FIELDS = set(CorpusChunk.model_fields)


def write_corpus(root: Path, documents=None) -> IndexConfig:
    """Run Phase 2 ingestion on a small corpus and return an index configuration for its outputs."""
    ingest = make_corpus(root, documents)
    write_outputs(serialise(build_corpus(ingest), ingest), ingest.output_dir)
    out = ingest.output_dir
    return IndexConfig(path=root / "qdrant", collection="test_corpus", chunks_path=out / "chunks.jsonl",
                       documents_path=out / "documents.jsonl", report_path=out / "ingestion_report.json")


@pytest.fixture
def corpus(tmp_path):
    config = write_corpus(tmp_path)
    chunks, sha = load_corpus_chunks(config)
    return config, chunks, sha


@pytest.fixture
def built(corpus):
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=DIM))
        result = index.build(chunks, sha)
        yield index, chunks, result


# ---------------------------------------------------------------- configuration and IDs

def test_repository_index_config_matches_the_approved_design():
    config = load_index_config()
    assert config.collection == "plantguard_corpus" and config.path == ROOT / "runtime/qdrant"
    assert config.chunks_path == ROOT / "data/processed/plantguard/chunks.jsonl"
    assert (config.top_k, config.max_top_k, config.score_threshold) == (5, 20, None)


@pytest.mark.parametrize("kwargs", [{"collection": "Bad Name"}, {"collection": ""}, {"top_k": 0},
                                    {"top_k": 30}, {"max_top_k": 0}, {"score_threshold": 2.0}])
def test_invalid_index_config_is_rejected(tmp_path, kwargs):
    base = dict(path=tmp_path, collection="c", chunks_path=tmp_path, documents_path=tmp_path, report_path=tmp_path)
    with pytest.raises(ValueError):
        IndexConfig(**{**base, **kwargs})


def test_index_config_rejects_unknown_keys(tmp_path):
    (tmp_path / "rag.yaml").write_text("index: {path: p, collection: c, chunks_path: a, documents_path: b, "
                                       "report_path: r, url: http://x}\n", encoding="utf-8")
    with pytest.raises(VectorIndexError, match="unknown"):
        load_index_config("rag.yaml", root=tmp_path)


def test_point_ids_are_stable_uuid5_values():
    assert point_id("lockout-tagout#s3-01") == str(uuid.uuid5(POINT_NAMESPACE, "lockout-tagout#s3-01"))
    assert point_id("lockout-tagout#s3-01") == point_id("lockout-tagout#s3-01")
    assert point_id("lockout-tagout#s3-01") != point_id("lockout-tagout#s3-02")


def test_embedding_text_adds_title_and_heading_path(corpus):
    _, chunks, _ = corpus
    table = next(c for c in chunks if c.chunk_id == "manual-pump-cent#s2-01")
    assert embedding_text(table).startswith(
        "Centrifugal Process Pump (PUMP-CENT) Equipment Manual and SOP\n2. ALARM SETPOINTS > Table 2.1: Thresholds\n\n")
    preamble = next(c for c in chunks if c.section_number == "0")
    assert embedding_text(preamble) == f"{preamble.title}\n\n{preamble.text}"


# ---------------------------------------------------------------- corpus loading (only ingestion output)

def test_corpus_loads_only_when_it_matches_the_ingestion_report(corpus):
    config, chunks, sha = corpus
    assert len(chunks) == 7 and sha == hashlib.sha256(config.chunks_path.read_bytes()).hexdigest()
    with config.chunks_path.open("a", encoding="utf-8") as handle:
        handle.write("\n")
    with pytest.raises(VectorIndexError, match="does not match ingestion_report"):
        load_corpus_chunks(config)


def test_missing_corpus_files_are_reported(tmp_path):
    config = IndexConfig(path=tmp_path / "q", collection="c", chunks_path=tmp_path / "none.jsonl",
                         documents_path=tmp_path / "d.jsonl", report_path=tmp_path / "r.json")
    with pytest.raises(VectorIndexError, match="run scripts/ingest_corpus.py first"):
        load_corpus_chunks(config)


def _forge(config: IndexConfig, lines: list[str]) -> None:
    """Replace chunks.jsonl and update the report hash, as a careless manual edit would."""
    data = "".join(line + "\n" for line in lines).encode("utf-8")
    config.chunks_path.write_bytes(data)
    report = json.loads(config.report_path.read_text(encoding="utf-8"))
    report["outputs"]["chunks.jsonl"] = hashlib.sha256(data).hexdigest()
    config.report_path.write_text(json.dumps(report), encoding="utf-8")


def test_records_that_are_not_corpus_chunks_are_never_indexed(corpus):
    config, _, _ = corpus
    _forge(config, [json.dumps({"id": "PLANTGUARD-EV-1", "question": "q", "expected": "a"})])
    with pytest.raises(VectorIndexError, match="line 1 is not a corpus chunk"):
        load_corpus_chunks(config)
    _forge(config, [json.dumps({"memory_id": 1, "user_id": "u1", "fact": "P-101 is critical"})])
    with pytest.raises(VectorIndexError, match="not a corpus chunk"):
        load_corpus_chunks(config)


def test_a_chunk_with_an_extra_label_field_is_rejected(corpus):
    config, chunks, _ = corpus
    record = chunks[0].model_dump(mode="json") | {"expected_route": "auto_log"}
    _forge(config, [json.dumps(record)])
    with pytest.raises(VectorIndexError, match="expected_route"):
        load_corpus_chunks(config)


def test_empty_and_duplicate_chunk_sets_are_rejected(corpus):
    config, chunks, _ = corpus
    _forge(config, [])
    with pytest.raises(VectorIndexError, match="no chunks to index"):
        load_corpus_chunks(config)
    line = json.dumps(chunks[0].model_dump(mode="json"))
    _forge(config, [line, line])
    with pytest.raises(VectorIndexError, match="duplicate chunk IDs"):
        load_corpus_chunks(config)
    with pytest.raises(VectorIndexError, match="no chunks"):
        check_chunks([])


# ---------------------------------------------------------------- building

def test_build_stores_one_point_per_chunk_with_vectors_and_metadata(built):
    index, chunks, result = built
    assert (result.created, result.points, result.embedded, result.reused, result.removed) == (True, 7, 7, 0, 0)
    stored = index.client.retrieve(index.config.collection, ids=[point_id(c.chunk_id) for c in chunks],
                                   with_payload=True, with_vectors=True)
    assert len(stored) == 7
    by_id = {p.payload["chunk_id"]: p for p in stored}
    for chunk in chunks:
        point = by_id[chunk.chunk_id]
        assert str(point.id) == point_id(chunk.chunk_id) and len(point.vector) == DIM
        assert set(point.payload) == CHUNK_FIELDS | set(INDEX_FIELDS)
        assert {k: point.payload[k] for k in CHUNK_FIELDS} == chunk.model_dump(mode="json")
        assert point.payload["embedding_model"] == "fake/hashed-bag-of-words" and point.payload["embedding_dim"] == DIM
        assert point.payload["embedding_text_sha256"] == hashlib.sha256(embedding_text(chunk).encode()).hexdigest()


def test_collection_records_dimension_distance_and_model(built):
    index, _, _ = built
    info = index.client.get_collection(index.config.collection)
    assert info.config.params.vectors.size == DIM and info.config.params.vectors.distance.value == "Cosine"
    sha = index.client.scroll(index.config.collection, limit=1)[0][0].payload["corpus_sha256"]
    assert info.config.metadata == {"embedding_model": "fake/hashed-bag-of-words", "embedding_dim": DIM,
                                    "distance": "cosine", "payload_version": 1, "embedding_text_version": 1,
                                    "build_status": "complete", "build_corpus_sha256": sha, "build_expected_points": 7}


def test_rebuild_reuses_vectors_and_makes_no_embedding_calls(built, corpus):
    index, chunks, _ = built
    _, _, sha = corpus
    requests = index.embedder.usage.requests
    again = index.build(chunks, sha)
    assert (again.created, again.points, again.embedded, again.reused, again.requests) == (False, 7, 0, 7, 0)
    assert index.embedder.usage.requests == requests


def test_changed_and_removed_chunks_are_reembedded_and_deleted(tmp_path):
    config = write_corpus(tmp_path / "a")
    chunks, sha = load_corpus_chunks(config)
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=DIM))
        index.build(chunks, sha)
        edited = write_corpus(tmp_path / "b", {"manual-pump-cent": PUMP_MANUAL.replace("for leaks.", "for wear.")})
        new_chunks, new_sha = load_corpus_chunks(edited)
        result = index.build(new_chunks, new_sha)
    assert (result.embedded, result.reused, result.removed, result.points) == (1, 3, 3, 4)


def test_metadata_only_change_updates_the_payload_without_embedding(built, corpus):
    index, chunks, sha = built[0], built[1], corpus[2]
    changed = [c.model_copy(update={"page_start": None, "page_end": None}) if i == 0 else c
               for i, c in enumerate(chunks)]
    result = index.build(changed, sha)
    assert (result.embedded, result.requests) == (0, 0)
    point = index.client.retrieve(index.config.collection, ids=[point_id(chunks[0].chunk_id)], with_payload=True)[0]
    assert point.payload["page_start"] is None


def test_other_model_or_dimension_requires_recreate(built, corpus):
    index, chunks, _ = built
    _, _, sha = corpus
    for other in (FakeEmbedder(dimension=DIM * 2), FakeEmbedder(dimension=DIM, model="other/model")):
        mismatch = CorpusIndex(index.client, index.config, other)
        with pytest.raises(VectorIndexError, match="does not match the configuration"):
            mismatch.build(chunks, sha)
        with pytest.raises(VectorIndexError, match="Rebuild with --recreate"):
            mismatch.search("lockout")
    rebuilt = CorpusIndex(index.client, index.config, FakeEmbedder(dimension=DIM * 2)).build(chunks, sha, recreate=True)
    assert rebuilt.created and rebuilt.points == 7


def test_embedding_failure_writes_no_vectors(corpus):
    config, chunks, sha = corpus

    class Failing(FakeEmbedder):
        def embed_documents(self, texts):
            raise EmbeddingError("provider down")

    with open_client(config.path) as client:
        index = CorpusIndex(client, config, Failing(dimension=DIM))
        with pytest.raises(BuildInterrupted) as raised:
            index.build(chunks, sha)
        assert isinstance(raised.value.cause, EmbeddingError) and raised.value.stored == 0
        assert client.count(config.collection, exact=True).count == 0
        assert index.build_status() == "building"


def test_wrong_vector_count_from_an_embedder_is_caught(corpus):
    config, chunks, sha = corpus

    @dataclasses.dataclass
    class Short:
        model: str = "short/model"
        dimension: int = DIM
        usage: EmbeddingUsage = dataclasses.field(default_factory=EmbeddingUsage)

        def embed_documents(self, texts):
            return [[1.0] * DIM]

        def embed_query(self, text):
            return [1.0] * DIM

    with open_client(config.path) as client:
        with pytest.raises(VectorIndexError, match="wrong count or dimension"):
            CorpusIndex(client, config, Short()).build(chunks, sha)


def test_plan_predicts_the_build_without_embedding(built, corpus):
    index, chunks, _ = built
    _, _, sha = corpus
    before = index.embedder.usage.requests
    plan = index.plan(chunks, sha)
    assert (plan["to_embed"], plan["reused"], plan["to_remove"], plan["texts"]) == (0, 7, 0, [])
    full = index.plan(chunks, sha, recreate=True)
    assert full["to_embed"] == 7 and len(full["texts"]) == 7
    assert index.embedder.usage.requests == before


# ---------------------------------------------------------------- persistence and locking

def test_index_survives_a_client_restart(corpus):
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        first = CorpusIndex(client, config, FakeEmbedder(dimension=DIM))
        first.build(chunks, sha)
        before = [(h.chunk_id, round(h.score, 6)) for h in first.search("lockout isolation steps")]
    with open_client(config.path) as client:
        reopened = CorpusIndex(client, config, FakeEmbedder(dimension=DIM))
        assert client.count(config.collection, exact=True).count == 7
        assert [(h.chunk_id, round(h.score, 6)) for h in reopened.search("lockout isolation steps")] == before


def test_a_second_process_cannot_open_the_same_folder(corpus):
    config, _, _ = corpus
    with open_client(config.path):
        with pytest.raises(VectorIndexError, match="another process"):
            with open_client(config.path):
                pass


# ---------------------------------------------------------------- search

def test_search_returns_cited_hits(built):
    index, _, _ = built
    hits = index.search("six step lockout sequence verify zero energy", top_k=3)
    assert hits[0].chunk_id == "lockout#s2-01"
    top = hits[0]
    assert (top.source_id, top.title, top.doc_ref, top.section_heading) == (
        "lockout", "Lockout Standard", "VPW-SOP-TEST-014", "2.0 SIX-STEP SEQUENCE")
    assert top.page_start == top.page_end == 2 and top.applies_to == "general" and top.asset_code is None
    assert top.citation == "Lockout Standard (VPW-SOP-TEST-014), 2.0 SIX-STEP SEQUENCE, p. 2"
    assert len(hits) == 3 and hits[0].score >= hits[1].score >= hits[2].score


def test_asset_filter_keeps_the_class_and_general_documents(built):
    index, _, _ = built
    hits = index.search("inspect seal leaks", asset_code="PUMP-CENT", top_k=10)
    assert {h.asset_code for h in hits} <= {"PUMP-CENT", None}
    assert all(h.asset_code == "PUMP-CENT" or h.applies_to == "general" for h in hits)
    only = index.search("inspect seal leaks", asset_code="PUMP-CENT", include_general=False, top_k=10)
    assert only and all(h.asset_code == "PUMP-CENT" for h in only)
    assert index.search("anything", asset_code="AIR-COMP", include_general=False) == []


def test_source_filter_and_score_threshold(built):
    index, _, _ = built
    assert {h.source_id for h in index.search("lockout", source_ids=["lockout"], top_k=10)} == {"lockout"}
    assert index.search("lockout", score_threshold=0.9999) == []


@pytest.mark.parametrize("kwargs, message", [
    ({"query": ""}, "query is empty"), ({"query": "   "}, "query is empty"),
    ({"query": "x", "top_k": 0}, "top_k"), ({"query": "x", "top_k": 21}, "top_k"),
    ({"query": "x", "top_k": True}, "top_k"),
    ({"query": "x", "asset_code": "pump-cent"}, "asset_code"),
    ({"query": "x", "asset_code": "PUMP-CENT; DROP"}, "asset_code"),
    ({"query": "x", "source_ids": []}, "source_ids"), ({"query": "x", "source_ids": ["../eval"]}, "source_ids"),
])
def test_invalid_search_requests_are_rejected(built, kwargs, message):
    index, _, _ = built
    with pytest.raises(VectorIndexError, match=message):
        index.search(**kwargs)


def test_search_before_build_and_query_embedding_failure(corpus):
    config, _, _ = corpus

    class Failing(FakeEmbedder):
        def embed_query(self, text):
            raise EmbeddingError("provider down")

    with open_client(config.path) as client:
        with pytest.raises(VectorIndexError, match="does not exist"):
            CorpusIndex(client, config, FakeEmbedder(dimension=DIM)).search("lockout")
        CorpusIndex(client, config, FakeEmbedder(dimension=DIM)).build(*load_corpus_chunks(config))
        with pytest.raises(VectorIndexError, match="query embedding failed"):
            CorpusIndex(client, config, Failing(dimension=DIM)).search("lockout")


# ---------------------------------------------------------------- inspection and reset

def test_describe_and_delete(built):
    index, _, _ = built
    details = index.describe()
    assert (details["exists"], details["points"], details["vector_size"], details["distance"]) == (True, 7, DIM, "Cosine")
    assert details["documents"] == 2 and details["asset_codes"] == ["PUMP-CENT"] and details["general_chunks"] == 3
    assert index.delete_collection() is True and index.exists() is False
    assert index.delete_collection() is False and index.describe() == {"collection": "test_corpus", "exists": False}


# ---------------------------------------------------------------- isolation

def test_index_code_does_not_touch_memory_evaluation_or_secrets():
    import ast

    for name in ("index.py", "embeddings.py"):
        tree = ast.parse((ROOT / "src/capstone/rag" / name).read_text(encoding="utf-8"))
        imports = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        imports += [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
        assert not [m for m in imports if m.startswith(("capstone.memory", "capstone.agents", "evaluation"))], name
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
                      and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        strings = [n.value.lower() for n in ast.walk(tree) if isinstance(n, ast.Constant)
                   and isinstance(n.value, str) and id(n) not in docstrings]
        for forbidden in ("golden", "eval/", "must_cite", "aiza", "runtime/memory"):
            assert not [s for s in strings if forbidden in s], (name, forbidden)
        from capstone.guardrails.redaction import redact
        assert not [s for s in strings if redact(s) != s], (name, "secret-like string literal")


def test_reset_leaves_no_old_points_even_after_reopening(corpus):
    """Regression: on Windows, qdrant-client local mode cannot delete the open storage file on reset."""
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=DIM))
        index.build(chunks, sha)
        assert index.delete_collection() is True
        index.create_collection()
        assert client.count(config.collection, exact=True).count == 0
    with open_client(config.path) as client:
        assert client.count(config.collection, exact=True).count == 0



# ---------------------------------------------------------------- interrupted builds and resume

class Batched(FakeEmbedder):
    """Fake embedder with batches of 3 that can fail on a given call."""

    def __init__(self, fail_on_call=None, **kwargs):
        super().__init__(**kwargs)
        self.fail_on_call, self.calls = fail_on_call, []

    def batches(self, texts):
        return [list(range(i, min(i + 3, len(texts)))) for i in range(0, len(texts), 3)]

    def embed_documents(self, texts):
        self.calls.append(len(texts))
        if self.fail_on_call is not None and len(self.calls) == self.fail_on_call:
            raise EmbeddingError("429 rate limited", kind="rate_limit", retry_after=30)
        return super().embed_documents(texts)


def test_interrupted_build_keeps_finished_batches_and_blocks_search(corpus):
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, Batched(fail_on_call=2, dimension=DIM))
        with pytest.raises(BuildInterrupted) as raised:
            index.build(chunks, sha)
        assert (raised.value.stored, raised.value.remaining) == (3, 4)
        assert raised.value.cause.kind == "rate_limit" and "re-run to resume" in str(raised.value)
        assert client.count(config.collection, exact=True).count == 3
        assert index.build_status() == "building" and index.describe()["build_status"] == "building"
        with pytest.raises(VectorIndexError, match="incomplete"):
            index.search("lockout")
        stored = client.scroll(config.collection, limit=10, with_payload=True, with_vectors=True)[0]
        assert all(len(p.vector) == DIM and p.payload["chunk_id"] for p in stored)  # complete, valid points


def test_resume_embeds_only_the_remaining_chunks_without_duplicates(corpus):
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        with pytest.raises(BuildInterrupted):
            CorpusIndex(client, config, Batched(fail_on_call=2, dimension=DIM)).build(chunks, sha)
        resumed_embedder = Batched(dimension=DIM)
        resumed = CorpusIndex(client, config, resumed_embedder)
        assert resumed.plan(chunks, sha)["to_embed"] == 4 and resumed.plan(chunks, sha)["requests"] == 2
        result = resumed.build(chunks, sha)
        assert (result.embedded, result.reused, result.points) == (4, 3, 7) and resumed_embedder.calls == [3, 1]
        ids = [str(p.id) for p in client.scroll(config.collection, limit=100)[0]]
        assert sorted(ids) == sorted(point_id(c.chunk_id) for c in chunks) and len(set(ids)) == 7
        assert resumed.build_status() == "complete" and resumed.search("lockout")


def test_a_resumed_index_equals_an_uninterrupted_one(tmp_path):
    def vectors(config, fail):
        chunks, sha = load_corpus_chunks(config)
        with open_client(config.path) as client:
            if fail:
                with pytest.raises(BuildInterrupted):
                    CorpusIndex(client, config, Batched(fail_on_call=2, dimension=DIM)).build(chunks, sha)
            CorpusIndex(client, config, Batched(dimension=DIM)).build(chunks, sha)
            points = client.scroll(config.collection, limit=100, with_payload=True, with_vectors=True)[0]
            return {str(p.id): (p.vector, p.payload) for p in points}

    assert vectors(write_corpus(tmp_path / "a"), fail=True) == vectors(write_corpus(tmp_path / "b"), fail=False)


def test_a_collection_without_build_status_is_treated_as_incomplete(corpus):
    """The real first attempt left an empty collection created before build statuses existed."""
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=DIM))
        index.create_collection()
        assert index.build_status() is None
        with pytest.raises(VectorIndexError, match="incomplete"):
            index.search("lockout")
        assert index.plan(chunks, sha)["to_embed"] == 7
        assert index.build(chunks, sha).points == 7 and index.build_status() == "complete"


def test_plan_counts_requests_with_the_embedder_batching(corpus):
    config, chunks, sha = corpus
    with open_client(config.path) as client:
        plan = CorpusIndex(client, config, Batched(dimension=DIM)).plan(chunks, sha)
    assert (plan["to_embed"], plan["requests"]) == (7, 3)
