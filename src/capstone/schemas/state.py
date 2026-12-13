"""PlantGuard M5 workflow state: typed, validated and checkpoint-safe (design: docs/m5_phase0_design.md §4, §6, §7, §9).

Two representations of the same state, on purpose:

- ``WorkflowStateDict`` — the LangGraph channel type: a ``TypedDict`` whose values are plain JSON types only (str,
  int, float, bool, None, list, dict). This is what nodes return and what the SQLite checkpointer stores, so a
  checkpoint never depends on pickled classes.
- ``WorkflowState`` — a strict, frozen Pydantic model that validates the dict at node boundaries, including every
  cross-field rule (identity, approval binding, positive proof for auto-log, status and outcome consistency).

``initial_state()`` creates a state, ``validate_state()`` checks one, ``to_graph_state()`` converts a validated model
back to the JSON dict. This module does no I/O, calls no model and decides no route: it only says which states are
well-formed. Routing, actions, approvals and the graph are later phases.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Any, Literal, TypedDict

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from capstone.schemas.intake import ASSET_TAG_PATTERN, AssetCode, MaintenanceEvent, QualityFlagCode, ResultStatus
from capstone.schemas.tools import REVIEW_ID_PATTERN

SCHEMA_VERSION = 1
RUN_ID_PATTERN = r"^RUN-[0-9A-F]{12}$"
SHA256_PATTERN = r"^[0-9a-f]{64}$"
MAX_RECORD_ID_CHARS = 100
MAX_TEXT_CHARS = 4000
MAX_QUESTION_CHARS = 2000
MAX_DETAIL_CHARS = 300
MAX_NAME_CHARS = 100
MAX_HISTORY_ITEMS = 50
MAX_LIST_ITEMS = 50
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_DETAIL_CHARS)]
Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Sha256 = Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]
RunId = Annotated[str, StringConstraints(pattern=RUN_ID_PATTERN)]
RecordId = Annotated[str, StringConstraints(min_length=1, max_length=MAX_RECORD_ID_CHARS, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]


class StateError(ValueError):
    """A workflow state cannot be created or is not well-formed."""


# ====================================================================== enums


class Route(StrEnum):
    """The risk-routing decision (design §6). Auto-log is the only route that needs positive proof of every condition."""

    CLARIFY = "clarify"
    REFUSE = "refuse"
    AUTO_LOG = "auto_log"
    HUMAN_APPROVAL = "human_approval"


class ApprovalStatus(StrEnum):
    NOT_REQUIRED = "not_required"  # clarify / refuse / auto_log routes
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Decision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class RunStatus(StrEnum):
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"


class Outcome(StrEnum):
    CLARIFICATION_REQUESTED = "clarification_requested"
    REFUSED = "refused"
    LOGGED = "logged"
    APPROVED_RECORDED = "approved_recorded"
    REJECTED = "rejected"


class RecommendationStatus(StrEnum):
    """Mirrors the M4 answer status (``answered`` / ``abstained`` / ``refused``)."""

    ANSWERED = "answered"
    ABSTAINED = "abstained"
    REFUSED = "refused"


class ActionType(StrEnum):
    LOG_MINOR_ISSUE = "log_minor_issue"  # A1
    REQUEST_HUMAN_REVIEW = "request_human_review"  # A2 (existing M2 review queue)
    APPROVED = "approved"  # A3: the approved recommendation, released only by a matching approval


class ActionStatus(StrEnum):
    CREATED = "created"  # this run wrote the record
    EXISTING = "existing"  # the record already existed for this key; nothing was written (idempotent no-op)


# ====================================================================== identity and hashing


def run_id_for(record_id: str) -> str:
    """Stable run identity: the same record always maps to the same run (and LangGraph thread)."""
    if not isinstance(record_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", record_id) or len(
            record_id) > MAX_RECORD_ID_CHARS:
        raise StateError("record_id must be 1-100 letters, digits, '.', '_' or '-' and start with a letter or digit")
    return "RUN-" + hashlib.sha256(record_id.encode("utf-8")).hexdigest()[:12].upper()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _require_json(value: Any, field: str) -> None:
    """Plain JSON only (no NaN, no bytes, no objects), so the checkpoint and every hash are stable."""
    try:
        canonical_json(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must contain plain JSON values only") from None


# ====================================================================== component models


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AssetInfo(_Frozen):
    """What the M2 repository says about the asset. An unknown asset has no criticality."""

    asset_tag: str = Field(pattern=ASSET_TAG_PATTERN)
    asset_code: AssetCode | None = None
    known: bool
    criticality: Literal["A", "B", "C"] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> AssetInfo:
        if not self.known and (self.criticality is not None or self.asset_code is not None):
            raise ValueError("an unknown asset cannot have a criticality or an asset code")
        return self


class Citation(_Frozen):
    chunk_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    doc_slug: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
    source: Annotated[str, StringConstraints(max_length=MAX_DETAIL_CHARS)] | None = None


class Recommendation(_Frozen):
    """The M4 answer result as the workflow keeps it. ``answered`` always carries text and at least one citation."""

    status: RecommendationStatus
    reason: Code | None = None
    text: Annotated[str, StringConstraints(max_length=MAX_TEXT_CHARS)] = ""
    citations: tuple[Citation, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    safety_categories: tuple[Code, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    issues: tuple[Code, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)

    @model_validator(mode="after")
    def _consistent(self) -> Recommendation:
        if self.status is RecommendationStatus.ANSWERED:
            if not self.text.strip() or not self.citations:
                raise ValueError("an answered recommendation needs text and at least one citation")
            if self.reason is not None:
                raise ValueError("an answered recommendation has no abstention or refusal reason")
        elif self.reason is None:
            raise ValueError("an abstained or refused recommendation needs a reason code")
        return self


def recommendation_hash(recommendation: Recommendation | Mapping[str, Any]) -> str:
    """SHA-256 of the canonical recommendation. An approval is bound to exactly this value."""
    model = recommendation if isinstance(recommendation, Recommendation) else Recommendation.model_validate(recommendation)
    return hashlib.sha256(canonical_json(model.model_dump(mode="json")).encode("utf-8")).hexdigest()


class ApprovalDecision(_Frozen):
    """A recorded human decision. The typed approver name is an audit record, not authentication (design §7)."""

    run_id: RunId
    record_id: RecordId
    recommendation_hash: Sha256
    decision: Decision
    approver: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_CHARS)]
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_DETAIL_CHARS)] = ""
    decided_at: AwareDatetime

    @model_validator(mode="after")
    def _consistent(self) -> ApprovalDecision:
        if _CONTROL.search(self.approver) or _CONTROL.search(self.note):
            raise ValueError("approver and note cannot contain control characters")
        if self.decision is Decision.REJECT and not self.note:
            raise ValueError("a rejection needs a note")
        return self


class ActionRecord(_Frozen):
    """One idempotent side effect as the state remembers it (the action database is the source of truth)."""

    action_type: ActionType
    action_key: Sha256
    status: ActionStatus
    record_id: RecordId
    recommendation_hash: Sha256 | None = None
    review_id: Annotated[str, StringConstraints(pattern=REVIEW_ID_PATTERN)] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ActionRecord:
        if (self.action_type is ActionType.REQUEST_HUMAN_REVIEW) != (self.review_id is not None):
            raise ValueError("review_id is required for request_human_review and not allowed otherwise")
        if self.action_type is not ActionType.REQUEST_HUMAN_REVIEW and self.recommendation_hash is None:
            raise ValueError(f"{self.action_type.value} must carry the recommendation hash it was written for")
        return self


class WorkflowError(_Frozen):
    """Where and what kind; never secrets or raw provider text."""

    node: Code
    kind: Code
    detail: ShortText | None = None


class UsageTotals(_Frozen):
    model_calls: int = Field(default=0, ge=0)
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _finite(self) -> UsageTotals:
        if self.cost_usd is not None and not math.isfinite(self.cost_usd):
            raise ValueError("cost_usd must be finite")
        return self


# ====================================================================== reducers for the audit lists
#
# ``actions`` and ``errors`` are audit lists. A node returns only the entries it adds; LangGraph combines the update
# with the current value through these reducers, so updates from two branches that run in the same step are both
# kept instead of the later one overwriting the earlier one (evaluator feedback M5.C1). ``apply_update`` applies the
# same rules where a node's update is merged outside the graph (the M6 team roles, tests).
#
# A new attempt of a failed run (``start_run(retry_failed=True)``) must start with empty lists, as before the
# reducers existed. Its input therefore begins each list with ``RESET_ENTRY``: the reducer then drops the current
# value and keeps only the entries after the marker. The marker is plain JSON, so a checkpointed input keeps it.

RESET_KEY = "__reset__"
RESET_ENTRY: dict[str, Any] = {RESET_KEY: True}


def _base_and_new(current: list[dict[str, Any]] | None,
                  new: list[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    entries = list(new or [])
    if entries and isinstance(entries[0], Mapping) and dict(entries[0]) == RESET_ENTRY:
        return [], entries[1:]
    return list(current or []), entries


def fresh_attempt_input(state: Mapping[str, Any]) -> dict[str, Any]:
    """The graph input of a new attempt on an existing thread: every reducer list replaces the stored one."""
    return {**state, **{name: [dict(RESET_ENTRY), *(state.get(name) or [])] for name in REDUCED_FIELD_NAMES}}


def append_errors(current: list[dict[str, Any]] | None, new: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Error log: the new entries are appended in order; only the last ``MAX_LIST_ITEMS`` are kept."""
    base, entries = _base_and_new(current, new)
    return [dict(e) for e in [*base, *entries]][-MAX_LIST_ITEMS:]


def upsert_actions(current: list[dict[str, Any]] | None, new: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Action list: at most one entry per ``action_type``. A new entry replaces the earlier entry of its type (the
    action store's view of that action is newer) and goes to the end; entries of other types keep their order."""
    merged: dict[Any, dict[str, Any]] = {}
    base, entries = _base_and_new(current, new)
    for entry in [*base, *entries]:  # re-inserting moves a replaced type to the end
        merged.pop(entry.get("action_type"), None)
        merged[entry.get("action_type")] = dict(entry)
    return list(merged.values())


REDUCED_FIELDS = {"actions": upsert_actions, "errors": append_errors}
REDUCED_FIELD_NAMES = tuple(REDUCED_FIELDS)


def apply_update(state: Mapping[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
    """The state after one node update, exactly as the graph's channels combine it: reducer fields through their
    reducer, every other field replaced."""
    merged = {**state, **update}
    for name, reducer in REDUCED_FIELDS.items():
        if name in update:
            merged[name] = reducer(state.get(name), update.get(name))
    return merged


# ====================================================================== the state


class WorkflowStateDict(TypedDict, total=False):
    """LangGraph channel type. Values are plain JSON; see ``WorkflowState`` for meaning and rules. ``actions`` and
    ``errors`` have reducers (above): a node returns only the entries it adds."""

    schema_version: int
    run_id: str
    record_id: str
    event_id: str | None
    raw_record: dict[str, Any]
    intake_status: str | None
    intake_errors: list[str]
    event: dict[str, Any] | None
    asset: dict[str, Any] | None
    quality_flags: list[str]
    sensor_summary: dict[str, Any] | None
    history: list[dict[str, Any]]
    question: str | None
    recommendation: dict[str, Any] | None
    recommendation_hash: str | None
    route: str | None
    risk_reasons: list[str]
    approval_status: str | None
    approval: dict[str, Any] | None
    actions: Annotated[list[dict[str, Any]], upsert_actions]
    status: str
    outcome: str | None
    errors: Annotated[list[dict[str, Any]], append_errors]
    usage: dict[str, Any]


_TERMINAL_OUTCOME_ROUTE = {
    Outcome.CLARIFICATION_REQUESTED: Route.CLARIFY,
    Outcome.REFUSED: Route.REFUSE,
    Outcome.LOGGED: Route.AUTO_LOG,
    Outcome.APPROVED_RECORDED: Route.HUMAN_APPROVAL,
    Outcome.REJECTED: Route.HUMAN_APPROVAL,
}


class WorkflowState(_Frozen):
    """One workflow run. Field meanings: docs/m5_phase0_design.md §4."""

    schema_version: Literal[1] = SCHEMA_VERSION
    run_id: RunId
    record_id: RecordId
    event_id: Annotated[str, StringConstraints(max_length=MAX_RECORD_ID_CHARS)] | None = None
    raw_record: dict[str, Any]

    # intake (M1)
    intake_status: ResultStatus | None = None
    intake_errors: tuple[ShortText, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    event: MaintenanceEvent | None = None

    # context / root-cause findings (M2 repository and tools, M3 plant history read-only)
    asset: AssetInfo | None = None
    quality_flags: tuple[QualityFlagCode, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    sensor_summary: dict[str, Any] | None = None
    history: tuple[dict[str, Any], ...] = Field(default=(), max_length=MAX_HISTORY_ITEMS)

    # recommendation (M4)
    question: Annotated[str, StringConstraints(min_length=1, max_length=MAX_QUESTION_CHARS)] | None = None
    recommendation: Recommendation | None = None
    recommendation_hash: Sha256 | None = None

    # risk decision
    route: Route | None = None
    risk_reasons: tuple[Code, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)

    # approval
    approval_status: ApprovalStatus | None = None
    approval: ApprovalDecision | None = None

    # actions and run status
    actions: tuple[ActionRecord, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    status: RunStatus = RunStatus.RUNNING
    outcome: Outcome | None = None
    errors: tuple[WorkflowError, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    usage: UsageTotals = Field(default_factory=UsageTotals)

    # ---------------------------------------------------------------- rules

    @model_validator(mode="after")
    def _well_formed(self) -> WorkflowState:
        self._check_identity()
        self._check_intake()
        self._check_context()
        self._check_recommendation()
        self._check_route_and_approval()
        self._check_actions()
        self._check_status()
        return self

    def _check_identity(self) -> None:
        if self.run_id != run_id_for(self.record_id):
            raise ValueError("run_id does not belong to record_id")
        if not isinstance(self.raw_record, dict):
            raise ValueError("raw_record must be a JSON object")
        _require_json(self.raw_record, "raw_record")
        if "record_id" in self.raw_record and self.raw_record["record_id"] != self.record_id:
            raise ValueError("raw_record.record_id does not match record_id")

    def _check_intake(self) -> None:
        if self.intake_status is None:
            if self.event is not None or self.intake_errors:
                raise ValueError("an event or intake errors need an intake status")
        elif self.intake_status is ResultStatus.OK:
            if self.event is None or self.intake_errors:
                raise ValueError("an ok intake needs an event and no errors")
            if self.event.record_id != self.record_id:
                raise ValueError("event.record_id does not match record_id")
            if self.event_id != self.event.event_id:
                raise ValueError("event_id does not match the event")
        elif self.event is not None or not self.intake_errors:
            raise ValueError("a failed intake has no event and at least one error")

    def _check_context(self) -> None:
        if self.sensor_summary is not None:
            _require_json(self.sensor_summary, "sensor_summary")
        _require_json(list(self.history), "history")
        if len(set(self.quality_flags)) != len(self.quality_flags):
            raise ValueError("quality_flags cannot repeat a code")
        if self.asset is None:
            if self.quality_flags or self.sensor_summary is not None or self.history:
                raise ValueError("context findings need the asset lookup result")
            return
        if self.event is None:
            raise ValueError("context findings need an event")
        if self.asset.asset_tag != self.event.asset_tag:
            raise ValueError("asset.asset_tag does not match the event")
        if set(self.quality_flags) != {flag.code for flag in self.event.quality_flags}:
            raise ValueError("quality_flags must equal the event's quality flag codes")

    def _check_recommendation(self) -> None:
        if self.recommendation is None:
            if self.recommendation_hash is not None:
                raise ValueError("a recommendation hash needs a recommendation")
            return
        if self.question is None:
            raise ValueError("a recommendation needs the question it answers")
        if self.recommendation_hash != recommendation_hash(self.recommendation):
            raise ValueError("recommendation_hash does not match the recommendation")

    def _check_route_and_approval(self) -> None:
        if self.route is None:
            if self.risk_reasons or self.approval_status is not None or self.approval is not None:
                raise ValueError("risk reasons and approval fields need a route")
            return
        if not self.risk_reasons:
            raise ValueError("a route needs at least one reason code")
        if len(set(self.risk_reasons)) != len(self.risk_reasons):
            raise ValueError("risk_reasons cannot repeat a code")
        if self.approval_status is None:
            raise ValueError("a route needs an approval status")
        if self.route is Route.AUTO_LOG:
            self._check_auto_log_proof()
        if self.route is not Route.HUMAN_APPROVAL:
            if self.approval_status is not ApprovalStatus.NOT_REQUIRED or self.approval is not None:
                raise ValueError(f"route {self.route.value} takes no approval")
            return
        if self.approval_status is ApprovalStatus.NOT_REQUIRED:
            raise ValueError("route human_approval requires an approval")
        if self.approval_status is ApprovalStatus.PENDING:
            if self.approval is not None:
                raise ValueError("a pending approval has no decision yet")
            return
        if self.approval is None:
            raise ValueError("an approved or rejected run needs its decision")
        expected = Decision.APPROVE if self.approval_status is ApprovalStatus.APPROVED else Decision.REJECT
        if self.approval.decision is not expected:
            raise ValueError("approval_status does not match the recorded decision")
        if self.recommendation_hash is None:
            raise ValueError("a decision needs a recommendation to bind to")
        if (self.approval.run_id, self.approval.record_id, self.approval.recommendation_hash) != (
                self.run_id, self.record_id, self.recommendation_hash):
            raise ValueError("the decision is not bound to this run, record and recommendation")

    def _check_auto_log_proof(self) -> None:
        """Auto-log needs positive proof of every condition the state can see (design §6); routing checks the rest."""
        asset, recommendation = self.asset, self.recommendation
        if asset is None or not asset.known or asset.criticality != "C":
            raise ValueError("auto_log needs a known criticality-C asset")
        if self.quality_flags:
            raise ValueError("auto_log is not allowed with any quality flag")
        if recommendation is None or recommendation.status is not RecommendationStatus.ANSWERED:
            raise ValueError("auto_log needs an answered recommendation")
        if recommendation.safety_categories:
            raise ValueError("auto_log is not allowed with a safety category")

    def _check_actions(self) -> None:
        keys = [a.action_key for a in self.actions]
        types = [a.action_type for a in self.actions]
        if len(set(keys)) != len(keys) or len(set(types)) != len(types):
            raise ValueError("actions cannot repeat an action key or an action type")
        for action in self.actions:
            if action.record_id != self.record_id:
                raise ValueError("an action belongs to another record")
            if action.recommendation_hash is not None and action.recommendation_hash != self.recommendation_hash:
                raise ValueError("an action was written for a different recommendation")
            if action.action_type is ActionType.LOG_MINOR_ISSUE and self.route is not Route.AUTO_LOG:
                raise ValueError("log_minor_issue is only allowed on the auto_log route")
            if action.action_type is ActionType.REQUEST_HUMAN_REVIEW and self.route is not Route.HUMAN_APPROVAL:
                raise ValueError("request_human_review is only allowed on the human_approval route")
            if action.action_type is ActionType.APPROVED and self.approval_status is not ApprovalStatus.APPROVED:
                raise ValueError("an approved action needs a matching approval decision")

    def _has(self, action_type: ActionType) -> bool:
        return any(a.action_type is action_type for a in self.actions)

    def _check_status(self) -> None:
        if (self.status is RunStatus.COMPLETED) != (self.outcome is not None):
            raise ValueError("a completed run has an outcome and only a completed run has one")
        if self.status is RunStatus.FAILED and not self.errors:
            raise ValueError("a failed run needs at least one error")
        if self.status is RunStatus.AWAITING_APPROVAL:
            if self.route is not Route.HUMAN_APPROVAL or self.approval_status is not ApprovalStatus.PENDING:
                raise ValueError("awaiting_approval needs the human_approval route and a pending approval")
            if not self._has(ActionType.REQUEST_HUMAN_REVIEW):
                raise ValueError("awaiting_approval needs the review request")
        if self.outcome is None:
            return
        if self.route is not _TERMINAL_OUTCOME_ROUTE[self.outcome]:
            raise ValueError(f"outcome {self.outcome.value} does not match route {self.route.value if self.route else None}")
        if self.outcome is Outcome.LOGGED and not self._has(ActionType.LOG_MINOR_ISSUE):
            raise ValueError("outcome logged needs the log_minor_issue action")
        if self.outcome is Outcome.APPROVED_RECORDED and not (
                self.approval_status is ApprovalStatus.APPROVED and self._has(ActionType.APPROVED)):
            raise ValueError("outcome approved_recorded needs an approval and the approved action")
        if self.outcome is Outcome.REJECTED and (
                self.approval_status is not ApprovalStatus.REJECTED or self._has(ActionType.APPROVED)):
            raise ValueError("outcome rejected needs a rejection and no approved action")


# ====================================================================== construction and conversion


def validate_state(state: Mapping[str, Any] | WorkflowState) -> WorkflowState:
    """Validate a graph-state dict (or re-validate a model). Raises ``StateError`` with the reasons."""
    if isinstance(state, WorkflowState):
        state = state.model_dump(mode="json")
    if not isinstance(state, Mapping):
        raise StateError("workflow state must be a mapping")
    version = state.get("schema_version")
    if version != SCHEMA_VERSION:
        raise StateError(f"unsupported workflow state schema_version {version!r} (this code reads version {SCHEMA_VERSION})")
    try:
        return WorkflowState.model_validate(dict(state))
    except ValueError as error:  # pydantic.ValidationError is a ValueError
        raise StateError(f"invalid workflow state: {error}") from None


def to_graph_state(state: WorkflowState) -> WorkflowStateDict:
    """The plain-JSON dict stored in LangGraph checkpoints (every field present; no shared mutable objects)."""
    return state.model_dump(mode="json")  # type: ignore[return-value]


def initial_state(raw_record: Mapping[str, Any]) -> WorkflowStateDict:
    """A new run for one intake record. The record must be a JSON object with a usable ``record_id``; whether the
    record is a valid intake record is decided later by M1 intake (an invalid one ends in the clarify route)."""
    if not isinstance(raw_record, Mapping):
        raise StateError("the intake record must be a JSON object")
    try:
        record = json.loads(canonical_json(dict(raw_record)))  # deep copy; rejects non-JSON values
    except (TypeError, ValueError):
        raise StateError("the intake record must contain plain JSON values only") from None
    record_id = record.get("record_id")
    if not isinstance(record_id, str):
        raise StateError("the intake record needs a record_id")
    run_id = run_id_for(record_id)  # StateError for an unusable record_id
    try:
        state = WorkflowState(run_id=run_id, record_id=record_id, raw_record=record)
    except ValueError as error:
        raise StateError(f"invalid workflow state: {error}") from None
    return to_graph_state(state)
