"""M5 idempotent action store (design: docs/m5_phase0_design.md §9, §9.1, §9.2).

**SQLite is the authority.** ``runtime/outputs/workflow_actions.sqlite3`` holds every workflow action and approval
decision. Exactly-once is enforced by the database (primary keys, partial UNIQUE indexes, triggers) inside
``BEGIN IMMEDIATE`` transactions, never by a check-then-write in application code: an insert either creates the one
record or fails on a constraint, and then the existing record is returned (same recommendation hash) or a conflict is
raised (different hash; nothing written). Rows are append-only (UPDATE and DELETE are refused by triggers).

**Mirrors are not authoritative.** ``maintenance_log.jsonl``, ``approved_recommendations.jsonl`` and
``approval_decisions.jsonl`` are human-readable exports, regenerated from the database with an atomic replace. The
existing M2 review queue (``human_review_requests.jsonl``, written only through the unchanged M2
``request_human_review``) is treated the same way: the requirement is recorded in SQLite first, the queue line is a
separately repeatable append, and ``reconcile`` recreates a missing line. No mirror or queue file is ever read to
decide whether an action, a review request or an approval exists.

Action types (exactly the approved three): ``log_minor_issue`` (A1), ``request_human_review`` (A2), ``approved`` (A3).
An ``approved`` row can only be inserted when a matching ``approve`` decision row already exists (database trigger).

**Decisions (P6).** ``record_decision`` is the ONLY code path that writes a decision. It writes the decision and, for
an approval, the approved action in ONE transaction (the trigger sees the decision inserted a statement earlier); if
anything fails, both are rolled back. The first valid decision for a run wins: the same decision again returns the
existing records, a different one is refused. ``decision_for_run`` is a read. ``reconcile`` never writes a decision.
The store validates the binding itself (run, record, recommendation hash RECOMPUTED from the stored recommendation,
pending status, an existing review request) and never trusts a hash supplied by a caller.

It makes no risk decision of its own: ``log_minor_issue`` re-applies the approved routing table to the state it is
given and refuses anything that table would not auto-log.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capstone.schemas.state import (
    ActionStatus,
    ActionType,
    ApprovalDecision,
    ApprovalStatus,
    Decision,
    RecommendationStatus,
    Route,
    RunStatus,
    WorkflowState,
    recommendation_hash,
    validate_state,
)
from capstone.schemas.tools import MAX_REVIEW_REASON_CHARS, RequestHumanReviewArgs
from capstone.tools.actions import request_human_review as m2_request_human_review
from capstone.tools.actions import review_id_for
from capstone.workflows.config import WorkflowConfig
from capstone.workflows.routing import decide_route

ACTIONS_DB_FILE = "workflow_actions.sqlite3"
MAINTENANCE_LOG_MIRROR = "maintenance_log.jsonl"
APPROVED_MIRROR = "approved_recommendations.jsonl"
DECISIONS_MIRROR = "approval_decisions.jsonl"
SCHEMA_VERSION = 1
BUSY_TIMEOUT_S = 30.0

SCHEMA = (
    """CREATE TABLE decisions (
        decision_key TEXT PRIMARY KEY CHECK (length(decision_key) = 64),
        run_id TEXT NOT NULL UNIQUE,
        record_id TEXT NOT NULL,
        recommendation_hash TEXT NOT NULL CHECK (length(recommendation_hash) = 64),
        decision TEXT NOT NULL CHECK (decision IN ('approve', 'reject')),
        approver TEXT NOT NULL CHECK (length(trim(approver)) > 0),
        note TEXT NOT NULL DEFAULT '',
        decided_at TEXT NOT NULL)""",
    """CREATE TABLE actions (
        action_key TEXT PRIMARY KEY CHECK (length(action_key) = 64),
        action_type TEXT NOT NULL CHECK (action_type IN ('log_minor_issue', 'request_human_review', 'approved')),
        run_id TEXT NOT NULL,
        record_id TEXT NOT NULL,
        recommendation_hash TEXT CHECK (recommendation_hash IS NULL OR length(recommendation_hash) = 64),
        decision_key TEXT REFERENCES decisions(decision_key),
        review_id TEXT,
        payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
        created_at TEXT NOT NULL,
        CHECK (action_type = 'request_human_review' OR recommendation_hash IS NOT NULL),
        CHECK ((action_type = 'request_human_review') = (review_id IS NOT NULL)),
        CHECK ((action_type = 'approved') = (decision_key IS NOT NULL)))""",
    # one auto-log entry and one approved recommendation per record; one review request per run
    """CREATE UNIQUE INDEX ux_actions_one_per_record ON actions(action_type, record_id)
        WHERE action_type IN ('log_minor_issue', 'approved')""",
    "CREATE UNIQUE INDEX ux_actions_one_review_per_run ON actions(run_id) WHERE action_type = 'request_human_review'",
    # approval evidence (design §9.2): no approved action without the matching approve decision
    """CREATE TRIGGER actions_approved_needs_decision BEFORE INSERT ON actions WHEN NEW.action_type = 'approved'
        BEGIN SELECT RAISE(ABORT, 'approval_evidence_missing') WHERE NOT EXISTS (
            SELECT 1 FROM decisions d WHERE d.decision_key = NEW.decision_key AND d.decision = 'approve'
              AND d.run_id = NEW.run_id AND d.record_id = NEW.record_id
              AND d.recommendation_hash = NEW.recommendation_hash); END""",
    "CREATE TRIGGER actions_no_update BEFORE UPDATE ON actions BEGIN SELECT RAISE(ABORT, 'append_only'); END",
    "CREATE TRIGGER actions_no_delete BEFORE DELETE ON actions BEGIN SELECT RAISE(ABORT, 'append_only'); END",
    "CREATE TRIGGER decisions_no_update BEFORE UPDATE ON decisions BEGIN SELECT RAISE(ABORT, 'append_only'); END",
    "CREATE TRIGGER decisions_no_delete BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT, 'append_only'); END",
)
EXPECTED_OBJECTS = frozenset({"decisions", "actions", "ux_actions_one_per_record", "ux_actions_one_review_per_run",
                              "actions_approved_needs_decision", "actions_no_update", "actions_no_delete",
                              "decisions_no_update", "decisions_no_delete"})


# ====================================================================== errors


class ActionStoreError(Exception):
    """Base class. Nothing was written unless stated otherwise."""


class ActionRejected(ActionStoreError):
    """The state does not allow this action (wrong route, failed re-validation, contradictory state)."""


class ActionConflict(ActionStoreError):
    """A record already exists for this key with different content (e.g. another recommendation hash)."""

    def __init__(self, message: str, existing: StoredAction | None = None) -> None:
        super().__init__(message)
        self.existing = existing


class ApprovalEvidenceMissing(ActionStoreError):
    """An approved action was refused: no matching ``approve`` decision exists in the database."""


class StoreUnavailable(ActionStoreError):
    """The action database cannot be opened or is not the expected schema."""


class DecisionRejected(ActionStoreError):
    """The decision is not valid for this run (binding, status, eligibility or content). Nothing was written."""


class DecisionConflict(ActionStoreError):
    """A different decision already exists for this run: the first valid decision stands. Nothing was written."""

    def __init__(self, message: str, existing: StoredDecision) -> None:
        super().__init__(message)
        self.existing = existing


# ====================================================================== keys and deterministic text


def _sha(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def log_action_key(record_id: str) -> str:
    """A1: one auto-log entry per record (the recommendation hash is stored as a guard, not part of the key)."""
    return _sha(ActionType.LOG_MINOR_ISSUE.value, record_id)


def approved_action_key(record_id: str) -> str:
    """A3: one approved recommendation per record."""
    return _sha(ActionType.APPROVED.value, record_id)


def review_action_key(run_id: str) -> str:
    """A2: one review request per run."""
    return _sha(ActionType.REQUEST_HUMAN_REVIEW.value, run_id)


def decision_key(run_id: str, recommendation_hash: str) -> str:
    return _sha("decision", run_id, recommendation_hash)


def review_reason(run_id: str, record_id: str, reasons: tuple[str, ...] | list[str]) -> str:
    """Fixed template: no timestamp, no recommendation text, no text from the record. The same run always produces
    the same reason, hence the same M2 review ID."""
    text = f"Workflow run {run_id} (record {record_id}): human approval required - {', '.join(reasons)}."
    if len(text) > MAX_REVIEW_REASON_CHARS:
        raise ActionRejected("the review reason exceeds the M2 length limit")
    return text


# ====================================================================== records


@dataclass(frozen=True)
class StoredAction:
    action_key: str
    action_type: ActionType
    run_id: str
    record_id: str
    recommendation_hash: str | None
    decision_key: str | None
    review_id: str | None
    payload: dict[str, Any]
    created_at: str

    def as_json(self) -> dict[str, Any]:
        return {"action_key": self.action_key, "action_type": self.action_type.value, "run_id": self.run_id,
                "record_id": self.record_id, "recommendation_hash": self.recommendation_hash,
                "decision_key": self.decision_key, "review_id": self.review_id, "created_at": self.created_at,
                **self.payload}


@dataclass(frozen=True)
class ActionResult:
    """Outcome of one idempotent action. ``created`` is False when the record already existed (a no-op).
    ``mirror_ok`` False means only that a human-readable mirror or the M2 queue line could not be written; the
    database record stands and ``reconcile`` repairs the mirror."""

    record: StoredAction
    created: bool
    mirror_ok: bool = True
    mirror_error: str | None = None

    def as_state_action(self) -> dict[str, Any]:
        """The entry for the workflow state's ``actions`` list."""
        return {"action_type": self.record.action_type.value, "action_key": self.record.action_key,
                "status": (ActionStatus.CREATED if self.created else ActionStatus.EXISTING).value,
                "record_id": self.record.record_id, "recommendation_hash": self.record.recommendation_hash,
                "review_id": self.record.review_id}


@dataclass(frozen=True)
class StoredDecision:
    decision_key: str
    run_id: str
    record_id: str
    recommendation_hash: str
    decision: Decision
    approver: str
    note: str
    decided_at: str

    def as_state_approval(self) -> dict[str, Any]:
        """The value of the workflow state's ``approval`` field (always taken from the database, never from a caller)."""
        return {"run_id": self.run_id, "record_id": self.record_id, "recommendation_hash": self.recommendation_hash,
                "decision": self.decision.value, "approver": self.approver, "note": self.note,
                "decided_at": self.decided_at}


@dataclass(frozen=True)
class DecisionResult:
    """Outcome of ``record_decision``. ``created`` is False when the same decision already existed (a no-op).
    ``approved_action`` is set for an approval (the action written in the same transaction, or the existing one)."""

    decision: StoredDecision
    created: bool
    approved_action: ActionResult | None = None
    mirror_ok: bool = True
    mirror_error: str | None = None


_DECISION_COLUMNS = "decision_key, run_id, record_id, recommendation_hash, decision, approver, note, decided_at"


def _row_to_decision(row: tuple[Any, ...]) -> StoredDecision:
    key, run_id, record_id, rec_hash, decision, approver, note, decided_at = row
    return StoredDecision(key, run_id, record_id, rec_hash, Decision(decision), approver, note, decided_at)


@dataclass(frozen=True)
class ReconcileReport:
    mirrors_written: tuple[str, ...] = ()
    mirror_errors: tuple[str, ...] = ()
    review_requests_checked: int = 0
    review_requests_recreated: tuple[str, ...] = ()
    review_request_errors: tuple[str, ...] = ()
    integrity_violations: tuple[str, ...] = ()  # approved rows without a matching approve decision (tampering)

    @property
    def clean(self) -> bool:
        return not (self.mirror_errors or self.review_request_errors or self.integrity_violations)


def _row_to_action(row: sqlite3.Row | tuple[Any, ...]) -> StoredAction:
    key, kind, run_id, record_id, rec_hash, dec_key, review_id, payload, created = row
    return StoredAction(key, ActionType(kind), run_id, record_id, rec_hash, dec_key, review_id, json.loads(payload), created)


_COLUMNS = "action_key, action_type, run_id, record_id, recommendation_hash, decision_key, review_id, payload_json, created_at"


# ====================================================================== the store


@dataclass(frozen=True)
class ActionStore:
    database_path: Path
    mirror_dir: Path
    review_store_path: Path  # the existing M2 queue file (written only through the unchanged M2 function)
    repository: Any  # M2 MockApiRepository (the M2 function checks the asset exists)
    config: WorkflowConfig
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    @classmethod
    def from_settings(cls, settings: Any, repository: Any, config: WorkflowConfig) -> ActionStore:
        from capstone.tools.actions import review_store_path

        outputs = review_store_path(settings).parent
        return cls(outputs / ACTIONS_DB_FILE, outputs, review_store_path(settings), repository, config)

    # ---------------------------------------------------------------- connections and schema

    def _connect(self) -> sqlite3.Connection:
        try:
            Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self.database_path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA synchronous = FULL")
            return conn
        except (sqlite3.Error, OSError) as error:
            raise StoreUnavailable(f"cannot open the action database: {type(error).__name__}") from None

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """``BEGIN IMMEDIATE``: the cross-process write lock is taken before anything is read."""
        conn = self._open()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    def _open(self) -> sqlite3.Connection:
        conn = self._connect()
        try:
            self._ensure_schema(conn)
        except BaseException:
            conn.close()
            raise
        return conn

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
                if not EXPECTED_OBJECTS <= names:
                    raise StoreUnavailable("the action database is missing tables, indexes or triggers")
                return
            if version != 0:
                raise StoreUnavailable(f"unsupported action database version {version}")
            conn.execute("BEGIN IMMEDIATE")
            try:
                if conn.execute("PRAGMA user_version").fetchone()[0] == 0:  # re-checked under the write lock
                    if conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]:
                        raise StoreUnavailable("the file is not an empty or PlantGuard action database")
                    for statement in SCHEMA:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the action database is unusable: {type(error).__name__}") from None

    def initialize(self) -> None:
        """Create the database if needed and verify its schema (idempotent)."""
        self._open().close()

    # ---------------------------------------------------------------- reads (SQLite only)

    def action(self, action_key: str) -> StoredAction | None:
        conn = self._open()
        try:
            row = conn.execute(f"SELECT {_COLUMNS} FROM actions WHERE action_key = ?", (action_key,)).fetchone()
        finally:
            conn.close()
        return _row_to_action(row) if row else None

    def actions(self, run_id: str | None = None) -> tuple[StoredAction, ...]:
        conn = self._open()
        try:
            sql = f"SELECT {_COLUMNS} FROM actions" + (" WHERE run_id = ?" if run_id else "") + " ORDER BY created_at, rowid"
            rows = conn.execute(sql, (run_id,) if run_id else ()).fetchall()
        finally:
            conn.close()
        return tuple(_row_to_action(r) for r in rows)

    def review_request(self, run_id: str) -> StoredAction | None:
        """Whether a review request exists for a run: answered from SQLite only, never from the queue file."""
        return self.action(review_action_key(run_id))

    def decisions(self) -> tuple[dict[str, Any], ...]:
        conn = self._open()
        try:
            rows = conn.execute("SELECT decision_key, run_id, record_id, recommendation_hash, decision, approver, note, "
                                "decided_at FROM decisions ORDER BY decided_at, rowid").fetchall()
        finally:
            conn.close()
        keys = ("decision_key", "run_id", "record_id", "recommendation_hash", "decision", "approver", "note", "decided_at")
        return tuple(dict(zip(keys, row, strict=True)) for row in rows)

    # ---------------------------------------------------------------- the one write path

    def _insert(self, action: StoredAction) -> ActionResult:
        """Insert or adopt. The database decides: no prior existence check is used for correctness."""
        try:
            with self._transaction() as conn:
                self._insert_action_row(conn, action)
            return ActionResult(action, created=True)
        except sqlite3.IntegrityError as error:
            if "approval_evidence_missing" in str(error):
                raise ApprovalEvidenceMissing(
                    "no matching approve decision exists for this run, record and recommendation") from None
            existing = self._existing_for(action)
            if existing is None:  # a constraint other than uniqueness failed: the row is not acceptable
                raise ActionRejected(f"the action record violates a database constraint: {error}") from None
            return self._adopt(action, existing)
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the action could not be stored: {type(error).__name__}") from None

    @staticmethod
    def _insert_action_row(conn: sqlite3.Connection, action: StoredAction) -> None:
        """The one INSERT into ``actions`` in this module (used inside a caller's transaction)."""
        payload = json.dumps(action.payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
        conn.execute(f"INSERT INTO actions ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?)",
                     (action.action_key, action.action_type.value, action.run_id, action.record_id,
                      action.recommendation_hash, action.decision_key, action.review_id, payload, action.created_at))

    def _existing_for(self, action: StoredAction) -> StoredAction | None:
        conn = self._open()
        try:
            if action.action_type is ActionType.REQUEST_HUMAN_REVIEW:
                row = conn.execute(f"SELECT {_COLUMNS} FROM actions WHERE action_type = ? AND run_id = ?",
                                   (action.action_type.value, action.run_id)).fetchone()
            else:
                row = conn.execute(f"SELECT {_COLUMNS} FROM actions WHERE action_type = ? AND record_id = ?",
                                   (action.action_type.value, action.record_id)).fetchone()
        finally:
            conn.close()
        return _row_to_action(row) if row else None

    @staticmethod
    def _adopt(wanted: StoredAction, existing: StoredAction) -> ActionResult:
        same = (existing.action_key == wanted.action_key and existing.run_id == wanted.run_id
                and existing.record_id == wanted.record_id
                and existing.recommendation_hash == wanted.recommendation_hash
                and existing.review_id == wanted.review_id and existing.decision_key == wanted.decision_key)
        if not same:
            raise ActionConflict(
                f"action_conflict: a {existing.action_type.value} record already exists for this "
                f"{'run' if existing.action_type is ActionType.REQUEST_HUMAN_REVIEW else 'record'} with different "
                "content (recommendation hash, run or review ID); nothing was written", existing)
        return ActionResult(existing, created=False)

    def _now(self) -> str:
        return self.clock().astimezone(UTC).isoformat(timespec="seconds")

    # ---------------------------------------------------------------- A1: log a minor issue

    def log_minor_issue(self, state: Mapping[str, Any] | WorkflowState) -> ActionResult:
        """One maintenance-log entry per record. Accepts only a valid state that the approved routing table itself
        would auto-log; makes no risk decision of its own."""
        model = _validated(state)
        if model.route is not Route.AUTO_LOG or model.approval_status is not ApprovalStatus.NOT_REQUIRED:
            raise ActionRejected("log_minor_issue is only allowed for a state routed to auto_log")
        if model.status is RunStatus.FAILED or model.errors:
            raise ActionRejected("log_minor_issue is not allowed for a failed run or a run with recorded errors")
        decision = decide_route(model, self.config)  # the same table that routed the run, re-applied to this state
        if decision.route is not Route.AUTO_LOG or decision.reasons != model.risk_reasons:
            raise ActionRejected("the state does not satisfy the auto-log conditions of the routing table "
                                 f"(table says {decision.route.value}: {', '.join(decision.reasons)})")
        assert model.asset is not None and model.recommendation is not None and model.event is not None  # by validation
        payload = {
            "event_id": model.event_id, "asset_tag": model.asset.asset_tag, "asset_code": model.event.asset_code.value,
            "criticality": model.asset.criticality, "source": model.event.source.value,
            "risk_reasons": list(model.risk_reasons), "question": model.question,
            "recommendation": model.recommendation.text,
            "citations": [c.model_dump(mode="json") for c in model.recommendation.citations],
        }
        action = StoredAction(log_action_key(model.record_id), ActionType.LOG_MINOR_ISSUE, model.run_id, model.record_id,
                              model.recommendation_hash, None, None, payload, self._now())
        return self._with_mirrors(self._insert(action))

    # ---------------------------------------------------------------- A2: the M2 review queue

    def request_review(self, state: Mapping[str, Any] | WorkflowState) -> ActionResult:
        """Record that a review request is required (SQLite, transactional), then append the M2 queue line as a
        separately repeatable step. A queue failure leaves the SQLite record in place (``mirror_ok`` False)."""
        model = _validated(state)
        if model.route is not Route.HUMAN_APPROVAL or model.approval_status is not ApprovalStatus.PENDING:
            raise ActionRejected("request_review is only allowed for a pending human_approval state")
        if model.asset is None or not model.asset.known:
            raise ActionRejected("request_review needs a known asset")
        reason = review_reason(model.run_id, model.record_id, model.risk_reasons)
        asset_tag = model.asset.asset_tag
        payload = {"reason": reason, "asset_tag": asset_tag, "risk_reasons": list(model.risk_reasons),
                   "event_id": model.event_id}
        action = StoredAction(review_action_key(model.run_id), ActionType.REQUEST_HUMAN_REVIEW, model.run_id,
                              model.record_id, model.recommendation_hash, None, review_id_for(reason, asset_tag),
                              payload, self._now())
        result = self._insert(action)  # step 1: the authoritative record
        error = self._append_review_line(result.record)  # step 2: the queue line (idempotent in M2)
        return ActionResult(result.record, result.created, mirror_ok=error is None, mirror_error=error)

    def _append_review_line(self, record: StoredAction) -> str | None:
        """Call the unchanged M2 function. Serialised across processes by the database write lock, because the M2
        store itself does a read-then-append. Returns an error code, or None when the line exists."""
        try:
            args = RequestHumanReviewArgs(reason=record.payload["reason"], asset_tag=record.payload["asset_tag"])
            with self._transaction():  # no row is written here: the lock is the point
                outcome = m2_request_human_review(args, self.repository, Path(self.review_store_path))
        except ActionStoreError:
            raise
        except Exception as error:  # ToolCallError (store unusable, unknown asset), OSError, validation
            return getattr(getattr(error, "code", None), "value", type(error).__name__).lower()
        if outcome.review_id != record.review_id:
            raise ActionConflict("review_id_mismatch: the M2 queue returned a different review ID", record)
        return None

    # ---------------------------------------------------------------- A3: the approved recommendation

    def _approved_action(self, model: WorkflowState, approver: str, decided_at: str) -> StoredAction:
        assert model.asset is not None and model.recommendation is not None and model.recommendation_hash is not None
        payload = {"event_id": model.event_id, "asset_tag": model.asset.asset_tag,
                   "criticality": model.asset.criticality, "risk_reasons": list(model.risk_reasons),
                   "question": model.question, "recommendation": model.recommendation.text,
                   "citations": [c.model_dump(mode="json") for c in model.recommendation.citations],
                   "approver": approver, "decided_at": decided_at}
        return StoredAction(approved_action_key(model.record_id), ActionType.APPROVED, model.run_id, model.record_id,
                            model.recommendation_hash, decision_key(model.run_id, model.recommendation_hash), None,
                            payload, self._now())

    def record_approved_recommendation(self, state: Mapping[str, Any] | WorkflowState) -> ActionResult:
        """One approved-recommendation record per record. Refused by the database unless the matching ``approve``
        decision row already exists. Since P6 the record is normally written by ``record_decision`` together with the
        decision; this method then finds it and returns it (``created`` False). It cannot create a decision."""
        model = _validated(state)
        if (model.route is not Route.HUMAN_APPROVAL or model.approval_status is not ApprovalStatus.APPROVED
                or model.approval is None or model.recommendation is None or model.recommendation_hash is None):
            raise ActionRejected("an approved recommendation needs an approved human_approval state")
        action = self._approved_action(model, model.approval.approver, model.approval.decided_at.isoformat())
        return self._with_mirrors(self._insert(action))

    # ---------------------------------------------------------------- decisions (P6): the only decision-writing path

    def decision_for_run(self, run_id: str) -> StoredDecision | None:
        """The recorded decision of a run, or None. Read-only."""
        conn = self._open()
        try:
            row = conn.execute(f"SELECT {_DECISION_COLUMNS} FROM decisions WHERE run_id = ?", (run_id,)).fetchone()
        finally:
            conn.close()
        return _row_to_decision(row) if row else None

    def record_decision(self, state: Mapping[str, Any] | WorkflowState,
                        decision: Mapping[str, Any] | ApprovalDecision) -> DecisionResult:
        """Record a human decision for a pending run. For an approval the approved action is written in the SAME
        transaction; a rejection writes the decision only. Everything is rolled back if any statement fails.

        Accepted only when: the state is a pending human_approval state; the decision names this run and this record;
        the recommendation hash RECOMPUTED from the stored recommendation equals the state's and the decision's; a
        review request for the run exists in this database; and, for an approval, the recommendation is ``answered``.
        The first valid decision wins: the same decision again returns the existing records, another one is refused."""
        model = _validated(state)
        try:
            wanted = decision if isinstance(decision, ApprovalDecision) else ApprovalDecision.model_validate(dict(decision))
        except (ValueError, TypeError) as error:
            raise DecisionRejected(f"invalid decision: {error}") from None
        if model.route is not Route.HUMAN_APPROVAL or model.approval_status is not ApprovalStatus.PENDING:
            raise DecisionRejected("a decision needs a pending human_approval run")
        if model.status is RunStatus.FAILED:
            raise DecisionRejected("a failed run cannot be decided")
        if model.recommendation is None or model.recommendation_hash is None:
            raise DecisionRejected("the run has no recommendation record to bind the decision to")
        recomputed = recommendation_hash(model.recommendation)  # never a caller-supplied value
        if recomputed != model.recommendation_hash:
            raise DecisionRejected("the stored recommendation does not match its recorded hash")
        if (wanted.run_id, wanted.record_id) != (model.run_id, model.record_id):
            raise DecisionRejected("the decision does not belong to this run and record")
        if wanted.recommendation_hash != recomputed:
            raise DecisionRejected("the decision is not for the recommendation on file")
        if wanted.decision is Decision.APPROVE and model.recommendation.status is not RecommendationStatus.ANSWERED:
            raise DecisionRejected("only an answered recommendation can be approved; this run can only be rejected")
        if self.review_request(model.run_id) is None:
            raise DecisionRejected("no review request is recorded for this run, so it is not awaiting a decision")

        key = decision_key(model.run_id, recomputed)
        decided_at = wanted.decided_at.astimezone(UTC).isoformat(timespec="seconds")
        stored = StoredDecision(key, model.run_id, model.record_id, recomputed, wanted.decision, wanted.approver,
                                wanted.note, decided_at)
        action = (self._approved_action(model, wanted.approver, decided_at)
                  if wanted.decision is Decision.APPROVE else None)
        try:
            with self._transaction() as conn:  # decision first, approved action second, one commit
                conn.execute(f"INSERT INTO decisions ({_DECISION_COLUMNS}) VALUES (?,?,?,?,?,?,?,?)",
                             (stored.decision_key, stored.run_id, stored.record_id, stored.recommendation_hash,
                              stored.decision.value, stored.approver, stored.note, stored.decided_at))
                if action is not None:
                    self._insert_action_row(conn, action)
        except sqlite3.IntegrityError as error:
            existing = self.decision_for_run(model.run_id)
            if existing is None:  # not a duplicate decision: the approved action (or a constraint) was refused
                if "approval_evidence_missing" in str(error):
                    raise ApprovalEvidenceMissing("the approved action was refused; the decision was rolled back") from None
                clash = self._existing_for(action) if action is not None else None
                if clash is not None:
                    raise ActionConflict("action_conflict: an approved recommendation already exists for this record "
                                         "with different content; the decision was rolled back", clash) from None
                raise DecisionRejected(f"the decision violates a database constraint: {error}") from None
            return self._adopt_decision(model, stored, existing)
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the decision could not be stored: {type(error).__name__}") from None
        _, errors = self.refresh_mirrors()
        return DecisionResult(stored, True, ActionResult(action, created=True) if action is not None else None,
                              mirror_ok=not errors, mirror_error="; ".join(errors) or None)

    def _adopt_decision(self, model: WorkflowState, wanted: StoredDecision, existing: StoredDecision) -> DecisionResult:
        """A decision already exists for the run. Same decision and binding -> the existing records; else refused."""
        same = (existing.decision is wanted.decision and existing.decision_key == wanted.decision_key
                and (existing.run_id, existing.record_id, existing.recommendation_hash)
                == (wanted.run_id, wanted.record_id, wanted.recommendation_hash))
        if not same:
            raise DecisionConflict(f"decision_conflict: this run was already decided ({existing.decision.value}); "
                                   "the first valid decision stands and nothing was written", existing)
        approved = None
        if existing.decision is Decision.APPROVE:
            stored_action = self.action(approved_action_key(model.record_id))
            if stored_action is None:  # only possible if the database file was altered outside this module
                raise ApprovalEvidenceMissing("the approval exists but its approved action is missing")
            approved = ActionResult(stored_action, created=False)
        return DecisionResult(existing, False, approved)

    # ---------------------------------------------------------------- mirrors and reconciliation

    def _with_mirrors(self, result: ActionResult) -> ActionResult:
        _, errors = self.refresh_mirrors()
        return ActionResult(result.record, result.created, mirror_ok=not errors, mirror_error="; ".join(errors) or None)

    def refresh_mirrors(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Regenerate the three JSON-lines mirrors from the database (temporary file, flush, fsync, atomic replace).
        Never raises: a mirror problem is reported and repaired by the next call."""
        written: list[str] = []
        errors: list[str] = []
        try:
            actions = self.actions()
            decisions = self.decisions()
        except ActionStoreError as error:
            return (), (f"database: {error}",)
        content = {
            MAINTENANCE_LOG_MIRROR: [a.as_json() for a in actions if a.action_type is ActionType.LOG_MINOR_ISSUE],
            APPROVED_MIRROR: [a.as_json() for a in actions if a.action_type is ActionType.APPROVED],
            DECISIONS_MIRROR: list(decisions),
        }
        for name, rows in content.items():
            target = Path(self.mirror_dir) / name
            try:
                if not rows and not target.exists():
                    continue  # nothing to show and nothing stale to correct
                text = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
                if target.is_file() and target.read_text(encoding="utf-8") == text:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
                with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, target)
                written.append(name)
            except OSError as error:
                errors.append(f"{name}: {type(error).__name__}")
        return tuple(written), tuple(errors)

    def reconcile(self, run_id: str | None = None) -> ReconcileReport:
        """Repair what is not authoritative from what is: regenerate the mirrors and recreate any missing M2 queue
        line for a recorded review request. Adopt-only: it inserts no action and no decision, and it never writes an
        approved action. Safe to repeat."""
        written, mirror_errors = self.refresh_mirrors()
        recreated: list[str] = []
        review_errors: list[str] = []
        requests = [a for a in self.actions(run_id) if a.action_type is ActionType.REQUEST_HUMAN_REVIEW]
        for request in requests:
            before = _queue_ids(Path(self.review_store_path))
            error = self._append_review_line(request)
            if error is not None:
                review_errors.append(f"{request.run_id}: {error}")
            elif before is not None and request.review_id not in before:
                recreated.append(request.run_id)
        return ReconcileReport(written, mirror_errors, len(requests), tuple(recreated), tuple(review_errors),
                               self.integrity_violations())

    def integrity_violations(self) -> tuple[str, ...]:
        """Approved rows that have no matching approve decision. The trigger makes this impossible through this
        module; a finding means the database file was altered outside it. Reported only, never repaired."""
        conn = self._open()
        try:
            rows = conn.execute(
                "SELECT a.action_key FROM actions a WHERE a.action_type = 'approved' AND NOT EXISTS ("
                "SELECT 1 FROM decisions d WHERE d.decision_key = a.decision_key AND d.decision = 'approve' "
                "AND d.run_id = a.run_id AND d.record_id = a.record_id "
                "AND d.recommendation_hash = a.recommendation_hash)").fetchall()
        finally:
            conn.close()
        return tuple(row[0] for row in rows)


def _validated(state: Mapping[str, Any] | WorkflowState) -> WorkflowState:
    try:
        return validate_state(state)
    except ValueError as error:  # StateError
        raise ActionRejected(f"invalid workflow state: {error}") from None


def _queue_ids(path: Path) -> set[str] | None:
    """Review IDs present in the M2 queue file, for reporting only (None when the file cannot be parsed)."""
    if not path.exists():
        return set()
    try:
        return {json.loads(line)["review_id"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}
    except (OSError, ValueError, KeyError, TypeError):
        return None
