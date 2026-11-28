"""M5 human approval (design: docs/m5_phase0_design.md §7, §9.2, §25): the three graph nodes after the review request
and the helpers that describe and verify a decision.

    request_review -> await_approval --(interrupt; the process may exit)--+-- execute_approved -> END
                                                                          +-- record_rejection -> END

Rules this module keeps:

* **The action database is the only proof of a decision.** ``await_approval`` ignores the value it is resumed with
  and ignores whatever the checkpoint claims: it reads the decision of the run from SQLite
  (``ActionStore.decision_for_run``) and checks that it names this run, this record and the hash RECOMPUTED from the
  recommendation in the state. ``execute_approved`` and ``record_rejection`` check the same evidence again before
  they report an outcome. No evidence, or evidence that does not match -> the run ends ``failed``; nothing is approved.
* **No node here writes a decision.** Decisions are written only by ``ActionStore.record_decision`` (called by
  ``capstone.workflows.checkpoints.decide_run``), which stores the decision and, for an approval, the approved action
  in one transaction. ``execute_approved`` only finds that action again through the P4 method (idempotent).
* **Only an answered recommendation can be approved.** An abstained or withheld one can only be rejected. A run that
  reached human review without any recommendation gets an explicit non-actionable abstention record
  (``NO_RECOMMENDATION_REASON``) so that a rejection has something to bind to; it is never shown as generated advice.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from langgraph.types import interrupt

from capstone.schemas.state import (
    ActionType,
    ApprovalDecision,
    ApprovalStatus,
    Decision,
    Outcome,
    RecommendationStatus,
    Route,
    RunStatus,
    recommendation_hash,
)
from capstone.tools.workflow_actions import (
    ActionConflict,
    ActionRejected,
    ActionStore,
    ActionStoreError,
    ApprovalEvidenceMissing,
    StoredDecision,
    StoreUnavailable,
    approved_action_key,
)
from capstone.workflows import nodes as wn

AWAIT_APPROVAL, EXECUTE_APPROVED, RECORD_REJECTION = "await_approval", "execute_approved", "record_rejection"

NO_RECOMMENDATION_REASON = "no_recommendation_generated"
NO_QUESTION_MARKER = "No question was generated for this record."


class EvidenceMismatch(Exception):
    """The workflow state claims an approval, rejection or approved action that the action database does not hold."""


# ====================================================================== helpers


def _failed(state: Mapping[str, Any], node: str, kind: str, detail: Any = None) -> dict[str, Any]:
    errors = [dict(e) for e in state.get("errors", [])] + [wn._entry(node, kind, detail)]
    return {"status": RunStatus.FAILED.value, "outcome": None, "errors": errors[-50:]}


def no_recommendation_record() -> dict[str, Any]:
    """The explicit, deterministic abstention record of a run for which no recommendation was generated."""
    return {"status": RecommendationStatus.ABSTAINED.value, "reason": NO_RECOMMENDATION_REASON, "text": "",
            "citations": [], "safety_categories": [], "issues": []}


def ensure_decidable(state: Mapping[str, Any]) -> dict[str, Any]:
    """State update that gives a run without a recommendation the abstention record (and its hash) a rejection can
    be bound to. Empty when the run already has a recommendation: an existing recommendation is never replaced."""
    if state.get("recommendation") is not None:
        return {}
    record = no_recommendation_record()
    update: dict[str, Any] = {"recommendation": record, "recommendation_hash": recommendation_hash(record)}
    if not state.get("question"):
        update["question"] = NO_QUESTION_MARKER
    return update


def is_placeholder(state: Mapping[str, Any]) -> bool:
    return (state.get("recommendation") or {}).get("reason") == NO_RECOMMENDATION_REASON


def can_approve(state: Mapping[str, Any]) -> bool:
    """Only an answered recommendation is eligible for approval; anything else can only be rejected."""
    return (state.get("recommendation") or {}).get("status") == RecommendationStatus.ANSWERED.value


def approval_request(state: Mapping[str, Any]) -> dict[str, Any]:
    """What the approver is shown (the interrupt payload). Plain JSON; the hash is recomputed, not copied."""
    recommendation = state.get("recommendation") or {}
    asset = state.get("asset") or {}
    review = next((a for a in state.get("actions", [])
                   if a.get("action_type") == ActionType.REQUEST_HUMAN_REVIEW.value), {})
    approvable = can_approve(state)
    return {"run_id": state.get("run_id"), "record_id": state.get("record_id"),
            "recommendation_hash": recommendation_hash(recommendation) if recommendation else None,
            "asset_tag": asset.get("asset_tag"), "criticality": asset.get("criticality"),
            "risk_reasons": list(state.get("risk_reasons", [])), "review_id": review.get("review_id"),
            "recommendation_status": recommendation.get("status"),
            "recommendation_generated": bool(recommendation) and not is_placeholder(state),
            "recommendation": recommendation.get("text", ""),
            "citations": [dict(c) for c in recommendation.get("citations", [])],
            "can_approve": approvable, "allowed_decisions": ["approve", "reject"] if approvable else ["reject"]}


def make_decision(run_id: str, record_id: str, recommendation_hash_value: str, decision: str, approver: str,
                  note: str = "", clock: Callable[[], datetime] | None = None) -> dict[str, Any]:
    """A decision request as plain JSON. It is validated by ``ActionStore.record_decision``, not here."""
    now = (clock or (lambda: datetime.now(UTC)))()
    return {"run_id": run_id, "record_id": record_id, "recommendation_hash": recommendation_hash_value,
            "decision": decision, "approver": approver, "note": note,
            "decided_at": now.astimezone(UTC).isoformat(timespec="seconds")}


def _matching_decision(state: Mapping[str, Any], store: ActionStore) -> StoredDecision | None:
    """The stored decision of this run if it names this run, this record and the recomputed recommendation hash."""
    stored = store.decision_for_run(str(state.get("run_id")))
    recommendation = state.get("recommendation")
    if stored is None or recommendation is None:
        return None
    recomputed = recommendation_hash(recommendation)
    bound = (stored.run_id, stored.record_id, stored.recommendation_hash) == (
        state.get("run_id"), state.get("record_id"), recomputed)
    return stored if bound and recomputed == state.get("recommendation_hash") else None


def _same_approval(stored: StoredDecision, approval: Any) -> bool:
    """Whether the state's approval is the stored decision (compared as typed values, so the spelling of the
    timestamp does not matter)."""
    try:
        return ApprovalDecision.model_validate(approval) == ApprovalDecision.model_validate(stored.as_state_approval())
    except (ValueError, TypeError):
        return False


def verify_evidence(state: Mapping[str, Any], store: ActionStore) -> None:
    """Raise ``EvidenceMismatch`` if the state claims a decision or an approved action the database does not hold.
    A checkpoint is never proof of an approval: this is checked whenever a stored run is reported."""
    claims_decision = state.get("approval") is not None or state.get("approval_status") in (
        ApprovalStatus.APPROVED.value, ApprovalStatus.REJECTED.value)
    claims_action = any(a.get("action_type") == ActionType.APPROVED.value for a in state.get("actions", []))
    if not claims_decision and not claims_action:
        return
    stored = _matching_decision(state, store)
    if stored is None:
        raise EvidenceMismatch("the run claims a decision that is not recorded in the action database")
    expected = ApprovalStatus.APPROVED if stored.decision is Decision.APPROVE else ApprovalStatus.REJECTED
    if not _same_approval(stored, state.get("approval")) or state.get("approval_status") != expected.value:
        raise EvidenceMismatch("the run's decision differs from the one recorded in the action database")
    if claims_action:
        action = store.action(approved_action_key(str(state.get("record_id"))))
        if (stored.decision is not Decision.APPROVE or action is None or action.run_id != state.get("run_id")
                or action.recommendation_hash != stored.recommendation_hash):
            raise EvidenceMismatch("the run claims an approved action that is not recorded in the action database")


_ACTION_ERROR_KINDS = ((ActionConflict, "action_conflict"), (ApprovalEvidenceMissing, "approval_evidence_missing"),
                       (ActionRejected, "action_rejected"), (StoreUnavailable, "store_unavailable"))


def _kind(error: Exception) -> str:
    return next((kind for cls, kind in _ACTION_ERROR_KINDS if isinstance(error, cls)), "action_failed")


# ====================================================================== nodes


def await_approval_node(state: Mapping[str, Any], store: ActionStore) -> dict[str, Any]:
    """Stop and wait for a human. Nothing is written before the interrupt (the node runs again from its first line
    when the run is resumed). After the interrupt the decision is taken from the action database only."""
    if (state.get("status") != RunStatus.AWAITING_APPROVAL.value or state.get("route") != Route.HUMAN_APPROVAL.value
            or state.get("approval_status") != ApprovalStatus.PENDING.value or not state.get("recommendation_hash")):
        return _failed(state, AWAIT_APPROVAL, "not_awaiting_approval", state.get("status"))
    interrupt(approval_request(state))  # the value passed to resume is deliberately not used
    try:
        stored = _matching_decision(state, store)
        present = stored is not None or store.decision_for_run(str(state.get("run_id"))) is not None
    except ActionStoreError as error:
        return _failed(state, AWAIT_APPROVAL, _kind(error), str(error))
    if stored is None:
        return _failed(state, AWAIT_APPROVAL, "approval_binding_mismatch" if present else "approval_evidence_missing")
    if stored.decision is Decision.APPROVE and not can_approve(state):
        return _failed(state, AWAIT_APPROVAL, "approval_not_allowed", (state.get("recommendation") or {}).get("status"))
    status = ApprovalStatus.APPROVED if stored.decision is Decision.APPROVE else ApprovalStatus.REJECTED
    return {"approval_status": status.value, "approval": stored.as_state_approval(), "status": RunStatus.RUNNING.value}


def execute_approved_node(state: Mapping[str, Any], store: ActionStore) -> dict[str, Any]:
    """Report the approved recommendation (action A3). The action was written with the decision; here the stored
    approval is verified again and the action is found through the P4 method, which cannot write it twice."""
    if state.get("approval_status") != ApprovalStatus.APPROVED.value or state.get("approval") is None:
        return _failed(state, EXECUTE_APPROVED, "not_approved", state.get("approval_status"))
    try:
        stored = _matching_decision(state, store)
        if stored is None or stored.decision is not Decision.APPROVE or not _same_approval(stored, state.get("approval")):
            return _failed(state, EXECUTE_APPROVED, "approval_evidence_missing")
        result = store.record_approved_recommendation(state)
    except ActionStoreError as error:
        return _failed(state, EXECUTE_APPROVED, _kind(error), str(error))
    entry = result.as_state_action()
    actions = [dict(a) for a in state.get("actions", []) if a.get("action_type") != entry["action_type"]] + [entry]
    update: dict[str, Any] = {"actions": actions, "status": RunStatus.COMPLETED.value,
                              "outcome": Outcome.APPROVED_RECORDED.value}
    if not result.mirror_ok:
        update["errors"] = ([dict(e) for e in state.get("errors", [])]
                            + [wn._entry(EXECUTE_APPROVED, "mirror_unavailable", result.mirror_error)])[-50:]
    return update


def record_rejection_node(state: Mapping[str, Any], store: ActionStore) -> dict[str, Any]:
    """Close a rejected run. The rejection is already recorded; nothing is written and no action is released."""
    if state.get("approval_status") != ApprovalStatus.REJECTED.value or state.get("approval") is None:
        return _failed(state, RECORD_REJECTION, "not_rejected", state.get("approval_status"))
    try:
        stored = _matching_decision(state, store)
    except ActionStoreError as error:
        return _failed(state, RECORD_REJECTION, _kind(error), str(error))
    if stored is None or stored.decision is not Decision.REJECT or not _same_approval(stored, state.get("approval")):
        return _failed(state, RECORD_REJECTION, "approval_evidence_missing")
    return {"status": RunStatus.COMPLETED.value, "outcome": Outcome.REJECTED.value}


def after_decision(state: Mapping[str, Any]) -> str:
    """The conditional edge after ``await_approval``: reads the typed approval status only."""
    if state.get("status") == RunStatus.FAILED.value:
        return "__end__"
    return {ApprovalStatus.APPROVED.value: EXECUTE_APPROVED,
            ApprovalStatus.REJECTED.value: RECORD_REJECTION}.get(state.get("approval_status"), "__end__")  # type: ignore[arg-type]
