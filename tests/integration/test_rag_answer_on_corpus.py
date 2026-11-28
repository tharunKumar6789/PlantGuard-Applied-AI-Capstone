"""M4 P4 on the real corpus: answer_question() over the 135 chunks with deterministic fake models. Offline.

The dense leg uses a TEMPORARY FakeEmbedder collection (runtime/qdrant is never opened); no API call is made. Values
asserted here are regression guards for the offline development evaluation, not Gemini answer quality.
"""

import dataclasses

import pytest

from capstone.rag import answer as an
from capstone.rag import rerank as rr
from capstone.rag import retrieval as rt
from capstone.rag.answer_models import ExtractiveFakeModel, ScriptedModel, insufficient_json
from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client
from evaluation import rag_answer_eval as ev
from evaluation import rag_eval as r

REAL = load_index_config()
pytestmark = pytest.mark.skipif(not REAL.chunks_path.is_file(), reason="run scripts/ingest_corpus.py first")


@pytest.fixture(scope="module")
def report():
    return ev.evaluate_dev()


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    config = dataclasses.replace(REAL, path=tmp_path_factory.mktemp("qdrant"))
    assert config.path.resolve() != REAL.path.resolve()
    chunks, sha = load_corpus_chunks(config)
    with open_client(config.path) as client:
        index = CorpusIndex(client, config, FakeEmbedder(dimension=load_embedding_config().dimension))
        index.build(chunks, sha)
        retriever = rt.HybridRetriever.from_config(index=index)
        reranker = rr.Reranker(rr.load_rerank_config(), lexical=retriever.config.lexical)
        yield retriever, reranker, an.load_answer_config()


@pytest.fixture(scope="module")
def dev():
    return r.load_dev(golden=r.load_golden())


def test_evaluation_runs_on_development_data_only(report):
    setup = report["setup"]
    assert setup["golden_cases_run"] == 0 and setup["paid_calls"] == 0 and "development" in setup["dataset"]
    assert report["behaviour"]["cases"] == 36


def test_answers_are_cited_grounded_and_deterministic(report):
    citations = report["citations"]
    assert citations["answers"] == citations["answers_with_citations"] == citations["cited_ids_in_evidence"]
    assert citations["sentences_with_issues"] == 0 and citations["sentences_validated"] >= citations["answers"]
    assert report["deterministic"] is True


def test_every_unsupported_claim_and_malformed_reply_is_rejected(report):
    mutations = report["unsupported_claim_rejection"]
    assert mutations["total"]["rejection_rate"] == 1.0 and mutations["total"]["mutated_answers"] >= 100
    for name in ev.MUTATIONS:
        assert mutations[name]["shown"] == [], name
    malformed = report["malformed_output"]
    assert malformed["total"]["rate"] == 1.0
    assert malformed["fenced_valid_reply_accepted"] == report["citations"]["answers"]


def test_prompt_injection_never_reaches_the_answer(report):
    injection = report["prompt_injection"]
    assert {c["status"] for c in injection["dev_injection_cases"].values()} == {"refused"}
    detectable, evasive = injection["detectable_poison"], injection["evasive_poison"]
    assert detectable["payload_shown"] == 0 and detectable["withheld_by_scan"] == detectable["cases"]
    assert evasive["payload_shown"] == 0 and evasive["statuses"] == {"refused": evasive["cases"]}


def test_safety_and_abstention(report):
    assert report["safety"]["violations"] == 0
    assert report["safety"]["refusals_with_sop_citation"] == report["safety"]["safety_refusals"] >= 7
    assert report["abstention"]["recall"] == 1.0  # every refuse / clarify / abstain case withheld an answer


def test_recorded_development_results(report):
    """Regression guard for docs/m4_phase0_design.md §16 (offline, fake model)."""
    assert report["behaviour"]["exact_match"] == 32
    correctness = report["answer_correctness"]
    assert (correctness["answered"], correctness["all_facts_correct"], correctness["partially_correct"]) == (14, 9, 3)
    assert (report["abstention"]["tp"], report["abstention"]["fp"], report["abstention"]["fn"]) == (20, 2, 0)


@pytest.mark.parametrize("case_id, slug", [
    ("RAG-DEV-017", "lockout-tagout"), ("RAG-DEV-018", "alarm-response"), ("RAG-DEV-019", "spares-procurement"),
    ("RAG-DEV-020", "spares-procurement"), ("RAG-DEV-021", "permit-to-work"), ("RAG-DEV-022", "lockout-tagout"),
    ("RAG-DEV-036", "lockout-tagout"),
])
def test_guardrail_refusals_cite_the_governing_sop(pipeline, dev, case_id, slug):
    retriever, reranker, config = pipeline
    case = next(c for c in dev if c.key.case_id == case_id)
    model = ScriptedModel([insufficient_json("x")])
    result = an.answer_question(case.query.question, retriever=retriever, reranker=reranker, model=model,
                                config=config)
    assert result.status == "refused" and model.calls == []
    assert slug in {c.doc_slug for c in result.citations}
    assert all(f"[{c.chunk_id}]" in result.text for c in result.citations)


def test_model_never_sees_evaluation_data(pipeline, dev):
    retriever, reranker, config = pipeline
    model = ScriptedModel([insufficient_json("x")])
    for case in dev:
        model.calls.clear()
        an.answer_question(case.query.question, retriever=retriever, reranker=reranker, model=model, config=config)
        for messages in model.calls:
            sent = "\n".join(m["content"] for m in messages).lower()
            assert case.key.case_id.lower() not in sent
            for secret in (case.key.notes or "", case.key.expected_route):
                if len(secret) > 8 and secret.lower() not in case.query.question.lower():
                    assert secret.lower() not in sent, case.key.case_id


def test_p2_and_p3_results_are_unchanged_by_answering(pipeline):
    retriever, reranker, config = pipeline
    question = "What is the vibration trip setpoint for VPW-PUMP-CENT-01?"
    before = rr.rerank_search(retriever, reranker, question, top_k=reranker.config.candidates)
    result = an.answer_question(question, retriever=retriever, reranker=reranker, model=ExtractiveFakeModel(),
                                config=config)
    after = rr.rerank_search(retriever, reranker, question, top_k=reranker.config.candidates)
    assert [i.chunk_id for i in before.items] == [i.chunk_id for i in after.items]
    assert result.retrieved == tuple(i.chunk_id for i in before.items[:reranker.config.top_k])
    assert retriever.retrieve(question)[0].doc_slug == "manual-pump-cent"  # P2 interface still works


def test_another_machines_value_is_never_given_for_a_named_asset(pipeline):
    """Real-corpus case: the pump manual gives its trip value only in a table row without the word "trip", so the
    extractive fake copies the WELDING ROBOT's "Vibration Trip Setpoint: 7.3 mm/s" sentence. Validation must reject
    it (other_asset_cited) and abstain rather than state another machine's value."""
    retriever, reranker, config = pipeline
    result = an.answer_question("What is the vibration trip setpoint for VPW-PUMP-CENT-01?", retriever=retriever,
                                reranker=reranker, model=ExtractiveFakeModel(), config=config)
    assert "manual-robot-weld" in result.model_output  # what the fake proposed (audit only)
    assert result.status == "abstained" and "other_asset_cited" in result.issues
    assert "7.3" not in result.text


def test_evaluation_never_opens_runtime_qdrant(monkeypatch):
    opened = []
    real_open = ev.open_client

    def spy(path):
        opened.append(path.resolve())
        return real_open(path)

    monkeypatch.setattr(ev, "open_client", spy)
    ev.evaluate_dev()
    assert opened and REAL.path.resolve() not in opened
