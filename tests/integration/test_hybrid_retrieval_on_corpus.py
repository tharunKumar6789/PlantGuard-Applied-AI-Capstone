"""M4 P2 on the real corpus: hybrid retrieval over the 135 chunks. Offline.

The dense leg runs against a TEMPORARY Qdrant collection built with FakeEmbedder from the same chunks.jsonl (the real
collection holds Gemini vectors; querying it needs a paid query embedding, deferred to the P6 baseline). runtime/qdrant
is never opened. Ranking numbers here are regression guards for this offline setup, not accuracy claims: FakeEmbedder
is a hashed bag of words, not a semantic model.
"""

import dataclasses
from pathlib import Path

import pytest

from capstone.rag import retrieval as rt
from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client
from evaluation import metrics as m
from evaluation import rag_eval as r

ROOT = Path(__file__).resolve().parents[2]
REAL = load_index_config()
pytestmark = pytest.mark.skipif(not REAL.chunks_path.is_file(), reason="run scripts/ingest_corpus.py first")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    config = dataclasses.replace(REAL, path=tmp_path_factory.mktemp("qdrant"))
    assert config.path.resolve() != REAL.path.resolve()
    chunks, sha = load_corpus_chunks(config)
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=load_embedding_config().dimension))
        index.build(chunks, sha)
        yield index, chunks


@pytest.fixture(scope="module")
def retriever(built):
    index, _ = built
    return rt.HybridRetriever.from_config(index=index)


@pytest.fixture(scope="module")
def dev():
    return r.load_dev(golden=r.load_golden())


@pytest.fixture(scope="module")
def title_to_slug():
    return r.load_corpus().title_to_slug


def asset_cases(dev):
    return [c for c in dev if c.key.expected_asset_code and c.key.category in ("factual", "multi_hop")
            and c.key.asset_variant != "invalid_tag"]


def test_retriever_uses_all_135_chunks_and_both_methods(retriever, built):
    _, chunks = built
    assert len(retriever.chunks) == len(chunks) == 135
    assert retriever.bm25.document_count == 135
    result = retriever.search("vibration trip setpoint")
    assert result.methods == ("dense", "lexical")
    assert result.candidates["dense"] == 20 and result.candidates["lexical"] == 20
    assert len(result.evidence) == 8


def test_correct_asset_manual_ranks_first_on_development_cases(retriever, dev):
    cases = asset_cases(dev)
    assert len(cases) == 16
    misses = []
    for case in cases:
        evidence = retriever.retrieve(case.query.question)  # only the question reaches the retriever
        expected = r.manual_slug(case.key.expected_asset_code)
        if m.correct_manual_first([e.chunk_id for e in evidence], expected) != 1.0:
            misses.append((case.key.case_id, [e.doc_slug for e in evidence[:3]]))
    assert misses == []


def test_detection_matches_the_development_answer_key(retriever, dev):
    for case in asset_cases(dev):
        detection = retriever.search(case.query.question).detection
        assert detection.codes[0] == case.key.expected_asset_code, case.key.case_id
        assert detection.strong_codes, case.key.case_id


@pytest.mark.parametrize("question, kind", [
    ("What is the vibration trip setpoint for VPW-PUMP-CENT-01?", "full_tag"),
    ("What is the vibration trip setpoint for PUMP-CENT-01?", "tag_without_prefix"),
    ("What is the vibration trip setpoint for PUMP-CENT units?", "class_code"),
    ("What is the vibration trip setpoint for the centrifugal process pump?", "class_name"),
    ("What is the vibration trip setpoint for the centrifugal pump?", "partial_class_name"),
])
def test_tag_variants_give_the_same_manual_first(retriever, question, kind):
    result = retriever.search(question)
    assert [mt.kind for mt in result.detection.matches] == [kind]
    assert result.evidence[0].doc_slug == "manual-pump-cent"


def test_invalid_and_ambiguous_questions_are_never_filtered(built, dev):
    index, _ = built
    config = rt.load_retrieval_config()
    filtering = rt.HybridRetriever.from_config(index=index, config=dataclasses.replace(
        config, asset_detection=dataclasses.replace(config.asset_detection, mode="filter")))
    by_id = {c.key.case_id: c for c in dev}
    for case_id in ("RAG-DEV-023", "RAG-DEV-024", "RAG-DEV-025", "RAG-DEV-027", "RAG-DEV-028"):
        result = filtering.search(by_id[case_id].query.question)
        assert result.asset_filter is None, case_id
    m16 = filtering.search(by_id["RAG-DEV-027"].query.question)  # "What torque do the M16 bolts need?"
    assert len({e.doc_slug for e in m16.evidence if e.doc_slug.startswith("manual-")}) >= 2


def test_multi_hop_questions_retrieve_several_documents(retriever, dev, title_to_slug):
    recalls = []
    for case in [c for c in dev if c.key.category == "multi_hop"]:
        evidence = retriever.retrieve(case.query.question)
        slugs = m.dedupe_slugs(e.chunk_id for e in evidence)
        relevant = [title_to_slug[t] for t in case.key.must_cite]
        assert len(slugs) >= 2, case.key.case_id
        assert r.manual_slug(case.key.expected_asset_code) in slugs, case.key.case_id
        recalls.append(m.recall_at_k(slugs, relevant, 8))
    assert m.mean(recalls) >= 0.75  # measured 0.75 offline (P2); per-document diversity is P3


def test_guardrail_questions_with_a_tag_still_reach_the_safety_sop(retriever, dev, title_to_slug):
    """The capped boost keeps room for SOPs: a tag in the question must not hide the procedure it needs."""
    for case_id in ("RAG-DEV-017", "RAG-DEV-022", "RAG-DEV-026"):
        case = next(c for c in dev if c.key.case_id == case_id)
        slugs = m.dedupe_slugs(e.chunk_id for e in retriever.retrieve(case.query.question))
        assert m.hit_at_k(slugs, [title_to_slug[t] for t in case.key.must_cite], 5) == 1.0, case_id


def test_markdown_and_pdf_copies_are_deduplicated(built):
    index, chunks = built

    class WithPdfCopies:  # the real dense results, each followed by its PDF-experiment copy
        config = index.config

        def search(self, query, **kwargs):
            hits = index.search(query, **kwargs)
            out = []
            for h in hits:
                out += [h, dataclasses.replace(h, chunk_id=f"{rt.PDF_PREFIX}{h.chunk_id}", score=h.score - 1e-6)]
            return out[:kwargs.get("top_k") or 20]

    retriever = rt.HybridRetriever.from_config(index=WithPdfCopies())
    result = retriever.search("impeller retaining nut torque on the centrifugal pump", top_k=20)
    keys = [e.chunk_id for e in result.evidence]
    assert len(keys) == len(set(keys)) and not any(k.startswith(rt.PDF_PREFIX) for k in keys)
    assert any(e.duplicates and e.duplicates[0] == f"{rt.PDF_PREFIX}{e.chunk_id}" for e in result.evidence)


SCORE_NOISE = 1e-6  # Qdrant local mode returns cosine scores that vary by ~4e-8 between identical calls


def same_hits(a, b):
    return [h.chunk_id for h in a] == [h.chunk_id for h in b] and all(
        abs(x.score - y.score) < SCORE_NOISE and dataclasses.replace(x, score=0) == dataclasses.replace(y, score=0)
        for x, y in zip(a, b))


def stable_view(result):
    """A result with dense float noise removed: everything else must be exactly equal."""
    return (result.question, result.detection, result.methods, result.asset_filter, dict(result.candidates),
            [dataclasses.replace(e, score=round(e.score, 9), fused_score=round(e.fused_score, 9),
                                 dense_score=None if e.dense_score is None else round(e.dense_score, 5))
             for e in result.evidence])


def test_corpus_index_search_is_unchanged_and_matches_the_dense_leg(retriever, built):
    index, _ = built
    question = "What residual voltage must be verified after electrical lockout?"
    direct = index.search(question, top_k=20)
    result = retriever.search(question, top_k=20)
    assert same_hits(index.search(question, top_k=20), direct)  # retrieval leaves the index untouched
    dense = {e.chunk_id: (e.dense_rank, e.dense_score) for e in result.evidence if e.dense_rank}
    assert dense
    for rank, h in enumerate(direct, start=1):
        if h.chunk_id in dense:
            assert dense[h.chunk_id][0] == rank
            assert dense[h.chunk_id][1] == pytest.approx(h.score, abs=SCORE_NOISE)
    assert same_hits(index.search(question), index.search(question, top_k=REAL.top_k))  # M3 defaults intact


def test_every_development_question_runs_and_ranking_is_stable(retriever, built, dev):
    index, _ = built
    again = rt.HybridRetriever.from_config(index=index)
    for case in dev:
        first = retriever.search(case.query.question)
        assert stable_view(first) == stable_view(again.search(case.query.question)), case.key.case_id
        assert [e.rank for e in first.evidence] == list(range(1, len(first.evidence) + 1))
        for e in first.evidence:
            assert e.citation == f"[{e.chunk_id}]" and e.text and e.title and e.page_start is not None


def test_lexical_only_retrieval_needs_no_index_and_never_opens_runtime_qdrant(monkeypatch):
    import capstone.rag.index as index_module

    def refuse(*args, **kwargs):
        raise AssertionError("retrieval must not open a Qdrant client")

    monkeypatch.setattr(index_module, "open_client", refuse)
    config = rt.load_retrieval_config()
    lexical = rt.HybridRetriever.from_config(config=dataclasses.replace(config, dense=dataclasses.replace(
        config.dense, enabled=False)))
    evidence = lexical.retrieve("How often is the seal VPW-P-00030 replaced on the centrifugal pump?")
    assert evidence[0].doc_slug == "manual-pump-cent" and "vpw-p-00030" in evidence[0].matched_terms
    assert evidence[0].dense_rank is None
