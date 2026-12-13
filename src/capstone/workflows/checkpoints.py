"""M5 persistent checkpoints, start, resume and decisions (design: docs/m5_phase0_design.md §7, §8, §25).

The LangGraph SQLite saver on its own file (``plantguard_workflow.sqlite3`` in the checkpoint folder; never the M3
memory database, the vector index or the action database). ``thread_id`` = ``run_id``; the state is saved after every
node, so a completed node is not run again in a later process.

Three operations, each under the per-run lock:

* ``start_run``  - a NEW run only. An existing run is never overwritten (``RunAlreadyExists``); the one exception is
  an explicitly requested retry (``retry_failed=True``) of a run whose latest state is finished and ``failed`` and
  that has no decision and no approved action anywhere (checked explicitly, see ``_retry_refusal``). A retry is a new
  ATTEMPT of the same run on the same thread: its checkpoints are appended, earlier checkpoints are never deleted or
  rewritten, and the acceptance is recorded in the append-only table ``plantguard_retries`` of the checkpoint
  database before anything runs. ``run_history`` reads every attempt and its retry record.
* ``resume_run`` - an EXISTING run only. A missing checkpoint is refused (``RunNotFound``); a new workflow is never
  started silently. A run waiting for a human stays waiting unless the action database already holds its decision.
  A finished run is reported as stored: no node runs.
* ``decide_run`` - approve or reject a waiting run. The decision is written by ``ActionStore.record_decision`` (one
  transaction with the approved action) BEFORE the graph is resumed, so a crash in between loses nothing: the next
  ``resume_run`` or the same ``decide_run`` again finds the stored decision and applies exactly that one.

A checkpoint is never proof of an approval: every stored run is checked against the action database before it is
reported (``approvals.verify_evidence``); a mismatch is refused (``CheckpointInconsistent``).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from capstone.schemas.state import (
    RUN_ID_PATTERN,
    ApprovalDecision,
    ApprovalStatus,
    RunStatus,
    StateError,
    WorkflowStateDict,
    initial_state,
    to_graph_state,
    validate_state,
)
from capstone.schemas.state import recommendation_hash as compute_recommendation_hash
from capstone.schemas.state import ActionType, fresh_attempt_input, run_id_for
from capstone.tools.workflow_actions import (
    ActionStoreError,
    DecisionConflict,
    DecisionRejected,
    approved_action_key,
)
from capstone.workflows import approvals as ap
from capstone.workflows.graph import GraphDeps, build_graph
from capstone.workflows.locks import run_lock

CHECKPOINT_DB_FILE = "plantguard_workflow.sqlite3"
_SQLITE_HEADER = b"SQLite format 3\x00"
_CHECKPOINT_TABLES = {"checkpoints", "writes"}
_BUSY_TIMEOUT_S = 30.0
_MAX_STEPS = 4  # continue-after-crash, reach the interrupt, apply the decision: never more invocations than this

# The retry audit record (P6 hardening). Its own table in the checkpoint database: created on the first accepted
# retry, append-only (triggers), never touched by LangGraph. It is an audit trail, not an authority: whether a retry
# is allowed is decided from the latest checkpoint and the action database only.
RETRY_TABLE = "plantguard_retries"
_RETRY_SCHEMA = (
    f"""CREATE TABLE IF NOT EXISTS {RETRY_TABLE} (
        retry_id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        record_id TEXT NOT NULL,
        attempt INTEGER NOT NULL CHECK (attempt >= 2),
        failed_attempt INTEGER NOT NULL CHECK (failed_attempt >= 1 AND failed_attempt < attempt),
        failed_checkpoint_id TEXT NOT NULL CHECK (length(failed_checkpoint_id) > 0),
        failed_errors_json TEXT NOT NULL,
        accepted_at TEXT NOT NULL)""",
    f"""CREATE TRIGGER IF NOT EXISTS {RETRY_TABLE}_no_update BEFORE UPDATE ON {RETRY_TABLE}
        BEGIN SELECT RAISE(ABORT, 'append_only'); END""",
    f"""CREATE TRIGGER IF NOT EXISTS {RETRY_TABLE}_no_delete BEFORE DELETE ON {RETRY_TABLE}
        BEGIN SELECT RAISE(ABORT, 'append_only'); END""",
)


class CheckpointError(Exception):
    """Base class: the operation was refused and nothing was changed."""


class RunNotFound(CheckpointError):
    """No checkpoint exists for this run. Nothing was started."""


class RunAlreadyExists(CheckpointError):
    """A checkpoint already exists for this run. It was not overwritten."""


class CheckpointUnavailable(CheckpointError):
    """The checkpoint file cannot be opened or read (missing folder, damaged or foreign file)."""


class CheckpointIncompatible(CheckpointError):
    """The stored state is not a valid workflow state of this schema version."""


class CheckpointInconsistent(CheckpointError):
    """The stored state claims a decision or an approved action that the action database does not hold."""


@dataclass(frozen=True)
class RunSnapshot:
    run_id: str
    state: WorkflowStateDict
    next_nodes: tuple[str, ...]
    waiting: bool  # stopped at the approval interrupt
    request: dict[str, Any] | None  # what the approver is shown, when waiting
    checkpoint_id: str = ""

    @property
    def finished(self) -> bool:
        return not self.next_nodes


@dataclass(frozen=True)
class RunSummary:
    """One stored run as ``list_runs`` reports it. ``error`` is set (and the other fields may be empty) when the
    run's checkpoint cannot be read, is not a valid state, or disagrees with the action database."""

    run_id: str
    record_id: str | None = None
    status: str | None = None
    route: str | None = None
    approval_status: str | None = None
    outcome: str | None = None
    waiting: bool = False
    finished: bool = False
    request: dict[str, Any] | None = None
    error: str | None = None


@dataclass(frozen=True)
class RetryRecord:
    """One accepted retry request, as stored in ``plantguard_retries``."""

    retry_id: int
    run_id: str
    record_id: str
    attempt: int  # the attempt this retry started (2 = first retry)
    failed_attempt: int  # the attempt that had failed
    failed_checkpoint_id: str  # the final checkpoint of the failed attempt (still in the history)
    failed_errors: tuple[tuple[str, str], ...]  # (node, kind) of the failed state's errors
    accepted_at: str


@dataclass(frozen=True)
class RunAttempt:
    """One attempt of a run, read from the checkpoint history (oldest first). Attempt 1 is the original start; each
    later attempt was started by an accepted retry. ``is_latest`` marks the attempt whose state is the run's state."""

    number: int
    started: bool  # False: a retry was accepted and recorded but the process stopped before its first checkpoint
    checkpoint_ids: tuple[str, ...]  # oldest first
    started_at: str | None
    status: str | None  # status in the attempt's last checkpoint
    errors: tuple[tuple[str, str], ...]
    finished: bool
    is_latest: bool
    retries: tuple[RetryRecord, ...]  # the accepted request(s) that started this attempt; empty for attempt 1

    @property
    def final_checkpoint_id(self) -> str | None:
        return self.checkpoint_ids[-1] if self.checkpoint_ids else None


@dataclass(frozen=True)
class RunResult:
    state: WorkflowStateDict
    waiting: bool  # the run is waiting for a human decision
    request: dict[str, Any] | None
    invocations: int  # how many times the graph was invoked by this call (0 = nothing ran)


# ====================================================================== storage


def checkpoint_path(checkpoint_dir: Path | str) -> Path:
    return Path(checkpoint_dir) / CHECKPOINT_DB_FILE


def thread_config(run_id: str) -> dict[str, Any]:
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise RunNotFound("run_id must look like RUN-0123456789AB")
    return {"configurable": {"thread_id": run_id}}


@contextmanager
def open_checkpointer(checkpoint_dir: Path | str, *, must_exist: bool) -> Iterator[SqliteSaver]:
    """Open the checkpoint database. ``must_exist`` (resume, decide, load): a missing file is ``RunNotFound`` and is
    NOT created. A file that is not a healthy SQLite checkpoint database is refused, never repaired or replaced."""
    path = checkpoint_path(checkpoint_dir)
    if not path.is_file():
        if must_exist:
            raise RunNotFound("no checkpoint database exists; nothing to resume")
    else:
        try:
            with path.open("rb") as handle:
                header = handle.read(len(_SQLITE_HEADER))
        except OSError as error:
            raise CheckpointUnavailable(f"cannot read the checkpoint file: {type(error).__name__}") from None
        if header and header != _SQLITE_HEADER:
            raise CheckpointUnavailable("the checkpoint file is not a SQLite database")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False, timeout=_BUSY_TIMEOUT_S)
    except (sqlite3.Error, OSError) as error:
        raise CheckpointUnavailable(f"cannot open the checkpoint file: {type(error).__name__}") from None
    with closing(conn):
        try:
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise CheckpointUnavailable("the checkpoint file is damaged")
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if tables and not _CHECKPOINT_TABLES <= tables:
                raise CheckpointUnavailable("the file is not a PlantGuard checkpoint database")
            saver = SqliteSaver(conn)
            saver.setup()
        except sqlite3.Error as error:
            raise CheckpointUnavailable(f"the checkpoint file is unusable: {type(error).__name__}") from None
        yield saver


def _snapshot(graph: Any, run_id: str) -> RunSnapshot | None:
    """The stored run, validated, or None when the thread has no usable checkpoint."""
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
        state = to_graph_state(validate_state(values))
    except StateError as error:
        raise CheckpointIncompatible(f"the checkpoint of {run_id} is not a valid workflow state: {error}") from None
    if state["run_id"] != run_id:
        raise CheckpointIncompatible(f"the checkpoint stored under {run_id} belongs to another run")
    interrupts = tuple(snap.interrupts or ())
    request = dict(interrupts[0].value) if interrupts and isinstance(interrupts[0].value, Mapping) else None
    return RunSnapshot(run_id, state, tuple(snap.next or ()), bool(interrupts), request,
                       str(snap.config["configurable"]["checkpoint_id"]))


def load_run(run_id: str, deps: GraphDeps, checkpoint_dir: Path | str) -> RunSnapshot:
    """Read a stored run without running anything (no lock needed). ``RunNotFound`` if it does not exist."""
    with open_checkpointer(checkpoint_dir, must_exist=True) as saver:
        snapshot = _snapshot(build_graph(deps, saver), run_id)
    if snapshot is None:
        raise RunNotFound(f"no checkpoint exists for {run_id}")
    _verified(snapshot, deps)
    return snapshot


def list_runs(deps: GraphDeps, checkpoint_dir: Path | str) -> tuple[RunSummary, ...]:
    """Read-only: every run in the checkpoint database, ordered by run ID. Nothing runs, nothing is written, no lock
    is taken, and a missing checkpoint database is an empty list (the file is not created). A run whose checkpoint is
    damaged, invalid or inconsistent with the action database is listed with ``error`` instead of failing the list."""
    try:
        with open_checkpointer(checkpoint_dir, must_exist=True) as saver:
            with saver.lock:
                thread_ids = [row[0] for row in saver.conn.execute(
                    "SELECT DISTINCT thread_id FROM checkpoints ORDER BY thread_id")]
            graph = build_graph(deps, saver)
            summaries = []
            for thread_id in thread_ids:
                if not isinstance(thread_id, str) or not re.fullmatch(RUN_ID_PATTERN, thread_id):
                    summaries.append(RunSummary(str(thread_id)[:64], error="not a PlantGuard run ID"))
                    continue
                try:
                    snapshot = _snapshot(graph, thread_id)
                    if snapshot is None:
                        summaries.append(RunSummary(thread_id, error="no usable checkpoint"))
                        continue
                    _verified(snapshot, deps)
                except CheckpointError as error:
                    summaries.append(RunSummary(thread_id, error=f"{type(error).__name__}: {error}"[:300]))
                    continue
                state = snapshot.state
                waiting = snapshot.waiting and state["status"] == RunStatus.AWAITING_APPROVAL.value
                summaries.append(RunSummary(thread_id, state["record_id"], state["status"], state.get("route"),
                                            state.get("approval_status"), state.get("outcome"), waiting,
                                            snapshot.finished, snapshot.request if waiting else None))
            return tuple(summaries)
    except RunNotFound:
        return ()
    except sqlite3.Error as error:
        raise CheckpointUnavailable(f"the checkpoint database cannot be listed: {type(error).__name__}") from None


def _verified(snapshot: RunSnapshot, deps: GraphDeps) -> None:
    try:
        ap.verify_evidence(snapshot.state, deps.actions)
    except ap.EvidenceMismatch as error:
        raise CheckpointInconsistent(f"{snapshot.run_id}: {error}; nothing was done") from None
    except ActionStoreError as error:
        raise CheckpointInconsistent(f"{snapshot.run_id}: the action database cannot confirm the run: {error}") from None


# ====================================================================== attempts and the retry audit record


def _error_pairs(values: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple((str(e.get("node")), str(e.get("kind"))) for e in values.get("errors") or () if isinstance(e, Mapping))


def _retry_records(saver: SqliteSaver, run_id: str) -> tuple[RetryRecord, ...]:
    with saver.lock:
        exists = saver.conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                                    (RETRY_TABLE,)).fetchone()
        rows = saver.conn.execute(
            f"SELECT retry_id, run_id, record_id, attempt, failed_attempt, failed_checkpoint_id, failed_errors_json, "
            f"accepted_at FROM {RETRY_TABLE} WHERE run_id = ? ORDER BY retry_id", (run_id,)).fetchall() if exists else []
    return tuple(RetryRecord(r[0], r[1], r[2], r[3], r[4], r[5], tuple(tuple(x) for x in json.loads(r[6])), r[7])
                 for r in rows)


def _record_retry(saver: SqliteSaver, snapshot: RunSnapshot, attempt: int, accepted_at: str) -> None:
    """Append the audit record of an accepted retry and commit it, BEFORE the new attempt writes anything."""
    errors = json.dumps(_error_pairs(snapshot.state))
    with saver.lock:
        for statement in _RETRY_SCHEMA:
            saver.conn.execute(statement)
        saver.conn.execute(
            f"INSERT INTO {RETRY_TABLE} (run_id, record_id, attempt, failed_attempt, failed_checkpoint_id, "
            "failed_errors_json, accepted_at) VALUES (?,?,?,?,?,?,?)",
            (snapshot.run_id, snapshot.state["record_id"], attempt, attempt - 1, snapshot.checkpoint_id, errors,
             accepted_at))
        saver.conn.commit()


def _attempts(graph: Any, saver: SqliteSaver, run_id: str) -> tuple[RunAttempt, ...]:
    """Every attempt of a run, oldest first: checkpoints grouped at each start (LangGraph marks the checkpoint that
    receives a start input with ``source == "input"``), joined with the retry records."""
    try:
        history = list(graph.get_state_history(thread_config(run_id)))[::-1]
        records = _retry_records(saver, run_id)
    except CheckpointError:
        raise
    except Exception as error:
        raise CheckpointUnavailable(f"the history of {run_id} cannot be read: {type(error).__name__}") from None
    groups: list[list[Any]] = []
    for snap in history:
        if (snap.metadata or {}).get("source") == "input" or not groups:
            groups.append([])
        groups[-1].append(snap)
    attempts = []
    for number, group in enumerate(groups, start=1):
        last = group[-1]
        values = last.values or {}
        attempts.append(RunAttempt(
            number=number, started=True,
            checkpoint_ids=tuple(str(s.config["configurable"]["checkpoint_id"]) for s in group),
            started_at=group[0].created_at, status=values.get("status"), errors=_error_pairs(values),
            finished=not last.next, is_latest=number == len(groups),
            retries=tuple(r for r in records if r.attempt == number)))
    pending = tuple(r for r in records if r.attempt > len(groups))
    if pending:  # accepted and recorded, but the process stopped before the attempt's first checkpoint
        attempts.append(RunAttempt(len(groups) + 1, False, (), None, None, (), False, False, pending))
    return tuple(attempts)


def run_history(run_id: str, deps: GraphDeps, checkpoint_dir: Path | str) -> tuple[RunAttempt, ...]:
    """Read-only: every attempt of a run with its checkpoints, final status and errors, and the retry record that
    started it. Nothing runs and nothing is written. ``RunNotFound`` if the run does not exist."""
    with open_checkpointer(checkpoint_dir, must_exist=True) as saver:
        attempts = _attempts(build_graph(deps, saver), saver, run_id)
    if not attempts:
        raise RunNotFound(f"no checkpoint exists for {run_id}")
    return attempts


def _retry_refusal(existing: RunSnapshot, new_state: Mapping[str, Any], deps: GraphDeps) -> str | None:
    """Why this existing run may NOT be started again, or None if a retry is allowed. Every condition is checked
    explicitly; nothing is inferred from a database trigger. (The caller holds the run lock; the checkpoint has
    already been opened, validated and compared with the action database.)"""
    state, run_id = existing.state, existing.run_id
    if (state["run_id"], state["record_id"]) != (new_state["run_id"], new_state["record_id"]) or (
            run_id_for(state["record_id"]) != run_id):
        return "the stored run does not belong to this record"
    if not existing.finished:
        return f"the run is not finished (status {state['status']}); use resume or a decision command"
    if state["status"] != RunStatus.FAILED.value:
        return f"the run did not fail (status {state['status']})"
    if (state.get("approval") is not None or state.get("approval_status") in (
            ApprovalStatus.APPROVED.value, ApprovalStatus.REJECTED.value) or state.get("outcome") is not None
            or any(a.get("action_type") == ActionType.APPROVED.value for a in state.get("actions", []))):
        return "the run carries a decision"
    if deps.actions.decision_for_run(run_id) is not None:
        return "a decision is recorded for the run"
    return None


def _approved_action_exists(existing: RunSnapshot, deps: GraphDeps) -> bool:
    """An approved action for this run OR this record, looked up directly (not inferred from the decision table)."""
    store = deps.actions
    return (store.action(approved_action_key(existing.state["record_id"])) is not None
            or any(a.action_type is ActionType.APPROVED for a in store.actions(existing.run_id)))


# ====================================================================== running


def _invoke(graph: Any, graph_input: Any, run_id: str) -> None:
    try:
        graph.invoke(graph_input, thread_config(run_id), durability="sync")  # saved before the next node starts
    except sqlite3.Error as error:
        raise CheckpointUnavailable(f"the checkpoint could not be written: {type(error).__name__}") from None


def _advance(graph: Any, run_id: str, deps: GraphDeps) -> RunResult:
    """Continue a stored run as far as the stored evidence allows, and report it. A waiting run is resumed ONLY if
    the action database holds its decision; a finished run is not invoked at all."""
    invocations = 0
    while True:
        snapshot = _snapshot(graph, run_id)
        if snapshot is None:
            raise RunNotFound(f"no checkpoint exists for {run_id}")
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
    waiting = snapshot.waiting and snapshot.state["status"] == RunStatus.AWAITING_APPROVAL.value
    return RunResult(snapshot.state, waiting, snapshot.request if waiting else None, invocations)


def start_run(raw_record: Mapping[str, Any], deps: GraphDeps, checkpoint_dir: Path | str, *,
              retry_failed: bool = False, clock: Callable[[], datetime] | None = None) -> RunResult:
    """Start a NEW persistent run for one intake record. Raises ``RunAlreadyExists`` if the run has a checkpoint
    (nothing is run, nothing is overwritten).

    ``retry_failed=True`` (never the default) allows a new attempt of an existing run, only if ALL of this holds:
    the stored checkpoint opens, validates and belongs to this run and record; it agrees with the action database
    (else ``CheckpointInconsistent``); its latest state is finished and ``failed``; neither the state nor the action
    database holds a decision; no approved action exists for the run or the record. Otherwise ``RunAlreadyExists``.
    An accepted retry is recorded (``plantguard_retries``) before it runs; its checkpoints are appended to the same
    thread, so the failed attempt stays in the history (``run_history``). Actions are never duplicated (P4), and a
    retry cannot write a decision or an approved action."""
    state = initial_state(raw_record)  # StateError for an unusable record: nothing is started
    run_id = state["run_id"]
    with run_lock(deps.lock_dir, run_id), open_checkpointer(checkpoint_dir, must_exist=False) as saver:
        graph = build_graph(deps, saver)
        existing = _snapshot(graph, run_id)  # damaged or invalid: CheckpointUnavailable / CheckpointIncompatible
        if existing is not None:
            if not retry_failed:
                raise RunAlreadyExists(f"{run_id} already exists (status {existing.state['status']}); it was not "
                                       "overwritten. Use resume or a decision command for an existing run")
            _verified(existing, deps)  # a checkpoint claiming a decision the database does not hold
            refusal = _retry_refusal(existing, state, deps)
            if refusal is None and _approved_action_exists(existing, deps):
                # no decision anywhere, yet an approved action: the action database was altered outside this program
                raise CheckpointInconsistent(f"{run_id}: an approved action exists without a decision; nothing was done")
            if refusal is not None:
                raise RunAlreadyExists(f"{run_id} cannot be retried: {refusal}. It was not overwritten")
            attempt = sum(1 for a in _attempts(graph, saver, run_id) if a.started) + 1
            now = (clock or (lambda: datetime.now(UTC)))().astimezone(UTC).isoformat(timespec="seconds")
            try:
                _record_retry(saver, existing, attempt, now)  # committed before the new attempt writes anything
            except sqlite3.Error as error:
                raise CheckpointUnavailable(f"the retry could not be recorded: {type(error).__name__}") from None
            # A new attempt starts with empty audit lists: the reducers would otherwise merge the failed attempt's
            # actions and errors into it (M5.C1 reducers; before them the input replaced the lists).
            state = fresh_attempt_input(state)
        _invoke(graph, state, run_id)
        result = _advance(graph, run_id, deps)
    return RunResult(result.state, result.waiting, result.request, result.invocations + 1)


def resume_run(run_id: str, deps: GraphDeps, checkpoint_dir: Path | str) -> RunResult:
    """Continue an EXISTING run. Raises ``RunNotFound`` if there is no checkpoint (a new run is never started)."""
    thread_config(run_id)
    with run_lock(deps.lock_dir, run_id), open_checkpointer(checkpoint_dir, must_exist=True) as saver:
        return _advance(build_graph(deps, saver), run_id, deps)


def decide_run(run_id: str, deps: GraphDeps, checkpoint_dir: Path | str, *, decision: str, record_id: str,
               recommendation_hash: str, approver: str, note: str = "",
               clock: Callable[[], datetime] | None = None) -> RunResult:
    """Approve or reject a waiting run, then continue it.

    The caller names what is being decided (run, record and recommendation hash, as shown in the approval request);
    all three must match the stored run, whose hash is recomputed from its stored recommendation. Refusals write
    nothing: ``RunNotFound`` (no such run), ``DecisionRejected`` (binding, eligibility, content, or the run is not
    waiting), ``DecisionConflict`` (the run already has a different decision). The same decision again is a no-op
    that reports the stored outcome."""
    thread_config(run_id)
    with run_lock(deps.lock_dir, run_id), open_checkpointer(checkpoint_dir, must_exist=True) as saver:
        graph = build_graph(deps, saver)
        snapshot = _snapshot(graph, run_id)
        if snapshot is None:
            raise RunNotFound(f"no checkpoint exists for {run_id}")
        _verified(snapshot, deps)
        state = snapshot.state
        request = ap.make_decision(run_id, record_id, recommendation_hash, decision, approver, note, clock)
        try:
            ApprovalDecision.model_validate(request)  # decision value, approver, note; a rejection needs a reason
        except ValueError as error:
            raise DecisionRejected(f"invalid decision: {error}") from None
        if record_id != state["record_id"]:
            raise DecisionRejected("the decision does not belong to this run and record")
        if state.get("recommendation") is None or recommendation_hash != compute_recommendation_hash(
                state["recommendation"]):
            raise DecisionRejected("the decision is not for the recommendation on file")
        existing = deps.actions.decision_for_run(run_id)
        if existing is not None:
            if existing.decision.value != decision or existing.recommendation_hash != recommendation_hash:
                raise DecisionConflict(f"decision_conflict: this run was already decided ({existing.decision.value}); "
                                       "the first valid decision stands and nothing was written", existing)
        else:
            if (state["status"] != RunStatus.AWAITING_APPROVAL.value
                    or state.get("approval_status") != ApprovalStatus.PENDING.value):
                raise DecisionRejected(f"the run is not waiting for a decision (status {state['status']})")
            deps.actions.record_decision(state, request)  # decision (+ approved action) committed before any resume
        return _advance(graph, run_id, deps)
