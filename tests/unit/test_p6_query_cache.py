"""M4 P6.0 unit tests: persistent query-embedding cache (fake vectors only)."""

import json

import pytest

from capstone.rag.embeddings import FakeEmbedder
from evaluation.p6 import query_cache as qc

MODEL, TASK, DIM = "gemini/gemini-embedding-001", "RETRIEVAL_QUERY", 16
FAKE = FakeEmbedder(dimension=DIM)


def cache(tmp_path, dataset="dev", **overrides):
    values = {"model": MODEL, "task_type": TASK, "dimension": DIM, "fake": True, **overrides}
    return qc.QueryEmbeddingCache(tmp_path / f"{dataset}.jsonl", dataset, **values)


def test_key_covers_normalised_query_model_task_and_dimension():
    key = qc.cache_key("What is the  torque?", model=MODEL, task_type=TASK, dimension=DIM)
    assert key == qc.cache_key(" What is the torque? ", model=MODEL, task_type=TASK, dimension=DIM)
    assert key == qc.cache_key("What is the torque?", model=MODEL, task_type=TASK, dimension=DIM)  # NFKC
    assert key != qc.cache_key("what is the torque?", model=MODEL, task_type=TASK, dimension=DIM)  # case kept
    for other in ({"model": "gemini/other"}, {"task_type": "RETRIEVAL_DOCUMENT"}, {"dimension": 8}):
        assert key != qc.cache_key("What is the torque?", **{"model": MODEL, "task_type": TASK, "dimension": DIM,
                                                             **other})


def test_vectors_persist_and_reload_with_header_and_hashes_only(tmp_path):
    c = cache(tmp_path)
    vector = FAKE.embed_query("q1")
    c.put("Secret question text?", vector)
    reloaded = cache(tmp_path)
    assert reloaded.get("Secret question text?") == pytest.approx(vector) and len(reloaded) == 1
    lines = (tmp_path / "dev.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0]) == {"type": "header", "dataset": "dev", "model": MODEL, "task_type": TASK,
                                    "dimension": DIM, "fake": True}
    assert "Secret question" not in "\n".join(lines)  # only the SHA-256 of the question is stored
    assert json.loads(lines[1])["query_sha256"] == qc.query_sha256("Secret question text?")


@pytest.mark.parametrize("overrides", [{"model": "gemini/other"}, {"task_type": None}, {"dimension": 8},
                                       {"fake": False}])
def test_cache_refuses_another_model_task_dimension_or_fake_flag(tmp_path, overrides):
    cache(tmp_path).put("q", FAKE.embed_query("q"))
    with pytest.raises(qc.CacheError, match="belongs to"):
        cache(tmp_path, **overrides)


def test_development_and_golden_caches_are_separate(tmp_path):
    dev = cache(tmp_path, "dev")
    dev.put("q", FAKE.embed_query("q"))
    golden = cache(tmp_path, "golden")
    assert golden.get("q") is None and golden.path != dev.path
    (tmp_path / "golden.jsonl").write_text((tmp_path / "dev.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(qc.CacheError, match="belongs to dev"):
        cache(tmp_path, "golden")
    with pytest.raises(qc.CacheError, match="dataset"):
        cache(tmp_path, "test")


@pytest.mark.parametrize("vector", [[1.0] * (DIM - 1), [float("nan")] + [1.0] * (DIM - 1), [0.0] * DIM,
                                    ["x"] * DIM, [True] * DIM])
def test_invalid_vectors_are_rejected(tmp_path, vector):
    with pytest.raises(qc.CacheError):
        cache(tmp_path).put("q", vector)


def test_corrupt_or_conflicting_files_are_rejected(tmp_path):
    c = cache(tmp_path)
    c.put("q", FAKE.embed_query("q"))
    with pytest.raises(qc.CacheError, match="different vector"):
        c.put("q", FAKE.embed_query("other"))
    path = tmp_path / "dev.jsonl"
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[1])
    row["vector"] = FAKE.embed_query("other")
    path.write_text(path.read_text(encoding="utf-8") + json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(qc.CacheError, match="conflicting"):
        cache(tmp_path)
    path.write_text("{broken\n", encoding="utf-8")
    with pytest.raises(qc.CacheError):
        cache(tmp_path)


def test_cached_embedder_avoids_duplicate_requests(tmp_path):
    calls = []

    def compute(text):
        calls.append(text)
        return FAKE.embed_query(text)

    embedder = qc.CachedQueryEmbedder(cache(tmp_path), compute=compute)
    first = embedder.embed_query("How often is the seal replaced?")
    second = embedder.embed_query("How often is the  seal replaced? ")  # same normalised query
    assert first == second and calls == ["How often is the seal replaced?"]
    assert (embedder.hits, embedder.misses) == (1, 1)
    assert embedder.model == MODEL and embedder.dimension == DIM


def test_replay_only_cache_never_calls_an_embedder(tmp_path):
    embedder = qc.CachedQueryEmbedder(cache(tmp_path))
    with pytest.raises(qc.CacheMiss):
        embedder.embed_query("not cached")
    with pytest.raises(qc.CacheError, match="questions only"):
        embedder.embed_documents(["chunk text"])
