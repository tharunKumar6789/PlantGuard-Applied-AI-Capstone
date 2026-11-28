"""M5 workflow graph (design: docs/m5_phase0_design.md §3, §5, §6): the P3 node functions and the P4 action store
wired into one LangGraph ``StateGraph`` over the typed workflow state (P2).

    START -> intake -> context -> recommend -> risk_route --+-- clarify --------> END
                                                             +-- refuse ---------> END
                                                             +-- auto_log -------> END   (action A1)
                                                             +-- request_review -> await_approval
                                                                 (action A2)           |  interrupt: wait for a human
                                                                    +------------------+------------------+
                                                                    execute_approved -> END   record_rejection -> END
                                                                    (action A3 found)         (nothing released)

The approval nodes live in ``capstone.workflows.approvals`` (P6). This module never writes a decision and never
resumes a run: persistent start, resume and decisions are in ``capstone.workflows.checkpoints``. ``build_graph`` takes
an optional checkpointer; ``run_record`` runs one record WITHOUT persistence and therefore stops at the pending
approval (the run cannot be continued later; use ``checkpoints.start_run`` for that).

Rules this module keeps:

* **The route is never chosen here and never by a model.** ``risk_route`` (P3) applies the approved decision table
  and writes ``state["route"]``; the conditional edge only reads that typed field.
* **Side effects go through the P4 store only** (``ActionStore.log_minor_issue`` / ``request_review``): this module
  opens no database, writes no file and appends to no queue.
* **A failed action is never reported as success:** a rejected, conflicting or unstorable action ends the run as
  ``failed`` with the error recorded and no outcome.
* **Building the graph does nothing** (no model call, no lookup, no action). ``run_record`` executes one record under
  the per-run lock; repeating it cannot duplicate an action (P4 idempotency), and a repeat that produced a different
  recommendation ends as a recorded ``action_conflict``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph

from capstone.schemas.state import (
    ActionType,
    ApprovalStatus,
    Outcome,
    Route,
    RunStatus,
    WorkflowStateDict,
    initial_state,
    to_graph_state,
    validate_state,
)
from capstone.tools.workflow_actions import (
    ActionConflict,
    ActionRejected,
    ActionResult,
    ActionStore,
    ActionStoreError,
    ApprovalEvidenceMissing,
    StoreUnavailable,
)
from capstone.workflows import approvals as ap
from capstone.workflows import nodes as wn
from capstone.workflows.locks import run_lock

INTAKE, CONTEXT, RECOMMEND, RISK_ROUTE = "intake", "context", "recommend", "risk_route"
CLARIFY, REFUSE, AUTO_LOG, REQUEST_REVIEW = "clarify", "refuse", "auto_log", "request_review"
AWAIT_APPROVAL, EXECUTE_APPROVED, RECORD_REJECTION = ap.AWAIT_APPROVAL, ap.EXECUTE_APPROVED, ap.RECORD_REJECTION
NODE_NAMES = (INTAKE, CONTEXT, RECOMMEND, RISK_ROUTE, CLARIFY, REFUSE, AUTO_LOG, REQUEST_REVIEW,
              AWAIT_APPROVAL, EXECUTE_APPROVED, RECORD_REJECTION)

# The only mapping from the deterministic route to a graph branch. Nothing else selects a branch.
ROUTE_TO_NODE: Mapping[str, str] = {
    Route.CLARIFY.value: CLARIFY,
    Route.REFUSE.value: REFUSE,
    Route.AUTO_LOG.value: AUTO_LOG,
    Route.HUMAN_APPROVAL.value: REQUEST_REVIEW,
}


@dataclass(frozen=True)
class GraphDeps:
    """Everything the graph needs, injected by the caller (tests pass fakes and temporary folders)."""

    nodes: wn.WorkflowDeps  # P3 dependencies (M1 intake, M2 register and tools, M3 reader, M4 pipeline, config)
    actions: ActionStore  # P4 action store: the only way to cause a side effect
    lock_dir: Path  # per-run lock files (P4 run lock)


# ====================================================================== helpers


def _errors(state: Mapping[str, Any], node: str, kind: str, detail: Any = None) -> list[dict[str, Any]]:
    current = [dict(e) for e in state.get("errors", [])]
    return (current + [wn._entry(node, kind, detail)])[-50:]


def _failed(state: Mapping[str, Any], node: str, kind: str, detail: Any = None) -> dict[str, Any]:
    return {"status": RunStatus.FAILED.value, "outcome": None, "errors": _errors(state, node, kind, detail)}


def _guarded(name: str, function: Callable[[Mapping[str, Any]], dict[str, Any]]) -> Callable[[WorkflowStateDict], dict]:
    """A node must never crash the graph or leave an invalid state behind: an unexpected exception, or an update that
    would make the state contradictory, ends the run as ``failed`` with the error recorded."""

    def node(state: WorkflowStateDict) -> dict[str, Any]:
        try:
            update = function(state)
            validate_state({**state, **update})
            return update
        except GraphBubbleUp:  # the approval interrupt is control flow, not a failure
            raise
        except Exception as error:
            return _failed(state, name, "node_exception", type(error).__name__)

    node.__name__ = f"{name}_node"
    return node


def _with_action(state: Mapping[str, Any], result: ActionResult) -> list[dict[str, Any]]:
    """The state's actions with this action's entry (replacing an earlier entry of the same type)."""
    entry = result.as_state_action()
    kept = [dict(a) for a in state.get("actions", []) if a.get("action_type") != entry["action_type"]]
    return kept + [entry]


_ACTION_ERROR_KINDS = ((ActionConflict, "action_conflict"), (ApprovalEvidenceMissing, "approval_evidence_missing"),
                       (ActionRejected, "action_rejected"), (StoreUnavailable, "store_unavailable"))


def _action_error_kind(error: Exception) -> str:
    return next((kind for cls, kind in _ACTION_ERROR_KINDS if isinstance(error, cls)), "action_failed")


# ====================================================================== terminal nodes


def clarify_node(state: Mapping[str, Any]) -> dict[str, Any]:
    """Nothing is done: the reasons (and any intake errors) already say what is missing or contradictory."""
    if state.get("route") != Route.CLARIFY.value:
        return _failed(state, CLARIFY, "wrong_route", state.get("route"))
    return {"status": RunStatus.COMPLETED.value, "outcome": Outcome.CLARIFICATION_REQUESTED.value}


def refuse_node(state: Mapping[str, Any]) -> dict[str, Any]:
    """Nothing is done: the M4 refusal with its SOP citation is already in the state."""
    if state.get("route") != Route.REFUSE.value:
        return _failed(state, REFUSE, "wrong_route", state.get("route"))
    return {"status": RunStatus.COMPLETED.value, "outcome": Outcome.REFUSED.value}


def auto_log_node(state: Mapping[str, Any], store: ActionStore) -> dict[str, Any]:
    """Action A1 through the P4 store. The store re-applies the routing table and enforces exactly-once."""
    if state.get("route") != Route.AUTO_LOG.value:
        return _failed(state, AUTO_LOG, "wrong_route", state.get("route"))
    try:
        result = store.log_minor_issue(state)
    except ActionStoreError as error:  # rejected, conflicting or unstorable: not logged, and reported as such
        return _failed(state, AUTO_LOG, _action_error_kind(error), str(error))
    update: dict[str, Any] = {"actions": _with_action(state, result), "status": RunStatus.COMPLETED.value,
                              "outcome": Outcome.LOGGED.value}
    if not result.mirror_ok:  # the record is stored; only the human-readable mirror is behind (reconcile repairs it)
        update["errors"] = _errors(state, AUTO_LOG, "mirror_unavailable", result.mirror_error)
    return update


def request_review_node(state: Mapping[str, Any], store: ActionStore) -> dict[str, Any]:
    """Action A2 through the P4 adapter; the run then waits for a decision (``await_approval``). If the review
    request is recorded but its queue line could not be written, the run is NOT presented as awaiting approval.
    A run without any recommendation gets the explicit abstention record a rejection can be bound to (P6)."""
    if state.get("route") != Route.HUMAN_APPROVAL.value or state.get("approval_status") != ApprovalStatus.PENDING.value:
        return _failed(state, REQUEST_REVIEW, "wrong_route", state.get("route"))
    try:
        result = store.request_review(state)
    except ActionStoreError as error:
        return _failed(state, REQUEST_REVIEW, _action_error_kind(error), str(error))
    actions = _with_action(state, result)
    if not result.mirror_ok:
        return {"actions": actions, **_failed(state, REQUEST_REVIEW, "review_queue_unavailable", result.mirror_error)}
    return {"actions": actions, "status": RunStatus.AWAITING_APPROVAL.value, "outcome": None, **ap.ensure_decidable(state)}


# ====================================================================== edges


def _continue_or_stop(next_node: str) -> Callable[[WorkflowStateDict], str]:
    def choose(state: WorkflowStateDict) -> str:
        return END if state.get("status") == RunStatus.FAILED.value else next_node

    return choose


def select_branch(state: Mapping[str, Any]) -> str:
    """The conditional edge after ``risk_route``: reads the typed ``route`` field only. A failed run, or a route
    that is missing or unknown, ends the graph (the run is already marked failed by the node guard)."""
    if state.get("status") == RunStatus.FAILED.value:
        return END
    return ROUTE_TO_NODE.get(state.get("route"), END)  # type: ignore[arg-type]


def _risk_route(state: Mapping[str, Any], deps: wn.WorkflowDeps) -> dict[str, Any]:
    update = wn.risk_route_node(state, deps)
    if {**state, **update}.get("route") not in ROUTE_TO_NODE:
        return _failed(state, RISK_ROUTE, "route_missing")
    return update


# ====================================================================== build and run


def build_graph(deps: GraphDeps, checkpointer: Any = None) -> Any:
    """Compile the workflow graph. Pure construction: no model call, no lookup, no action, no file. With a
    checkpointer the state is saved after every node and the approval interrupt can be resumed in another process."""
    n, store = deps.nodes, deps.actions
    builder = StateGraph(WorkflowStateDict)
    builder.add_node(INTAKE, _guarded(INTAKE, lambda s: wn.intake_node(s, n)))
    builder.add_node(CONTEXT, _guarded(CONTEXT, lambda s: wn.context_node(s, n)))
    builder.add_node(RECOMMEND, _guarded(RECOMMEND, lambda s: wn.recommend_node(s, n)))
    builder.add_node(RISK_ROUTE, _guarded(RISK_ROUTE, lambda s: _risk_route(s, n)))
    builder.add_node(CLARIFY, _guarded(CLARIFY, clarify_node))
    builder.add_node(REFUSE, _guarded(REFUSE, refuse_node))
    builder.add_node(AUTO_LOG, _guarded(AUTO_LOG, lambda s: auto_log_node(s, store)))
    builder.add_node(REQUEST_REVIEW, _guarded(REQUEST_REVIEW, lambda s: request_review_node(s, store)))
    builder.add_node(AWAIT_APPROVAL, _guarded(AWAIT_APPROVAL, lambda s: ap.await_approval_node(s, store)))
    builder.add_node(EXECUTE_APPROVED, _guarded(EXECUTE_APPROVED, lambda s: ap.execute_approved_node(s, store)))
    builder.add_node(RECORD_REJECTION, _guarded(RECORD_REJECTION, lambda s: ap.record_rejection_node(s, store)))

    builder.add_edge(START, INTAKE)
    builder.add_conditional_edges(INTAKE, _continue_or_stop(CONTEXT), {CONTEXT: CONTEXT, END: END})
    builder.add_conditional_edges(CONTEXT, _continue_or_stop(RECOMMEND), {RECOMMEND: RECOMMEND, END: END})
    builder.add_conditional_edges(RECOMMEND, _continue_or_stop(RISK_ROUTE), {RISK_ROUTE: RISK_ROUTE, END: END})
    builder.add_conditional_edges(RISK_ROUTE, select_branch, {**{v: v for v in ROUTE_TO_NODE.values()}, END: END})
    builder.add_conditional_edges(REQUEST_REVIEW, _continue_or_stop(AWAIT_APPROVAL), {AWAIT_APPROVAL: AWAIT_APPROVAL, END: END})
    builder.add_conditional_edges(AWAIT_APPROVAL, ap.after_decision,
                                  {EXECUTE_APPROVED: EXECUTE_APPROVED, RECORD_REJECTION: RECORD_REJECTION, END: END})
    for terminal in (CLARIFY, REFUSE, AUTO_LOG, EXECUTE_APPROVED, RECORD_REJECTION):
        builder.add_edge(terminal, END)
    return builder.compile(checkpointer=checkpointer)


def run_record(raw_record: Mapping[str, Any], deps: GraphDeps, graph: Any = None) -> WorkflowStateDict:
    """Run one intake record through the graph WITHOUT persistence, under its run lock, and return the validated
    state. A human-approval run is returned as it stands at the approval interrupt (``awaiting_approval``); it cannot
    be decided or resumed from here.

    Raises ``StateError`` for a record without a usable ``record_id`` (nothing is started) and ``RunBusy`` when
    another process holds the run (nothing is changed)."""
    state = initial_state(raw_record)
    compiled = graph if graph is not None else build_graph(deps)
    with run_lock(deps.lock_dir, state["run_id"]):
        final = dict(compiled.invoke(state))
    final.pop("__interrupt__", None)  # the pending approval request; the state itself says awaiting_approval
    return to_graph_state(validate_state(final))


def has_action(state: Mapping[str, Any], action_type: ActionType) -> bool:
    return any(a.get("action_type") == action_type.value for a in state.get("actions", []))
