"""PlantGuard M6 team runs: persistent start, resume and decisions (design: docs/m6_phase0_design.md §10.3, §13).

The LangGraph SQLite saver on its own file in its own folder (``<checkpoint_dir>/team/``), opened with the M5 helper
(same handling of missing, damaged and foreign files). ``thread_id`` = run ID; the team state is saved after every
node. The per-run lock is M5's, in the same lock folder, so an M5 command and an M6 command cannot work on one run at
the same time.

* ``start_team_run``  - a NEW run only; an existing run is never overwritten.
* ``resume_team_run`` - an EXISTING run only. A waiting run stays waiting unless the action database holds its
  decision; a finished run is reported as stored and no node runs.
* ``decide_team_run`` - approve or reject a waiting run. For an approval of a run with a passed procurement draft
  the approver must name the draft's exact hash: the confirmation is recorded first (``ProcurementStore.confirm_draft``),
  then the decision through the unchanged M5 ``ActionStore.record_decision``, then the graph is resumed. A crash in
  between loses nothing: the same command again adopts the confirmation and the decision.
* ``approval_request`` - what the approver is shown: the M5 approval request and, from the database, the complete
  stored draft with its recomputed hash.

A checkpoint is never proof. Before a stored run is reported or continued, whatever it claims is compared with the
action database: the decision and approved action (M5 ``verify_evidence``), the stored draft and the purchase record.
A mismatch is refused (``CheckpointInconsistent``) and nothing runs. This module has no code that writes a decision
other than passing the operator's request to M5, and none that writes a purchase record.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from langgraph.types import Command

from capstone.schemas.state import ApprovalDecision, ApprovalStatus, Decision, RunStatus, recommendation_hash
from capstone.schemas.team import (
    StoredVerdict,
    TeamRunInput,
    TeamRunOutput,
    TeamStateDict,
    TeamStateError,
    initial_team_state,
    team_output,
    to_team_state_dict,
    validate_team_state,
)
from capstone.tools.procurement_actions import ProcurementStoreError
from capstone.tools.workflow_actions import ActionStoreError, DecisionConflict, DecisionRejected
from capstone.workflows import approvals as ap
from capstone.workflows.checkpoints import (
    CheckpointError,
    CheckpointIncompatible,
    CheckpointInconsistent,
    CheckpointUnavailable,
    RunAlreadyExists,
    RunNotFound,
    open_checkpointer,
    thread_config,
)
from capstone.workflows.locks import run_lock
from capstone.workflows.team_graph import TeamDeps, build_team_graph

TEAM_CHECKPOINT_DIR = "team"
_MAX_STEPS = 4  # continue after a crash, reach the interrupt, apply the decision: never more invocations than this


@dataclass(frozen=True)
class TeamSnapshot:
    run_id: str
    state: TeamStateDict
    next_nodes: tuple[str, ...]
    waiting: bool  # stopped at the approval interrupt
    checkpoint_id: str = ""

    @property
    def finished(self) -> bool:
        return not self.next_nodes


@dataclass(frozen=True)
class TeamRunResult:
    state: TeamStateDict
    waiting: bool  # the run is waiting for a human decision
    request: dict[str, Any] | None  # what the approver is shown, when waiting
    invocations: int  # how many times the graph was invoked by this call (0 = nothing ran)

    @property
    def output(self) -> TeamRunOutput:
        return team_output(self.state)


def team_checkpoint_dir(checkpoint_dir: Path | str) -> Path:
    return Path(checkpoint_dir) / TEAM_CHECKPOINT_DIR


# ====================================================================== reading a stored run


def _snapshot(graph: Any, run_id: str) -> TeamSnapshot | None:
    """The stored team run, validated, or None when the thread has no usable checkpoint."""
    try:
        snap = graph.get_state(thread_config(run_id))
    except CheckpointError:
        raise
    except Exception as error:  # damaged rows, undecodable values
        raise CheckpointUnavailable(f"the checkpoint of {run_id} cannot be read: {type(error).__name__}") from None
    values = dict(snap.values or {})
    if not snap.config.get("configurable", {}).get("checkpoint_id") or not values:
        return None
    try:
        state = to_team_state_dict(validate_team_state(values))
    except TeamStateError as error:
        raise CheckpointIncompatible(f"the checkpoint of {run_id} is not a valid team state: {error}") from None
    if state["run_id"] != run_id:
        raise CheckpointIncompatible(f"the checkpoint stored under {run_id} belongs to another run")
    return TeamSnapshot(run_id, state, tuple(snap.next or ()), bool(tuple(snap.interrupts or ())),
                        str(snap.config["configurable"]["checkpoint_id"]))


def _verified(snapshot: TeamSnapshot, deps: TeamDeps) -> None:
    """Refuse a stored run that claims a decision, an approved action, a stored draft or a purchase record the action
    database does not hold."""
    state, run_id = snapshot.state, snapshot.run_id
    try:
        ap.verify_evidence(state["workflow"], deps.actions)
        claimed_draft, claimed_record = state.get("draft_stored"), state.get("purchase_record")
        if claimed_draft is not None:
            stored = deps.procurement.stored_draft(run_id)
            if stored is None or (stored.draft_hash, stored.verdict.value) != (
                    claimed_draft["draft_hash"], claimed_draft["verdict"]):
                raise CheckpointInconsistent(
                    f"{run_id}: the run claims a stored draft the action database does not hold; nothing was done")
        if claimed_record is not None:
            record = deps.procurement.purchase_record(run_id)
            if record is None or (record.purchase_key, record.draft_hash, record.total_inr) != (
                    claimed_record["purchase_key"], claimed_record["draft_hash"], claimed_record["total_inr"]):
                raise CheckpointInconsistent(
                    f"{run_id}: the run claims a purchase record the action database does not hold; nothing was done")
    except ap.EvidenceMismatch as error:
        raise CheckpointInconsistent(f"{run_id}: {error}; nothing was done") from None
    except (ActionStoreError, ProcurementStoreError) as error:
        raise CheckpointInconsistent(f"{run_id}: the action database cannot confirm the run: {error}") from None


def approval_request(state: Mapping[str, Any], deps: TeamDeps) -> dict[str, Any]:
    """What the approver is shown. The recommendation part is M5's own request; the procurement part is read from the
    database (never from the checkpoint): the complete stored draft as text and its recomputed hash."""
    request = ap.approval_request(state["workflow"])
    procurement = None
    try:
        shown = deps.procurement.approval_presentation(state["run_id"])
    except ProcurementStoreError as error:
        if getattr(error, "code", None) != "draft_missing":
            procurement = {"available": False, "problem": getattr(error, "code", "store_unavailable")}
    else:
        draft = shown.draft
        procurement = {"available": True, "draft_hash": shown.draft_hash, "verdict": shown.verdict.value,
                       "can_confirm": shown.can_confirm, "total_inr": draft.total_inr,
                       "record_kind": draft.record_kind.value if draft.record_kind else None,
                       "policy_authorisation_level": (draft.required_authorisation.value
                                                      if draft.required_authorisation else None),
                       "line_count": len(draft.lines), "text": shown.text}
    request["procurement"] = procurement
    request["draft_hash_required"] = bool(procurement and procurement.get("can_confirm") and request["can_approve"])
    return request


def load_team_run(run_id: str, deps: TeamDeps, checkpoint_dir: Path | str) -> TeamSnapshot:
    """Read a stored team run without running anything. ``RunNotFound`` if it does not exist."""
    with open_checkpointer(team_checkpoint_dir(checkpoint_dir), must_exist=True) as saver:
        snapshot = _snapshot(build_team_graph(deps, saver), run_id)
    if snapshot is None:
        raise RunNotFound(f"no team checkpoint exists for {run_id}")
    _verified(snapshot, deps)
    return snapshot


def list_team_runs(deps: TeamDeps, checkpoint_dir: Path | str) -> tuple[dict[str, Any], ...]:
    """Read-only: every team run in the team checkpoint database, ordered by run ID. Nothing runs, nothing is
    written and no lock is taken; a missing database is an empty list. A run whose checkpoint is damaged, invalid or
    inconsistent with the action database is listed with ``error`` instead of failing the list."""
    try:
        with open_checkpointer(team_checkpoint_dir(checkpoint_dir), must_exist=True) as saver:
            with saver.lock:
                thread_ids = [str(row[0]) for row in saver.conn.execute(
                    "SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id")]
            graph = build_team_graph(deps, saver)
            runs: list[dict[str, Any]] = []
            for thread_id in thread_ids:
                try:
                    snapshot = _snapshot(graph, thread_id)
                    if snapshot is None:
                        raise CheckpointUnavailable("no usable checkpoint")
                    _verified(snapshot, deps)
                except CheckpointError as error:
                    runs.append({"run_id": thread_id[:64], "error": f"{type(error).__name__}: {error}"[:300]})
                    continue
                state = snapshot.state
                waiting = snapshot.waiting and state["team_status"] == RunStatus.AWAITING_APPROVAL.value
                runs.append({"run_id": thread_id, "record_id": state["record_id"], "team_status": state["team_status"],
                             "route": state["workflow"].get("route"), "outcome": state["workflow"].get("outcome"),
                             "waiting": waiting, "finished": snapshot.finished, "error": None})
            return tuple(runs)
    except RunNotFound:
        return ()


# ====================================================================== running


def _invoke(graph: Any, graph_input: Any, run_id: str) -> None:
    try:
        graph.invoke(graph_input, thread_config(run_id), durability="sync")  # saved before the next node starts
    except sqlite3.Error as error:
        raise CheckpointUnavailable(f"the checkpoint could not be written: {type(error).__name__}") from None


def _advance(graph: Any, run_id: str, deps: TeamDeps) -> TeamRunResult:
    """Continue a stored run as far as the stored evidence allows, and report it. A waiting run is resumed ONLY if
    the action database holds its decision; a finished run is not invoked at all."""
    invocations = 0
    while True:
        snapshot = _snapshot(graph, run_id)
        if snapshot is None:
            raise RunNotFound(f"no team checkpoint exists for {run_id}")
        _verified(snapshot, deps)
        if snapshot.finished or invocations >= _MAX_STEPS:
            break
        if snapshot.waiting:
            stored = deps.actions.decision_for_run(run_id)
            if stored is None:
                break  # still waiting for a human; nothing runs
            _invoke(graph, Command(resume={"decision_key": stored.decision_key}), run_id)
        else:
            _invoke(graph, None, run_id)  # the process stopped between two nodes: continue from the saved state
        invocations += 1
    waiting = snapshot.waiting and snapshot.state["team_status"] == RunStatus.AWAITING_APPROVAL.value
    return TeamRunResult(snapshot.state, waiting, approval_request(snapshot.state, deps) if waiting else None, invocations)


def start_team_run(raw_record: Mapping[str, Any], deps: TeamDeps, checkpoint_dir: Path | str) -> TeamRunResult:
    """Start a NEW persistent team run for one intake record. ``RunAlreadyExists`` if the run has a team checkpoint
    (nothing is run, nothing is overwritten). ``TeamStateError`` for a record without a usable ``record_id``."""
    try:
        state = initial_team_state(TeamRunInput(raw_record=dict(raw_record)).raw_record)
    except ValueError as error:  # pydantic's validation error and TeamStateError are both ValueErrors
        raise TeamStateError(str(error)) from None
    run_id = state["run_id"]
    with run_lock(deps.lock_dir, run_id), open_checkpointer(team_checkpoint_dir(checkpoint_dir), must_exist=False) as saver:
        graph = build_team_graph(deps, saver)
        existing = _snapshot(graph, run_id)
        if existing is not None:
            raise RunAlreadyExists(f"{run_id} already exists (status {existing.state['team_status']}); it was not "
                                   "overwritten. Use resume or a decision command for an existing run")
        _invoke(graph, state, run_id)
        result = _advance(graph, run_id, deps)
    return TeamRunResult(result.state, result.waiting, result.request, result.invocations + 1)


def resume_team_run(run_id: str, deps: TeamDeps, checkpoint_dir: Path | str) -> TeamRunResult:
    """Continue an EXISTING team run. ``RunNotFound`` if there is no checkpoint (a new run is never started)."""
    thread_config(run_id)
    with run_lock(deps.lock_dir, run_id), open_checkpointer(team_checkpoint_dir(checkpoint_dir), must_exist=True) as saver:
        return _advance(build_team_graph(deps, saver), run_id, deps)


def decide_team_run(run_id: str, deps: TeamDeps, checkpoint_dir: Path | str, *, decision: str, record_id: str,
                    recommendation_hash_value: str, approver: str, note: str = "", draft_hash: str | None = None,
                    clock: Callable[[], datetime] | None = None) -> TeamRunResult:
    """Approve or reject a waiting team run, then continue it.

    The caller names what is being decided: run, record and recommendation hash (recomputed here from the stored
    recommendation), and - to approve a run that has a passed procurement draft - the draft's exact hash, as shown by
    ``approval_request``. Refusals write nothing: ``RunNotFound``, ``DecisionRejected`` (binding, eligibility,
    content, a missing or unexpected draft hash, the run is not waiting), ``ProcurementRejected`` (the hash is not
    the stored draft's; another approver already confirmed), ``DecisionConflict`` (the run already has a different
    decision). The same decision again is a no-op that reports the stored outcome."""
    thread_config(run_id)
    with run_lock(deps.lock_dir, run_id), open_checkpointer(team_checkpoint_dir(checkpoint_dir), must_exist=True) as saver:
        graph = build_team_graph(deps, saver)
        snapshot = _snapshot(graph, run_id)
        if snapshot is None:
            raise RunNotFound(f"no team checkpoint exists for {run_id}")
        _verified(snapshot, deps)
        workflow = snapshot.state["workflow"]
        request = ap.make_decision(run_id, record_id, recommendation_hash_value, decision, approver, note,
                                   clock or deps.actions.clock)
        try:
            wanted = ApprovalDecision.model_validate(request)
        except ValueError as error:
            raise DecisionRejected(f"invalid decision: {error}") from None
        if record_id != workflow["record_id"]:
            raise DecisionRejected("the decision does not belong to this run and record")
        if workflow.get("recommendation") is None or recommendation_hash_value != recommendation_hash(
                workflow["recommendation"]):
            raise DecisionRejected("the decision is not for the recommendation on file")
        stored_draft = deps.procurement.stored_draft(run_id)  # from the database, validated and re-hashed
        confirmable = stored_draft is not None and stored_draft.verdict is StoredVerdict.PASS
        if draft_hash is not None and (stored_draft is None or draft_hash != stored_draft.draft_hash):
            raise DecisionRejected("the draft hash is not the hash of this run's stored procurement draft")
        if draft_hash is not None and wanted.decision is not Decision.APPROVE:
            raise DecisionRejected("a draft hash is only given with an approval")
        existing = deps.actions.decision_for_run(run_id)
        if existing is not None:
            if existing.decision is not wanted.decision or existing.recommendation_hash != recommendation_hash_value:
                raise DecisionConflict(f"decision_conflict: this run was already decided ({existing.decision.value}); "
                                       "the first valid decision stands and nothing was written", existing)
        else:
            if (snapshot.state["team_status"] != RunStatus.AWAITING_APPROVAL.value
                    or workflow.get("approval_status") != ApprovalStatus.PENDING.value):
                raise DecisionRejected(f"the run is not waiting for a decision (status {snapshot.state['team_status']})")
            if wanted.decision is Decision.APPROVE and confirmable:
                if not ap.can_approve(workflow):
                    raise DecisionRejected("only an answered recommendation can be approved; this run can only be rejected")
                if draft_hash is None:
                    raise DecisionRejected("this run has a procurement draft: to approve, confirm the draft hash shown "
                                           "in the approval request; to decline the purchase, reject the run")
                # the approver names this exact draft BEFORE the decision exists (refusals write nothing)
                deps.procurement.confirm_draft(run_id, record_id, recommendation_hash_value, draft_hash, wanted.approver)
            # The decision is timed only now, after the confirmation is on disk: taken earlier (when the request was
            # first validated) it could be a second older than the confirmation, and the store then rightly refuses
            # the purchase (confirmation_after_decision).
            request = ap.make_decision(run_id, record_id, recommendation_hash_value, decision, approver, note,
                                       clock or deps.actions.clock)
            deps.actions.record_decision(workflow, request)  # M5, unchanged: decision (+ approved action), one transaction
        return _advance(graph, run_id, deps)
