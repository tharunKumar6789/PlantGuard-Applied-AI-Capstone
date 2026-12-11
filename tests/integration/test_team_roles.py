"""M6 P4: the Log Intake, Manual RAG and Maintenance Recommendation roles against the real M1-M5 components with
fakes (src/capstone/agents/team_roles.py, rag_agent.py).

Offline: the fixtures of test_workflow_nodes (fake intake completion, FakeEmbedder on a TEMPORARY index, fake answer
models, runtime tables and memory database read-only, sockets blocked, nothing written - asserted at module end).

What is proven: the three roles in sequence give exactly the state the M5 node chain gives; M4 is called once per
run and never by the recommendation role; cited evidence is the corpus text, and a citation that cannot be verified
is listed, not dropped or invented."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import m2, nothing_is_written_and_no_network, pipeline  # noqa: E402,F401 (shared fixtures)

from capstone.agents import rag_agent as ra  # noqa: E402
from capstone.agents import team_roles as tr  # noqa: E402
from capstone.rag import answer as an  # noqa: E402
from capstone.rag.answer_models import ScriptedModel, insufficient_json  # noqa: E402
from capstone.rag.index import load_corpus_chunks  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.schemas import team as tm  # noqa: E402
from capstone.workflows import nodes as wn  # noqa: E402
from capstone.workflows import offline as off  # noqa: E402
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = tn.pytestmark
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "workflow"
SCENARIOS = sorted(path.stem for path in FIXTURES.glob("*.json"))
pg.skip_module_unless("chunks")  # the lines below read the data while the module is imported
CHUNKS, _ = load_corpus_chunks(tn.REAL_INDEX)
BY_ID = {chunk.chunk_id: chunk for chunk in CHUNKS}


@pytest.fixture(scope="module")
def corpus():
    return ra.CorpusEvidence(CHUNKS)


def identity(raw) -> dict:
    return {"run_id": st.run_id_for(raw["record_id"]), "record_id": raw["record_id"]}


def intake(deps, raw) -> tm.LogIntakeResult:
    return tr.LogIntakeRole(deps).run(tm.LogIntakeRequest(**identity(raw), raw_record=raw))


def rag(deps, corpus, result) -> tm.ManualRagResult:
    return ra.ManualRagRole(deps, corpus).run(tm.ManualRagRequest(
        run_id=result.run_id, record_id=result.record_id, workflow=result.workflow))


def recommend(deps, result, attempt=1) -> tm.RecommendationResult:
    return tr.MaintenanceRecommendationRole(deps).run(tm.RecommendationRequest(
        run_id=result.run_id, record_id=result.record_id, attempt=attempt, workflow=result.workflow,
        evidence=result.evidence))


def three_roles(deps, corpus, raw):
    first = intake(deps, raw)
    second = rag(deps, corpus, first)
    return first, second, recommend(deps, second)


def scenario_deps(pipeline, m2, name):
    scenario = off.load_scenario(FIXTURES / f"{name}.json")
    deps, fake = tn.make_deps(pipeline, m2, intake_replies=(json.dumps(scenario.intake_reply),),
                              answer_model=off.answer_model_for(scenario))
    return scenario, deps, fake


# ---------------------------------------------------------------- 1. Log Intake


def test_log_intake_returns_the_m5_intake_and_context_state(pipeline, m2):
    deps, fake = tn.make_deps(pipeline, m2)
    result = intake(deps, tn.record())
    expected = tn.run(tn.make_deps(pipeline, m2)[0], tn.record(), upto=("intake", "context"))
    assert result.workflow == expected and isinstance(result, tm.LogIntakeResult)
    state = st.validate_state(result.workflow)
    assert state.intake_status.value == "ok" and state.event.asset_tag == "VPW-CONV-BELT-01"
    assert state.asset.known and state.asset.criticality == "C" and state.asset.asset_code.value == "CONV-BELT"
    assert state.sensor_summary["available"] is True and state.recommendation is None and state.route is None
    assert len(fake.calls) == 1 and result.attempt == 1


@pytest.mark.parametrize(("raw", "fragment"), [
    ({"record_id": "PLANTGUARD-00042"}, "input"),
    (tn.record(asset_tag="not a tag"), "asset_tag"),
    (tn.record(raw_text="   "), "raw_text"),
    (tn.record(source="telepathy"), "source"),
])
def test_a_record_m1_rejects_is_a_failed_intake_result_without_a_model_call(pipeline, m2, raw, fragment):
    deps, fake = tn.make_deps(pipeline, m2)
    result = intake(deps, raw)
    assert result.workflow["intake_status"] == "failed" and result.workflow["event"] is None and fake.calls == []
    assert any(fragment in message for message in result.workflow["intake_errors"])
    assert result.workflow["asset"] is None  # no lookup for a record that is not an event


def test_impossible_readings_are_reported_as_quality_flags(pipeline, m2):
    deps, _ = tn.make_deps(pipeline, m2)
    raw = tn.record(readings={"vibration_mm_s": -4.0, "temp_c": 900.0, "pressure_bar": None, "current_a": 9.0})
    state = st.validate_state(intake(deps, raw).workflow)
    assert state.intake_status.value == "ok" and state.quality_flags
    assert set(state.quality_flags) == {flag.code for flag in state.event.quality_flags}


def test_an_unknown_asset_is_reported_not_guessed(pipeline, m2):
    deps, _ = tn.make_deps(pipeline, m2)
    state = st.validate_state(intake(deps, tn.record(asset_tag="VPW-CONV-BELT-99")).workflow)
    assert state.asset.known is False and state.asset.criticality is None and state.sensor_summary is None


def test_a_failing_intake_model_is_a_failed_intake_not_an_exception(pipeline, m2):
    class Broken:
        def process(self, raw):
            raise TimeoutError("provider unavailable, key=sk-secret")

    deps, _ = tn.make_deps(pipeline, m2, intake_agent=Broken())
    result = intake(deps, tn.record())
    assert result.workflow["intake_status"] == "failed" and "sk-secret" not in json.dumps(result.workflow)


def test_log_intake_refuses_anything_but_its_typed_request(pipeline, m2):
    role = tr.LogIntakeRole(tn.make_deps(pipeline, m2)[0])
    for bad in (tn.record(), None, {"raw_record": tn.record()}, st.initial_state(tn.record())):
        with pytest.raises(TypeError, match="LogIntakeRequest"):
            role.run(bad)
    with pytest.raises(ValueError):
        tm.LogIntakeRequest(run_id="RUN-000000000000", record_id="PLANTGUARD-00042", raw_record=tn.record())


def test_log_intake_is_deterministic_and_does_not_change_its_request(pipeline, m2):
    raw = tn.record()
    request = tm.LogIntakeRequest(**identity(raw), raw_record=raw)
    before = request.model_dump(mode="json")
    first = tr.LogIntakeRole(tn.make_deps(pipeline, m2)[0]).run(request)
    second = tr.LogIntakeRole(tn.make_deps(pipeline, m2)[0]).run(request)
    assert first == second and request.model_dump(mode="json") == before and raw == tn.record()


# ---------------------------------------------------------------- 2. Manual RAG


def test_manual_rag_answers_through_the_real_m4_pipeline_and_returns_the_cited_text(pipeline, m2, corpus):
    scenario, deps, _ = scenario_deps(pipeline, m2, "minor_belt_auto_log")
    result = rag(deps, corpus, intake(deps, scenario.record))
    state = st.validate_state(result.workflow)
    assert state.recommendation.status is st.RecommendationStatus.ANSWERED and state.route is None
    cited = [c.chunk_id for c in state.recommendation.citations]
    assert cited == ["manual-conv-belt#s3-01"] and result.evidence.unresolved_chunk_ids == ()
    item = result.evidence.items[0]
    assert item.text == BY_ID["manual-conv-belt#s3-01"].text and item.doc_slug == "manual-conv-belt"
    assert item.asset_code.value == "CONV-BELT"
    assert "belt tracking deviation" in item.text  # the wording the answer quotes really is in the cited chunk


def test_manual_rag_state_equals_the_m5_recommend_node_state(pipeline, m2, corpus):
    scenario, deps, _ = scenario_deps(pipeline, m2, "critical_compressor_approve")
    result = rag(deps, corpus, intake(deps, scenario.record))
    _, again, _ = scenario_deps(pipeline, m2, "critical_compressor_approve")
    assert result.workflow == tn.run(again, scenario.record, upto=("intake", "context", "recommend"))


def test_m4_is_called_exactly_once_and_unchanged(pipeline, m2, corpus, monkeypatch):
    deps, _ = tn.make_deps(pipeline, m2)
    calls = tn.patch_answer(monkeypatch, tn.answered())
    first = intake(deps, tn.record())
    second = rag(deps, corpus, first)
    assert len(calls) == 1 and calls[0].startswith("VPW-CONV-BELT-01: Belt tracking slightly off")
    third = recommend(deps, second)
    assert len(calls) == 1  # the recommendation role never calls M4
    assert third.workflow["recommendation"] == second.workflow["recommendation"]
    assert second.evidence.items[0].text == BY_ID["manual-conv-belt#s4-01"].text


def test_an_abstained_answer_has_an_empty_evidence_pack_not_a_missing_one(pipeline, m2, corpus):
    deps, _ = tn.make_deps(pipeline, m2, answer_model=ScriptedModel([insufficient_json("not in the excerpts")], name="t"))
    result = rag(deps, corpus, intake(deps, tn.record()))
    assert result.workflow["recommendation"]["status"] == "abstained"
    assert result.evidence is not None and result.evidence.items == () and result.evidence.unresolved_chunk_ids == ()


def test_no_answer_is_attempted_and_no_evidence_exists_when_routing_will_clarify(pipeline, m2, corpus, monkeypatch):
    calls = tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = tn.make_deps(pipeline, m2)
    for raw in (tn.record(asset_tag="VPW-CONV-BELT-99"), {"record_id": "PLANTGUARD-00042"}):
        result = rag(deps, corpus, intake(deps, raw))
        assert result.workflow["recommendation"] is None and result.evidence is None
    assert calls == []


def test_a_failing_pipeline_is_no_recommendation_and_no_evidence(pipeline, m2, corpus, monkeypatch):
    tn.patch_answer(monkeypatch, RuntimeError("index unavailable"))
    deps, _ = tn.make_deps(pipeline, m2)
    result = rag(deps, corpus, intake(deps, tn.record()))
    assert result.workflow["recommendation"] is None and result.evidence is None
    assert [(e["node"], e["kind"]) for e in result.workflow["errors"]] == [("recommend", "recommendation_failed")]


@pytest.mark.parametrize(("chunk", "slug", "why"), [
    ("manual-conv-belt#s99-01", "manual-conv-belt", "no such chunk"),
    ("manual-conv-belt#s4-01", "manual-chiller", "the chunk belongs to another document"),
    ("made-up-manual#s1-01", "made-up-manual", "no such document"),
])
def test_a_citation_that_cannot_be_verified_is_listed_as_unresolved(pipeline, m2, corpus, monkeypatch, chunk, slug, why):
    text = f"Check belt tracking and re-tension the belt [{chunk}]."
    tn.patch_answer(monkeypatch, tn.answered(text=text, slug=slug, chunk=chunk))
    deps, _ = tn.make_deps(pipeline, m2)
    result = rag(deps, corpus, intake(deps, tn.record()))
    assert result.evidence.items == () and result.evidence.unresolved_chunk_ids == (chunk,), why
    assert result.workflow["recommendation"]["text"] == text  # the answer is not edited


def test_resolved_and_unresolved_citations_are_kept_apart(pipeline, m2, corpus, monkeypatch):
    refs = (an.SourceRef("manual-conv-belt#s4-01", "manual-conv-belt", "section 4"),
            an.SourceRef("manual-conv-belt#s77-01", "manual-conv-belt", "section 77"),
            an.SourceRef("lockout-tagout#s3-01", "lockout-tagout", "section 3"))
    tn.patch_answer(monkeypatch, tn.answered(citations=refs))
    deps, _ = tn.make_deps(pipeline, m2)
    evidence = rag(deps, corpus, intake(deps, tn.record())).evidence
    assert [item.chunk_id for item in evidence.items] == ["manual-conv-belt#s4-01", "lockout-tagout#s3-01"]
    assert evidence.unresolved_chunk_ids == ("manual-conv-belt#s77-01",)
    assert evidence.items[1].asset_code is None  # a general procedure has no machine class


def test_corpus_evidence_checks_class_size_and_duplicates():
    chunk = BY_ID["manual-conv-belt#s4-01"]
    citation = st.Citation(chunk_id=chunk.chunk_id, doc_slug=chunk.source_id)
    assert ra.CorpusEvidence([chunk]).item_for(citation).text == chunk.text
    unknown_class = chunk.model_copy(update={"asset_code": "TURBINE"})
    assert ra.CorpusEvidence([unknown_class]).item_for(citation) is None
    huge = "x" * (tm.MAX_EVIDENCE_TEXT_CHARS + 1)
    assert ra.CorpusEvidence([chunk.model_copy(update={"text": huge, "char_count": len(huge)})]).item_for(citation) is None
    with pytest.raises(ValueError, match="twice"):
        ra.CorpusEvidence([chunk, chunk])
    with pytest.raises(TypeError):
        ra.CorpusEvidence([chunk.model_dump()])
    pack = ra.CorpusEvidence([chunk]).resolve([citation, citation])
    assert len(pack.items) == 1 and pack.unresolved_chunk_ids == ()
    assert ra.CorpusEvidence([]).resolve([]) == tm.EvidencePack()


def test_corpus_evidence_is_read_with_the_m4_loader():
    corpus = ra.CorpusEvidence.from_index_config(tn.REAL_INDEX)
    assert len(corpus) == len(CHUNKS) == 135
    resolved = 0
    for start in range(0, len(CHUNKS), 50):  # an evidence pack holds at most 50 items
        pack = corpus.resolve(st.Citation(chunk_id=c.chunk_id, doc_slug=c.source_id) for c in CHUNKS[start:start + 50])
        assert pack.unresolved_chunk_ids == ()
        resolved += len(pack.items)
    assert resolved == 135  # every real chunk is usable as evidence


def test_manual_rag_refuses_other_requests_and_a_routed_state(pipeline, m2, corpus):
    deps, _ = tn.make_deps(pipeline, m2)
    role = ra.ManualRagRole(deps, corpus)
    first = intake(deps, tn.record())
    for bad in (first, first.workflow, None):
        with pytest.raises(TypeError, match="ManualRagRequest"):
            role.run(bad)
    with pytest.raises(TypeError):
        ra.ManualRagRole(deps, BY_ID)
    routed = tn.run(tn.make_deps(pipeline, m2)[0], tn.record())
    with pytest.raises(ValueError, match="no route and no action"):
        tm.ManualRagRequest(run_id=first.run_id, record_id=first.record_id, workflow=routed)


# ---------------------------------------------------------------- 3. Maintenance Recommendation: equivalence with M5


@pytest.mark.parametrize("name", SCENARIOS)
def test_the_three_roles_reproduce_the_m5_node_chain_for_every_m5_fixture(pipeline, m2, corpus, name):
    scenario, deps, _ = scenario_deps(pipeline, m2, name)
    _, second, third = three_roles(deps, corpus, scenario.record)
    _, again, _ = scenario_deps(pipeline, m2, name)
    expected = tn.run(again, scenario.record)
    assert third.workflow == expected and isinstance(third, tm.RecommendationResult)
    assert third.workflow["route"] in ("auto_log", "human_approval") and third.workflow["actions"] == []
    assert third.workflow["approval"] is None and third.workflow["status"] == "running"
    if expected["recommendation"]["citations"]:
        assert second.evidence.unresolved_chunk_ids == ()
        assert {i.chunk_id for i in second.evidence.items} == {c["chunk_id"] for c in expected["recommendation"]["citations"]}


TABLE_CASES = {
    "invalid record": (lambda: {"record_id": "PLANTGUARD-00042"}, None),
    "unknown asset": (lambda: tn.record(asset_tag="VPW-CONV-BELT-99"), None),
    "criticality C answered": (tn.record, tn.answered),
    "criticality C abstained": (tn.record, lambda: tn.answered(status="abstained", text="", reason="weak_evidence",
                                                               citations=())),
    "refused": (tn.record, lambda: tn.answered(status="refused", reason="safety_refusal", text="I can't help with that.",
                                               safety_categories=("isolation_bypass",))),
    "safety document cited": (tn.record, lambda: tn.answered(
        text="Apply the lockout procedure first [lockout-tagout#s3-01].", slug="lockout-tagout", chunk="lockout-tagout#s3-01")),
    "safety term in the answer": (tn.record, lambda: tn.answered(
        text="Apply isolation before re-tensioning [manual-conv-belt#s4-01].")),
    "quality flag": (lambda: tn.record(readings={"vibration_mm_s": -4.0, "temp_c": 40.0, "pressure_bar": None,
                                                 "current_a": 9.0}), tn.answered),
    "pipeline failure": (tn.record, lambda: RuntimeError("index unavailable")),
    "input sanitised": (tn.record, lambda: tn.answered(input_notice="instruction-like text was removed")),
    "other machine class": (lambda: tn.record(asset_code="AIR-COMP", asset_tag="VPW-AIR-COMP-01",
                                              raw_text="Discharge temperature slightly high."), tn.answered),
}


@pytest.mark.parametrize("case", sorted(TABLE_CASES))
def test_the_roles_reach_the_same_decision_table_row_as_m5(pipeline, m2, corpus, monkeypatch, case):
    make_raw, make_answer = TABLE_CASES[case]
    calls = tn.patch_answer(monkeypatch, make_answer()) if make_answer else tn.patch_answer(monkeypatch, tn.answered())
    _, _, third = three_roles(tn.make_deps(pipeline, m2)[0], corpus, make_raw())
    role_calls = len(calls)
    expected = tn.run(tn.make_deps(pipeline, m2)[0], make_raw())
    assert third.workflow == expected
    assert len(calls) == 2 * role_calls  # the M5 chain made as many M4 calls as the three roles did: 0 or 1
    assert role_calls <= 1 and third.workflow["route"] is not None and third.workflow["risk_reasons"]


def test_the_cases_cover_every_route_and_the_main_reason_codes(pipeline, m2, corpus, monkeypatch):
    seen = {}
    for case, (make_raw, make_answer) in TABLE_CASES.items():
        tn.patch_answer(monkeypatch, make_answer() if make_answer else tn.answered())
        _, _, third = three_roles(tn.make_deps(pipeline, m2)[0], corpus, make_raw())
        seen[case] = (third.workflow["route"], tuple(third.workflow["risk_reasons"]))
    assert {route for route, _ in seen.values()} == {"clarify", "refuse", "auto_log", "human_approval"}
    reasons = {code for _, codes in seen.values() for code in codes}
    assert {"intake_failed", "unknown_asset", "unsafe_or_refused_request", "minor_c_asset", "safety_recommendation",
            "data_quality", "uncertain_no_recommendation", "default_safe"} <= reasons
    assert seen["criticality C answered"] == ("auto_log", ("minor_c_asset",))


def test_recommendation_role_never_calls_m4_even_when_manual_rag_did_not_run(pipeline, m2, corpus):
    class Counting:
        name, calls = "counting", 0

        def generate(self, messages):
            Counting.calls += 1
            raise AssertionError("the recommendation role called the answer model")

    deps, _ = tn.make_deps(pipeline, m2, answer_model=Counting())  # the real, unpatched M4 answer_question
    first = intake(deps, tn.record())
    skipped = tm.RecommendationRequest(run_id=first.run_id, record_id=first.record_id, workflow=first.workflow)
    result = tr.MaintenanceRecommendationRole(deps).run(skipped)
    assert Counting.calls == 0 and result.workflow["recommendation"] is None
    assert [(e["node"], e["kind"], e["detail"]) for e in result.workflow["errors"]] == [
        ("recommend", "recommendation_failed", "ManualRagNotRun")]
    assert result.workflow["route"] == "human_approval"  # never auto-logged without an answer
    assert "uncertain_no_recommendation" in result.workflow["risk_reasons"]


def test_recommendation_role_without_m4_uses_no_retriever_or_model(pipeline, m2):
    class Explodes:
        def __getattr__(self, name):
            raise AssertionError("the recommendation role touched the retriever or the model")

    deps, _ = tn.make_deps(pipeline, m2, retriever=Explodes(), reranker=Explodes(), answer_model=Explodes())
    good, _ = tn.make_deps(pipeline, m2)
    state = tn.run(good, tn.record(), upto=("intake", "context", "recommend"))
    result = tr.MaintenanceRecommendationRole(deps).run(tm.RecommendationRequest(
        run_id=state["run_id"], record_id=state["record_id"], workflow=state,
        evidence=ra.CorpusEvidence(CHUNKS).resolve(st.validate_state(state).recommendation.citations)))
    assert result.workflow["route"] in ("auto_log", "human_approval")


def test_recommendation_role_is_deterministic_idempotent_and_takes_no_action(pipeline, m2, corpus):
    scenario, deps, _ = scenario_deps(pipeline, m2, "minor_belt_auto_log")
    _, second, third = three_roles(deps, corpus, scenario.record)
    assert recommend(deps, second) == third
    assert third.workflow["route"] == "auto_log" and third.workflow["actions"] == [] and third.workflow["outcome"] is None
    with pytest.raises(ValueError, match="no route and no action"):  # a routed state cannot be routed again
        tm.RecommendationRequest(run_id=third.run_id, record_id=third.record_id, workflow=third.workflow,
                                 evidence=second.evidence)


def test_recommendation_request_must_carry_the_evidence_of_this_recommendation(pipeline, m2, corpus):
    scenario, deps, _ = scenario_deps(pipeline, m2, "minor_belt_auto_log")
    second = rag(deps, corpus, intake(deps, scenario.record))
    other = ra.CorpusEvidence(CHUNKS).resolve([st.Citation(chunk_id="manual-chiller#s4-01", doc_slug="manual-chiller")])
    for evidence, match in ((None, "exactly when there is a recommendation"), (other, "exactly the chunks")):
        with pytest.raises(ValueError, match=match):
            tm.RecommendationRequest(run_id=second.run_id, record_id=second.record_id, workflow=second.workflow,
                                     evidence=evidence)
    role = tr.MaintenanceRecommendationRole(deps)
    for bad in (second.workflow, None, tm.ManualRagRequest(run_id=second.run_id, record_id=second.record_id,
                                                           workflow=intake(deps, scenario.record).workflow)):
        with pytest.raises(TypeError, match="RecommendationRequest"):
            role.run(bad)


def test_roles_do_not_modify_their_requests(pipeline, m2, corpus):
    scenario, deps, _ = scenario_deps(pipeline, m2, "minor_belt_auto_log")
    first = intake(deps, scenario.record)
    before = first.model_dump(mode="json")
    second = rag(deps, corpus, first)
    middle = second.model_dump(mode="json")
    recommend(deps, second)
    assert first.model_dump(mode="json") == before and second.model_dump(mode="json") == middle
