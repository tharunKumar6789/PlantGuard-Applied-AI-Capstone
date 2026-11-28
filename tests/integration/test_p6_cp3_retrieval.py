"""M4 P6 CP3 retrieval comparison, exercised offline with a FAKE query cache (FakeEmbedder vectors) on a temporary
copy of the runtime index. Network sockets are blocked; the real runtime index and the real E1-dev cache are never
written. These tests check the mechanics, not retrieval quality."""

import json
import socket
from pathlib import Path

import pytest

from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import load_index_config
from evaluation import rag_eval as r
from evaluation.p6 import cp3_retrieval as cp3
from evaluation.p6 import harness as h
from evaluation.p6 import index_copy as ic
from evaluation.p6.query_cache import QueryEmbeddingCache

RUNTIME = load_index_config().path
pytestmark = pytest.mark.skipif(not RUNTIME.is_dir(), reason="runtime index not present")


@pytest.fixture(scope="module")
def no_network():
    original_connect, original_create = socket.socket.connect, socket.create_connection

    def refuse(*args, **kwargs):
        raise RuntimeError("network access attempted during an offline CP3 test")

    socket.socket.connect = refuse
    socket.create_connection = refuse
    yield
    socket.socket.connect, socket.create_connection = original_connect, original_create


def fake_cache(path: Path, skip: int = 0) -> Path:
    emb = load_embedding_config()
    cache = QueryEmbeddingCache(path, "dev", emb.model, emb.query_task_type, emb.dimension, fake=True)
    fake = FakeEmbedder(dimension=emb.dimension)
    for case in r.load_dev(golden=r.load_golden())[skip:]:
        cache.put(r.system_input(case), fake.embed_query(r.system_input(case)))
    return path


@pytest.fixture(scope="module")
def result(tmp_path_factory, no_network):
    before = ic.fingerprint(RUNTIME)
    reports = tmp_path_factory.mktemp("cp3")
    cache_path = fake_cache(reports / "dev_fake_cache.jsonl")
    out = cp3.run(reports_root=reports, cache_path=cache_path, fake_cache=True)
    assert ic.fingerprint(RUNTIME) == before
    return out


def test_cp3_completes_from_the_cache_only(result):
    m = result["manifest"]
    assert m["status"] == "complete" and m["error"] is None and m["paid_requests"] == 0
    assert m["query_cache"]["hits"] > 0 and m["query_cache"]["misses"] == 0 and m["query_cache"]["unchanged"]
    assert m["dataset"]["cases"] == 36 and len(result["rows"]) == 36
    assert (result["run_dir"] / "requests.jsonl").read_text() == ""


def test_cp3_uses_and_removes_an_index_copy(result):
    m = result["manifest"]
    assert m["runtime_index_unchanged"] is True and m["index_copy"]["points"] == 135
    assert not (result["run_dir"] / "index_copy").exists()


def test_cp3_reports_all_four_configurations_and_metrics(result):
    configs = result["metrics"]["configs"]
    assert set(configs) == set(cp3.CONFIGS)
    for values in configs.values():
        for key in ("correct_manual_first", "hit@1", "hit@5", "recall@5", "recall@8", "mrr", "multi_hop_full@8",
                    "sop@5", "sop@8", "latency_ms"):
            assert key in values
    assert result["metrics"]["denominators"]["cases"] == 36
    assert set(result["metrics"]["focus_cases"]) == set(cp3.FOCUS_CASES)


def test_cp3_reports_contain_no_question_text_and_scan_clean(result):
    text = "\n".join(p.read_text(encoding="utf-8") for p in result["run_dir"].iterdir() if p.is_file()).lower()
    for case in r.load_dev(golden=r.load_golden()):
        assert case.query.question.lower() not in text
    assert json.loads((result["run_dir"] / "leak_scan.json").read_text())["clean"]


def test_bm25_only_is_deterministic_and_independent_of_the_query_vectors(result):
    """BM25 has no dense leg, so its CP3 numbers do not depend on the cache. With the configured boost cap (2) they
    are 16/16, 24/28, 0.821; the P2 §14.3 BM25 row (22/28, 0.732) was measured before the cap existed (§20)."""
    bm25 = result["metrics"]["configs"]["bm25"]
    assert (bm25["correct_manual_first"], bm25["hit@1"], bm25["hit@5"], bm25["recall@8"], bm25["mrr"]) == (
        "16/16", "22/28", "24/28", 0.821, 0.815)


def test_a_cache_miss_fails_the_run_without_embedding(tmp_path, no_network):
    cache_path = fake_cache(tmp_path / "partial.jsonl", skip=1)
    out = cp3.run(reports_root=tmp_path, cache_path=cache_path, fake_cache=True)
    assert out["manifest"]["status"] == "failed" and "CacheMiss" in out["manifest"]["error"]
    assert out["manifest"]["runtime_index_unchanged"] is True


def test_cp3_refuses_without_a_cache(tmp_path):
    with pytest.raises(h.HarnessError, match="never embeds"):
        cp3.run(reports_root=tmp_path, cache_path=tmp_path / "missing.jsonl")


def test_score_ranking_definitions():
    ids = ["manual-a#1", "manual-a#2", "sop-x#1", "manual-b#1"]
    s = cp3.score_ranking(ids, ["sop-x", "manual-a"], "manual-a")
    assert s["docs"] == ["manual-a", "sop-x", "manual-b"] and s["first_relevant_rank"] == 1
    assert s["manual_first"] == 1.0 and s["hit@1"] == 1.0 and s["recall@5"] == 1.0 and s["rr"] == 1.0
    assert s["sop@5"] == [True] and s["missing@8"] == []
    miss = cp3.score_ranking(ids, ["sop-y"], None)
    assert miss["hit@5"] == 0.0 and miss["rr"] == 0.0 and miss["missing@8"] == ["sop-y"] and miss["manual_first"] is None
