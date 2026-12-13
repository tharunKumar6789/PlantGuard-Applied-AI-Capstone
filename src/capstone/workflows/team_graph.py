"""PlantGuard M6 team graph: the five specialist roles coordinated on the unchanged M5 approval and action code
(design: docs/m6_phase0_design.md §4, §6, §8.3, §10, §12, §13).

    START -> log_intake -> manual_rag -> maintenance_recommendation --+-- clarify -> END        (M5 node)
                                              ^                       +-- refuse  -> END        (M5 node)
                                              |                       v
                                              |                   procurement  <--------+
                                              |                       v                 |
                                              +----- revise ---- safety_reviewer -- revise (once per run)
                                                                      v  pass / escalate
                                                                apply_overlay           (escalate-only)
                                                                      v
                                                                  store_draft           (only a draft with lines)
                                                                      v
                                               auto_log -> END   or   request_review -> await_approval (interrupt)
                                               (M5 A1)                (M5 A2)               |
                                                                         +------------------+------------------+
                                                                  execute_approved                    record_rejection -> END
                                                                  (M5 A3 found)
                                                                         v
                                                                create_purchase_record -> END   (M6: 0 or 1 mock record)

Rules this module keeps:

* **Roles are classes; coordination is this graph.** A role never calls another role. Every transfer is recorded as a
  handoff in the team state; the contract (``schemas/team``) refuses a transition that is not one of the seven
  permitted ones, a ninth handoff and a second revision, and the edge after the reviewer turns a revision that is no
  longer possible into an escalation.
* **The compiled M5 graph is not used.** The M5 node functions are called as functions on the embedded M5 state, so
  M5's edge "after the route, auto-log" does not exist here. The four steps before the overlay take no action store.
  The first row in the action database is written after the reviewer's final verdict and the overlay.
* **M6 can add caution, never remove it.** The overlay only ever turns ``auto_log`` into ``human_approval``. Nothing
  here approves, writes a decision or a confirmation, or turns a human approval into an automatic action.
* **Every M5 side effect is M5's own** (``auto_log_node``, ``request_review_node``, the approval nodes). The one M6
  side effect is the mock purchase record, created by ``ProcurementStore.ensure_purchase_record`` from the run ID
  alone, after ``execute_approved``.
* **A failure is never reported as success.** An exception, or an update that would make the team state
  contradictory, ends the run as ``failed`` with the error recorded. A valid approval whose purchase record could not
  be created ends ``completed`` with the error ``approved_but_not_created`` and the reason: the approval of the
  recommendation stands, and no record exists.

Building the graph does nothing (no model call, no lookup, no action, no file). Persistent start, resume and
decisions are in ``capstone.workflows.team_runner``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph

from capstone.agents.procurement_agent import ProcurementRole
from capstone.agents.rag_agent import CorpusEvidence, ManualRagRole
from capstone.agents.safety_reviewer import HANDOFF_LIMIT_REACHED, REVISION_LIMIT_REACHED, SafetyReviewer
from capstone.agents.team_roles import LogIntakeRole, MaintenanceRecommendationRole, part_numbers_in, record_handoff
from capstone.schemas.state import MAX_DETAIL_CHARS, MAX_LIST_ITEMS, ApprovalStatus, Route, RunStatus, apply_update
from capstone.schemas.team import (
    HUMAN,
    MAX_HANDOFFS,
    MAX_REVISIONS,
    LogIntakeRequest,
    ManualRagRequest,
    OverlayRule,
    ProcurementRequest,
    RecommendationRequest,
    ReviewRequest,
    ReviewVerdict,
    TeamRole,
    TeamStateDict,
    Verdict,
    validate_team_state,
)
from capstone.tools.erp_lookups import ErpLookups
from capstone.tools.procurement_actions import ProcurementStore, ProcurementStoreError, PurchaseOutcome
from capstone.tools.workflow_actions import ActionStore, ActionStoreError
from capstone.workflows import approvals as ap
from capstone.workflows import graph as m5
from capstone.workflows import nodes as wn

LOG_INTAKE, MANUAL_RAG = TeamRole.LOG_INTAKE.value, TeamRole.MANUAL_RAG.value
RECOMMENDATION, PROCUREMENT = TeamRole.MAINTENANCE_RECOMMENDATION.value, TeamRole.PROCUREMENT.value
SAFETY_REVIEWER = TeamRole.SAFETY_REVIEWER.value
OVERLAY, STORE_DRAFT, PURCHASE = "apply_overlay", "store_draft", "create_purchase_record"
CLARIFY, REFUSE, AUTO_LOG, REQUEST_REVIEW = m5.CLARIFY, m5.REFUSE, m5.AUTO_LOG, m5.REQUEST_REVIEW
AWAIT_APPROVAL, EXECUTE_APPROVED, RECORD_REJECTION = m5.AWAIT_APPROVAL, m5.EXECUTE_APPROVED, m5.RECORD_REJECTION
NODE_NAMES = (LOG_INTAKE, MANUAL_RAG, RECOMMENDATION, PROCUREMENT, SAFETY_REVIEWER, OVERLAY, STORE_DRAFT, CLARIFY,
              REFUSE, AUTO_LOG, REQUEST_REVIEW, AWAIT_APPROVAL, EXECUTE_APPROVED, RECORD_REJECTION, PURCHASE)
ROLE_NODES = (LOG_INTAKE, MANUAL_RAG, RECOMMENDATION, PROCUREMENT, SAFETY_REVIEWER)
APPROVED_BUT_NOT_CREATED = PurchaseOutcome.APPROVED_BUT_NOT_CREATED.value

# Handoffs a revision still needs after the review that asks for it (design §6: the worst case is exactly 8).
_HANDOFFS_NEEDED = {TeamRole.MAINTENANCE_RECOMMENDATION: 4, TeamRole.PROCUREMENT: 3}


@dataclass(frozen=True)
class TeamDeps:
    """Everything the team graph needs, injected by the caller (tests pass fakes and temporary folders)."""

    nodes: wn.WorkflowDeps  # M1 intake, M2 register and tools, M3 reader, M4 pipeline, M5 configuration
    actions: ActionStore  # the unchanged M5 action store: the only way to cause an M5 side effect
    procurement: ProcurementStore  # the M6 store on the same database (draft, confirmation, purchase record)
    corpus: CorpusEvidence  # the indexed corpus by chunk ID (the cited text for the evidence pack)
    lookups: ErpLookups  # the two read-only inventory/ERP lookups (in process or through the MCP client)
    lock_dir: Path  # per-run lock files, shared with M5
    observer: Any = None  # optional (M7): told when each node starts and ends; None = nothing is observed
    suppliers: Any = None  # the supplier register source (MCP resource erp://suppliers, or local); None = no lines

    def __post_init__(self) -> None:
        if not isinstance(self.procurement, ProcurementStore) or self.procurement.actions is not self.actions:
            raise TypeError("the procurement store must be built on the same M5 action store")


# ====================================================================== helpers


def _error(step: str, kind: str, detail: Any = None) -> dict[str, Any]:
    text = " ".join(str(detail).split())[:MAX_DETAIL_CHARS] if detail not in (None, "") else None
    return {"step": step, "kind": kind, "detail": text or None}


def _errors(state: Mapping[str, Any], step: str, kind: str, detail: Any = None) -> list[dict[str, Any]]:
    return ([dict(e) for e in state.get("team_errors", [])] + [_error(step, kind, detail)])[-MAX_LIST_ITEMS:]


def _failed(state: Mapping[str, Any], step: str, kind: str, detail: Any = None) -> dict[str, Any]:
    return {"team_status": RunStatus.FAILED.value, "team_errors": _errors(state, step, kind, detail)}


def _ids(state: Mapping[str, Any]) -> dict[str, Any]:
    return {"run_id": state["run_id"], "record_id": state["record_id"]}


def _with_workflow(state: Mapping[str, Any], workflow: Mapping[str, Any], *, final: bool = False) -> dict[str, Any]:
    """The update for a new embedded M5 state, with the team status that follows from it. ``final``: the node ends the
    run, so a completed M5 state completes the team run."""
    status = workflow.get("status")
    if status == RunStatus.FAILED.value:
        team = RunStatus.FAILED
    elif status == RunStatus.AWAITING_APPROVAL.value:
        team = RunStatus.AWAITING_APPROVAL
    elif final and status == RunStatus.COMPLETED.value:
        team = RunStatus.COMPLETED
    else:
        team = RunStatus.RUNNING
    return {"workflow": dict(workflow), "team_status": team.value}


def _arrive(state: Mapping[str, Any], source: str, target: str) -> dict[str, Any]:
    """Record the handoff into ``target`` unless the last handoff already ended there (a revision sent by the
    reviewer). Returns the counters that changed. A transition the contract does not permit raises."""
    handoffs = state.get("handoffs", [])
    if handoffs and handoffs[-1]["to_role"] == target:
        return {}
    after = record_handoff(state, source, target)
    return {"handoffs": after["handoffs"]}


def _unrouted(workflow: Mapping[str, Any]) -> dict[str, Any]:
    """The embedded state as the Manual RAG role left it (what the recommendation role's request carries)."""
    return {**workflow, "route": None, "risk_reasons": [], "approval_status": None}


def _guarded(name: str, function: Callable[[Mapping[str, Any]], dict[str, Any]]) -> Callable[[TeamStateDict], dict]:
    """A node never crashes the graph and never leaves an invalid team state behind."""

    def node(state: TeamStateDict) -> dict[str, Any]:
        try:
            update = function(state)
            validate_team_state({**state, **update})
            return update
        except GraphBubbleUp:  # the approval interrupt is control flow, not a failure
            raise
        except Exception as error:
            return _failed(state, name, "node_exception", type(error).__name__)

    node.__name__ = f"{name}_node"
    return node


def _observed(name: str, node: Callable[[TeamStateDict], dict], observer: Any) -> Callable[[TeamStateDict], dict]:
    """Optional (M7): report the start and the end of a node to an observer. The node's result and exceptions are
    passed on unchanged, and a problem inside the observer never reaches the graph."""

    def tell(method: str, *arguments: Any) -> Any:
        try:
            return getattr(observer, method)(*arguments)
        except Exception:
            return None

    def observed(state: TeamStateDict) -> dict[str, Any]:
        token = tell("start", name, state)
        try:
            update = node(state)
        except GraphBubbleUp:  # waiting for a human: not a failure
            tell("end", token, "waiting", None)
            raise
        failed = update.get("team_status") == RunStatus.FAILED.value
        tell("end", token, "failed" if failed else "ok", update)
        return update

    observed.__name__ = f"{name}_node"
    return observed


# ====================================================================== the five roles


def log_intake_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    result = LogIntakeRole(deps.nodes).run(LogIntakeRequest(**_ids(state), raw_record=state["workflow"]["raw_record"]))
    return _with_workflow(state, result.workflow)


def manual_rag_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    update = _arrive(state, LOG_INTAKE, MANUAL_RAG)
    result = ManualRagRole(deps.nodes, deps.corpus).run(ManualRagRequest(**_ids(state), workflow=state["workflow"]))
    evidence = result.evidence.model_dump(mode="json") if result.evidence is not None else None
    return {**update, **_with_workflow(state, result.workflow), "evidence": evidence}


def recommendation_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    update = _arrive(state, MANUAL_RAG, RECOMMENDATION)
    request = RecommendationRequest(**_ids(state), attempt=state["attempt"], workflow=_unrouted(state["workflow"]),
                                    evidence=state.get("evidence"))
    result = MaintenanceRecommendationRole(deps.nodes).run(request)
    workflow = result.workflow
    if workflow.get("route") not in m5.ROUTE_TO_NODE:
        return {**update, **_failed(state, RECOMMENDATION, "route_missing")}
    if workflow["route"] == Route.HUMAN_APPROVAL.value and workflow.get("recommendation") is None:
        # No recommendation was generated. M5 gives such a run its explicit abstention record when the review is
        # requested (``ensure_decidable``); here the same M5 record is set before the Safety Reviewer runs, so that
        # the verdict is bound to the recommendation hash the human will decide on. It cites nothing.
        workflow = {**workflow, **ap.ensure_decidable(workflow)}
        update["evidence"] = {"items": [], "unresolved_chunk_ids": []}
    return {**update, **_with_workflow(state, workflow)}


def procurement_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    """The Procurement role, when there is something it can assess: a recommendation, its evidence and a known asset
    class. Otherwise no draft is produced and the reviewer escalates (``procurement_draft_missing``)."""
    update = _arrive(state, RECOMMENDATION, PROCUREMENT)
    workflow, evidence = state["workflow"], state.get("evidence")
    asset, recommendation = workflow.get("asset") or {}, workflow.get("recommendation")
    if recommendation is None or evidence is None or not asset.get("known") or not asset.get("asset_code"):
        return {**update, "procurement_draft": None, "draft_hash": None}
    # earlier M6 purchases are duplicate candidates for ever; only the parts this run names can matter to the role
    named = set(part_numbers_in([recommendation.get("text", ""), *(item["text"] for item in evidence["items"])]))
    earlier = sorted(named & set(deps.procurement.purchased_part_numbers())) if named else []
    result = ProcurementRole(deps.lookups, deps.suppliers).run(ProcurementRequest(
        **_ids(state), attempt=state["attempt"], asset_tag=asset["asset_tag"], asset_code=asset["asset_code"],
        recommendation=recommendation, recommendation_hash=workflow["recommendation_hash"], evidence=evidence,
        earlier_purchase_part_numbers=earlier))
    return {**update, "procurement_draft": result.draft.model_dump(mode="json"), "draft_hash": result.draft_hash}


def _within_bounds(verdict: ReviewVerdict, state: Mapping[str, Any], handoffs: int) -> ReviewVerdict:
    """The bounds are enforced here, at the edge, whatever a role says: a revision that is no longer possible becomes
    an escalation with the reason added. It is never retried silently and never passed."""
    if verdict.verdict is not Verdict.REVISE:
        return verdict
    limit = None
    if state["revision_count"] >= MAX_REVISIONS or state["attempt"] != 1:
        limit = REVISION_LIMIT_REACHED
    elif handoffs + _HANDOFFS_NEEDED[verdict.revise_role] > MAX_HANDOFFS:
        limit = HANDOFF_LIMIT_REACHED
    if limit is None:
        return verdict
    return ReviewVerdict(verdict=Verdict.ESCALATE, reason_codes=(*verdict.reason_codes, limit), attempt=verdict.attempt,
                         recommendation_hash=verdict.recommendation_hash, draft_hash=verdict.draft_hash)


def safety_reviewer_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    update = _arrive(state, PROCUREMENT, SAFETY_REVIEWER)
    current = {**state, **update}
    request = ReviewRequest(**_ids(state), attempt=state["attempt"], workflow=state["workflow"],
                            evidence=state.get("evidence"), draft=state.get("procurement_draft"),
                            draft_hash=state.get("draft_hash"), revision_count=state["revision_count"],
                            handoff_count=len(current["handoffs"]))
    verdict = _within_bounds(SafetyReviewer(deps.nodes.config, deps.lookups).run(request), state, len(current["handoffs"]))
    current["reviews"] = [*state.get("reviews", []), verdict.model_dump(mode="json")]
    if verdict.verdict is Verdict.PASS:
        return {**update, "reviews": current["reviews"]}
    target = HUMAN if verdict.verdict is Verdict.ESCALATE else verdict.revise_role.value
    after = record_handoff(current, SAFETY_REVIEWER, target, verdict.reason_codes)
    return {"reviews": current["reviews"], "handoffs": after["handoffs"], "attempt": after["attempt"],
            "revision_count": after["revision_count"]}


# ====================================================================== overlay and draft


def overlay_rules(state: Mapping[str, Any]) -> tuple[OverlayRule, ...]:
    """Which rules apply to a state the M5 table routed to ``auto_log`` (design §8.3). Empty for every other route:
    ``human_approval``, ``clarify`` and ``refuse`` are never changed, and no rule exists in the other direction."""
    if state["workflow"].get("route") != Route.AUTO_LOG.value:
        return ()
    reviews, draft = state.get("reviews") or [], state.get("procurement_draft") or {}
    rules = []
    if reviews and reviews[-1]["verdict"] == Verdict.ESCALATE.value:
        rules.append(OverlayRule.REVIEWER_ESCALATION)
    if draft.get("lines"):
        rules.append(OverlayRule.PROCUREMENT_REQUIRES_APPROVAL)
    return tuple(rules)


def overlay_node(state: Mapping[str, Any]) -> dict[str, Any]:
    """Escalate-only: ``auto_log`` becomes ``human_approval`` (pending) when the reviewer escalated or the draft has
    a purchase line. Writes nothing outside the state."""
    reviews = state.get("reviews") or []
    if not reviews or reviews[-1]["verdict"] == Verdict.REVISE.value:
        return _failed(state, OVERLAY, "review_not_final")
    rules = overlay_rules(state)
    if not rules:
        return {}
    workflow = dict(state["workflow"])
    workflow.update(route=Route.HUMAN_APPROVAL.value, approval_status=ApprovalStatus.PENDING.value,
                    risk_reasons=[*workflow.get("risk_reasons", []), *(rule.value for rule in rules)])
    return {**_with_workflow(state, workflow), "overlay": {"rules": [rule.value for rule in rules],
                                                           "original_route": Route.AUTO_LOG.value}}


def store_draft_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    """The first write of a run with something to buy: its one immutable draft, before any review request."""
    draft = state.get("procurement_draft") or {}
    if not draft.get("lines"):
        return {}
    try:
        result = deps.procurement.store_draft(state)
    except (ProcurementStoreError, ActionStoreError) as error:
        return _failed(state, STORE_DRAFT, getattr(error, "code", "store_unavailable"), str(error))
    return {"draft_stored": result.as_state_ref()}


# ====================================================================== M5 nodes on the embedded state


def _m5_node(state: Mapping[str, Any], function: Callable[[Mapping[str, Any]], dict[str, Any]], *,
             final: bool = False) -> dict[str, Any]:
    workflow = state["workflow"]
    return _with_workflow(state, apply_update(workflow, function(workflow)), final=final)


def auto_log_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    """M5 action A1, reachable only when the FINAL route is still ``auto_log``: the reviewer passed and there is
    nothing to buy. The M5 store re-applies the routing table itself and refuses anything else."""
    reviews, draft = state.get("reviews") or [], state.get("procurement_draft") or {}
    if (state["workflow"].get("route") != Route.AUTO_LOG.value or not reviews
            or reviews[-1]["verdict"] != Verdict.PASS.value or draft.get("lines") or state.get("overlay")):
        return _failed(state, AUTO_LOG, "auto_log_not_allowed")
    return _m5_node(state, lambda workflow: m5.auto_log_node(workflow, deps.actions), final=True)


def purchase_node(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    """After ``execute_approved``: create the run's mock purchase record, or adopt the one that exists. The store
    takes the run ID only and reads all evidence from the database; this node cannot make it create anything."""
    done = {"team_status": RunStatus.COMPLETED.value}
    if state.get("draft_stored") is None:
        return done  # nothing to buy: the approval covers the recommendation
    try:
        result = deps.procurement.ensure_purchase_record(state["run_id"])
    except (ProcurementStoreError, ActionStoreError) as error:
        return {**done, "team_errors": _errors(state, PURCHASE, APPROVED_BUT_NOT_CREATED,
                                               getattr(error, "code", "store_unavailable"))}
    if result.record is not None:
        return {**done, "purchase_record": result.as_state_ref()}
    return {**done, "team_errors": _errors(state, PURCHASE, APPROVED_BUT_NOT_CREATED, result.reason)}


# ====================================================================== edges


def _stop_or(target: str | Callable[[Mapping[str, Any]], str]) -> Callable[[TeamStateDict], str]:
    def choose(state: TeamStateDict) -> str:
        if state.get("team_status") == RunStatus.FAILED.value:
            return END
        return target if isinstance(target, str) else target(state)

    return choose


def after_recommendation(state: Mapping[str, Any]) -> str:
    """Clarify and refuse skip procurement and review (design §6); every other route goes on to the Procurement role."""
    route = state["workflow"].get("route")
    return m5.ROUTE_TO_NODE[route] if route in (Route.CLARIFY.value, Route.REFUSE.value) else PROCUREMENT


def after_review(state: Mapping[str, Any]) -> str:
    """Reads the typed verdict only: a revision goes to the named role, anything else to the overlay."""
    last = (state.get("reviews") or [{}])[-1]
    if last.get("verdict") == Verdict.REVISE.value:
        return last.get("revise_role") if last.get("revise_role") in (RECOMMENDATION, PROCUREMENT) else END
    return OVERLAY


def after_store_draft(state: Mapping[str, Any]) -> str:
    """The final route, read from the typed field after the overlay. Nothing else selects the action branch."""
    return {Route.AUTO_LOG.value: AUTO_LOG, Route.HUMAN_APPROVAL.value: REQUEST_REVIEW}.get(
        state["workflow"].get("route"), END)


def after_decision(state: Mapping[str, Any]) -> str:
    return {ap.EXECUTE_APPROVED: EXECUTE_APPROVED, ap.RECORD_REJECTION: RECORD_REJECTION}.get(
        ap.after_decision(state["workflow"]), END)


# ====================================================================== build


def build_team_graph(deps: TeamDeps, checkpointer: Any = None, observer: Any = None) -> Any:
    """Compile the team graph. Pure construction. With a checkpointer the team state is saved after every node and
    the approval interrupt can be resumed in another process. ``observer`` (default: ``deps.observer``, normally
    None) is told when each node starts and ends; without one the graph is exactly the unobserved graph."""
    if not isinstance(deps, TeamDeps):
        raise TypeError("the team graph needs TeamDeps")
    store = deps.actions
    watcher = observer if observer is not None else deps.observer
    builder = StateGraph(TeamStateDict)
    nodes: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
        LOG_INTAKE: lambda s: log_intake_node(s, deps),
        MANUAL_RAG: lambda s: manual_rag_node(s, deps),
        RECOMMENDATION: lambda s: recommendation_node(s, deps),
        PROCUREMENT: lambda s: procurement_node(s, deps),
        SAFETY_REVIEWER: lambda s: safety_reviewer_node(s, deps),
        OVERLAY: overlay_node,
        STORE_DRAFT: lambda s: store_draft_node(s, deps),
        CLARIFY: lambda s: _m5_node(s, m5.clarify_node, final=True),
        REFUSE: lambda s: _m5_node(s, m5.refuse_node, final=True),
        AUTO_LOG: lambda s: auto_log_node(s, deps),
        REQUEST_REVIEW: lambda s: _m5_node(s, lambda w: m5.request_review_node(w, store)),
        AWAIT_APPROVAL: lambda s: _m5_node(s, lambda w: ap.await_approval_node(w, store)),
        EXECUTE_APPROVED: lambda s: _m5_node(s, lambda w: ap.execute_approved_node(w, store)),
        RECORD_REJECTION: lambda s: _m5_node(s, lambda w: ap.record_rejection_node(w, store), final=True),
        PURCHASE: lambda s: purchase_node(s, deps),
    }
    for name, function in nodes.items():
        node = _guarded(name, function)
        builder.add_node(name, node if watcher is None else _observed(name, node, watcher))

    builder.add_edge(START, LOG_INTAKE)
    builder.add_conditional_edges(LOG_INTAKE, _stop_or(MANUAL_RAG), {MANUAL_RAG: MANUAL_RAG, END: END})
    builder.add_conditional_edges(MANUAL_RAG, _stop_or(RECOMMENDATION), {RECOMMENDATION: RECOMMENDATION, END: END})
    builder.add_conditional_edges(RECOMMENDATION, _stop_or(after_recommendation),
                                  {CLARIFY: CLARIFY, REFUSE: REFUSE, PROCUREMENT: PROCUREMENT, END: END})
    builder.add_conditional_edges(PROCUREMENT, _stop_or(SAFETY_REVIEWER), {SAFETY_REVIEWER: SAFETY_REVIEWER, END: END})
    builder.add_conditional_edges(SAFETY_REVIEWER, _stop_or(after_review),
                                  {RECOMMENDATION: RECOMMENDATION, PROCUREMENT: PROCUREMENT, OVERLAY: OVERLAY, END: END})
    builder.add_conditional_edges(OVERLAY, _stop_or(STORE_DRAFT), {STORE_DRAFT: STORE_DRAFT, END: END})
    builder.add_conditional_edges(STORE_DRAFT, _stop_or(after_store_draft),
                                  {AUTO_LOG: AUTO_LOG, REQUEST_REVIEW: REQUEST_REVIEW, END: END})
    builder.add_conditional_edges(REQUEST_REVIEW, _stop_or(AWAIT_APPROVAL), {AWAIT_APPROVAL: AWAIT_APPROVAL, END: END})
    builder.add_conditional_edges(AWAIT_APPROVAL, _stop_or(after_decision),
                                  {EXECUTE_APPROVED: EXECUTE_APPROVED, RECORD_REJECTION: RECORD_REJECTION, END: END})
    builder.add_conditional_edges(EXECUTE_APPROVED, _stop_or(PURCHASE), {PURCHASE: PURCHASE, END: END})
    for terminal in (CLARIFY, REFUSE, AUTO_LOG, RECORD_REJECTION, PURCHASE):
        builder.add_edge(terminal, END)
    return builder.compile(checkpointer=checkpointer)
