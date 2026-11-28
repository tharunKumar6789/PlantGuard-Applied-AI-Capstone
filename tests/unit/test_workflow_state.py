"""M5 P2: typed workflow state (src/capstone/schemas/state.py). Offline; no model, no I/O beyond temporary files.

Covers: enums, identity, initial state, the valid state at every stage of the workflow, each cross-field rule
(invalid and contradictory combinations), boundaries, JSON purity, and LangGraph checkpoint compatibility (serializer
round trip and a real SQLite checkpoint written and re-read through a second connection)."""

import copy
import json
import sqlite3
from datetime import UTC, datetime

import pytest

import test_intake_schema as intake_helpers
from capstone.schemas import intake as m1
from capstone.schemas import state as st

HASH = "a" * 64
REVIEW_ID = "HR-0123456789AB"


# ---------------------------------------------------------------- builders


def raw_record(**overrides):
    record = intake_helpers.record(asset_code="CONV-BELT", asset_tag="VPW-CONV-BELT-01",
                                   raw_text="Belt tracking slightly off, no alarm.",
                                   readings={"vibration_mm_s": 2.1, "temp_c": 40.0, "pressure_bar": None, "current_a": 9.0})
    record.update(overrides)
    return record


def event_for(record) -> dict:
    event = m1.build_event(intake_helpers.parse(record), m1.TextExtraction(), intake_helpers.RULES)
    return event.model_dump(mode="json")


def recommendation(status="answered", **overrides) -> dict:
    base = {"status": status, "reason": None, "text": "Check belt tracking and re-tension [manual-conv-belt#s4-01].",
            "citations": [{"chunk_id": "manual-conv-belt#s4-01", "doc_slug": "manual-conv-belt", "source": "section 4"}],
            "safety_categories": [], "issues": []}
    if status != "answered":
        base.update(reason="model_insufficient_evidence", text="", citations=[])
    base.update(overrides)
    return base


def with_intake(record=None) -> dict:
    record = record or raw_record()
    state = st.initial_state(record)
    event = event_for(record)
    state.update(intake_status="ok", event=event, event_id=event["event_id"])
    return state


def with_context(criticality="C", record=None) -> dict:
    state = with_intake(record)
    event = state["event"]
    flags = sorted({f["code"] for f in event["checks"]["quality_flags"]} | {f["code"] for f in event["reconciliation_flags"]})
    state.update(asset={"asset_tag": event["asset_tag"], "asset_code": event["asset_code"], "known": True,
                        "criticality": criticality},
                 quality_flags=flags, sensor_summary={"points": 12, "max_vibration_mm_s": 2.4},
                 history=[{"kind": "episodic", "content": "belt re-tensioned"}])
    return state


def with_recommendation(criticality="C", rec=None) -> dict:
    state = with_context(criticality)
    rec = rec or recommendation()
    state.update(question="VPW-CONV-BELT-01: belt tracking slightly off. Causes and corrective actions?",
                 recommendation=rec, recommendation_hash=st.recommendation_hash(rec))
    return state


def routed(route, reasons, approval_status, criticality="C", rec=None) -> dict:
    state = with_recommendation(criticality, rec)
    state.update(route=route, risk_reasons=list(reasons), approval_status=approval_status)
    return state


def action(state, action_type, status="created", **overrides) -> dict:
    record = {"action_type": action_type, "action_key": "b" * 64, "status": status, "record_id": state["record_id"],
              "recommendation_hash": state["recommendation_hash"], "review_id": None}
    if action_type == "request_human_review":
        record.update(review_id=REVIEW_ID, recommendation_hash=None, action_key="c" * 64)
    if action_type == "approved":
        record.update(action_key="d" * 64)
    record.update(overrides)
    return record


def decision(state, choice="approve", **overrides) -> dict:
    record = {"run_id": state["run_id"], "record_id": state["record_id"],
              "recommendation_hash": state["recommendation_hash"], "decision": choice, "approver": "Asha Rao",
              "note": "" if choice == "approve" else "Not now: line must keep running.",
              "decided_at": datetime(2026, 11, 22, 9, 30, tzinfo=UTC).isoformat()}
    record.update(overrides)
    return record


def awaiting(criticality="A") -> dict:
    state = routed("human_approval", ["criticality_a"], "pending", criticality)
    state.update(status="awaiting_approval", actions=[action(state, "request_human_review")])
    return state


def approved_completed() -> dict:
    state = awaiting()
    state.update(approval_status="approved", approval=decision(state), status="completed", outcome="approved_recorded",
                 actions=state["actions"] + [action(state, "approved")])
    return state


def invalid(state, match):
    with pytest.raises(st.StateError, match=match):
        st.validate_state(state)


# ---------------------------------------------------------------- 1. enums and identity


def test_enum_values_are_the_designed_vocabulary():
    assert [r.value for r in st.Route] == ["clarify", "refuse", "auto_log", "human_approval"]
    assert [a.value for a in st.ApprovalStatus] == ["not_required", "pending", "approved", "rejected"]
    assert [a.value for a in st.ActionStatus] == ["created", "existing"]
    assert [a.value for a in st.ActionType] == ["log_minor_issue", "request_human_review", "approved"]
    assert [s.value for s in st.RunStatus] == ["running", "awaiting_approval", "completed", "failed"]
    assert [o.value for o in st.Outcome] == ["clarification_requested", "refused", "logged", "approved_recorded", "rejected"]
    assert [d.value for d in st.Decision] == ["approve", "reject"]
    assert [r.value for r in st.RecommendationStatus] == ["answered", "abstained", "refused"]


def test_run_id_is_stable_and_bound_to_the_record():
    a, b = st.run_id_for("PLANTGUARD-00000"), st.run_id_for("PLANTGUARD-00001")
    assert a == st.run_id_for("PLANTGUARD-00000") and a != b
    assert st.RUN_ID_PATTERN and a.startswith("RUN-") and len(a) == 16 and a[4:] == a[4:].upper()


@pytest.mark.parametrize("bad", ["", " ", "a b", "-x", "x" * 101, "id\n1", None, 7])
def test_run_id_rejects_unusable_record_ids(bad):
    with pytest.raises(st.StateError):
        st.run_id_for(bad)


def test_record_id_boundary_length():
    assert st.run_id_for("x" * 100)
    assert st.validate_state(st.initial_state({"record_id": "x" * 100})).record_id == "x" * 100


# ---------------------------------------------------------------- 2. initial state


def test_initial_state_is_valid_complete_and_plain_json():
    record = raw_record()
    state = st.initial_state(record)
    model = st.validate_state(state)
    assert set(state) == set(st.WorkflowState.model_fields) == set(st.WorkflowStateDict.__annotations__)
    assert state["schema_version"] == st.SCHEMA_VERSION == 1 and state["run_id"] == st.run_id_for(record["record_id"])
    assert (state["status"], state["outcome"], state["route"], state["approval_status"]) == ("running", None, None, None)
    assert state["actions"] == [] and state["errors"] == [] and state["history"] == [] and state["event"] is None
    assert model.usage.model_calls == 0 and json.loads(json.dumps(state)) == state


def test_initial_state_copies_the_record_and_shares_no_mutable_defaults():
    record = raw_record()
    first, second = st.initial_state(record), st.initial_state(record)
    first["actions"].append("x")
    first["raw_record"]["readings"]["temp_c"] = 999
    assert second["actions"] == [] and second["raw_record"]["readings"]["temp_c"] == 40.0
    assert record["readings"]["temp_c"] == 40.0  # the caller's record is never modified
    assert st.initial_state(raw_record())["errors"] is not st.initial_state(raw_record())["errors"]


@pytest.mark.parametrize("record, match", [
    ("not a mapping", "JSON object"), ({"event_id": "VPW-E-000001"}, "needs a record_id"),
    ({"record_id": 12}, "needs a record_id"), ({"record_id": "bad id"}, "record_id must be"),
    ({"record_id": "R-1", "x": float("nan")}, "plain JSON"), ({"record_id": "R-1", "x": {1, 2}}, "plain JSON"),
])
def test_initial_state_rejects_unusable_records(record, match):
    with pytest.raises(st.StateError, match=match):
        st.initial_state(record)


def test_a_record_that_is_not_a_valid_intake_record_still_gets_a_run():
    state = st.initial_state({"record_id": "PLANTGUARD-99999", "raw_text": ""})  # M1 intake will fail it later
    state.update(intake_status="failed", intake_errors=["input: raw_text must not be empty"])
    assert st.validate_state(state).intake_status is m1.ResultStatus.FAILED


# ---------------------------------------------------------------- 3. valid states at every stage


def test_every_stage_of_the_auto_log_path_is_valid():
    for state in (with_intake(), with_context(), with_recommendation()):
        assert st.validate_state(state).status is st.RunStatus.RUNNING
    done = routed("auto_log", ["minor_c_asset"], "not_required")
    done.update(status="completed", outcome="logged", actions=[action(done, "log_minor_issue")])
    model = st.validate_state(done)
    assert model.route is st.Route.AUTO_LOG and model.actions[0].status is st.ActionStatus.CREATED
    assert isinstance(model.event, m1.MaintenanceEvent) and model.asset.criticality == "C"


def test_human_approval_path_pending_approved_and_rejected_are_valid():
    assert st.validate_state(awaiting()).approval_status is st.ApprovalStatus.PENDING
    assert st.validate_state(approved_completed()).outcome is st.Outcome.APPROVED_RECORDED
    rejected = awaiting()
    rejected.update(approval_status="rejected", approval=decision(rejected, "reject"), status="completed",
                    outcome="rejected")
    model = st.validate_state(rejected)
    assert model.approval.decision is st.Decision.REJECT and model.approval.approver == "Asha Rao"


def test_clarify_refuse_and_failed_states_are_valid():
    clarify = st.initial_state({"record_id": "PLANTGUARD-99999"})
    clarify.update(intake_status="failed", intake_errors=["input: missing fields"], route="clarify",
                   risk_reasons=["intake_failed"], approval_status="not_required", status="completed",
                   outcome="clarification_requested")
    assert st.validate_state(clarify).route is st.Route.CLARIFY
    refused = routed("refuse", ["unsafe_or_refused_request"], "not_required",
                     rec=recommendation("refused", reason="safety_refusal", text="I can't help with bypassing lockout.",
                                        citations=[{"chunk_id": "lockout-tagout#s3-01", "doc_slug": "lockout-tagout"}],
                                        safety_categories=["isolation_bypass"]))
    refused.update(status="completed", outcome="refused")
    assert st.validate_state(refused).recommendation.status is st.RecommendationStatus.REFUSED
    failed = with_intake()
    failed.update(status="failed", errors=[{"node": "context", "kind": "lookup_error", "detail": "repository unavailable"}])
    assert st.validate_state(failed).errors[0].kind == "lookup_error"


def test_existing_action_status_records_an_idempotent_no_op():
    done = routed("auto_log", ["minor_c_asset"], "not_required")
    done.update(status="completed", outcome="logged", actions=[action(done, "log_minor_issue", status="existing")])
    assert st.validate_state(done).actions[0].status is st.ActionStatus.EXISTING


# ---------------------------------------------------------------- 4. schema, missing fields, unknown values


def test_schema_version_is_checked_first():
    state = st.initial_state(raw_record())
    for version in (None, 0, 2, "1"):
        invalid({**state, "schema_version": version}, "schema_version")
    missing = dict(state)
    del missing["schema_version"]
    invalid(missing, "schema_version")


@pytest.mark.parametrize("field", ["run_id", "record_id", "raw_record"])
def test_required_identity_fields_cannot_be_missing(field):
    state = st.initial_state(raw_record())
    del state[field]
    invalid(state, field)


def test_unknown_fields_and_non_mappings_are_rejected():
    invalid({**st.initial_state(raw_record()), "approved_by_model": True}, "approved_by_model")
    invalid(["not", "a", "state"], "mapping")


@pytest.mark.parametrize("field, value", [
    ("route", "auto_approve"), ("approval_status", "granted"), ("status", "done"), ("outcome", "executed"),
    ("intake_status", "maybe"), ("quality_flags", ["NOT_A_FLAG"]),
])
def test_unknown_enum_values_are_rejected(field, value):
    invalid({**approved_completed(), field: value}, field)


def test_unknown_action_and_decision_values_are_rejected():
    state = approved_completed()
    bad_action = copy.deepcopy(state)
    bad_action["actions"][0]["action_type"] = "raise_purchase_order"
    invalid(bad_action, "action_type")
    bad_status = copy.deepcopy(state)
    bad_status["actions"][0]["status"] = "pending"
    invalid(bad_status, "status")
    bad_decision = copy.deepcopy(state)
    bad_decision["approval"]["decision"] = "auto"
    invalid(bad_decision, "decision")


# ---------------------------------------------------------------- 5. identity and intake rules


def test_run_id_must_belong_to_the_record():
    invalid({**st.initial_state(raw_record()), "run_id": st.run_id_for("PLANTGUARD-00009")}, "run_id does not belong")
    invalid({**st.initial_state(raw_record()), "run_id": "RUN-xyz"}, "run_id")


def test_raw_record_must_match_the_record_id_and_be_plain_json():
    state = st.initial_state(raw_record())
    invalid({**state, "raw_record": {**state["raw_record"], "record_id": "PLANTGUARD-00007"}}, "raw_record.record_id")
    invalid({**state, "raw_record": {"record_id": state["record_id"], "x": float("inf")}}, "plain JSON")


def test_intake_consistency_rules():
    ok = with_intake()
    invalid({**ok, "event": None}, "ok intake needs an event")
    invalid({**ok, "intake_errors": ["x"]}, "ok intake needs an event and no errors")
    invalid({**ok, "event_id": "VPW-E-000000"}, "event_id does not match")
    invalid({**ok, "intake_status": None}, "need an intake status")
    invalid({**ok, "intake_status": "failed"}, "failed intake")
    other = {**ok, "event": event_for(raw_record(record_id="PLANTGUARD-00042"))}
    invalid(other, "event.record_id does not match")
    start = st.initial_state(raw_record())
    invalid({**start, "intake_status": "failed"}, "at least one error")


# ---------------------------------------------------------------- 6. context and recommendation rules


def test_context_rules():
    state = with_context()
    invalid({**state, "asset": None}, "need the asset lookup")
    invalid({**state, "asset": {**state["asset"], "asset_tag": "VPW-CONV-BELT-02"}}, "does not match the event")
    invalid({**state, "quality_flags": ["CONTRADICTION"]}, "must equal the event's quality flag codes")
    invalid({**state, "asset": {"asset_tag": "VPW-CONV-BELT-01", "known": False, "criticality": "C"}}, "unknown asset")
    invalid({**state, "asset": {**state["asset"], "criticality": "D"}}, "criticality")
    invalid({**state, "history": [{"n": i} for i in range(st.MAX_HISTORY_ITEMS + 1)]}, "history")
    invalid({**state, "sensor_summary": {"x": float("nan")}}, "plain JSON")
    assert st.validate_state({**state, "history": [{"n": i} for i in range(st.MAX_HISTORY_ITEMS)]})
    unknown = {**state, "asset": {"asset_tag": "VPW-CONV-BELT-01", "known": False}}
    assert st.validate_state(unknown).asset.criticality is None


def test_flagged_event_must_carry_its_flags_in_the_state():
    record = raw_record(readings=None)  # READINGS_ABSENT
    state = with_context(record=record)
    assert "READINGS_ABSENT" in state["quality_flags"]
    invalid({**state, "quality_flags": []}, "must equal the event's quality flag codes")
    invalid({**state, "quality_flags": state["quality_flags"] * 2}, "cannot repeat")


def test_recommendation_rules_and_hash_binding():
    state = with_recommendation()
    invalid({**state, "recommendation_hash": HASH}, "does not match the recommendation")
    invalid({**state, "recommendation_hash": None}, "does not match the recommendation")
    invalid({**state, "recommendation": None}, "needs a recommendation")
    invalid({**state, "question": None}, "needs the question")
    changed = {**state, "recommendation": {**state["recommendation"], "text": state["recommendation"]["text"] + " Also X."}}
    invalid(changed, "does not match the recommendation")  # any change to the text breaks the binding
    for bad in (recommendation(text=""), recommendation(citations=[]), recommendation(reason="x_y"),
                recommendation("abstained", reason=None), recommendation(text="x" * (st.MAX_TEXT_CHARS + 1))):
        with pytest.raises(ValueError):
            st.Recommendation.model_validate(bad)
    assert st.recommendation_hash(recommendation()) == st.recommendation_hash(dict(reversed(list(recommendation().items()))))
    assert st.recommendation_hash(recommendation()) != st.recommendation_hash(recommendation(text="Other [manual-conv-belt#s4-01]."))


# ---------------------------------------------------------------- 7. route and approval rules


def test_route_needs_reasons_and_an_approval_status():
    state = with_recommendation()
    invalid({**state, "route": "auto_log", "approval_status": "not_required"}, "at least one reason")
    invalid({**state, "route": "auto_log", "risk_reasons": ["minor_c_asset"]}, "needs an approval status")
    invalid({**state, "risk_reasons": ["minor_c_asset"]}, "need a route")
    invalid({**state, "approval_status": "pending"}, "need a route")
    invalid({**routed("auto_log", ["a_b", "a_b"], "not_required")}, "cannot repeat")
    invalid({**routed("auto_log", ["Not A Code"], "not_required")}, "risk_reasons")


@pytest.mark.parametrize("criticality", ["A", "B"])
def test_auto_log_requires_criticality_c(criticality):
    invalid(routed("auto_log", ["minor_c_asset"], "not_required", criticality), "criticality-C")


def test_auto_log_requires_positive_proof_of_every_condition():
    good = routed("auto_log", ["minor_c_asset"], "not_required")
    assert st.validate_state(good)
    invalid({**good, "asset": {"asset_tag": "VPW-CONV-BELT-01", "known": False}}, "known criticality-C")
    invalid({**good, "asset": {**good["asset"], "criticality": None}}, "known criticality-C")
    flagged = with_context(record=raw_record(readings=None))
    rec = recommendation()
    flagged.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec), route="auto_log",
                   risk_reasons=["minor_c_asset"], approval_status="not_required")
    invalid(flagged, "any quality flag")
    for rec in (recommendation("abstained"), recommendation(safety_categories=["isolation_bypass"])):
        state = routed("auto_log", ["minor_c_asset"], "not_required", rec=rec)
        invalid(state, "answered recommendation|safety category")
    no_rec = with_context()
    no_rec.update(route="auto_log", risk_reasons=["minor_c_asset"], approval_status="not_required")
    invalid(no_rec, "answered recommendation")


@pytest.mark.parametrize("route", ["clarify", "refuse", "auto_log"])
def test_routes_without_approval_cannot_carry_one(route):
    state = routed(route, ["some_reason"], "pending")
    invalid(state, "takes no approval")
    state = routed(route, ["some_reason"], "not_required")
    state["approval"] = decision(state)
    invalid(state, "takes no approval")


def test_human_approval_lifecycle_rules():
    pending = awaiting()
    invalid({**pending, "approval_status": "not_required"}, "requires an approval")
    invalid({**pending, "approval": decision(pending)}, "pending approval has no decision")
    invalid({**pending, "approval_status": "approved"}, "needs its decision")
    invalid({**pending, "approval_status": "approved", "approval": decision(pending, "reject")}, "does not match the recorded decision")
    invalid({**pending, "approval_status": "rejected", "approval": decision(pending, "approve")}, "does not match the recorded decision")


@pytest.mark.parametrize("field, value", [
    ("run_id", st.run_id_for("PLANTGUARD-00077")), ("record_id", "PLANTGUARD-00077"), ("recommendation_hash", HASH),
])
def test_a_decision_must_be_bound_to_this_run_record_and_recommendation(field, value):
    state = approved_completed()
    state["approval"] = decision(state, **{field: value})
    invalid(state, "not bound to this run, record and recommendation")


@pytest.mark.parametrize("overrides", [
    {"approver": ""}, {"approver": "   "}, {"approver": "x" * (st.MAX_NAME_CHARS + 1)}, {"approver": "Asha\x07Rao"},
    {"decided_at": "2026-11-22T09:30:00"}, {"decision": "reject", "note": ""}, {"note": "x" * (st.MAX_DETAIL_CHARS + 1)},
    {"signature": "trust me"},
])
def test_decision_details_are_validated(overrides):
    state = approved_completed()
    with pytest.raises(ValueError):
        st.ApprovalDecision.model_validate(decision(state, **overrides))
    assert st.ApprovalDecision.model_validate(decision(state, approver="x" * st.MAX_NAME_CHARS))


# ---------------------------------------------------------------- 8. action rules


def test_an_approved_action_is_impossible_without_a_matching_approval():
    pending = awaiting()
    invalid({**pending, "actions": pending["actions"] + [action(pending, "approved")]}, "needs a matching approval decision")
    rejected = awaiting()
    rejected.update(approval_status="rejected", approval=decision(rejected, "reject"))
    invalid({**rejected, "actions": rejected["actions"] + [action(rejected, "approved")]}, "needs a matching approval decision")
    auto = routed("auto_log", ["minor_c_asset"], "not_required")
    invalid({**auto, "actions": [action(auto, "approved")]}, "needs a matching approval decision")


def test_actions_must_fit_the_route_record_and_recommendation():
    auto = routed("auto_log", ["minor_c_asset"], "not_required")
    invalid({**auto, "actions": [action(auto, "request_human_review")]}, "only allowed on the human_approval route")
    pending = awaiting()
    invalid({**pending, "actions": pending["actions"] + [action(pending, "log_minor_issue")]}, "only allowed on the auto_log route")
    invalid({**auto, "actions": [action(auto, "log_minor_issue", record_id="PLANTGUARD-00077")]}, "another record")
    invalid({**auto, "actions": [action(auto, "log_minor_issue", recommendation_hash=HASH)]}, "different recommendation")


def test_actions_cannot_repeat_a_key_or_a_type():
    state = approved_completed()
    twice = state["actions"] + [{**state["actions"][1], "action_key": "e" * 64}]
    invalid({**state, "actions": twice}, "cannot repeat")
    same_key = [state["actions"][0], {**state["actions"][1], "action_key": state["actions"][0]["action_key"]}]
    invalid({**state, "actions": same_key}, "cannot repeat")


@pytest.mark.parametrize("overrides", [
    {"action_key": "short"}, {"action_key": "G" * 64}, {"status": "done"}, {"review_id": REVIEW_ID},
    {"recommendation_hash": None}, {"extra": 1},
])
def test_action_record_field_rules(overrides):
    with pytest.raises(ValueError):
        st.ActionRecord.model_validate({"action_type": "log_minor_issue", "action_key": "b" * 64, "status": "created",
                                        "record_id": "PLANTGUARD-00000", "recommendation_hash": HASH, **overrides})


def test_review_request_needs_a_well_formed_review_id():
    base = {"action_type": "request_human_review", "action_key": "c" * 64, "status": "created",
            "record_id": "PLANTGUARD-00000"}
    assert st.ActionRecord.model_validate({**base, "review_id": REVIEW_ID})
    for bad in (None, "HR-123", "hr-0123456789ab"):
        with pytest.raises(ValueError):
            st.ActionRecord.model_validate({**base, "review_id": bad})


# ---------------------------------------------------------------- 9. status and outcome rules


def test_status_and_outcome_must_agree():
    done = approved_completed()
    invalid({**done, "status": "running"}, "only a completed run has one")
    invalid({**done, "outcome": None}, "completed run has an outcome")
    invalid({**with_intake(), "status": "failed"}, "needs at least one error")
    invalid({**done, "outcome": "logged"}, "does not match route")
    invalid({**done, "outcome": "rejected"}, "needs a rejection")
    invalid({**done, "actions": done["actions"][:1]}, "needs an approval and the approved action")


def test_awaiting_approval_needs_route_pending_status_and_the_review_request():
    pending = awaiting()
    invalid({**pending, "actions": []}, "needs the review request")
    auto = routed("auto_log", ["minor_c_asset"], "not_required")
    invalid({**auto, "status": "awaiting_approval"}, "needs the human_approval route")
    decided = approved_completed()
    invalid({**decided, "status": "awaiting_approval", "outcome": None}, "pending approval")


def test_logged_outcome_needs_the_log_action():
    done = routed("auto_log", ["minor_c_asset"], "not_required")
    invalid({**done, "status": "completed", "outcome": "logged"}, "needs the log_minor_issue action")


def test_error_and_usage_field_rules():
    for bad in ({"node": "Context", "kind": "x"}, {"node": "context", "kind": "x", "detail": "y" * (st.MAX_DETAIL_CHARS + 1)},
                {"node": "context"}):
        with pytest.raises(ValueError):
            st.WorkflowError.model_validate(bad)
    for bad in ({"model_calls": -1}, {"cost_usd": -0.1}, {"cost_usd": float("inf")}, {"tokens": 1}):
        with pytest.raises(ValueError):
            st.UsageTotals.model_validate(bad)
    assert st.UsageTotals.model_validate({"model_calls": 2, "prompt_tokens": 10, "completion_tokens": 5, "cost_usd": 0.0})


# ---------------------------------------------------------------- 10. immutability and conversion


def test_models_are_frozen_and_conversion_round_trips():
    model = st.validate_state(approved_completed())
    with pytest.raises(ValueError):
        model.route = st.Route.AUTO_LOG
    with pytest.raises(ValueError):
        model.approval.approver = "someone else"
    dumped = st.to_graph_state(model)
    assert json.loads(json.dumps(dumped)) == dumped  # plain JSON only
    assert st.validate_state(dumped) == model == st.validate_state(model)
    assert st.to_graph_state(st.validate_state(dumped)) == dumped  # stable fixed point
    dumped["actions"].append("x")
    assert len(st.to_graph_state(model)["actions"]) == 2  # each conversion returns fresh containers


# ---------------------------------------------------------------- 11. LangGraph checkpoint compatibility


STAGES = {"initial": lambda: st.initial_state(raw_record()), "intake": with_intake, "context": with_context,
          "recommendation": with_recommendation, "awaiting": awaiting, "approved": approved_completed}


@pytest.mark.parametrize("stage", sorted(STAGES))
def test_state_round_trips_through_the_langgraph_checkpoint_serializer(stage):
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    state = st.to_graph_state(st.validate_state(STAGES[stage]()))
    serializer = JsonPlusSerializer()
    restored = serializer.loads_typed(serializer.dumps_typed(state))
    assert restored == state and st.validate_state(restored) == st.validate_state(state)


def test_state_survives_a_real_sqlite_checkpoint_and_a_second_connection(tmp_path):
    """A one-node pass-through graph (test only; not the M5 workflow) writes the state through LangGraph's SQLite
    saver; a second connection to the same file reads it back unchanged and it still validates."""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, START, StateGraph

    def passthrough(state: st.WorkflowStateDict) -> st.WorkflowStateDict:
        return {"usage": {**state["usage"], "model_calls": state["usage"]["model_calls"] + 1}}

    def build(conn):
        builder = StateGraph(st.WorkflowStateDict)
        builder.add_node("passthrough", passthrough)
        builder.add_edge(START, "passthrough")
        builder.add_edge("passthrough", END)
        return builder.compile(checkpointer=SqliteSaver(conn))

    state = st.to_graph_state(st.validate_state(approved_completed()))
    config = {"configurable": {"thread_id": state["run_id"]}}
    path = tmp_path / "checkpoints.sqlite3"
    first = sqlite3.connect(path, check_same_thread=False)
    result = build(first).invoke(state, config)
    first.close()
    expected = {**state, "usage": {**state["usage"], "model_calls": 1}}
    assert result == expected

    second = sqlite3.connect(path, check_same_thread=False)
    stored = build(second).get_state(config).values
    second.close()
    assert stored == expected and json.loads(json.dumps(stored)) == stored
    model = st.validate_state(stored)
    assert model.outcome is st.Outcome.APPROVED_RECORDED and model.usage.model_calls == 1
    assert model.approval.recommendation_hash == model.recommendation_hash
