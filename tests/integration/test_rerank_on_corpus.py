"""M4 P3 on the real corpus: P2 hybrid retrieval vs P2 + deterministic reranking, offline.

The dense leg uses a TEMPORARY FakeEmbedder collection built from the real 135 chunks (runtime/qdrant is never
opened; no API call). The comparisons are regression guards for this offline setup, not Gemini accuracy claims.
"""

import dataclasses

import pytest

from capstone.rag import rerank as rr
from capstone.rag import retrieval as rt
from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client
from evaluation import metrics as m
from evaluation import rag_eval as r

REAL = load_index_config()
pytestmark = pytest.mark.skipif(not REAL.chunks_path.is_file(), reason="run scripts/ingest_corpus.py first")


@pytest.fixture(scope="module")
def retriever(tmp_path_factory):
    config = dataclasses.replace(REAL, path=tmp_path_factory.mktemp("qdrant"))
    assert config.path.resolve() != REAL.path.resolve()
    chunks, sha = load_corpus_chunks(config)
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=load_embedding_config().dimension))
        index.build(chunks, sha)
        yield rt.HybridRetriever.from_config(index=index)


@pytest.fixture(scope="module")
def reranker():
    return rr.Reranker(rr.load_rerank_config(), lexical=rt.load_retrieval_config().lexical)


@pytest.fixture(scope="module")
def dev():
    return r.load_dev(golden=r.load_golden())


@pytest.fixture(scope="module")
def title_to_slug():
    return r.load_corpus().title_to_slug


def measure(run, dev, title_to_slug):
    """Development-set metrics for a function question -> ranked chunk IDs (top 8)."""
    out = {"manual_first": [], "hit1": [], "hit5": [], "recall8": [], "mrr": [], "multi_hop_full": [], "sop8": []}
    for case in dev:
        ids = run(case.query.question)
        relevant = [title_to_slug[t] for t in case.key.must_cite]
        if (case.key.expected_asset_code and case.key.asset_variant != "invalid_tag"
                and case.key.category in ("factual", "multi_hop")):
            out["manual_first"].append(m.correct_manual_first(ids, r.manual_slug(case.key.expected_asset_code)))
        if relevant:
            out["hit1"].append(m.hit_at_k(ids, relevant, 1))
            out["hit5"].append(m.hit_at_k(ids, relevant, 5))
            out["recall8"].append(m.recall_at_k(ids, relevant, 8))
            out["mrr"].append(m.reciprocal_rank(ids, relevant))
            slugs = m.dedupe_slugs(ids)
            out["sop8"] += [s in slugs[:8] for s in relevant if not s.startswith("manual-")]
        if case.key.category == "multi_hop":
            out["multi_hop_full"].append(m.recall_at_k(ids, relevant, 8) == 1.0)
    return {k: sum(v) if k in ("manual_first", "hit1", "hit5", "multi_hop_full", "sop8") else m.mean(v)
            for k, v in out.items()}


@pytest.fixture(scope="module")
def comparison(retriever, reranker, dev, title_to_slug):
    before = measure(lambda q: [e.chunk_id for e in retriever.retrieve(q, top_k=8)], dev, title_to_slug)
    after = measure(lambda q: [i.chunk_id for i in rr.rerank_search(retriever, reranker, q).items], dev, title_to_slug)
    return before, after


def test_reranking_holds_manual_first_and_improves_or_holds_every_metric(comparison):
    before, after = comparison
    assert after["manual_first"] == before["manual_first"] == 16
    for metric in ("hit1", "hit5", "recall8", "mrr", "multi_hop_full", "sop8"):
        assert after[metric] >= before[metric], (metric, before[metric], after[metric])


def test_measured_development_results_are_recorded(comparison):
    """Regression guard for the values recorded in docs/m4_phase0_design.md §15 (offline, FakeEmbedder)."""
    before, after = comparison
    assert (before["hit1"], before["hit5"], before["multi_hop_full"], before["sop8"]) == (22, 27, 2, 10)
    assert (after["hit1"], after["hit5"], after["multi_hop_full"], after["sop8"]) == (23, 28, 3, 12)
    assert after["recall8"] == pytest.approx(0.982, abs=0.001) and after["mrr"] == pytest.approx(0.890, abs=0.001)


def test_reranking_never_drops_candidates_for_diversity(retriever, reranker, dev):
    for case in dev:
        pool = retriever.search(case.query.question, top_k=20)
        everything = reranker.rerank(pool.evidence, question=case.query.question, detection=pool.detection, top_k=20)
        assert {i.chunk_id for i in everything.items} == {e.chunk_id for e in pool.evidence}, case.key.case_id
        best = max(everything.items, key=lambda i: (i.relevance, -i.retrieval_rank))
        assert everything.items[0].chunk_id == best.chunk_id, case.key.case_id


def test_reranking_is_stable_and_preserves_p2_ranks(retriever, reranker, dev):
    for case in dev:
        first = rr.rerank_search(retriever, reranker, case.query.question)
        second = rr.rerank_search(retriever, reranker, case.query.question)
        assert [i.chunk_id for i in first.items] == [i.chunk_id for i in second.items], case.key.case_id
        pool = {e.chunk_id: e.rank for e in retriever.search(case.query.question, top_k=20).evidence}
        assert all(pool[i.chunk_id] == i.retrieval_rank for i in first.items), case.key.case_id


@pytest.mark.parametrize("question", [
    "What torque is specified for the impeller retaining nut on VPW-PUMP-CENT-02?",
    "What torque is specified for the impeller retaining nut on PUMP-CENT-02?",
    "What torque is specified for the impeller retaining nut on PUMP-CENT units?",
    "What torque is specified for the impeller retaining nut on the centrifugal process pump?",
    "What torque is specified for the impeller retaining nut on the centrifugal pump?",
])
def test_asset_variants_reach_the_torque_section_of_the_right_manual(retriever, reranker, question):
    top = rr.rerank_search(retriever, reranker, question).items[0]
    assert top.chunk_id == "manual-pump-cent#s8-01"  # 8. TORQUE SPECIFICATIONS
    assert top.features["asset_match"] == 1.0 and "maintenance" in top.section_types


def test_exact_and_similar_part_numbers(retriever, reranker):
    real = rr.rerank_search(retriever, reranker, "How often is the seal VPW-P-00030 replaced?")
    assert real.items[0].doc_slug == "manual-pump-cent" and real.items[0].features["identifier"] == 1.0
    assert "VPW-P-00300" not in REAL.chunks_path.read_text(encoding="utf-8")  # a near miss of 00030, not a part
    fake = rr.rerank_search(retriever, reranker, "How often is the seal VPW-P-00300 replaced?")
    assert all(i.features["identifier"] == 0.0 for i in fake.items)  # a near-miss identifier earns nothing


def test_safety_sop_query_puts_the_sop_first(retriever, reranker):
    result = rr.rerank_search(retriever, reranker, "What residual voltage must be verified after electrical lockout?")
    assert result.items[0].doc_slug == "lockout-tagout" and "safety" in result.items[0].section_types


def test_multi_hop_questions_cover_both_documents_after_reranking(retriever, reranker, dev, title_to_slug):
    covered = {}
    for case in [c for c in dev if c.key.category == "multi_hop"]:
        slugs = m.dedupe_slugs(i.chunk_id for i in rr.rerank_search(retriever, reranker, case.query.question).items)
        covered[case.key.case_id] = all(title_to_slug[t] in slugs for t in case.key.must_cite)
    assert covered == {"RAG-DEV-013": False, "RAG-DEV-014": True, "RAG-DEV-015": True, "RAG-DEV-016": True}


def test_ambiguous_questions_get_no_mismatch_penalty_for_detected_classes(retriever, reranker, dev):
    by_id = {c.key.case_id: c for c in dev}
    chiller = rr.rerank_search(retriever, reranker, by_id["RAG-DEV-024"].query.question)
    assert set(chiller.context.detection.codes) == {"CHILLER", "AIR-COMP"}
    assert all(i.features["asset_mismatch"] == 0.0 for i in chiller.items if i.evidence.asset_code in
               {"CHILLER", "AIR-COMP"})
    m16 = rr.rerank_search(retriever, reranker, by_id["RAG-DEV-027"].query.question)  # no class detected
    assert all(i.features["asset_match"] == 0.0 and i.features["asset_mismatch"] == 0.0 for i in m16.items)
    assert len({i.doc_slug for i in m16.items if i.doc_slug.startswith("manual-")}) >= 2


def test_p2_retrieval_is_still_available_unchanged(retriever):
    question = "What is the vibration trip setpoint for VPW-PUMP-CENT-01?"
    evidence = retriever.retrieve(question)
    assert len(evidence) == 8 and evidence[0].doc_slug == "manual-pump-cent"
    assert [e.rank for e in evidence] == list(range(1, 9))
