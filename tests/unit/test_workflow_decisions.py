"""M5 P6: the decision interface of the action store (``ActionStore.record_decision`` and ``decision_for_run`` in
src/capstone/tools/workflow_actions.py).

Offline; every database, mirror and queue file lives under pytest's temporary directory.

What is proven: a decision and (for an approval) its approved action are written in ONE transaction and rolled back
together; a rejection never produces an approved action and needs a reason; the first valid decision wins; the
binding to run, record and RECOMPUTED recommendation hash is enforced by the store; only an answered recommendation
can be approved; reconciliation never creates a decision or an approved action."""

import sqlite3
from datetime import UTC, datetime, timedelta, timezone

import pytest

import test_workflow_actions as ta
import test_workflow_state as ws
from capstone.schemas import state as st
from capstone.tools import workflow_actions as wa
from capstone.workflows import approvals as ap

store = ta.store  # the temporary-folder store fixture of the P4 tests


def reviewed(store, state=None) -> dict:
    """A pending human-approval state whose review request is recorded (what the graph has done before a decision)."""
    state = state or ta.pending_state()
    store.request_review(state)
    return state


def decision_rows(store):
    return ta.rows(store, "decisions")


def approved_rows(store):
    return [r for r in ta.rows(store) if r[1] == "approved"]


def abstained_state(rec=None) -> dict:
    rec = rec or ws.recommendation("abstained")
    return ws.routed("human_approval", ["uncertain_no_recommendation"], "pending", "A", rec)


# ---------------------------------------------------------------- 1. approval: decision and action together


def test_an_approval_writes_the_decision_and_the_approved_action_together(store):
    state = reviewed(store)
    result = store.record_decision(state, ws.decision(state))
    assert result.created and result.decision.decision is st.Decision.APPROVE and result.mirror_ok
    assert result.approved_action is not None and result.approved_action.created
    (d,), (a,) = decision_rows(store), approved_rows(store)
    assert d[0] == wa.decision_key(state["run_id"], state["recommendation_hash"]) == a[5]  # the action names its decision
    assert (d[1], d[2], d[3], d[4], d[5]) == (state["run_id"], state["record_id"], state["recommendation_hash"],
                                              "approve", "Asha Rao")
    assert (a[0], a[2], a[3], a[4]) == (wa.approved_action_key(state["record_id"]), state["run_id"],
                                        state["record_id"], state["recommendation_hash"])
    assert store.integrity_violations() == ()
    assert len(ta.mirror(store, wa.APPROVED_MIRROR)) == 1 and len(ta.mirror(store, wa.DECISIONS_MIRROR)) == 1
    payload = store.action(a[0]).payload
    assert payload["approver"] == "Asha Rao" and payload["recommendation"] == state["recommendation"]["text"]


def test_decision_for_run_is_a_read_and_returns_the_stored_decision(store):
    state = reviewed(store)
    assert store.decision_for_run(state["run_id"]) is None
    before = store.database_path.read_bytes()
    assert store.decision_for_run(state["run_id"]) is None and store.database_path.read_bytes() == before
    store.record_decision(state, ws.decision(state))
    stored = store.decision_for_run(state["run_id"])
    assert stored.decision is st.Decision.APPROVE and stored.run_id == state["run_id"]
    assert stored.as_state_approval()["recommendation_hash"] == state["recommendation_hash"]
    assert store.decision_for_run("RUN-000000000000") is None
    approved = {**state, "approval_status": "approved", "approval": stored.as_state_approval()}
    assert st.validate_state(approved).approval.approver == "Asha Rao"  # usable as the state's approval as it is


def test_the_timestamp_is_stored_in_utc(store):
    state = reviewed(store)
    local = datetime(2026, 11, 22, 15, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    store.record_decision(state, ws.decision(state, decided_at=local.isoformat()))
    assert store.decision_for_run(state["run_id"]).decided_at == "2026-11-22T09:30:00+00:00"


def test_the_existing_p4_method_then_finds_the_action_and_cannot_write_it_twice(store):
    state = reviewed(store)
    result = store.record_decision(state, ws.decision(state))
    approved = {**state, "approval_status": "approved", "approval": result.decision.as_state_approval()}
    for _ in range(3):
        again = store.record_approved_recommendation(approved)
        assert again.created is False and again.record.action_key == result.approved_action.record.action_key
    assert len(approved_rows(store)) == 1 and len(decision_rows(store)) == 1


# ---------------------------------------------------------------- 2. rollback: both or neither


def test_if_the_approved_action_cannot_be_written_the_decision_is_rolled_back(store):
    state = reviewed(store)
    conn = sqlite3.connect(store.database_path)  # a real database-level refusal of the second statement
    conn.execute("CREATE TRIGGER test_block_approved BEFORE INSERT ON actions WHEN NEW.action_type = 'approved' "
                 "BEGIN SELECT RAISE(ABORT, 'blocked_for_the_test'); END")
    conn.commit()
    conn.close()
    with pytest.raises(wa.DecisionRejected, match="database constraint"):
        store.record_decision(state, ws.decision(state))
    assert decision_rows(store) == [] and approved_rows(store) == []  # the decision insert was undone
    assert store.decision_for_run(state["run_id"]) is None and ta.mirror(store, wa.DECISIONS_MIRROR) is None
    conn = sqlite3.connect(store.database_path)
    conn.execute("DROP TRIGGER test_block_approved")
    conn.commit()
    conn.close()
    assert store.record_decision(state, ws.decision(state)).created  # nothing was left behind: it works afterwards
    assert len(decision_rows(store)) == 1 and len(approved_rows(store)) == 1


@pytest.mark.parametrize("error, expected", [
    (sqlite3.IntegrityError("approval_evidence_missing"), wa.ApprovalEvidenceMissing),
    (sqlite3.OperationalError("disk I/O error"), wa.StoreUnavailable),
    (RuntimeError("anything else"), RuntimeError),
])
def test_any_failure_between_the_two_statements_rolls_back_everything(store, monkeypatch, error, expected):
    state = reviewed(store)

    def fail(conn, action):
        assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 1  # the decision is in the open transaction
        raise error

    monkeypatch.setattr(wa.ActionStore, "_insert_action_row", staticmethod(fail))
    with pytest.raises(expected):
        store.record_decision(state, ws.decision(state))
    assert decision_rows(store) == [] and approved_rows(store) == []
    assert [a.action_type.value for a in store.actions()] == ["request_human_review"]


def test_the_approval_trigger_still_guards_the_action_inside_the_transaction(store, monkeypatch):
    """If the decision row written first did not match the action, the P4 trigger refuses the action: both vanish."""
    state = reviewed(store)
    real = wa.ActionStore._approved_action

    def mismatching(self, model, approver, decided_at):
        action = real(self, model, approver, decided_at)
        return wa.StoredAction(action.action_key, action.action_type, action.run_id, action.record_id, "9" * 64,
                               action.decision_key, None, action.payload, action.created_at)

    monkeypatch.setattr(wa.ActionStore, "_approved_action", mismatching)
    with pytest.raises(wa.ApprovalEvidenceMissing):
        store.record_decision(state, ws.decision(state))
    assert decision_rows(store) == [] and approved_rows(store) == []


# ---------------------------------------------------------------- 3. rejection


def test_a_rejection_writes_the_decision_only_and_never_an_approved_action(store):
    state = reviewed(store)
    result = store.record_decision(state, ws.decision(state, "reject"))
    assert result.created and result.approved_action is None and result.decision.note
    assert len(decision_rows(store)) == 1 and approved_rows(store) == []
    assert ta.mirror(store, wa.APPROVED_MIRROR) is None and len(ta.mirror(store, wa.DECISIONS_MIRROR)) == 1
    rejected = {**state, "approval_status": "rejected", "approval": result.decision.as_state_approval()}
    with pytest.raises(wa.ActionRejected):  # a rejected run can never obtain an approved action
        store.record_approved_recommendation(rejected)
    forged = {**state, "approval_status": "approved",
              "approval": {**result.decision.as_state_approval(), "decision": "approve", "note": ""}}
    with pytest.raises(wa.ApprovalEvidenceMissing):  # not even with a state that pretends it was approved
        store.record_approved_recommendation(forged)
    assert approved_rows(store) == []


@pytest.mark.parametrize("note", ["", "   ", "\t\n"])
def test_a_rejection_without_a_reason_is_refused_and_nothing_is_written(store, note):
    state = reviewed(store)
    with pytest.raises(wa.DecisionRejected, match="invalid decision"):
        store.record_decision(state, ws.decision(state, "reject", note=note))
    assert decision_rows(store) == []


# ---------------------------------------------------------------- 4. first valid decision wins


@pytest.mark.parametrize("choice", ["approve", "reject"])
def test_the_same_decision_again_returns_the_existing_records(store, choice):
    state = reviewed(store)
    first = store.record_decision(state, ws.decision(state, choice))
    for approver in ("Asha Rao", "Someone Else"):  # a replay, and the same decision typed by another person later
        again = store.record_decision(state, ws.decision(state, choice, approver=approver,
                                                         decided_at=datetime(2026, 11, 23, tzinfo=UTC).isoformat()))
        assert again.created is False and again.decision == first.decision  # the FIRST record, unchanged
        assert (again.approved_action is None) == (choice == "reject")
        if choice == "approve":
            assert again.approved_action.created is False
    assert len(decision_rows(store)) == 1 and len(approved_rows(store)) == (1 if choice == "approve" else 0)


@pytest.mark.parametrize("first, second", [("approve", "reject"), ("reject", "approve")])
def test_a_conflicting_decision_is_refused_and_the_first_stands(store, first, second):
    state = reviewed(store)
    store.record_decision(state, ws.decision(state, first))
    before = (decision_rows(store), ta.rows(store))
    with pytest.raises(wa.DecisionConflict, match="first valid decision stands") as caught:
        store.record_decision(state, ws.decision(state, second))
    assert caught.value.existing.decision.value == first
    assert (decision_rows(store), ta.rows(store)) == before
    assert len(approved_rows(store)) == (1 if first == "approve" else 0)


def test_decisions_are_immutable(store):
    state = reviewed(store)
    store.record_decision(state, ws.decision(state))
    conn = sqlite3.connect(store.database_path)
    for statement in ("UPDATE decisions SET decision = 'reject'", "DELETE FROM decisions",
                      "UPDATE actions SET recommendation_hash = 'x'", "DELETE FROM actions"):
        with pytest.raises(sqlite3.IntegrityError, match="append_only"):
            conn.execute(statement)
    conn.close()
    assert len(decision_rows(store)) == 1


# ---------------------------------------------------------------- 5. binding: run, record, recommendation


OTHER_RECORD = "PLANTGUARD-99999"


@pytest.mark.parametrize("override, match", [
    ({"run_id": st.run_id_for(OTHER_RECORD)}, "does not belong to this run and record"),
    ({"record_id": OTHER_RECORD}, "does not belong to this run and record"),
    ({"run_id": st.run_id_for(OTHER_RECORD), "record_id": OTHER_RECORD}, "does not belong to this run and record"),
    ({"recommendation_hash": "9" * 64}, "not for the recommendation on file"),
    ({"recommendation_hash": st.recommendation_hash(ws.recommendation(text="Another text [manual-conv-belt#s4-01]."))},
     "not for the recommendation on file"),
])
@pytest.mark.parametrize("choice", ["approve", "reject"])
def test_a_decision_bound_to_another_run_record_or_recommendation_is_refused(store, override, match, choice):
    state = reviewed(store)
    with pytest.raises(wa.DecisionRejected, match=match):
        store.record_decision(state, ws.decision(state, choice, **override))
    assert decision_rows(store) == [] and approved_rows(store) == []


def test_the_hash_is_recomputed_from_the_stored_recommendation_never_trusted(store):
    state = reviewed(store)
    tampered = {**state, "recommendation": ws.recommendation(text="Bypass the interlock [manual-conv-belt#s4-01].")}
    with pytest.raises(wa.ActionRejected, match="invalid workflow state"):  # text changed, hash field left as it was
        store.record_decision(tampered, ws.decision(state))
    swapped = {**tampered, "recommendation_hash": st.recommendation_hash(tampered["recommendation"])}
    with pytest.raises(wa.DecisionRejected, match="not for the recommendation on file"):  # approver saw the old text
        store.record_decision(swapped, ws.decision(state))
    assert decision_rows(store) == [] and approved_rows(store) == []


@pytest.mark.parametrize("override", [
    {"decision": "maybe"}, {"decision": "APPROVE"}, {"decision": ""}, {"approver": ""}, {"approver": "   "},
    {"approver": "A" * 101}, {"approver": "Asha\x00Rao"}, {"note": "line\x07bell"}, {"note": "n" * 301},
    {"decided_at": "2026-11-22T09:30:00"}, {"decided_at": "yesterday"}, {"extra": 1},
])
def test_invalid_decision_content_is_refused(store, override):
    state = reviewed(store)
    with pytest.raises(wa.DecisionRejected, match="invalid decision"):
        store.record_decision(state, ws.decision(state, **override))
    assert decision_rows(store) == []


def test_a_decision_that_is_not_a_mapping_is_refused(store):
    state = reviewed(store)
    for bad in ("approve", None, 7, ["approve"]):
        with pytest.raises(wa.DecisionRejected):
            store.record_decision(state, bad)
    assert decision_rows(store) == []


# ---------------------------------------------------------------- 6. only a pending, requested review can be decided


def test_a_run_without_a_recorded_review_request_cannot_be_decided(store):
    state = ta.pending_state()
    store.initialize()
    with pytest.raises(wa.DecisionRejected, match="no review request is recorded"):
        store.record_decision(state, ws.decision(state))
    assert decision_rows(store) == [] and ta.rows(store) == []


def test_states_that_are_not_pending_human_approval_cannot_be_decided(store):
    pending = reviewed(store)
    auto = ta.auto_state()
    failed = {**pending, "status": "failed", "errors": [{"node": "request_review", "kind": "store_unavailable", "detail": None}]}
    already = {**pending, "approval_status": "approved", "approval": ws.decision(pending)}
    for state, match in ((auto, "pending human_approval"), (already, "pending human_approval"), (failed, "failed run")):
        with pytest.raises(wa.DecisionRejected, match=match):
            store.record_decision(state, ws.decision(pending))
    with pytest.raises(wa.ActionRejected, match="invalid workflow state"):
        store.record_decision({"schema_version": 1}, ws.decision(pending))
    assert decision_rows(store) == [] and approved_rows(store) == []


# ---------------------------------------------------------------- 7. eligibility: only an answered recommendation


@pytest.mark.parametrize("rec", [
    ws.recommendation("abstained"),
    ws.recommendation("abstained", reason="validation_failed"),  # withheld by M4 validation
    ws.recommendation("abstained", reason="ambiguous_asset"),
    ap.no_recommendation_record(),  # the explicit record of a run that produced no recommendation at all
], ids=["abstained", "withheld", "clarification", "no_recommendation"])
def test_a_run_without_an_answered_recommendation_can_only_be_rejected(store, rec):
    state = reviewed(store, abstained_state(rec))
    with pytest.raises(wa.DecisionRejected, match="only an answered recommendation can be approved"):
        store.record_decision(state, ws.decision(state))
    assert decision_rows(store) == [] and approved_rows(store) == []
    result = store.record_decision(state, ws.decision(state, "reject", note="No usable recommendation."))
    assert result.created and result.approved_action is None and approved_rows(store) == []
    with pytest.raises(wa.DecisionRejected, match="only an answered recommendation"):
        store.record_decision(state, ws.decision(state))  # still not approvable after the rejection
    assert len(decision_rows(store)) == 1 and approved_rows(store) == []


def test_the_no_recommendation_record_is_explicit_deterministic_and_valid_in_the_state():
    record = ap.no_recommendation_record()
    assert record == ap.no_recommendation_record() and record is not ap.no_recommendation_record()
    assert (record["status"], record["reason"], record["text"], record["citations"]) == (
        "abstained", "no_recommendation_generated", "", [])
    assert st.recommendation_hash(record) == st.recommendation_hash(ap.no_recommendation_record())
    state = abstained_state(record)
    assert st.validate_state(state).recommendation.status is st.RecommendationStatus.ABSTAINED
    assert ap.is_placeholder(state) and not ap.can_approve(state)
    request = ap.approval_request(state)
    assert request["recommendation_generated"] is False and request["allowed_decisions"] == ["reject"]
    assert request["recommendation"] == "" and request["can_approve"] is False
    assert ap.ensure_decidable(state) == {}  # an existing recommendation is never replaced
    answered = ta.pending_state()
    assert ap.ensure_decidable(answered) == {} and ap.can_approve(answered) and not ap.is_placeholder(answered)
    assert ap.approval_request(answered)["allowed_decisions"] == ["approve", "reject"]


def test_ensure_decidable_fills_only_what_is_missing():
    base = ws.with_context("A")
    update = ap.ensure_decidable(base)
    assert update["recommendation"] == ap.no_recommendation_record() and update["question"] == ap.NO_QUESTION_MARKER
    assert update["recommendation_hash"] == st.recommendation_hash(ap.no_recommendation_record())
    with_question = {**base, "question": "What should be done?"}
    assert "question" not in ap.ensure_decidable(with_question)
    state = {**with_question, **ap.ensure_decidable(with_question), "route": "human_approval",
             "risk_reasons": ["default_safe"], "approval_status": "pending"}
    assert st.validate_state(state)


# ---------------------------------------------------------------- 8. reconciliation creates no approval evidence


def test_reconcile_never_creates_a_decision_or_an_approved_action_for_a_pending_run(store):
    state = reviewed(store)
    for _ in range(3):
        report = store.reconcile()
        assert report.clean and store.reconcile(state["run_id"]).clean
    assert decision_rows(store) == [] and approved_rows(store) == [] and store.decision_for_run(state["run_id"]) is None
    assert ta.mirror(store, wa.DECISIONS_MIRROR) is None and ta.mirror(store, wa.APPROVED_MIRROR) is None


def test_reconcile_after_a_rejection_or_an_approval_changes_no_evidence(store):
    rejected = reviewed(store)
    store.record_decision(rejected, ws.decision(rejected, "reject"))
    before = (decision_rows(store), ta.rows(store))
    (store.mirror_dir / wa.DECISIONS_MIRROR).unlink()  # a lost mirror is regenerated from the database, nothing more
    report = store.reconcile()
    assert report.clean and wa.DECISIONS_MIRROR in report.mirrors_written
    assert (decision_rows(store), ta.rows(store)) == before and approved_rows(store) == []
    assert len(ta.mirror(store, wa.DECISIONS_MIRROR)) == 1 and ta.mirror(store, wa.APPROVED_MIRROR) is None


def test_reconcile_cannot_turn_a_mirror_line_into_evidence(store):
    """Someone writes an 'approved' line into the mirror files by hand: reconcile removes it, it creates nothing."""
    state = reviewed(store)
    forged = '{"action_type": "approved", "run_id": "%s"}\n' % state["run_id"]
    (store.mirror_dir / wa.APPROVED_MIRROR).write_text(forged, encoding="utf-8")
    (store.mirror_dir / wa.DECISIONS_MIRROR).write_text('{"decision": "approve", "run_id": "%s"}\n' % state["run_id"],
                                                        encoding="utf-8")
    assert store.reconcile().clean
    assert decision_rows(store) == [] and approved_rows(store) == []
    assert (store.mirror_dir / wa.APPROVED_MIRROR).read_text(encoding="utf-8") == ""
    assert (store.mirror_dir / wa.DECISIONS_MIRROR).read_text(encoding="utf-8") == ""
    with pytest.raises(wa.ApprovalEvidenceMissing):
        store.record_approved_recommendation({**state, "approval_status": "approved", "approval": ws.decision(state)})
