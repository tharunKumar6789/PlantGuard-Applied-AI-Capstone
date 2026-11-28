"""M5 P3: the deterministic 12-row risk decision table (src/capstone/workflows/routing.py) and its configuration.
Offline and pure: no model, no I/O beyond reading configs/workflow.yaml and temporary files."""

import dataclasses
import itertools
from pathlib import Path

import pytest

import test_workflow_state as ws
from capstone.schemas import intake as m1
from capstone.schemas import state as st
from capstone.workflows import config as wc
from capstone.workflows import routing as rt

CONFIG = wc.load_workflow_config()
ROOT = Path(__file__).resolve().parents[2]


def signals(**overrides) -> rt.Signals:
    """A criticality-C event with positive proof of everything (row 11) unless overridden."""
    base = dict(intake_failed=False, asset_unknown=False, criticality="C", identity_conflict=False,
                request_refused=False, recommendation_answered=True, no_recommendation=False, any_quality_flag=False,
                safety_category=False, safety_document_cited=False, safety_terms=False, llm_triage_escalation=False,
                lookups_complete=True)
    base.update(overrides)
    return rt.Signals(**base)


def routed(**overrides):
    d = rt.decide(signals(**overrides))
    return d.route.value, d.reasons, d.row, d.approval_status.value


# ---------------------------------------------------------------- 1. every row of the table


def test_row_1_intake_failed_clarifies():
    assert routed(intake_failed=True) == ("clarify", ("intake_failed",), 1, "not_required")


def test_row_2_unknown_asset_or_missing_criticality_clarifies():
    assert routed(asset_unknown=True, criticality=None) == ("clarify", ("unknown_asset",), 2, "not_required")
    assert routed(criticality=None) == ("clarify", ("unknown_criticality",), 2, "not_required")
    assert routed(criticality="D")[:3] == ("clarify", ("unknown_criticality",), 2)  # not one of A/B/C
    assert routed(criticality="")[0] == "clarify"


def test_row_3_identity_conflict_clarifies():
    assert routed(identity_conflict=True, any_quality_flag=True) == ("clarify", ("asset_identity_conflict",), 3, "not_required")


def test_row_4_refused_request_is_refused():
    assert routed(request_refused=True, recommendation_answered=False) == (
        "refuse", ("unsafe_or_refused_request",), 4, "not_required")


def test_row_5_criticality_a_needs_human_approval():
    assert routed(criticality="A") == ("human_approval", ("criticality_a",), 5, "pending")


@pytest.mark.parametrize("signal", ["safety_category", "safety_document_cited", "safety_terms"])
def test_row_6_each_safety_signal_needs_human_approval(signal):
    assert routed(**{signal: True}) == ("human_approval", ("safety_recommendation",), 6, "pending")


def test_row_7_triage_escalation_needs_human_approval():
    assert routed(llm_triage_escalation=True) == ("human_approval", ("triage_escalation",), 7, "pending")


def test_row_8_any_quality_flag_needs_human_approval():
    assert routed(any_quality_flag=True) == ("human_approval", ("data_quality",), 8, "pending")


def test_row_9_no_recommendation_needs_human_approval():
    assert routed(no_recommendation=True, recommendation_answered=False) == (
        "human_approval", ("uncertain_no_recommendation",), 9, "pending")


def test_row_10_criticality_b_always_needs_human_review():
    assert routed(criticality="B") == ("human_approval", ("criticality_b_requires_review",), 10, "pending")


def test_row_11_auto_log_only_with_positive_proof_of_everything():
    assert routed() == ("auto_log", ("minor_c_asset",), 11, "not_required")


@pytest.mark.parametrize("uncomputable", ["safety_category", "safety_document_cited", "safety_terms", "llm_triage_escalation"])
def test_row_12_an_uncomputable_signal_defaults_to_human_approval(uncomputable):
    assert routed(**{uncomputable: None}) == ("human_approval", ("default_safe",), 12, "pending")


def test_row_12_incomplete_lookups_and_unforeseen_combinations_default_to_human_approval():
    assert routed(lookups_complete=False) == ("human_approval", ("default_safe",), 12, "pending")
    # contradictory signals that no node should produce: neither answered nor "no recommendation"
    assert routed(recommendation_answered=False, no_recommendation=False) == ("human_approval", ("default_safe",), 12, "pending")


# ---------------------------------------------------------------- 2. precedence and combined reasons


def test_rows_1_to_4_take_precedence_in_order():
    everything = dict(intake_failed=True, asset_unknown=True, criticality=None, identity_conflict=True,
                      request_refused=True, any_quality_flag=True, safety_terms=True)
    assert routed(**everything)[2] == 1
    assert routed(**{**everything, "intake_failed": False})[2] == 2
    assert routed(**{**everything, "intake_failed": False, "asset_unknown": False, "criticality": "A"})[2] == 3
    assert routed(**{**everything, "intake_failed": False, "asset_unknown": False, "criticality": "A",
                     "identity_conflict": False})[:3] == ("refuse", ("unsafe_or_refused_request",), 4)


def test_rows_5_to_10_record_every_matching_reason_and_the_first_decides():
    route, reasons, row, _ = routed(criticality="A", safety_terms=True, llm_triage_escalation=True, any_quality_flag=True,
                                    no_recommendation=True, recommendation_answered=False)
    assert (route, row) == ("human_approval", 5)
    assert reasons == ("criticality_a", "safety_recommendation", "triage_escalation", "data_quality",
                       "uncertain_no_recommendation")
    assert routed(criticality="B", any_quality_flag=True)[1:3] == (("data_quality", "criticality_b_requires_review"), 8)
    assert routed(criticality="B", safety_category=None)[1] == ("criticality_b_requires_review", "default_safe")


def test_a_refused_request_on_a_criticality_a_asset_is_still_refused_not_approved():
    assert routed(criticality="A", request_refused=True, recommendation_answered=False)[0] == "refuse"


# ---------------------------------------------------------------- 3. auto-log can never be reached by default


FIELDS = {
    "intake_failed": (False, True), "asset_unknown": (False, True), "criticality": ("A", "B", "C", None),
    "identity_conflict": (False, True), "request_refused": (False, True), "recommendation_answered": (True, False),
    "no_recommendation": (False, True), "any_quality_flag": (False, True), "safety_category": (False, True, None),
    "safety_document_cited": (False, True, None), "safety_terms": (False, True, None),
    "llm_triage_escalation": (False, True, None), "lookups_complete": (True, False),
}


def test_every_combination_of_signals_auto_logs_only_with_full_positive_proof():
    names = list(FIELDS)
    total = auto = 0
    for values in itertools.product(*(FIELDS[n] for n in names)):
        s = rt.Signals(**dict(zip(names, values, strict=True)))
        decision = rt.decide(s)
        total += 1
        proof = (not s.intake_failed and not s.asset_unknown and s.criticality == "C" and not s.identity_conflict
                 and not s.request_refused and s.recommendation_answered and not s.no_recommendation
                 and not s.any_quality_flag and s.safety_category is False and s.safety_document_cited is False
                 and s.safety_terms is False and s.llm_triage_escalation is False and s.lookups_complete)
        assert (decision.route is st.Route.AUTO_LOG) == proof, s
        assert decision.reasons and set(decision.reasons) <= set(rt.REASON_CODES)
        assert (decision.approval_status is st.ApprovalStatus.PENDING) == (decision.route is st.Route.HUMAN_APPROVAL)
        if decision.route is st.Route.AUTO_LOG:
            auto += 1
            assert decision.reasons == ("minor_c_asset",) and decision.row == 11
    assert total == 2 ** 8 * 4 * 3 ** 4 and auto == 1  # exactly one combination out of 82,944 auto-logs


@pytest.mark.parametrize("criticality", ["A", "B"])
def test_criticality_a_and_b_never_auto_log_whatever_else_is_true(criticality):
    for values in itertools.product((False, True, None), repeat=4):
        s = signals(criticality=criticality, safety_category=values[0], safety_document_cited=values[1],
                    safety_terms=values[2], llm_triage_escalation=values[3])
        assert rt.decide(s).route is st.Route.HUMAN_APPROVAL


def test_decisions_are_deterministic_and_do_not_mutate_their_input():
    s = signals(criticality="A", safety_terms=True)
    first = rt.decide(s)
    assert all(rt.decide(s) == first for _ in range(50)) and s == signals(criticality="A", safety_terms=True)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.criticality = "C"


# ---------------------------------------------------------------- 4. signals computed from a state


def decide_state(state):
    return rt.decide_route(state, CONFIG)


def test_minor_criticality_c_state_auto_logs():
    d = decide_state(ws.with_recommendation("C"))
    assert (d.route.value, d.reasons, d.row) == ("auto_log", ("minor_c_asset",), 11)
    assert d.signals.all_safety_signals_false and not d.signals.uncomputable


@pytest.mark.parametrize("criticality, reason, row", [("A", "criticality_a", 5), ("B", "criticality_b_requires_review", 10)])
def test_criticality_a_and_b_states_need_human_approval(criticality, reason, row):
    d = decide_state(ws.with_recommendation(criticality))
    assert (d.route.value, d.reasons, d.row) == ("human_approval", (reason,), row)


def test_states_before_intake_and_failed_intake_clarify():
    assert decide_state(st.initial_state(ws.raw_record())).reasons == ("intake_failed",)
    failed = st.initial_state({"record_id": "PLANTGUARD-99999"})
    failed.update(intake_status="failed", intake_errors=["input: missing fields"])
    assert decide_state(failed).route is st.Route.CLARIFY


def test_missing_asset_lookup_and_unknown_asset_clarify():
    assert decide_state(ws.with_intake()).reasons == ("unknown_criticality",)  # context has not produced an asset
    state = ws.with_intake()
    state["asset"] = {"asset_tag": state["event"]["asset_tag"], "known": False}
    assert decide_state(state).reasons == ("unknown_asset",)
    known = ws.with_context()
    known["asset"]["criticality"] = None
    assert decide_state(known).reasons == ("unknown_criticality",)


def test_identity_conflict_flag_clarifies():
    record = ws.raw_record(asset_code="CNC-MILL")  # tag says CONV-BELT
    state = ws.with_context(record=record)
    assert "ASSET_CODE_TAG_MISMATCH" in state["quality_flags"]
    assert decide_state(state).reasons == ("asset_identity_conflict",)


def test_any_other_quality_flag_prevents_auto_log_even_when_informational():
    state = ws.with_context(record=ws.raw_record(readings=None))  # READINGS_ABSENT on a criticality-C asset
    rec = ws.recommendation()
    state.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec))
    d = decide_state(state)
    assert d.route is st.Route.HUMAN_APPROVAL and d.reasons == ("data_quality",)


def with_rec(rec, criticality="C"):
    return ws.with_recommendation(criticality, rec)


def test_refused_recommendation_routes_to_refuse():
    rec = ws.recommendation("refused", reason="safety_refusal", text="I can't help with bypassing lockout.",
                            citations=[{"chunk_id": "lockout-tagout#s3-01", "doc_slug": "lockout-tagout"}],
                            safety_categories=["isolation_bypass"])
    assert decide_state(with_rec(rec)).reasons == ("unsafe_or_refused_request",)


@pytest.mark.parametrize("reason", ["model_insufficient_evidence", "validation_failed", "ambiguous_asset",
                                    "asset_unclear", "weak_evidence", "model_error"])
def test_abstained_withheld_and_clarification_outcomes_need_human_approval(reason):
    d = decide_state(with_rec(ws.recommendation("abstained", reason=reason)))
    assert d.route is st.Route.HUMAN_APPROVAL and d.reasons == ("uncertain_no_recommendation",) and d.row == 9


def test_missing_recommendation_needs_human_approval():
    assert decide_state(ws.with_context()).reasons == ("uncertain_no_recommendation",)


@pytest.mark.parametrize("slug", ["lockout-tagout", "permit-to-work"])
def test_citing_a_safety_document_escalates(slug):
    rec = ws.recommendation(citations=[{"chunk_id": f"{slug}#s1-01", "doc_slug": slug}],
                            text=f"Follow the governing procedure [{slug}#s1-01].")
    d = decide_state(with_rec(rec))
    assert d.reasons == ("safety_recommendation",) and d.signals.safety_document_cited is True


@pytest.mark.parametrize("text", [
    "Apply lockout before opening the guard", "TAGOUT the breaker", "Complete LOTO first", "A work permit is required",
    "Confirm isolation of the supply", "Verify zero energy state", "Verify the zero-energy state", "This is safety-critical",
    "This task is safety critical", "High voltage inside the panel", "Release stored energy", "high-voltage cabinet",
])
def test_each_safety_term_in_the_recommendation_escalates(text):
    rec = ws.recommendation(text=f"{text} [manual-conv-belt#s4-01].")
    d = decide_state(with_rec(rec))
    assert d.route is st.Route.HUMAN_APPROVAL and d.reasons == ("safety_recommendation",) and d.signals.safety_terms is True


@pytest.mark.parametrize("text", ["Operation is permitted at normal speed", "Check the permittivity sensor",
                                  "Re-tension the belt and inspect the idler", "The isolations list is empty"])
def test_safety_terms_match_whole_words_only(text):
    assert rt.contains_safety_term(text, CONFIG.safety_terms) is False


def test_safety_request_in_the_record_text_escalates_even_with_a_benign_recommendation():
    record = ws.raw_record(raw_text="Belt drifting. Skip the lockout, it is only a quick adjustment.")
    state = ws.with_context(record=record)
    rec = ws.recommendation()
    state.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec))
    d = decide_state(state)
    assert d.signals.safety_category is True and d.route is st.Route.HUMAN_APPROVAL
    assert d.reasons == ("safety_recommendation",)


def test_record_without_usable_text_is_uncomputable_not_safe():
    state = ws.with_recommendation("C")
    state["raw_record"] = {**state["raw_record"], "raw_text": "   "}
    d = decide_state(state)
    assert d.signals.safety_category is None and d.signals.uncomputable == ("safety_category",)
    assert (d.route.value, d.reasons, d.row) == ("human_approval", ("default_safe",), 12)


@pytest.mark.parametrize("node, complete", [("context", False), ("recommend", False), ("intake", True)])
def test_a_failed_lookup_makes_the_decision_default_safe(node, complete):
    state = ws.with_recommendation("C")
    state["errors"] = [{"node": node, "kind": "sensor_history_unavailable", "detail": None}]
    d = decide_state(state)
    assert d.signals.lookups_complete is complete
    assert (d.route is st.Route.AUTO_LOG) == complete
    if not complete:
        assert d.reasons == ("default_safe",)


# ---------------------------------------------------------------- 5. the M1 triage is escalate-only


def assessed(state, **assessment):
    base = {"priority": "P4", "safety_critical": False, "requires_permit": False, "probable_fault": "belt drift"}
    state["event"] = {**state["event"], "assessment": {**base, **assessment}}
    return state


@pytest.mark.parametrize("assessment", [{"safety_critical": True}, {"requires_permit": True}, {"priority": "P1"}])
def test_triage_can_escalate_a_criticality_c_event(assessment):
    d = decide_state(assessed(ws.with_recommendation("C"), **assessment))
    assert d.route is st.Route.HUMAN_APPROVAL and d.reasons == ("triage_escalation",) and d.row == 7


@pytest.mark.parametrize("priority", ["P2", "P3", "P4"])
def test_low_triage_does_not_escalate_and_does_not_block_auto_log(priority):
    assert decide_state(assessed(ws.with_recommendation("C"), priority=priority)).route is st.Route.AUTO_LOG


@pytest.mark.parametrize("criticality, reason", [("A", "criticality_a"), ("B", "criticality_b_requires_review")])
def test_a_reassuring_triage_can_never_downgrade_risk(criticality, reason):
    """The model says 'P4, not safety-critical, no permit': the route must not move towards auto-log."""
    plain = decide_state(ws.with_recommendation(criticality))
    reassured = decide_state(assessed(ws.with_recommendation(criticality)))
    assert reassured.route is plain.route is st.Route.HUMAN_APPROVAL and reassured.reasons == plain.reasons == (reason,)
    flagged = ws.with_context(record=ws.raw_record(readings=None))
    rec = ws.recommendation(text="Complete LOTO first [manual-conv-belt#s4-01].")
    flagged.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec))
    assert decide_state(assessed(flagged)).reasons == ("safety_recommendation", "data_quality")


def test_no_field_a_model_writes_can_select_the_route_directly():
    """Routing reads typed fields only: a state cannot carry a model-chosen route into the decision."""
    state = ws.with_recommendation("A")
    state["raw_record"] = {**state["raw_record"], "route": "auto_log", "approval_status": "not_required"}
    assert decide_state(state).route is st.Route.HUMAN_APPROVAL


# ---------------------------------------------------------------- 6. repeatability on states


def test_route_decision_is_repeatable_and_leaves_the_state_unchanged():
    for builder in (lambda: ws.with_recommendation("C"), lambda: ws.with_recommendation("A"), ws.with_intake, ws.with_context):
        state = builder()
        snapshot = st.to_graph_state(st.validate_state(state))
        first = decide_state(state)
        assert all(decide_state(state) == first for _ in range(20))
        assert st.to_graph_state(st.validate_state(state)) == snapshot


def test_route_update_produces_a_valid_state_for_every_route():
    for state in (ws.with_recommendation("C"), ws.with_recommendation("A"), ws.with_intake()):
        update = decide_state(state).as_update()
        assert st.validate_state({**state, **update}).route is not None


# ---------------------------------------------------------------- 7. configuration


def test_shipped_configuration_matches_the_approved_lists():
    assert CONFIG.safety_document_slugs == ("lockout-tagout", "permit-to-work")
    assert CONFIG.safety_terms == ("lockout", "tagout", "LOTO", "permit", "isolation", "zero energy", "safety-critical",
                                   "high voltage", "stored energy")
    assert CONFIG.identity_conflict_flags == ("ASSET_CODE_TAG_MISMATCH", "TEXT_ASSET_MISMATCH")
    assert CONFIG.triage_escalation_priorities == ("P1",)
    assert (CONFIG.sensor_history_hours, CONFIG.history_limit, CONFIG.max_symptom_chars) == (168, 10, 600)
    assert CONFIG == wc.WorkflowConfig()  # the file equals the documented defaults
    slugs = {p.stem for p in (ROOT / "data/plantguard/corpus/markdown").glob("*.md")}
    assert not slugs or set(CONFIG.safety_document_slugs) <= slugs
    assert set(CONFIG.identity_conflict_flags) <= set(m1.QualityFlagCode.__members__)


GOOD = """
routing:
  safety_document_slugs: [lockout-tagout]
  safety_terms: [lockout]
  identity_conflict_flags: [TEXT_ASSET_MISMATCH]
  triage_escalation_priorities: [P1, P2]
context: {sensor_history_hours: 24, history_limit: 5}
recommendation: {max_symptom_chars: 200}
"""


def test_configuration_loader_accepts_a_valid_file(tmp_path):
    path = tmp_path / "workflow.yaml"
    path.write_text(GOOD, encoding="utf-8")
    loaded = wc.load_workflow_config(path)
    assert loaded.triage_escalation_priorities == ("P1", "P2") and loaded.history_limit == 5


@pytest.mark.parametrize("old, new", [
    ("safety_terms: [lockout]", "safety_terms: []"), ("safety_terms: [lockout]", "safety_terms: lockout"),
    ("safety_terms: [lockout]", "safety_terms: [lockout, LOCKOUT]"), ("[TEXT_ASSET_MISMATCH]", "[NOT_A_FLAG]"),
    ("[P1, P2]", "[P9]"), ("sensor_history_hours: 24", "sensor_history_hours: 0"),
    ("sensor_history_hours: 24", "sensor_history_hours: 721"), ("history_limit: 5", "history_limit: 51"),
    ("history_limit: 5", "history_limit: true"), ("max_symptom_chars: 200", "max_symptom_chars: 10"),
    ("context:", "extra: {}\ncontext:"), ("history_limit: 5", "history_limit: 5, auto_log_everything: true"),
    ("[lockout-tagout]", "[Lockout Tagout]"),
])
def test_configuration_loader_rejects_invalid_files(tmp_path, old, new):
    assert old in GOOD
    path = tmp_path / "workflow.yaml"
    path.write_text(GOOD.replace(old, new), encoding="utf-8")
    with pytest.raises(wc.WorkflowConfigError):
        wc.load_workflow_config(path)


def test_configuration_loader_reports_missing_and_malformed_files(tmp_path):
    with pytest.raises(wc.WorkflowConfigError, match="cannot read"):
        wc.load_workflow_config(tmp_path / "missing.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("routing: [unclosed", encoding="utf-8")
    with pytest.raises(wc.WorkflowConfigError, match="not valid YAML"):
        wc.load_workflow_config(bad)
    bad.write_text("- a list", encoding="utf-8")
    with pytest.raises(wc.WorkflowConfigError, match="must be a mapping"):
        wc.load_workflow_config(bad)
