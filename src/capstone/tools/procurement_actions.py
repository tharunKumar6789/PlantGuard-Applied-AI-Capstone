"""M6 procurement store: stored drafts, exact-draft confirmations, the pre-creation re-check and mock purchase
records (design: docs/m6_phase0_design.md §9-§13; plan: docs/m6_p5_execution_plan.md, revision 4).

**Mock only.** A "purchase record" is a row in the local action database. Nothing is ordered, no supplier is
contacted, nothing is paid, and the mock ERP tables are never written. This module is not reachable through MCP.

**Same file as M5, new objects only.** The M6 tables live in ``workflow_actions.sqlite3`` because the approval
evidence is the M5 ``decisions`` table and a trigger can only read its own database. Every M6 object is created with
``CREATE`` and the prefix ``m6_``; no M5 table, index, trigger or ``user_version`` is touched, and this module contains
no statement that writes ``decisions`` or ``actions``. "Approved" means exactly one thing: the unchanged M5
``ActionStore.record_decision`` has written an ``approve`` decision for the run.

**What authorises a purchase record** (checked here in Python and again by a database trigger):

1. the run's one immutable stored draft, passed by the Safety Reviewer, whose hash is recomputed on every use;
2. a confirmation: the approver was shown that draft and named its exact SHA-256 hash *before* any decision existed;
3. the M5 ``approve`` decision for the same run, record and recommendation hash, by the same recorded approver;
4. a fresh re-check, made by this store itself after the approval and at most ``RECHECK_VALID_SECONDS`` before
   creation: every part of the stored draft is looked up again through the read-only inventory and purchase-order
   lookups and must still agree with the draft.

A matching approver name alone proves nothing; the proof that the *draft* was approved is the confirmation row, which
carries the draft hash and cannot be written once a decision exists. The approver name is a typed audit value, not
authentication (as in M5).

**The re-check cannot be supplied.** ``ensure_purchase_record`` takes a run ID and nothing else. The store performs
the lookups itself, writes the result as an ``m6_rechecks`` row, and the purchase trigger requires that row. No public
method accepts a re-check result, a flag or a timestamp from a caller.

**Duplicates.** One record per run; one M6 record per part number, for ever (unique index, no time condition).
Exactly-once comes from constraints inside ``BEGIN IMMEDIATE``: insert, or adopt the row that is already there.

Policy thresholds (``record_kind_for``, ``required_authorisation_for``) only choose the kind of record and the policy
level. The level ``automatic`` is the policy's name for totals up to 200,000 INR; it never replaces the human approval.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from capstone.schemas.erp import ErpIssueCode, inventory_finding, purchase_order_finding
from capstone.schemas.state import (
    MAX_NAME_CHARS,
    ActionStatus,
    ActionType,
    ApprovalStatus,
    Decision,
    Route,
    canonical_json,
)
from capstone.schemas.team import (
    MAINTENANCE_MANAGER_LIMIT_INR,
    PURCHASE_ORDER_LIMIT_INR,
    ProcurementDraft,
    StoredVerdict,
    TeamState,
    TeamStateError,
    Verdict,
    draft_hash,
    purchase_key_for,
    record_kind_for,
    required_authorisation_for,
    validate_team_state,
)
from capstone.tools.erp_lookups import ErpLookups
from capstone.tools.workflow_actions import (
    BUSY_TIMEOUT_S,
    ActionStore,
    ActionStoreError,
    StoreUnavailable,
    StoredDecision,
    approved_action_key,
)

M6_SCHEMA_VERSION = 1
PURCHASE_MIRROR = "purchase_records.jsonl"
RECHECK_VALID_SECONDS = 300  # a re-check older than this at creation time is refused (owner decision 2026-11-25)
DUPLICATE_WINDOW_DAYS = 30  # the approved argument of the purchase-order lookup (design §9.5)

_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]+00:00"
_STRFTIME = "%Y-%m-%dT%H:%M:%S+00:00"


def _time_check(column: str) -> str:
    return f"CHECK (length({column}) = 25 AND {column} GLOB '{_GLOB}')"


M6_SCHEMA = (
    "CREATE TABLE m6_meta (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version INTEGER NOT NULL)",
    # ---- the one immutable draft of a run
    f"""CREATE TABLE m6_drafts (
        run_id TEXT PRIMARY KEY,
        record_id TEXT NOT NULL,
        recommendation_hash TEXT NOT NULL CHECK (length(recommendation_hash) = 64),
        draft_hash TEXT NOT NULL CHECK (length(draft_hash) = 64),
        draft_json TEXT NOT NULL CHECK (json_valid(draft_json)),
        verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'escalated')),
        created_at TEXT NOT NULL {_time_check('created_at')})""",
    """CREATE TRIGGER m6_drafts_not_after_decision BEFORE INSERT ON m6_drafts BEGIN
        SELECT RAISE(ABORT, 'm6_draft_after_decision')
          WHERE EXISTS (SELECT 1 FROM decisions d WHERE d.run_id = NEW.run_id); END""",
    # ---- the approver named this exact draft, before any decision
    f"""CREATE TABLE m6_confirmations (
        run_id TEXT PRIMARY KEY,
        record_id TEXT NOT NULL,
        recommendation_hash TEXT NOT NULL CHECK (length(recommendation_hash) = 64),
        draft_hash TEXT NOT NULL CHECK (length(draft_hash) = 64),
        approver TEXT NOT NULL CHECK (length(trim(approver)) > 0),
        confirmed_at TEXT NOT NULL {_time_check('confirmed_at')})""",
    """CREATE TRIGGER m6_confirmations_guard BEFORE INSERT ON m6_confirmations BEGIN
        SELECT RAISE(ABORT, 'm6_confirmation_after_decision')
          WHERE EXISTS (SELECT 1 FROM decisions d WHERE d.run_id = NEW.run_id);
        SELECT RAISE(ABORT, 'm6_confirmation_without_passed_draft') WHERE NOT EXISTS (
          SELECT 1 FROM m6_drafts f WHERE f.run_id = NEW.run_id AND f.record_id = NEW.record_id
            AND f.recommendation_hash = NEW.recommendation_hash AND f.draft_hash = NEW.draft_hash
            AND f.verdict = 'pass'); END""",
    # ---- the store's own re-check of stock and orders, made after the approval
    f"""CREATE TABLE m6_rechecks (
        recheck_id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        record_id TEXT NOT NULL,
        draft_hash TEXT NOT NULL CHECK (length(draft_hash) = 64),
        outcome TEXT NOT NULL CHECK (outcome IN ('verified', 'not_verified')),
        reason_codes_json TEXT NOT NULL CHECK (json_valid(reason_codes_json)),
        parts_json TEXT NOT NULL CHECK (json_valid(parts_json)),
        checked_at TEXT NOT NULL {_time_check('checked_at')},
        valid_until TEXT NOT NULL {_time_check('valid_until')},
        CHECK ((outcome = 'verified') = (reason_codes_json = '[]')),
        CHECK (valid_until = strftime('{_STRFTIME}', checked_at, '+{RECHECK_VALID_SECONDS} seconds')))""",
    """CREATE TRIGGER m6_rechecks_guard BEFORE INSERT ON m6_rechecks BEGIN
        SELECT RAISE(ABORT, 'm6_recheck_before_approval') WHERE NOT EXISTS (
          SELECT 1 FROM decisions d WHERE d.run_id = NEW.run_id AND d.record_id = NEW.record_id
            AND d.decision = 'approve' AND d.decided_at <= NEW.checked_at);
        SELECT RAISE(ABORT, 'm6_recheck_without_passed_draft') WHERE NOT EXISTS (
          SELECT 1 FROM m6_drafts f WHERE f.run_id = NEW.run_id AND f.record_id = NEW.record_id
            AND f.draft_hash = NEW.draft_hash AND f.verdict = 'pass'); END""",
    # ---- the mock purchase order or requisition: at most one per run
    f"""CREATE TABLE m6_purchase_records (
        purchase_key TEXT PRIMARY KEY CHECK (length(purchase_key) = 64),
        run_id TEXT NOT NULL UNIQUE,
        record_id TEXT NOT NULL,
        recommendation_hash TEXT NOT NULL CHECK (length(recommendation_hash) = 64),
        draft_hash TEXT NOT NULL CHECK (length(draft_hash) = 64),
        approver TEXT NOT NULL CHECK (length(trim(approver)) > 0),
        kind TEXT NOT NULL CHECK (kind IN ('purchase_order', 'purchase_requisition')),
        total_inr INTEGER NOT NULL CHECK (typeof(total_inr) = 'integer' AND total_inr > 0),
        required_authorisation TEXT NOT NULL
          CHECK (required_authorisation IN ('automatic', 'maintenance_manager', 'plant_head')),
        recheck_id INTEGER NOT NULL REFERENCES m6_rechecks(recheck_id),
        payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
        created_at TEXT NOT NULL {_time_check('created_at')},
        CHECK ((kind = 'purchase_order') = (total_inr <= {PURCHASE_ORDER_LIMIT_INR})),
        CHECK ((required_authorisation = 'automatic') = (total_inr <= {PURCHASE_ORDER_LIMIT_INR})),
        CHECK ((required_authorisation = 'plant_head') = (total_inr > {MAINTENANCE_MANAGER_LIMIT_INR})))""",
    # all five bindings (run, record, recommendation hash, draft hash, approver) plus the fresh re-check
    """CREATE TRIGGER m6_purchase_needs_evidence BEFORE INSERT ON m6_purchase_records BEGIN
        SELECT RAISE(ABORT, 'm6_approval_evidence_missing') WHERE NOT EXISTS (
          SELECT 1 FROM decisions d WHERE d.run_id = NEW.run_id AND d.record_id = NEW.record_id
            AND d.recommendation_hash = NEW.recommendation_hash AND d.decision = 'approve'
            AND d.approver = NEW.approver);
        SELECT RAISE(ABORT, 'm6_passed_draft_missing') WHERE NOT EXISTS (
          SELECT 1 FROM m6_drafts f WHERE f.run_id = NEW.run_id AND f.record_id = NEW.record_id
            AND f.recommendation_hash = NEW.recommendation_hash AND f.draft_hash = NEW.draft_hash
            AND f.verdict = 'pass');
        SELECT RAISE(ABORT, 'm6_confirmation_missing') WHERE NOT EXISTS (
          SELECT 1 FROM m6_confirmations c JOIN decisions d ON d.run_id = c.run_id
           WHERE c.run_id = NEW.run_id AND c.record_id = NEW.record_id
            AND c.recommendation_hash = NEW.recommendation_hash AND c.draft_hash = NEW.draft_hash
            AND c.approver = NEW.approver AND c.confirmed_at <= d.decided_at);
        SELECT RAISE(ABORT, 'm6_recheck_missing') WHERE NOT EXISTS (
          SELECT 1 FROM m6_rechecks r JOIN decisions d ON d.run_id = r.run_id
           WHERE r.recheck_id = NEW.recheck_id AND r.run_id = NEW.run_id AND r.record_id = NEW.record_id
            AND r.draft_hash = NEW.draft_hash AND r.outcome = 'verified'
            AND d.decided_at <= r.checked_at AND r.checked_at <= NEW.created_at
            AND NEW.created_at <= r.valid_until); END""",
    # ---- which parts each record contains; a part can be in one M6 record only, with no time condition
    """CREATE TABLE m6_purchase_lines (
        purchase_key TEXT NOT NULL REFERENCES m6_purchase_records(purchase_key),
        part_number TEXT NOT NULL CHECK (length(part_number) > 0),
        quantity INTEGER NOT NULL CHECK (typeof(quantity) = 'integer' AND quantity > 0),
        PRIMARY KEY (purchase_key, part_number))""",
    "CREATE UNIQUE INDEX m6_ux_one_purchase_per_part ON m6_purchase_lines(part_number)",
    # ---- audit trail: identifiers, codes, hashes and times only
    f"""CREATE TABLE m6_events (
        event_id INTEGER PRIMARY KEY,
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL
          CHECK (kind IN ('draft_stored', 'draft_confirmed', 'purchase_created', 'purchase_refused')),
        reason TEXT,
        draft_hash TEXT CHECK (draft_hash IS NULL OR length(draft_hash) = 64),
        recheck_id INTEGER,
        at TEXT NOT NULL {_time_check('at')},
        CHECK ((kind = 'purchase_refused') = (reason IS NOT NULL)))""",
) + tuple(
    f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table} BEGIN SELECT RAISE(ABORT, 'append_only'); END"
    for table in ("m6_meta", "m6_drafts", "m6_confirmations", "m6_rechecks", "m6_purchase_records",
                  "m6_purchase_lines", "m6_events")
    for verb in ("UPDATE", "DELETE")
)
EXPECTED_M6_OBJECTS = frozenset(
    re.match(r"CREATE (?:UNIQUE INDEX|TABLE|TRIGGER) (\w+)", statement).group(1) for statement in M6_SCHEMA)


# ====================================================================== timestamps


def canonical_timestamp(moment: datetime) -> str:
    """The one M6 time format: UTC, whole seconds, ``YYYY-MM-DDTHH:MM:SS+00:00`` (what the M5 store writes)."""
    if not isinstance(moment, datetime) or moment.utcoffset() is None:
        raise ValueError("a timestamp needs a timezone-aware datetime")
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def parse_timestamp(text: Any) -> datetime:
    """Parse a canonical timestamp; anything else (other offset, ``Z``, fractions, date only) is refused."""
    if not isinstance(text, str) or len(text) != 25:
        raise ValueError("not a canonical UTC timestamp")
    try:
        moment = datetime.strptime(text, _STRFTIME).replace(tzinfo=UTC)
    except ValueError:
        raise ValueError("not a canonical UTC timestamp") from None
    if canonical_timestamp(moment) != text:
        raise ValueError("not a canonical UTC timestamp")
    return moment


# ====================================================================== errors, outcomes and reasons


class ProcurementStoreError(Exception):
    """Base class. Nothing was written unless stated otherwise."""


class ProcurementRejected(ProcurementStoreError):
    """The request is not acceptable. ``code`` says why; nothing was written."""

    def __init__(self, code: str, message: str | None = None) -> None:
        super().__init__(message or EXPLANATIONS.get(code, code))
        self.code = code


class DraftConflict(ProcurementRejected):
    """The run already has a different stored draft or confirmation. The first one stands."""


class PurchaseOutcome(StrEnum):
    CREATED = "created"
    EXISTING = "existing"
    NOT_APPROVED = "not_approved"
    APPROVED_BUT_NOT_CREATED = "approved_but_not_created"
    NOTHING_TO_CREATE = "nothing_to_create"


EXPLANATIONS: Mapping[str, str] = {
    "invalid_team_state": "The team state is not valid.",
    "draft_without_lines": "Only a draft with purchase lines is stored.",
    "review_not_final": "A draft is stored after the Safety Reviewer's final verdict.",
    "not_pending_human_approval": "A draft with purchase lines needs a run that is waiting for a human approval.",
    "draft_after_decision": "The run already has a decision; no draft can be added.",
    "draft_conflict": "The run already has a different stored draft; the first one stands.",
    "draft_missing": "No procurement draft is stored for this run.",
    "draft_invalid": "The stored draft is not a valid procurement draft.",
    "draft_not_canonical": "The stored draft text is not in canonical form.",
    "draft_hash_mismatch": "The stored draft does not match its recorded hash.",
    "draft_binding_mismatch": "The stored draft does not belong to its run, record and recommendation.",
    "draft_not_passed": "The Safety Reviewer did not pass this draft; it can never become a purchase record.",
    "confirmation_for_other_run": "The confirmation does not name this run's record and recommendation.",
    "confirmation_for_other_draft": "The confirmed hash is not the hash of the stored draft.",
    "confirmation_after_decision": "The run was decided before this draft was confirmed; the approval covers the "
                                   "recommendation only.",
    "confirmation_conflict": "This draft was already confirmed by another approver.",
    "not_awaiting_decision": "No review request is recorded for this run, so it is not awaiting a decision.",
    "invalid_approver": "The approver name is missing or not usable.",
    "approval_missing": "No human approval is recorded for this run.",
    "run_rejected": "The run was rejected by the human approver.",
    "approval_for_other_record": "The recorded approval belongs to another record.",
    "approval_for_other_recommendation": "The recorded approval is for another recommendation.",
    "approved_action_missing": "The M5 approved-recommendation record is missing or inconsistent.",
    "confirmation_missing": "The approver did not confirm this exact draft before approving.",
    "approver_mismatch": "The draft was confirmed by one approver and the run approved by another.",
    "policy_mismatch": "The record kind or authorisation level does not follow from the draft total.",
    "recheck_unavailable": "The inventory and purchase-order lookups are not available, so stock and orders could "
                           "not be re-checked.",
    "recheck_before_approval": "The re-check would not be later than the approval.",
    "recheck_not_verified": "Stock or existing purchase orders no longer agree with the approved draft, or could "
                            "not be verified.",
    "recheck_incomplete": "The re-check did not cover every part of the draft.",
    "recheck_stale": "The re-check was too old when the record was to be created.",
    "duplicate_part": "A part of this draft is already in another M6 purchase record.",
    "record_integrity": "The stored purchase record does not match its draft.",
    "constraint_violation": "The database refused the purchase record.",
}

# re-check reason codes (the Safety Reviewer's vocabulary for the same findings)
STOCK_LOOKUP_UNVERIFIED = "stock_lookup_unverified"
ORDER_LOOKUP_UNVERIFIED = "order_lookup_unverified"
PART_FOR_OTHER_ASSET_CLASS = "part_for_other_asset_class"
LINE_DIFFERS_FROM_INVENTORY = "line_differs_from_inventory"
PRICE_MISMATCH = "price_mismatch"
QUANTITY_MISMATCH = "quantity_mismatch"
STOCK_STATUS_MISMATCH = "stock_status_mismatch"
POSSIBLE_DUPLICATE = "possible_duplicate_procurement"

_TRIGGER_REASONS = (("m6_approval_evidence_missing", "approval_missing"), ("m6_passed_draft_missing", "draft_not_passed"),
                    ("m6_confirmation_missing", "confirmation_missing"), ("m6_recheck_missing", "recheck_stale"),
                    ("m6_purchase_lines.part_number", "duplicate_part"))


class _Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ====================================================================== records


@dataclass(frozen=True)
class StoredDraft:
    run_id: str
    record_id: str
    recommendation_hash: str
    draft_hash: str
    verdict: StoredVerdict
    draft: ProcurementDraft
    created_at: str


@dataclass(frozen=True)
class DraftResult:
    record: StoredDraft
    created: bool

    def as_state_ref(self) -> dict[str, Any]:
        """The value of the team state's ``draft_stored`` field."""
        return {"run_id": self.record.run_id, "draft_hash": self.record.draft_hash,
                "verdict": self.record.verdict.value,
                "status": (ActionStatus.CREATED if self.created else ActionStatus.EXISTING).value}


@dataclass(frozen=True)
class StoredConfirmation:
    run_id: str
    record_id: str
    recommendation_hash: str
    draft_hash: str
    approver: str
    confirmed_at: str


@dataclass(frozen=True)
class ConfirmationResult:
    record: StoredConfirmation
    created: bool


@dataclass(frozen=True)
class DraftPresentation:
    """What the approver is shown: the complete stored draft, its hash and whether it can still be confirmed."""

    run_id: str
    record_id: str
    recommendation_hash: str
    draft_hash: str
    verdict: StoredVerdict
    draft: ProcurementDraft
    can_confirm: bool
    text: str


@dataclass(frozen=True)
class StoredRecheck:
    recheck_id: int
    run_id: str
    record_id: str
    draft_hash: str
    outcome: str
    reason_codes: tuple[str, ...]
    parts: tuple[dict[str, Any], ...]
    checked_at: str
    valid_until: str

    @property
    def verified(self) -> bool:
        return self.outcome == "verified"


@dataclass(frozen=True)
class StoredPurchase:
    purchase_key: str
    run_id: str
    record_id: str
    recommendation_hash: str
    draft_hash: str
    approver: str
    kind: str
    total_inr: int
    required_authorisation: str
    recheck_id: int
    payload: dict[str, Any]
    created_at: str
    lines: tuple[tuple[str, int], ...]

    def as_json(self) -> dict[str, Any]:
        return {"purchase_key": self.purchase_key, "run_id": self.run_id, "record_id": self.record_id,
                "recommendation_hash": self.recommendation_hash, "draft_hash": self.draft_hash,
                "approver": self.approver, "kind": self.kind, "total_inr": self.total_inr,
                "policy_authorisation_level": self.required_authorisation, "recheck_id": self.recheck_id,
                "created_at": self.created_at, **self.payload}


@dataclass(frozen=True)
class PurchaseResult:
    """Outcome of ``ensure_purchase_record``. ``record`` is set for ``created`` and ``existing`` only; every other
    outcome carries a ``reason`` code and its fixed ``explanation``. ``approved_but_not_created``: the M5 approval
    stands untouched, and no purchase record exists."""

    outcome: PurchaseOutcome
    record: StoredPurchase | None = None
    reason: str | None = None
    recheck_id: int | None = None
    recheck_reason_codes: tuple[str, ...] = ()
    mirror_ok: bool = True

    @property
    def created(self) -> bool:
        return self.outcome is PurchaseOutcome.CREATED

    @property
    def explanation(self) -> str | None:
        return EXPLANATIONS.get(self.reason, self.reason) if self.reason else None

    def as_state_ref(self) -> dict[str, Any] | None:
        """The value of the team state's ``purchase_record`` field (None when there is no record)."""
        if self.record is None:
            return None
        r = self.record
        return {"purchase_key": r.purchase_key, "run_id": r.run_id, "record_id": r.record_id,
                "recommendation_hash": r.recommendation_hash, "draft_hash": r.draft_hash, "kind": r.kind,
                "total_inr": r.total_inr, "required_authorisation": r.required_authorisation,
                "status": (ActionStatus.CREATED if self.created else ActionStatus.EXISTING).value}


@dataclass(frozen=True)
class ProcurementReconcileReport:
    mirrors_written: tuple[str, ...] = ()
    mirror_errors: tuple[str, ...] = ()
    integrity_violations: tuple[str, ...] = ()
    approved_but_not_created: tuple[str, ...] = ()  # run IDs: approved, draft stored, no purchase record

    @property
    def clean(self) -> bool:
        return not (self.mirror_errors or self.integrity_violations)


_DRAFT_COLUMNS = "run_id, record_id, recommendation_hash, draft_hash, draft_json, verdict, created_at"
_CONFIRMATION_COLUMNS = "run_id, record_id, recommendation_hash, draft_hash, approver, confirmed_at"
_RECHECK_COLUMNS = ("recheck_id, run_id, record_id, draft_hash, outcome, reason_codes_json, parts_json, checked_at, "
                    "valid_until")
_PURCHASE_COLUMNS = ("purchase_key, run_id, record_id, recommendation_hash, draft_hash, approver, kind, total_inr, "
                     "required_authorisation, recheck_id, payload_json, created_at")


def _required_quantity(on_hand: int, reorder_point: int, min_order_quantity: int) -> int | None:
    """The quantity rule of design §9.3, stated here for the re-check: nothing above the reorder point; otherwise
    bring stock to one above it, never less than the minimum order quantity."""
    if on_hand > reorder_point:
        return None
    return max(min_order_quantity, reorder_point + 1 - on_hand)


def _money(value: int) -> str:
    return f"INR {value:,}"


def render_draft(stored: StoredDraft) -> str:
    """The complete draft as plain text for the approver: every line, every figure, every note, the total and the
    hash. Deterministic: the same stored draft always gives the same text."""
    draft = stored.draft
    out = ["PROCUREMENT DRAFT FOR HUMAN APPROVAL (mock: nothing is ordered, no supplier is contacted)",
           f"Run: {stored.run_id}    Record: {stored.record_id}",
           f"Asset: {draft.asset_tag} ({draft.asset_code.value})",
           f"Recommendation hash: {stored.recommendation_hash}",
           f"Safety Reviewer verdict on this draft: {stored.verdict.value}",
           f"Purchase lines ({len(draft.lines)}):"]
    for number, line in enumerate(draft.lines, start=1):
        out += [f"  {number}. {line.part_number}  {line.description}",
                f"     quantity {line.quantity} x {_money(line.unit_cost_inr)} = {_money(line.line_total_inr)}",
                f"     supplier {line.supplier_id} (tier {line.supplier_tier}), lead time {line.lead_time_days} days",
                f"     on hand {line.on_hand}, reorder point {line.reorder_point}, minimum order quantity "
                f"{line.min_order_quantity}"]
    out.append(f"In stock, no purchase ({len(draft.in_stock)}):")
    out += [f"  - {part.part_number}  {part.description}: on hand {part.on_hand}, reorder point {part.reorder_point}"
            for part in draft.in_stock]
    out.append(f"Notes ({len(draft.notes)}):")
    for note in draft.notes:
        orders = ", ".join(order.po_id for order in note.existing_orders)
        out.append(f"  - {note.kind.value} / {note.code}" + (f" / {note.part_number}" if note.part_number else "")
                   + (f" / {note.detail}" if note.detail else "") + (f" / existing orders: {orders}" if orders else ""))
    kind = draft.record_kind.value if draft.record_kind else "none"
    level = draft.required_authorisation.value if draft.required_authorisation else "none"
    out += [f"Total: {_money(draft.total_inr)}",
            f"Record if approved: mock {kind}",
            f"Policy authorisation level: {level} (the policy's level for this total; it does not replace your approval)",
            "Human approval: REQUIRED. Nothing is created without it.",
            f"Draft hash (SHA-256): {stored.draft_hash}"]
    if stored.verdict is StoredVerdict.PASS:
        out.append("To approve this exact draft, confirm this hash. A different draft has a different hash.")
    else:
        out.append("This draft was escalated by the Safety Reviewer. It cannot be confirmed and can never become a "
                   "purchase record.")
    return "\n".join(out) + "\n"


# ====================================================================== the store


@dataclass(frozen=True)
class ProcurementStore:
    """``actions`` is the M5 store (same database file, mirror folder and clock). ``lookups`` are the two read-only
    inventory/ERP lookups used for the pre-creation re-check; without them no purchase record can be created."""

    actions: ActionStore
    lookups: ErpLookups | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.actions, ActionStore):
            raise TypeError("the procurement store is built on the M5 action store")
        if self.lookups is not None and not all(
                callable(getattr(self.lookups, name, None)) for name in ("find_spare_parts", "get_open_purchase_orders")):
            raise TypeError("the re-check needs the two read-only ERP lookups")

    # ---------------------------------------------------------------- connections and schema

    def _now(self) -> str:
        return canonical_timestamp(self.actions.clock())

    def _open(self) -> sqlite3.Connection:
        self.actions.initialize()  # the M5 schema first: the unmodified M5 store refuses a file with only M6 objects
        try:
            conn = sqlite3.connect(self.actions.database_path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
        except (sqlite3.Error, OSError) as error:
            raise StoreUnavailable(f"cannot open the action database: {type(error).__name__}") from None
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA synchronous = FULL")
            self._ensure_schema(conn)
        except sqlite3.Error as error:
            conn.close()
            raise StoreUnavailable(f"the procurement tables are unusable: {type(error).__name__}") from None
        except BaseException:
            conn.close()
            raise
        return conn

    @staticmethod
    def _m6_names(conn: sqlite3.Connection) -> set[str]:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'm6\\_%' ESCAPE '\\'")}

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        if not self._m6_names(conn):
            conn.execute("BEGIN IMMEDIATE")
            try:
                if not self._m6_names(conn):  # re-checked under the write lock
                    for statement in M6_SCHEMA:
                        conn.execute(statement)
                    conn.execute("INSERT INTO m6_meta (id, schema_version) VALUES (1, ?)", (M6_SCHEMA_VERSION,))
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        if not EXPECTED_M6_OBJECTS <= self._m6_names(conn):
            raise StoreUnavailable("the procurement tables, indexes or triggers are incomplete")
        row = conn.execute("SELECT schema_version FROM m6_meta WHERE id = 1").fetchone()
        if row is None or row[0] != M6_SCHEMA_VERSION:
            raise StoreUnavailable("unsupported procurement schema version")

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

    @contextmanager
    def _reading(self) -> Iterator[sqlite3.Connection]:
        conn = self._open()
        try:
            yield conn
        finally:
            conn.close()

    def initialize(self) -> None:
        """Create the M5 schema if needed, then the M6 objects, and verify both (idempotent)."""
        self._open().close()

    @staticmethod
    def _event(conn: sqlite3.Connection, run_id: str, kind: str, at: str, *, reason: str | None = None,
               draft_hash_value: str | None = None, recheck_id: int | None = None) -> None:
        conn.execute("INSERT INTO m6_events (run_id, kind, reason, draft_hash, recheck_id, at) VALUES (?,?,?,?,?,?)",
                     (run_id, kind, reason, draft_hash_value, recheck_id, at))

    # ---------------------------------------------------------------- drafts

    @staticmethod
    def _draft_from_row(row: tuple[Any, ...]) -> StoredDraft:
        """Parse, validate and re-hash a stored draft. Raises ``ProcurementRejected`` when it cannot be trusted."""
        run_id, record_id, rec_hash, stored_hash, text, verdict, created_at = row
        try:
            draft = ProcurementDraft.model_validate(json.loads(text))
        except ValueError:
            raise ProcurementRejected("draft_invalid") from None
        if canonical_json(draft.model_dump(mode="json")) != text:
            raise ProcurementRejected("draft_not_canonical")
        if draft_hash(draft) != stored_hash:  # always recomputed, never trusted
            raise ProcurementRejected("draft_hash_mismatch")
        if (draft.run_id, draft.record_id, draft.recommendation_hash) != (run_id, record_id, rec_hash):
            raise ProcurementRejected("draft_binding_mismatch")
        return StoredDraft(run_id, record_id, rec_hash, stored_hash, StoredVerdict(verdict), draft, created_at)

    def _read_draft(self, conn: sqlite3.Connection, run_id: str) -> StoredDraft | None:
        row = conn.execute(f"SELECT {_DRAFT_COLUMNS} FROM m6_drafts WHERE run_id = ?", (run_id,)).fetchone()
        return self._draft_from_row(row) if row else None

    def stored_draft(self, run_id: str) -> StoredDraft | None:
        """The run's stored draft, validated and re-hashed; None when there is none."""
        with self._reading() as conn:
            return self._read_draft(conn, run_id)

    def store_draft(self, state: Mapping[str, Any] | TeamState) -> DraftResult:
        """Store the run's one draft: a draft with purchase lines, after the Safety Reviewer's final verdict, for a
        run that waits for a human approval. The same draft again returns the stored one; another is a conflict."""
        try:
            team = validate_team_state(state)
        except TeamStateError as error:
            raise ProcurementRejected("invalid_team_state", f"invalid team state: {error}") from None
        draft, final, workflow = team.procurement_draft, team.final_review, team.workflow_state
        if draft is None or not draft.has_lines or team.draft_hash is None:
            raise ProcurementRejected("draft_without_lines")
        if final is None:
            raise ProcurementRejected("review_not_final")
        if workflow.route is not Route.HUMAN_APPROVAL or workflow.approval_status is not ApprovalStatus.PENDING:
            raise ProcurementRejected("not_pending_human_approval")
        verdict = StoredVerdict.PASS if final.verdict is Verdict.PASS else StoredVerdict.ESCALATED
        text = canonical_json(draft.model_dump(mode="json"))
        wanted = StoredDraft(team.run_id, team.record_id, draft.recommendation_hash, draft_hash(draft), verdict, draft,
                             self._now())
        try:
            with self._transaction() as conn:
                conn.execute(f"INSERT INTO m6_drafts ({_DRAFT_COLUMNS}) VALUES (?,?,?,?,?,?,?)",
                             (wanted.run_id, wanted.record_id, wanted.recommendation_hash, wanted.draft_hash, text,
                              verdict.value, wanted.created_at))
                self._event(conn, wanted.run_id, "draft_stored", wanted.created_at, draft_hash_value=wanted.draft_hash)
            return DraftResult(wanted, created=True)
        except sqlite3.IntegrityError as error:
            if "m6_draft_after_decision" in str(error):
                raise ProcurementRejected("draft_after_decision") from None
            existing = self.stored_draft(wanted.run_id)
            if existing is None:
                raise ProcurementRejected("constraint_violation", f"the draft was refused: {error}") from None
            if (existing.record_id, existing.recommendation_hash, existing.draft_hash, existing.verdict) != (
                    wanted.record_id, wanted.recommendation_hash, wanted.draft_hash, wanted.verdict):
                raise DraftConflict("draft_conflict") from None
            return DraftResult(existing, created=False)
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the draft could not be stored: {type(error).__name__}") from None

    # ---------------------------------------------------------------- presentation and confirmation

    def approval_presentation(self, run_id: str) -> DraftPresentation:
        """What the approver must be shown before confirming: the complete stored draft and its recomputed hash."""
        stored = self.stored_draft(run_id)
        if stored is None:
            raise ProcurementRejected("draft_missing")
        can_confirm = stored.verdict is StoredVerdict.PASS and self.actions.decision_for_run(run_id) is None
        return DraftPresentation(stored.run_id, stored.record_id, stored.recommendation_hash, stored.draft_hash,
                                 stored.verdict, stored.draft, can_confirm, render_draft(stored))

    @staticmethod
    def _read_confirmation(conn: sqlite3.Connection, run_id: str) -> StoredConfirmation | None:
        row = conn.execute(f"SELECT {_CONFIRMATION_COLUMNS} FROM m6_confirmations WHERE run_id = ?", (run_id,)).fetchone()
        return StoredConfirmation(*row) if row else None

    def confirmation(self, run_id: str) -> StoredConfirmation | None:
        with self._reading() as conn:
            return self._read_confirmation(conn, run_id)

    def confirm_draft(self, run_id: str, record_id: str, recommendation_hash: str, draft_hash: str,
                      approver: str) -> ConfirmationResult:
        """Record that ``approver`` confirmed exactly this draft. All four identifying values must equal the stored
        draft's (whose hash is recomputed); the draft must have been passed; the run must be awaiting a decision and
        must not have one yet. The M5 approval comes afterwards, by the same approver. This writes no decision."""
        if not isinstance(approver, str) or not approver.strip() or len(approver.strip()) > MAX_NAME_CHARS or any(
                ord(char) < 32 or ord(char) == 127 for char in approver):
            raise ProcurementRejected("invalid_approver")
        approver = approver.strip()
        stored = self.stored_draft(run_id)
        if stored is None:
            raise ProcurementRejected("draft_missing")
        if (record_id, recommendation_hash) != (stored.record_id, stored.recommendation_hash):
            raise ProcurementRejected("confirmation_for_other_run")
        if draft_hash != stored.draft_hash:
            raise ProcurementRejected("confirmation_for_other_draft")
        if stored.verdict is not StoredVerdict.PASS:
            raise ProcurementRejected("draft_not_passed")
        if self.actions.decision_for_run(run_id) is not None:
            raise ProcurementRejected("confirmation_after_decision")
        if self.actions.review_request(run_id) is None:
            raise ProcurementRejected("not_awaiting_decision")
        wanted = StoredConfirmation(run_id, record_id, recommendation_hash, draft_hash, approver, self._now())
        try:
            with self._transaction() as conn:
                conn.execute(f"INSERT INTO m6_confirmations ({_CONFIRMATION_COLUMNS}) VALUES (?,?,?,?,?,?)",
                             (wanted.run_id, wanted.record_id, wanted.recommendation_hash, wanted.draft_hash,
                              wanted.approver, wanted.confirmed_at))
                self._event(conn, run_id, "draft_confirmed", wanted.confirmed_at, draft_hash_value=draft_hash)
            return ConfirmationResult(wanted, created=True)
        except sqlite3.IntegrityError as error:
            message = str(error)
            if "m6_confirmation_after_decision" in message:
                raise ProcurementRejected("confirmation_after_decision") from None
            if "m6_confirmation_without_passed_draft" in message:
                raise ProcurementRejected("draft_not_passed") from None
            existing = self.confirmation(run_id)
            if existing is None:
                raise ProcurementRejected("constraint_violation", f"the confirmation was refused: {error}") from None
            if (existing.record_id, existing.recommendation_hash, existing.draft_hash, existing.approver) != (
                    record_id, recommendation_hash, draft_hash, approver):
                raise DraftConflict("confirmation_conflict") from None
            return ConfirmationResult(existing, created=False)
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the confirmation could not be stored: {type(error).__name__}") from None

    # ---------------------------------------------------------------- the re-check (performed here, never supplied)

    def _lookup(self, name: str, arguments: Mapping[str, Any]) -> Any:
        try:
            return getattr(self.lookups, name)(arguments)
        except Exception:  # a lookup that raises is "no response": never read as "fine"
            return None

    def _look_again(self, draft: ProcurementDraft) -> tuple[tuple[str, ...], tuple[dict[str, Any], ...]]:
        """Look up every part of the draft again. Returns the reason codes (empty = everything still agrees) and one
        evidence entry per part: what was asked and what was seen (figures and codes only)."""
        codes: list[str] = []
        parts: list[dict[str, Any]] = []
        asset_class = draft.asset_code.value

        def add(code: str, entry: dict[str, Any]) -> None:
            entry["codes"].append(code)
            if code not in codes:
                codes.append(code)

        def stock_of(part_number: str, role: str) -> tuple[Any, dict[str, Any]]:
            finding = inventory_finding(part_number, self._lookup("find_spare_parts", {"part_number": part_number}),
                                        asset_code=asset_class)
            entry: dict[str, Any] = {"part_number": part_number, "role": role, "inventory_lookup": "find_spare_parts",
                                     "inventory_verified": finding.verified, "orders_lookup": None,
                                     "orders_complete": None, "orders_found": None, "codes": [],
                                     "issues": [issue.code.value for issue in finding.issues]}
            if finding.verified:
                entry.update(on_hand=finding.part.on_hand, reorder_point=finding.part.reorder_point,
                             unit_cost_inr=finding.part.unit_cost_inr)
            parts.append(entry)
            return finding, entry

        for line in draft.lines:
            stock, entry = stock_of(line.part_number, "line")
            if not stock.verified:
                other = [issue.code for issue in stock.issues] == [ErpIssueCode.ASSET_CLASS_MISMATCH]
                add(PART_FOR_OTHER_ASSET_CLASS if other else STOCK_LOOKUP_UNVERIFIED, entry)
            else:
                part = stock.part
                if line.unit_cost_inr != part.unit_cost_inr:
                    add(PRICE_MISMATCH, entry)
                if (line.description, line.supplier_id, line.supplier_tier, line.lead_time_days, line.on_hand,
                        line.reorder_point, line.min_order_quantity) != (
                        part.description, part.supplier_id, part.supplier_tier, part.lead_time_days, part.on_hand,
                        part.reorder_point, part.min_order_quantity):
                    add(LINE_DIFFERS_FROM_INVENTORY, entry)
                if line.quantity != _required_quantity(part.on_hand, part.reorder_point, part.min_order_quantity):
                    add(QUANTITY_MISMATCH, entry)
            orders = purchase_order_finding(line.part_number, self._lookup(
                "get_open_purchase_orders", {"part_number": line.part_number, "raised_within_days": DUPLICATE_WINDOW_DAYS}))
            entry.update(orders_lookup="get_open_purchase_orders", orders_complete=orders.complete,
                         orders_found=len(orders.orders) if orders.complete else None)
            entry["issues"] += [issue.code.value for issue in orders.issues]
            if not orders.complete:
                add(ORDER_LOOKUP_UNVERIFIED, entry)
            elif orders.orders:
                add(POSSIBLE_DUPLICATE, entry)
        for item in draft.in_stock:
            stock, entry = stock_of(item.part_number, "in_stock")
            if not stock.verified:
                add(STOCK_LOOKUP_UNVERIFIED, entry)
            elif (item.on_hand, item.reorder_point) != (stock.part.on_hand, stock.part.reorder_point) or (
                    stock.part.on_hand <= stock.part.reorder_point):
                add(STOCK_STATUS_MISMATCH, entry)
        expected = [line.part_number for line in draft.lines] + [item.part_number for item in draft.in_stock]
        if [entry["part_number"] for entry in parts] != expected or any(
                entry["role"] == "line" and entry["orders_lookup"] is None for entry in parts):
            codes.append("recheck_incomplete")
        return tuple(codes), tuple(parts)

    @staticmethod
    def _recheck_from_row(row: tuple[Any, ...]) -> StoredRecheck:
        recheck_id, run_id, record_id, hash_value, outcome, codes, parts, checked_at, valid_until = row
        return StoredRecheck(recheck_id, run_id, record_id, hash_value, outcome, tuple(json.loads(codes)),
                             tuple(json.loads(parts)), checked_at, valid_until)

    def rechecks(self, run_id: str) -> tuple[StoredRecheck, ...]:
        """Every re-check made for a run, oldest first (read)."""
        with self._reading() as conn:
            rows = conn.execute(f"SELECT {_RECHECK_COLUMNS} FROM m6_rechecks WHERE run_id = ? ORDER BY recheck_id",
                                (run_id,)).fetchall()
        return tuple(self._recheck_from_row(row) for row in rows)

    def _recheck(self, stored: StoredDraft, decision: StoredDecision) -> StoredRecheck:
        """Perform and record one re-check of the stored draft. The time recorded is the moment *before* the lookups
        start, so the evidence is never older than stated. Raises ``_Refused`` when no re-check can be made."""
        if self.lookups is None:
            raise _Refused("recheck_unavailable")
        checked_at = self._now()
        if checked_at < decision.decided_at:  # fixed-width UTC strings order like the instants they denote
            raise _Refused("recheck_before_approval")
        codes, parts = self._look_again(stored.draft)
        valid_until = canonical_timestamp(parse_timestamp(checked_at) + timedelta(seconds=RECHECK_VALID_SECONDS))
        try:
            with self._transaction() as conn:
                cursor = conn.execute(
                    "INSERT INTO m6_rechecks (run_id, record_id, draft_hash, outcome, reason_codes_json, parts_json, "
                    "checked_at, valid_until) VALUES (?,?,?,?,?,?,?,?)",
                    (stored.run_id, stored.record_id, stored.draft_hash, "not_verified" if codes else "verified",
                     json.dumps(list(codes), separators=(",", ":")), canonical_json(list(parts)), checked_at, valid_until))
                recheck_id = cursor.lastrowid
        except sqlite3.IntegrityError as error:
            raise _Refused("recheck_before_approval" if "m6_recheck_before_approval" in str(error)
                           else "draft_not_passed" if "m6_recheck_without_passed_draft" in str(error)
                           else "constraint_violation") from None
        return StoredRecheck(recheck_id, stored.run_id, stored.record_id, stored.draft_hash,
                             "not_verified" if codes else "verified", codes, parts, checked_at, valid_until)

    # ---------------------------------------------------------------- purchase records

    @staticmethod
    def _read_purchase(conn: sqlite3.Connection, run_id: str) -> StoredPurchase | None:
        row = conn.execute(f"SELECT {_PURCHASE_COLUMNS} FROM m6_purchase_records WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        lines = conn.execute("SELECT part_number, quantity FROM m6_purchase_lines WHERE purchase_key = ? "
                             "ORDER BY part_number", (row[0],)).fetchall()
        return StoredPurchase(*row[:10], json.loads(row[10]), row[11], tuple((p, q) for p, q in lines))

    def purchase_record(self, run_id: str) -> StoredPurchase | None:
        with self._reading() as conn:
            return self._read_purchase(conn, run_id)

    def purchase_records(self) -> tuple[StoredPurchase, ...]:
        with self._reading() as conn:
            runs = [row[0] for row in conn.execute("SELECT run_id FROM m6_purchase_records ORDER BY created_at, rowid")]
            return tuple(self._read_purchase(conn, run_id) for run_id in runs)

    def purchased_part_numbers(self) -> tuple[str, ...]:
        """Every part of every M6 purchase record, however old: the duplicate candidates for later runs."""
        with self._reading() as conn:
            return tuple(row[0] for row in conn.execute("SELECT part_number FROM m6_purchase_lines ORDER BY part_number"))

    def events(self, run_id: str | None = None) -> tuple[dict[str, Any], ...]:
        with self._reading() as conn:
            sql = ("SELECT event_id, run_id, kind, reason, draft_hash, recheck_id, at FROM m6_events"
                   + (" WHERE run_id = ?" if run_id else "") + " ORDER BY event_id")
            rows = conn.execute(sql, (run_id,) if run_id else ()).fetchall()
        keys = ("event_id", "run_id", "kind", "reason", "draft_hash", "recheck_id", "at")
        return tuple(dict(zip(keys, row, strict=True)) for row in rows)

    @staticmethod
    def _matches_draft(record: StoredPurchase, stored: StoredDraft) -> bool:
        draft = stored.draft
        return (record.purchase_key == purchase_key_for(stored.run_id, stored.draft_hash)
                and (record.run_id, record.record_id, record.recommendation_hash, record.draft_hash) == (
                    stored.run_id, stored.record_id, stored.recommendation_hash, stored.draft_hash)
                and draft.record_kind is not None and draft.required_authorisation is not None
                and (record.kind, record.total_inr, record.required_authorisation) == (
                    draft.record_kind.value, draft.total_inr, draft.required_authorisation.value)
                and record.lines == tuple(sorted((line.part_number, line.quantity) for line in draft.lines)))

    def _adopt(self, record: StoredPurchase) -> PurchaseResult:
        """A record already exists for the run: return it, after checking that it still matches its stored draft."""
        stored = self.stored_draft(record.run_id)
        if stored is None or not self._matches_draft(record, stored):
            raise ProcurementRejected("record_integrity")
        return PurchaseResult(PurchaseOutcome.EXISTING, record, recheck_id=record.recheck_id)

    def _approval_evidence(self, run_id: str, stored: StoredDraft) -> tuple[StoredDecision, StoredConfirmation]:
        """The application-level check of every binding, from the database. Raises ``_Refused`` with the reason."""
        decision = self.actions.decision_for_run(run_id)
        if decision is None:
            raise _Refused("approval_missing")
        if decision.decision is not Decision.APPROVE:
            raise _Refused("run_rejected")
        if decision.record_id != stored.record_id:
            raise _Refused("approval_for_other_record")
        if decision.recommendation_hash != stored.recommendation_hash:
            raise _Refused("approval_for_other_recommendation")
        approved = self.actions.action(approved_action_key(stored.record_id))
        if (approved is None or approved.action_type is not ActionType.APPROVED
                or (approved.run_id, approved.record_id, approved.recommendation_hash, approved.decision_key) != (
                    run_id, stored.record_id, stored.recommendation_hash, decision.decision_key)
                or approved.action_key in self.actions.integrity_violations()):
            raise _Refused("approved_action_missing")
        if stored.verdict is not StoredVerdict.PASS or stored.draft.blocking_notes or not stored.draft.has_lines:
            raise _Refused("draft_not_passed")
        with self._reading() as conn:
            confirmation = self._read_confirmation(conn, run_id)
        if confirmation is None:
            raise _Refused("confirmation_missing")
        if (confirmation.record_id, confirmation.recommendation_hash, confirmation.draft_hash) != (
                stored.record_id, stored.recommendation_hash, stored.draft_hash):
            raise _Refused("confirmation_for_other_draft")
        if confirmation.approver != decision.approver:
            raise _Refused("approver_mismatch")
        if confirmation.confirmed_at > decision.decided_at:
            raise _Refused("confirmation_after_decision")
        draft = stored.draft
        if (draft.total_inr <= 0 or draft.record_kind is not record_kind_for(draft.total_inr)
                or draft.required_authorisation is not required_authorisation_for(draft.total_inr)):
            raise _Refused("policy_mismatch")
        return decision, confirmation

    def _create(self, stored: StoredDraft, decision: StoredDecision, recheck: StoredRecheck) -> PurchaseResult:
        """T4: record, lines and event in one transaction; insert or adopt. The trigger re-checks every binding."""
        draft = stored.draft
        key = purchase_key_for(stored.run_id, stored.draft_hash)
        payload = {"mock": True, "kind": draft.record_kind.value,
                   "policy_authorisation_level": draft.required_authorisation.value,
                   "human_approval": "required_and_recorded", "m5_decision_key": decision.decision_key,
                   "decided_at": decision.decided_at, "asset_tag": draft.asset_tag, "asset_code": draft.asset_code.value,
                   "lines": [line.model_dump(mode="json") for line in draft.lines],
                   "recheck_checked_at": recheck.checked_at}
        try:
            with self._transaction() as conn:
                existing = self._read_purchase(conn, stored.run_id)
                if existing is not None:
                    return self._adopt(existing)
                parts = [line.part_number for line in draft.lines]
                marks = ",".join("?" * len(parts))
                if conn.execute(f"SELECT 1 FROM m6_purchase_lines WHERE part_number IN ({marks})", parts).fetchone():
                    raise _Refused("duplicate_part")
                now = self._now()
                if not recheck.checked_at <= now <= recheck.valid_until:
                    raise _Refused("recheck_stale")
                conn.execute(f"INSERT INTO m6_purchase_records ({_PURCHASE_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                             (key, stored.run_id, stored.record_id, stored.recommendation_hash, stored.draft_hash,
                              decision.approver, draft.record_kind.value, draft.total_inr,
                              draft.required_authorisation.value, recheck.recheck_id, canonical_json(payload), now))
                conn.executemany("INSERT INTO m6_purchase_lines (purchase_key, part_number, quantity) VALUES (?,?,?)",
                                 [(key, line.part_number, line.quantity) for line in draft.lines])
                self._event(conn, stored.run_id, "purchase_created", now, draft_hash_value=stored.draft_hash,
                            recheck_id=recheck.recheck_id)
                record = self._read_purchase(conn, stored.run_id)
        except sqlite3.IntegrityError as error:
            message = str(error)
            for needle, code in _TRIGGER_REASONS:
                if needle in message:
                    raise _Refused(code) from None
            existing = self.purchase_record(stored.run_id)  # lost a race for the same run: adopt the winner's row
            if existing is None:
                raise _Refused("constraint_violation") from None
            return self._adopt(existing)
        assert record is not None
        return PurchaseResult(PurchaseOutcome.CREATED, record, recheck_id=recheck.recheck_id)

    def _refuse(self, run_id: str, code: str, stored: StoredDraft | None, approved: bool,
                recheck: StoredRecheck | None) -> PurchaseResult:
        """T5: one ``purchase_refused`` event (codes, hash and time only). The M5 decision is never touched."""
        try:
            with self._transaction() as conn:
                self._event(conn, run_id, "purchase_refused", self._now(), reason=code,
                            draft_hash_value=stored.draft_hash if stored else None,
                            recheck_id=recheck.recheck_id if recheck else None)
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the refusal could not be recorded: {type(error).__name__}") from None
        outcome = PurchaseOutcome.APPROVED_BUT_NOT_CREATED if approved else PurchaseOutcome.NOT_APPROVED
        return PurchaseResult(outcome, None, code, recheck.recheck_id if recheck else None,
                              recheck.reason_codes if recheck else ())

    def ensure_purchase_record(self, run_id: str) -> PurchaseResult:
        """Create the run's mock purchase record, or return the one that exists. Idempotent; the recovery entry point.

        Takes the run ID only: the draft, the confirmation and the approval are read from the database, the draft
        hash is recomputed, and stock and orders are re-checked here. Nothing a caller holds (a checkpoint, a hash, a
        flag, a re-check result) can make this method create a record. It never writes an M5 table.

        Existing record -> ``existing`` (no new re-check: the purchase already happened). No stored draft ->
        ``nothing_to_create``. No approval -> ``not_approved``. Approved but anything else missing, changed,
        mismatched, unverified or stale -> ``approved_but_not_created`` with a reason and an audit event."""
        try:
            existing = self.purchase_record(run_id)
            if existing is not None:
                return self._adopt(existing)
            decision = self.actions.decision_for_run(run_id)
            approved = decision is not None and decision.decision is Decision.APPROVE
            stored: StoredDraft | None = None
            recheck: StoredRecheck | None = None
            try:
                try:
                    stored = self.stored_draft(run_id)
                except ProcurementRejected as error:
                    raise _Refused(error.code) from None
                if stored is None:
                    return PurchaseResult(PurchaseOutcome.NOTHING_TO_CREATE, None, "draft_missing")
                decision, _ = self._approval_evidence(run_id, stored)
                recheck = self._recheck(stored, decision)
                if "recheck_incomplete" in recheck.reason_codes:
                    raise _Refused("recheck_incomplete")
                if not recheck.verified:
                    raise _Refused("recheck_not_verified")
                result = self._create(stored, decision, recheck)
            except _Refused as refusal:
                return self._refuse(run_id, refusal.code, stored, approved, recheck)
        except sqlite3.Error as error:
            raise StoreUnavailable(f"the purchase record could not be stored: {type(error).__name__}") from None
        if result.created:
            _, errors = self.refresh_mirror()
            return PurchaseResult(result.outcome, result.record, recheck_id=result.recheck_id, mirror_ok=not errors)
        return result

    # ---------------------------------------------------------------- mirror, reconciliation, integrity

    def refresh_mirror(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Regenerate ``purchase_records.jsonl`` from the database (atomic replace). Never raises; never read back."""
        target = Path(self.actions.mirror_dir) / PURCHASE_MIRROR
        try:
            rows = [record.as_json() for record in self.purchase_records()]
        except (ActionStoreError, ProcurementStoreError, sqlite3.Error) as error:
            return (), (f"database: {type(error).__name__}",)
        try:
            if not rows and not target.exists():
                return (), ()
            text = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
            if target.is_file() and target.read_text(encoding="utf-8") == text:
                return (), ()
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
            with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
            return (PURCHASE_MIRROR,), ()
        except OSError as error:
            return (), (f"{PURCHASE_MIRROR}: {type(error).__name__}",)

    def integrity_violations(self) -> tuple[str, ...]:
        """Stored drafts that no longer match their hash, and purchase records without their evidence, lines or
        draft. The triggers make these impossible through this module; a finding means the file was altered outside
        it. Reported only, never repaired."""
        found: list[str] = []
        with self._reading() as conn:
            for row in conn.execute(f"SELECT {_DRAFT_COLUMNS} FROM m6_drafts ORDER BY run_id").fetchall():
                try:
                    self._draft_from_row(row)
                except ProcurementRejected as error:
                    found.append(f"draft:{row[0]}:{error.code}")
            orphans = conn.execute(
                """SELECT p.run_id FROM m6_purchase_records p WHERE NOT EXISTS (
                     SELECT 1 FROM decisions d WHERE d.run_id = p.run_id AND d.record_id = p.record_id
                       AND d.recommendation_hash = p.recommendation_hash AND d.decision = 'approve'
                       AND d.approver = p.approver)
                   OR NOT EXISTS (
                     SELECT 1 FROM m6_confirmations c WHERE c.run_id = p.run_id AND c.record_id = p.record_id
                       AND c.recommendation_hash = p.recommendation_hash AND c.draft_hash = p.draft_hash
                       AND c.approver = p.approver)
                   OR NOT EXISTS (
                     SELECT 1 FROM m6_rechecks r WHERE r.recheck_id = p.recheck_id AND r.run_id = p.run_id
                       AND r.draft_hash = p.draft_hash AND r.outcome = 'verified')
                   ORDER BY p.run_id""").fetchall()
            found += [f"purchase:{row[0]}:evidence_missing" for row in orphans]
            runs = [row[0] for row in conn.execute("SELECT run_id FROM m6_purchase_records ORDER BY run_id")]
            for run_id in runs:
                record = self._read_purchase(conn, run_id)
                try:
                    stored = self._read_draft(conn, run_id)
                except ProcurementRejected:
                    stored = None
                if record is None or stored is None or not self._matches_draft(record, stored):
                    found.append(f"purchase:{run_id}:record_integrity")
        return tuple(found)

    def reconcile(self) -> ProcurementReconcileReport:
        """Regenerate the mirror and report. Adopt-only: it creates no record, no confirmation and no decision."""
        written, errors = self.refresh_mirror()
        with self._reading() as conn:
            waiting = conn.execute(
                """SELECT f.run_id FROM m6_drafts f JOIN decisions d ON d.run_id = f.run_id AND d.decision = 'approve'
                   WHERE NOT EXISTS (SELECT 1 FROM m6_purchase_records p WHERE p.run_id = f.run_id)
                   ORDER BY f.run_id""").fetchall()
        return ProcurementReconcileReport(written, errors, self.integrity_violations(), tuple(row[0] for row in waiting))
