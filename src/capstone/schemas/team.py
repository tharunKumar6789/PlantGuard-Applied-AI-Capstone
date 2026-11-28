"""PlantGuard M6 team contracts: typed, validated and checkpoint-safe (design: docs/m6_phase0_design.md §5, §6,
§8.1, §8.3, §9.2, §9.6, §11.1; decisions M6-D6, D7, D17, D18, D20).

What is here:

- the handoff record, the permitted transitions and the two bounds (1 revision, 8 handoffs);
- the request and result of each of the five specialist roles;
- the procurement draft with its hash, and the reviewer's verdict (``pass`` / ``revise`` / ``escalate`` — there is no
  "approve");
- the versioned team state, which embeds the complete M5 workflow state and never extends it;
- the input and the summarised output of one team run.

As in M5 there are two representations of the state: ``TeamStateDict`` (plain JSON, what a checkpoint stores) and
``TeamState`` (a strict, frozen model with every cross-field rule). ``validate_team_state()`` checks one,
``to_team_state_dict()`` converts back, ``initial_team_state()`` creates one.

Contracts only. This module does no I/O, calls no model, runs no role, looks nothing up and decides nothing: it only
says which values are well-formed. The embedded M5 state is validated by the unmodified M5 ``validate_state``.
Policy constants (₹200,000 and ₹1,000,000) come from the indexed policy chunk ``spares-procurement#s5-01``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator

from capstone.schemas.erp import PurchaseOrderRow
from capstone.schemas.intake import ASSET_TAG_PATTERN, AssetCode
from capstone.schemas.state import (
    MAX_LIST_ITEMS,
    ActionStatus,
    ActionType,
    ApprovalStatus,
    Citation,
    Code,
    Outcome,
    Recommendation,
    RecordId,
    Route,
    RunId,
    RunStatus,
    Sha256,
    ShortText,
    StateError,
    WorkflowState,
    canonical_json,
    initial_state,
    recommendation_hash,
    run_id_for,
    to_graph_state,
    validate_state,
)
from capstone.tools.repository import PartNumber, SupplierId, SupplierTier, Text

TEAM_SCHEMA_VERSION = 1
MAX_REVISIONS = 1  # reviewer-requested revisions per run (M6-D6)
MAX_HANDOFFS = 8  # agent handoffs per run (M6-D18)
MAX_REVIEWS = MAX_REVISIONS + 1
MAX_ATTEMPT = MAX_REVISIONS + 1
MAX_EVIDENCE_TEXT_CHARS = 8000
MAX_DRAFT_PARTS = 50
PURCHASE_ORDER_LIMIT_INR = 200_000  # inclusive: a total of exactly this value is still a purchase order (M6-D17)
MAINTENANCE_MANAGER_LIMIT_INR = 1_000_000  # inclusive: strictly above needs the plant head
HUMAN = "human"

Attempt = Literal[1, 2]


class TeamStateError(ValueError):
    """A team state or run input cannot be created or is not well-formed."""


# ====================================================================== vocabulary


class TeamRole(StrEnum):
    LOG_INTAKE = "log_intake"
    MANUAL_RAG = "manual_rag"
    MAINTENANCE_RECOMMENDATION = "maintenance_recommendation"
    PROCUREMENT = "procurement"
    SAFETY_REVIEWER = "safety_reviewer"


class HandoffPurpose(StrEnum):
    EVIDENCE = "evidence"
    RECOMMENDATION = "recommendation"
    PROCUREMENT_CHECK = "procurement_check"
    REVIEW = "review"
    REVISION = "revision"
    ESCALATION = "escalation"


class Verdict(StrEnum):
    """The reviewer's vocabulary (design §8.1). ``pass`` is "no objection", not an approval."""

    PASS = "pass"
    REVISE = "revise"
    ESCALATE = "escalate"


class RecordKind(StrEnum):
    PURCHASE_ORDER = "purchase_order"
    PURCHASE_REQUISITION = "purchase_requisition"


class RequiredAuthorisation(StrEnum):
    """The sign-off the policy requires for a total. Recorded as required, never as granted."""

    AUTOMATIC = "automatic"
    MAINTENANCE_MANAGER = "maintenance_manager"
    PLANT_HEAD = "plant_head"


class OverlayRule(StrEnum):
    """Why a run the M5 table routed to auto_log needs a human after all (design §8.3). Also the added reason code."""

    REVIEWER_ESCALATION = "m6_reviewer_escalation"
    PROCUREMENT_REQUIRES_APPROVAL = "m6_procurement_requires_approval"


class NoteKind(StrEnum):
    CANNOT_EVALUATE = "cannot_evaluate"  # design §9.4: no quantity or total is invented
    POSSIBLE_DUPLICATE = "possible_duplicate"  # design §9.5
    LINE_DROPPED = "line_dropped"  # the part does not belong to the asset's class


class StoredVerdict(StrEnum):
    PASS = "pass"
    ESCALATED = "escalated"


# Nothing else is representable (design §6). Each transition has exactly one purpose.
PERMITTED_TRANSITIONS: Mapping[tuple[str, str], HandoffPurpose] = MappingProxyType({
    (TeamRole.LOG_INTAKE.value, TeamRole.MANUAL_RAG.value): HandoffPurpose.EVIDENCE,
    (TeamRole.MANUAL_RAG.value, TeamRole.MAINTENANCE_RECOMMENDATION.value): HandoffPurpose.RECOMMENDATION,
    (TeamRole.MAINTENANCE_RECOMMENDATION.value, TeamRole.PROCUREMENT.value): HandoffPurpose.PROCUREMENT_CHECK,
    (TeamRole.PROCUREMENT.value, TeamRole.SAFETY_REVIEWER.value): HandoffPurpose.REVIEW,
    (TeamRole.SAFETY_REVIEWER.value, TeamRole.MAINTENANCE_RECOMMENDATION.value): HandoffPurpose.REVISION,
    (TeamRole.SAFETY_REVIEWER.value, TeamRole.PROCUREMENT.value): HandoffPurpose.REVISION,
    (TeamRole.SAFETY_REVIEWER.value, HUMAN): HandoffPurpose.ESCALATION,
})
REVISABLE_ROLES: frozenset[TeamRole] = frozenset({TeamRole.MAINTENANCE_RECOMMENDATION, TeamRole.PROCUREMENT})
_BLOCKING_NOTES: frozenset[NoteKind] = frozenset({NoteKind.CANNOT_EVALUATE, NoteKind.POSSIBLE_DUPLICATE})
_NO_TEAM_ROUTES: frozenset[Route] = frozenset({Route.CLARIFY, Route.REFUSE})


# ====================================================================== policy thresholds and hashing


def _whole_rupees(total_inr: int) -> None:
    if isinstance(total_inr, bool) or not isinstance(total_inr, int) or total_inr <= 0:
        raise ValueError("a total must be a whole number of rupees above 0")


def record_kind_for(total_inr: int) -> RecordKind:
    """Up to and including ₹200,000 → purchase order; strictly above → purchase requisition (design §9.2)."""
    _whole_rupees(total_inr)
    return RecordKind.PURCHASE_ORDER if total_inr <= PURCHASE_ORDER_LIMIT_INR else RecordKind.PURCHASE_REQUISITION


def required_authorisation_for(total_inr: int) -> RequiredAuthorisation:
    """The policy's sign-off tier for a total; both boundaries are inclusive on the lower tier (design §9.2)."""
    _whole_rupees(total_inr)
    if total_inr <= PURCHASE_ORDER_LIMIT_INR:
        return RequiredAuthorisation.AUTOMATIC
    if total_inr <= MAINTENANCE_MANAGER_LIMIT_INR:
        return RequiredAuthorisation.MAINTENANCE_MANAGER
    return RequiredAuthorisation.PLANT_HEAD


def purchase_key_for(run_id: str, draft_hash: str) -> str:
    """Deterministic key of a run's mock purchase record: SHA-256("m6-purchase" | run ID | draft hash) (design §11.2)."""
    return hashlib.sha256(f"m6-purchase|{run_id}|{draft_hash}".encode("utf-8")).hexdigest()


# ====================================================================== component models


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _unique(values: Sequence[Any], what: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{what} cannot repeat")


class Handoff(_Frozen):
    """One transfer of work, appended to the team state (design §6)."""

    seq: int = Field(ge=1, le=MAX_HANDOFFS)
    from_role: TeamRole
    to_role: TeamRole | Literal["human"]
    purpose: HandoffPurpose
    reason_codes: tuple[Code, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    attempt: Attempt

    @model_validator(mode="after")
    def _permitted(self) -> Handoff:
        target = self.to_role.value if isinstance(self.to_role, TeamRole) else self.to_role
        expected = PERMITTED_TRANSITIONS.get((self.from_role.value, target))
        if expected is None:
            raise ValueError(f"handoff {self.from_role.value} -> {target} is not a permitted transition")
        if self.purpose is not expected:
            raise ValueError(f"handoff {self.from_role.value} -> {target} has purpose {expected.value}")
        _unique(self.reason_codes, "reason_codes")
        if self.purpose in (HandoffPurpose.REVISION, HandoffPurpose.ESCALATION) and not self.reason_codes:
            raise ValueError(f"a {self.purpose.value} handoff needs at least one reason code")
        if self.purpose is HandoffPurpose.REVISION and self.attempt != 1:
            raise ValueError("a revision can only be requested on attempt 1")
        return self


def _check_handoffs(handoffs: Sequence[Handoff]) -> int:
    """Order, chain, attempts and the revision bound. Returns the number of revision handoffs."""
    revisions = 0
    for index, handoff in enumerate(handoffs):
        if handoff.seq != index + 1:
            raise ValueError("handoff seq must count 1, 2, 3, ... without gaps")
        if index == 0:
            if handoff.from_role is not TeamRole.LOG_INTAKE:
                raise ValueError("the first handoff starts at log_intake")
        elif handoff.from_role != handoffs[index - 1].to_role:
            raise ValueError("each handoff must start where the previous one ended")
        if handoff.attempt != (2 if revisions else 1):
            raise ValueError("handoffs are on attempt 1 up to the revision request and on attempt 2 after it")
        if handoff.purpose is HandoffPurpose.REVISION:
            revisions += 1
            if revisions > MAX_REVISIONS:
                raise ValueError(f"at most {MAX_REVISIONS} revision per run; a further objection must escalate")
    return revisions


class EvidenceItem(_Frozen):
    """One cited manual chunk with its text, resolved by chunk ID from the indexed corpus."""

    chunk_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    doc_slug: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
    asset_code: AssetCode | None = None  # the machine class of the manual; None for a general procedure
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_EVIDENCE_TEXT_CHARS)]


class EvidencePack(_Frozen):
    """What the Manual RAG role returned besides the recommendation: the cited chunks' text. A citation whose chunk
    cannot be resolved is listed, never dropped and never replaced."""

    items: tuple[EvidenceItem, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    unresolved_chunk_ids: tuple[Annotated[str, StringConstraints(min_length=1, max_length=200)], ...] = Field(
        default=(), max_length=MAX_LIST_ITEMS)

    @model_validator(mode="after")
    def _consistent(self) -> EvidencePack:
        ids = [item.chunk_id for item in self.items]
        _unique(ids, "evidence chunk IDs")
        _unique(self.unresolved_chunk_ids, "unresolved chunk IDs")
        if set(ids) & set(self.unresolved_chunk_ids):
            raise ValueError("a chunk cannot be both resolved and unresolved")
        return self

    @property
    def chunk_ids(self) -> frozenset[str]:
        return frozenset(item.chunk_id for item in self.items) | frozenset(self.unresolved_chunk_ids)


class ProcurementLine(_Frozen):
    """One purchase line. Every value comes from the typed lookup results; nothing is invented (design §9.3)."""

    part_number: PartNumber
    description: Text
    quantity: int = Field(ge=1)
    unit_cost_inr: int = Field(ge=1)
    line_total_inr: int = Field(ge=1)
    supplier_id: SupplierId
    supplier_tier: SupplierTier
    lead_time_days: int = Field(ge=0)
    on_hand: int = Field(ge=0)
    reorder_point: int = Field(ge=0)
    min_order_quantity: int = Field(ge=1)

    @model_validator(mode="after")
    def _consistent(self) -> ProcurementLine:
        if self.line_total_inr != self.quantity * self.unit_cost_inr:
            raise ValueError("line_total_inr must equal quantity x unit_cost_inr")
        if self.on_hand > self.reorder_point:
            raise ValueError("a purchase line is only for a part at or below its reorder point")
        return self


class InStockPart(_Frozen):
    """A named part that needs no purchase line: stock on hand is above the reorder point."""

    part_number: PartNumber
    description: Text
    on_hand: int = Field(ge=0)
    reorder_point: int = Field(ge=0)

    @model_validator(mode="after")
    def _consistent(self) -> InStockPart:
        if self.on_hand <= self.reorder_point:
            raise ValueError("an in-stock part has more on hand than its reorder point")
        return self


class DraftNote(_Frozen):
    """Why a part has no purchase line (design §9.4, §9.5). ``existing_orders`` are the rows shown to the human."""

    kind: NoteKind
    code: Code
    part_number: PartNumber | None = None
    detail: ShortText | None = None
    existing_orders: tuple[PurchaseOrderRow, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)

    @model_validator(mode="after")
    def _consistent(self) -> DraftNote:
        if self.kind is not NoteKind.CANNOT_EVALUATE and self.part_number is None:
            raise ValueError(f"a {self.kind.value} note names its part")
        if self.existing_orders and self.kind is not NoteKind.POSSIBLE_DUPLICATE:
            raise ValueError("existing orders belong to a possible_duplicate note")
        if any(order.part_number != self.part_number for order in self.existing_orders):
            raise ValueError("an existing order must be for the note's part")
        _unique([order.po_id for order in self.existing_orders], "existing orders")
        return self


class ProcurementDraft(_Frozen):
    """The Procurement role's proposal for one run (design §9.6). One draft, one total, never split."""

    run_id: RunId
    record_id: RecordId
    asset_tag: str = Field(pattern=ASSET_TAG_PATTERN)
    asset_code: AssetCode
    recommendation_hash: Sha256
    lines: tuple[ProcurementLine, ...] = Field(default=(), max_length=MAX_DRAFT_PARTS)
    in_stock: tuple[InStockPart, ...] = Field(default=(), max_length=MAX_DRAFT_PARTS)
    notes: tuple[DraftNote, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    total_inr: int = Field(ge=0)
    record_kind: RecordKind | None = None
    required_authorisation: RequiredAuthorisation | None = None
    attempt: Attempt

    @model_validator(mode="after")
    def _consistent(self) -> ProcurementDraft:
        if self.run_id != run_id_for(self.record_id):
            raise ValueError("run_id does not belong to record_id")
        line_parts = [line.part_number for line in self.lines]
        stock_parts = [part.part_number for part in self.in_stock]
        _unique(line_parts, "purchase-line part numbers")
        _unique(stock_parts, "in-stock part numbers")
        if set(line_parts) & set(stock_parts):
            raise ValueError("a part cannot be both a purchase line and in stock")
        noted = {note.part_number for note in self.notes if note.part_number is not None}
        if noted & set(line_parts):
            raise ValueError("a part with a note gets no purchase line")
        if self.total_inr != sum(line.line_total_inr for line in self.lines):
            raise ValueError("total_inr must equal the sum of the line totals")
        if not self.lines:
            if self.record_kind is not None or self.required_authorisation is not None:
                raise ValueError("an empty draft has no record kind and no required authorisation")
            return self
        if self.record_kind is not record_kind_for(self.total_inr):
            raise ValueError("record_kind does not match the total (purchase order up to 200,000 INR inclusive)")
        if self.required_authorisation is not required_authorisation_for(self.total_inr):
            raise ValueError("required_authorisation does not match the total")
        return self

    @property
    def has_lines(self) -> bool:
        return bool(self.lines)

    @property
    def blocking_notes(self) -> tuple[DraftNote, ...]:
        """Notes that mean the draft cannot be passed and can never become a purchase record (design §9.4, §9.5)."""
        return tuple(note for note in self.notes if note.kind in _BLOCKING_NOTES)


def draft_hash(draft: ProcurementDraft | Mapping[str, Any]) -> str:
    """SHA-256 of the canonical draft (the canonical form M5 uses for the recommendation hash). An M6 approval is
    bound to exactly this value; it is always recomputed, never trusted."""
    model = draft if isinstance(draft, ProcurementDraft) else ProcurementDraft.model_validate(draft)
    return hashlib.sha256(canonical_json(model.model_dump(mode="json")).encode("utf-8")).hexdigest()


class ReviewVerdict(_Frozen):
    """The Safety Reviewer's result for one attempt, bound to what it reviewed."""

    verdict: Verdict
    reason_codes: tuple[Code, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)
    revise_role: TeamRole | None = None
    attempt: Attempt
    recommendation_hash: Sha256 | None = None
    draft_hash: Sha256 | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ReviewVerdict:
        _unique(self.reason_codes, "reason_codes")
        if self.verdict is Verdict.PASS:
            if self.reason_codes or self.revise_role is not None:
                raise ValueError("a pass has no reason code and no role to revise")
            return self
        if not self.reason_codes:
            raise ValueError(f"a {self.verdict.value} verdict needs at least one reason code")
        if self.verdict is Verdict.REVISE:
            if self.revise_role not in REVISABLE_ROLES:
                raise ValueError("a revise verdict names maintenance_recommendation or procurement")
            if self.attempt != 1:
                raise ValueError("a second objection must escalate; revise is only possible on attempt 1")
        elif self.revise_role is not None:
            raise ValueError("an escalate verdict names no role to revise")
        return self


class Overlay(_Frozen):
    """The escalate-only overlay (design §8.3): which rule or rules turned auto_log into human_approval."""

    rules: tuple[OverlayRule, ...] = Field(min_length=1, max_length=len(OverlayRule))
    original_route: Literal["auto_log"] = "auto_log"

    @model_validator(mode="after")
    def _consistent(self) -> Overlay:
        _unique(self.rules, "overlay rules")
        return self


class StoredDraftRef(_Frozen):
    """Reference to the run's one stored draft (the action database is the source of truth)."""

    run_id: RunId
    draft_hash: Sha256
    verdict: StoredVerdict
    status: ActionStatus


class PurchaseRecordRef(_Frozen):
    """Reference to the run's mock purchase order or requisition (the action database is the source of truth)."""

    purchase_key: Sha256
    run_id: RunId
    record_id: RecordId
    recommendation_hash: Sha256
    draft_hash: Sha256
    kind: RecordKind
    total_inr: int = Field(ge=1)
    required_authorisation: RequiredAuthorisation
    status: ActionStatus

    @model_validator(mode="after")
    def _consistent(self) -> PurchaseRecordRef:
        if self.run_id != run_id_for(self.record_id):
            raise ValueError("run_id does not belong to record_id")
        if self.purchase_key != purchase_key_for(self.run_id, self.draft_hash):
            raise ValueError("purchase_key does not belong to this run and draft")
        if self.kind is not record_kind_for(self.total_inr):
            raise ValueError("kind does not match the total")
        if self.required_authorisation is not required_authorisation_for(self.total_inr):
            raise ValueError("required_authorisation does not match the total")
        return self


class TeamError(_Frozen):
    """Where and what kind; never secrets or raw provider text (same shape as the M5 workflow error)."""

    step: Code
    kind: Code
    detail: ShortText | None = None


# ====================================================================== the embedded M5 state and shared rules


def _embedded_workflow(value: Any) -> dict[str, Any]:
    try:
        return dict(to_graph_state(validate_state(value)))
    except StateError as error:
        raise ValueError(str(error)) from None


EmbeddedWorkflow = Annotated[dict[str, Any], BeforeValidator(_embedded_workflow)]


def _model(workflow: Mapping[str, Any]) -> WorkflowState:
    return WorkflowState.model_validate(dict(workflow))


def _check_evidence(workflow: WorkflowState, evidence: EvidencePack | None) -> None:
    if evidence is None:
        return
    if workflow.recommendation is None:
        raise ValueError("evidence needs the recommendation it belongs to")
    cited = {citation.chunk_id for citation in workflow.recommendation.citations}
    if evidence.chunk_ids != cited:
        raise ValueError("evidence must cover exactly the chunks the recommendation cites")
    slugs = {citation.chunk_id: citation.doc_slug for citation in workflow.recommendation.citations}
    if any(item.doc_slug != slugs[item.chunk_id] for item in evidence.items):
        raise ValueError("an evidence item names another document than its citation")


def _check_draft(workflow: WorkflowState, draft: ProcurementDraft | None, stated_hash: str | None) -> None:
    if (draft is None) != (stated_hash is None):
        raise ValueError("a procurement draft and its hash come together")
    if draft is None:
        return
    if stated_hash != draft_hash(draft):
        raise ValueError("draft_hash does not match the procurement draft")
    if (draft.run_id, draft.record_id) != (workflow.run_id, workflow.record_id):
        raise ValueError("the procurement draft belongs to another run or record")
    asset = workflow.asset
    if asset is None or not asset.known or asset.asset_code is None:
        raise ValueError("a procurement draft needs a known asset with its class")
    if (draft.asset_tag, draft.asset_code) != (asset.asset_tag, asset.asset_code):
        raise ValueError("the procurement draft is for another asset or asset class")
    if workflow.recommendation_hash is None or draft.recommendation_hash != workflow.recommendation_hash:
        raise ValueError("the procurement draft is not bound to this recommendation")


# ====================================================================== role requests and results


class _RoleMessage(_Frozen):
    """Identity every role request and result carries: the run, its record and the attempt."""

    run_id: RunId
    record_id: RecordId
    attempt: Attempt = 1

    @model_validator(mode="after")
    def _identity(self) -> _RoleMessage:
        if self.run_id != run_id_for(self.record_id):
            raise ValueError("run_id does not belong to record_id")
        workflow = getattr(self, "workflow", None)
        if workflow is not None and (workflow["run_id"], workflow["record_id"]) != (self.run_id, self.record_id):
            raise ValueError("the workflow state belongs to another run or record")
        return self


class LogIntakeRequest(_RoleMessage):
    """Raw record in. A revision never goes back to intake, so the attempt is always 1."""

    attempt: Literal[1] = 1
    raw_record: dict[str, Any]

    @model_validator(mode="after")
    def _record(self) -> LogIntakeRequest:
        try:
            canonical_json(self.raw_record)
        except (TypeError, ValueError):
            raise ValueError("raw_record must contain plain JSON values only") from None
        if self.raw_record.get("record_id") != self.record_id:
            raise ValueError("raw_record.record_id does not match record_id")
        return self


class LogIntakeResult(_RoleMessage):
    """Intake status, event, asset and findings — as the embedded M5 state holds them. No recommendation, no route."""

    attempt: Literal[1] = 1
    workflow: EmbeddedWorkflow

    @model_validator(mode="after")
    def _stage(self) -> LogIntakeResult:
        state = _model(self.workflow)
        if state.intake_status is None:
            raise ValueError("the intake result needs an intake status")
        if state.recommendation is not None or state.route is not None or state.actions:
            raise ValueError("the intake role returns no recommendation, route or action")
        return self


class ManualRagRequest(_RoleMessage):
    workflow: EmbeddedWorkflow

    @model_validator(mode="after")
    def _stage(self) -> ManualRagRequest:
        state = _model(self.workflow)
        if state.intake_status is None or state.route is not None or state.actions:
            raise ValueError("the manual RAG role starts from an intake result that has no route and no action")
        return self


class ManualRagResult(_RoleMessage):
    """The answer (in the embedded state) and the text of the chunks it cites."""

    workflow: EmbeddedWorkflow
    evidence: EvidencePack | None = None

    @model_validator(mode="after")
    def _stage(self) -> ManualRagResult:
        state = _model(self.workflow)
        if state.route is not None or state.actions:
            raise ValueError("the manual RAG role returns no route and no action")
        if (state.recommendation is None) != (self.evidence is None):
            raise ValueError("evidence is returned exactly when there is a recommendation")
        _check_evidence(state, self.evidence)
        return self


class RecommendationRequest(ManualRagResult):
    """What the Maintenance Recommendation role receives: the Manual RAG result."""


class RecommendationResult(_RoleMessage):
    """Recommendation, hash, route and reason codes — as the embedded M5 state holds them. No action."""

    workflow: EmbeddedWorkflow

    @model_validator(mode="after")
    def _stage(self) -> RecommendationResult:
        state = _model(self.workflow)
        if state.route is None:
            raise ValueError("the recommendation role returns a route")
        if state.actions or state.approval is not None:
            raise ValueError("the recommendation role returns no action and no decision")
        return self


class ProcurementRequest(_RoleMessage):
    """Asset class, recommendation and cited evidence. ``earlier_purchase_part_numbers`` are the parts of earlier
    M6 purchase records, supplied by the caller because a role reads no database (design §9.5)."""

    asset_tag: str = Field(pattern=ASSET_TAG_PATTERN)
    asset_code: AssetCode
    recommendation: Recommendation
    recommendation_hash: Sha256
    evidence: EvidencePack
    earlier_purchase_part_numbers: tuple[PartNumber, ...] = Field(default=(), max_length=1000)

    @model_validator(mode="after")
    def _bound(self) -> ProcurementRequest:
        if self.recommendation_hash != recommendation_hash(self.recommendation):
            raise ValueError("recommendation_hash does not match the recommendation")
        if self.evidence.chunk_ids != {citation.chunk_id for citation in self.recommendation.citations}:
            raise ValueError("evidence must cover exactly the chunks the recommendation cites")
        _unique(self.earlier_purchase_part_numbers, "earlier purchase part numbers")
        return self


class ProcurementResult(_RoleMessage):
    draft: ProcurementDraft
    draft_hash: Sha256

    @model_validator(mode="after")
    def _bound(self) -> ProcurementResult:
        if self.draft_hash != draft_hash(self.draft):
            raise ValueError("draft_hash does not match the procurement draft")
        if (self.draft.run_id, self.draft.record_id, self.draft.attempt) != (self.run_id, self.record_id, self.attempt):
            raise ValueError("the procurement draft belongs to another run, record or attempt")
        return self


class ReviewRequest(_RoleMessage):
    """Event, recommendation, citations and route (in the embedded state), the evidence, the draft and the counters."""

    workflow: EmbeddedWorkflow
    evidence: EvidencePack | None = None
    draft: ProcurementDraft | None = None
    draft_hash: Sha256 | None = None
    revision_count: int = Field(ge=0, le=MAX_REVISIONS)
    handoff_count: int = Field(ge=0, le=MAX_HANDOFFS)

    @model_validator(mode="after")
    def _bound(self) -> ReviewRequest:
        state = _model(self.workflow)
        if state.route is None or state.actions:
            raise ValueError("a review needs a routed state on which no action has been taken")
        _check_evidence(state, self.evidence)
        _check_draft(state, self.draft, self.draft_hash)
        if self.attempt != self.revision_count + 1:
            raise ValueError("the attempt is 1 before a revision and 2 after it")
        return self


# ====================================================================== the team state


class TeamStateDict(TypedDict, total=False):
    """LangGraph channel type. Values are plain JSON; see ``TeamState`` for meaning and rules."""

    team_schema_version: int
    run_id: str
    record_id: str
    workflow: dict[str, Any]
    handoffs: list[dict[str, Any]]
    attempt: int
    revision_count: int
    evidence: dict[str, Any] | None
    procurement_draft: dict[str, Any] | None
    draft_hash: str | None
    reviews: list[dict[str, Any]]
    overlay: dict[str, Any] | None
    draft_stored: dict[str, Any] | None
    purchase_record: dict[str, Any] | None
    team_status: str
    team_errors: list[dict[str, Any]]


class TeamState(_Frozen):
    """One team run. Field meanings: docs/m6_phase0_design.md §11.1."""

    team_schema_version: Literal[1] = TEAM_SCHEMA_VERSION
    run_id: RunId
    record_id: RecordId
    workflow: EmbeddedWorkflow

    handoffs: tuple[Handoff, ...] = Field(default=(), max_length=MAX_HANDOFFS)
    attempt: Attempt = 1
    revision_count: int = Field(default=0, ge=0, le=MAX_REVISIONS)

    evidence: EvidencePack | None = None
    procurement_draft: ProcurementDraft | None = None
    draft_hash: Sha256 | None = None
    reviews: tuple[ReviewVerdict, ...] = Field(default=(), max_length=MAX_REVIEWS)
    overlay: Overlay | None = None

    draft_stored: StoredDraftRef | None = None
    purchase_record: PurchaseRecordRef | None = None

    team_status: RunStatus = RunStatus.RUNNING
    team_errors: tuple[TeamError, ...] = Field(default=(), max_length=MAX_LIST_ITEMS)

    # ---------------------------------------------------------------- derived

    @property
    def workflow_state(self) -> WorkflowState:
        """The embedded M5 state as its validated model."""
        return _model(self.workflow)

    @property
    def final_review(self) -> ReviewVerdict | None:
        """The last verdict when it closes the review (pass or escalate); None while a revision is outstanding."""
        if self.reviews and self.reviews[-1].verdict is not Verdict.REVISE:
            return self.reviews[-1]
        return None

    # ---------------------------------------------------------------- rules

    @model_validator(mode="after")
    def _well_formed(self) -> TeamState:
        workflow = self.workflow_state
        self._check_identity(workflow)
        self._check_handoffs()
        _check_evidence(workflow, self.evidence)
        _check_draft(workflow, self.procurement_draft, self.draft_hash)
        self._check_reviews(workflow)
        self._check_skipped_roles(workflow)
        self._check_overlay(workflow)
        self._check_m5_actions(workflow)
        self._check_stored_draft()
        self._check_purchase_record(workflow)
        self._check_status(workflow)
        return self

    def _check_identity(self, workflow: WorkflowState) -> None:
        if self.run_id != run_id_for(self.record_id):
            raise ValueError("run_id does not belong to record_id")
        if (workflow.run_id, workflow.record_id) != (self.run_id, self.record_id):
            raise ValueError("the embedded workflow state belongs to another run or record")

    def _check_handoffs(self) -> None:
        revisions = _check_handoffs(self.handoffs)
        if self.revision_count != revisions:
            raise ValueError("revision_count must equal the number of revision handoffs")
        if self.attempt != revisions + 1:
            raise ValueError("attempt is 1 before the revision and 2 after it")
        if self.procurement_draft is not None and self.procurement_draft.attempt > self.attempt:
            raise ValueError("the procurement draft is from a later attempt than the run has reached")

    def _check_reviews(self, workflow: WorkflowState) -> None:
        if self.revision_count > sum(review.verdict is Verdict.REVISE for review in self.reviews):
            raise ValueError("a revision handoff needs the revise verdict that requested it")
        if not self.reviews:
            return
        if [review.attempt for review in self.reviews] != list(range(1, len(self.reviews) + 1)):
            raise ValueError("reviews are in order: attempt 1, then attempt 2")
        if len(self.reviews) == 2 and self.reviews[0].verdict is not Verdict.REVISE:
            raise ValueError("a second review only follows a revise verdict")
        if len(self.reviews) > self.attempt:
            raise ValueError("a review of attempt 2 needs the revision handoff")
        if workflow.route is None:
            raise ValueError("a review needs a routed workflow state")
        final = self.final_review
        if final is None:
            return
        if final.recommendation_hash != workflow.recommendation_hash or final.draft_hash != self.draft_hash:
            raise ValueError("the final review is not bound to this recommendation and draft")
        if final.verdict is Verdict.PASS and self.procurement_draft is not None and self.procurement_draft.blocking_notes:
            raise ValueError("a draft with a cannot-evaluate or possible-duplicate note cannot be passed")

    def _check_skipped_roles(self, workflow: WorkflowState) -> None:
        if workflow.route not in _NO_TEAM_ROUTES:
            return
        later = {TeamRole.PROCUREMENT, TeamRole.SAFETY_REVIEWER, HUMAN}
        if self.procurement_draft is not None or self.reviews or self.overlay is not None or any(
                handoff.to_role in later for handoff in self.handoffs):
            raise ValueError(f"route {workflow.route.value} skips procurement and review")

    def _check_overlay(self, workflow: WorkflowState) -> None:
        added = {rule for rule in OverlayRule if rule.value in workflow.risk_reasons}
        if self.overlay is None:
            if added:
                raise ValueError("an M6 overlay reason code needs the overlay record")
            return
        if workflow.route is not Route.HUMAN_APPROVAL:
            raise ValueError("the overlay only ever turns auto_log into human_approval")
        if set(self.overlay.rules) != added:
            raise ValueError("the overlay rules must equal the M6 reason codes of the route")
        final = self.final_review
        if final is None:
            raise ValueError("the overlay runs after the reviewer's final verdict")
        if OverlayRule.REVIEWER_ESCALATION in added and final.verdict is not Verdict.ESCALATE:
            raise ValueError("m6_reviewer_escalation needs an escalate verdict")
        if OverlayRule.PROCUREMENT_REQUIRES_APPROVAL in added and not (
                self.procurement_draft is not None and self.procurement_draft.has_lines):
            raise ValueError("m6_procurement_requires_approval needs a draft with purchase lines")

    def _check_m5_actions(self, workflow: WorkflowState) -> None:
        """No M5 action before the reviewer and the overlay have run (design §8.3, §10.3)."""
        types = {action.action_type for action in workflow.actions}
        if not types or workflow.route in _NO_TEAM_ROUTES:
            return
        final = self.final_review
        has_lines = self.procurement_draft is not None and self.procurement_draft.has_lines
        if final is None:
            raise ValueError("an M5 action needs the reviewer's final verdict first")
        if ActionType.LOG_MINOR_ISSUE in types and (final.verdict is not Verdict.PASS or has_lines):
            raise ValueError("auto-log needs a pass verdict and a draft without purchase lines")
        if workflow.route is Route.AUTO_LOG:
            return
        if ActionType.REQUEST_HUMAN_REVIEW in types and has_lines and self.draft_stored is None:
            raise ValueError("a draft with purchase lines is stored before the review request")

    def _check_stored_draft(self) -> None:
        stored = self.draft_stored
        if stored is None:
            return
        draft, final = self.procurement_draft, self.final_review
        if draft is None or not draft.has_lines:
            raise ValueError("only a draft with purchase lines is stored")
        if final is None:
            raise ValueError("a draft is stored after the reviewer's final verdict")
        if (stored.run_id, stored.draft_hash) != (self.run_id, self.draft_hash):
            raise ValueError("the stored draft is not this run's draft")
        expected = StoredVerdict.PASS if final.verdict is Verdict.PASS else StoredVerdict.ESCALATED
        if stored.verdict is not expected:
            raise ValueError("the stored draft's verdict must be the reviewer's final verdict")

    def _check_purchase_record(self, workflow: WorkflowState) -> None:
        record = self.purchase_record
        if record is None:
            return
        draft, stored = self.procurement_draft, self.draft_stored
        if workflow.approval_status is not ApprovalStatus.APPROVED:
            raise ValueError("a purchase record needs an approved M5 state")
        if draft is None or stored is None or stored.verdict is not StoredVerdict.PASS:
            raise ValueError("a purchase record needs the stored draft that the reviewer passed")
        if (record.run_id, record.record_id, record.recommendation_hash, record.draft_hash) != (
                self.run_id, self.record_id, workflow.recommendation_hash, self.draft_hash):
            raise ValueError("the purchase record is not bound to this run, record, recommendation and draft")
        if (record.kind, record.total_inr, record.required_authorisation) != (
                draft.record_kind, draft.total_inr, draft.required_authorisation):
            raise ValueError("the purchase record does not match the draft")

    def _check_status(self, workflow: WorkflowState) -> None:
        if self.team_status is RunStatus.FAILED:
            if not self.team_errors and workflow.status is not RunStatus.FAILED:
                raise ValueError("a failed team run needs at least one error")
            return
        if workflow.status is RunStatus.FAILED:
            raise ValueError("a failed workflow state makes the team run failed")
        if self.team_status is RunStatus.COMPLETED and workflow.status is not RunStatus.COMPLETED:
            raise ValueError("a completed team run needs a completed workflow state")
        if (self.team_status is RunStatus.AWAITING_APPROVAL) != (workflow.status is RunStatus.AWAITING_APPROVAL):
            raise ValueError("the team run awaits approval exactly when the workflow state does")


# ====================================================================== run input and output


class TeamRunInput(_Frozen):
    """What starts a team run: one raw intake record. Whether it is a valid intake record is decided by M1 intake."""

    raw_record: dict[str, Any]

    @model_validator(mode="after")
    def _usable(self) -> TeamRunInput:
        try:
            initial_state(self.raw_record)
        except StateError as error:
            raise ValueError(str(error)) from None
        return self

    @property
    def record_id(self) -> str:
        return self.raw_record["record_id"]

    @property
    def run_id(self) -> str:
        return run_id_for(self.record_id)


class TeamRunOutput(_Frozen):
    """What a caller is told about a run. Derived from a validated state by ``team_output``; holds no new fact."""

    team_schema_version: Literal[1] = TEAM_SCHEMA_VERSION
    run_id: RunId
    record_id: RecordId
    team_status: RunStatus
    route: Route | None
    risk_reasons: tuple[Code, ...]
    approval_status: ApprovalStatus | None
    outcome: Outcome | None
    recommendation_hash: Sha256 | None
    final_verdict: Verdict | None
    review_reason_codes: tuple[Code, ...]
    overlay_rules: tuple[OverlayRule, ...]
    handoff_count: int = Field(ge=0, le=MAX_HANDOFFS)
    revision_count: int = Field(ge=0, le=MAX_REVISIONS)
    draft_hash: Sha256 | None
    draft_line_count: int = Field(ge=0)
    draft_total_inr: int | None
    record_kind: RecordKind | None
    required_authorisation: RequiredAuthorisation | None
    purchase_record: PurchaseRecordRef | None
    errors: tuple[TeamError, ...]


# ====================================================================== construction and conversion


def validate_team_state(state: Mapping[str, Any] | TeamState) -> TeamState:
    """Validate a team-state dict (or re-validate a model). Raises ``TeamStateError`` with the reasons."""
    if isinstance(state, TeamState):
        state = state.model_dump(mode="json")
    if not isinstance(state, Mapping):
        raise TeamStateError("team state must be a mapping")
    version = state.get("team_schema_version")
    if version != TEAM_SCHEMA_VERSION or isinstance(version, bool):
        raise TeamStateError(
            f"unsupported team state team_schema_version {version!r} (this code reads version {TEAM_SCHEMA_VERSION})")
    try:
        return TeamState.model_validate(dict(state))
    except ValueError as error:  # pydantic.ValidationError is a ValueError
        raise TeamStateError(f"invalid team state: {error}") from None


def to_team_state_dict(state: TeamState) -> TeamStateDict:
    """The plain-JSON dict stored in checkpoints (every field present; no shared mutable objects)."""
    return json.loads(canonical_json(state.model_dump(mode="json")))


def initial_team_state(raw_record: Mapping[str, Any]) -> TeamStateDict:
    """A new team run for one intake record: an initial M5 state and nothing else."""
    try:
        workflow = initial_state(raw_record)
    except StateError as error:
        raise TeamStateError(str(error)) from None
    try:
        state = TeamState(run_id=workflow["run_id"], record_id=workflow["record_id"], workflow=workflow)
    except ValueError as error:
        raise TeamStateError(f"invalid team state: {error}") from None
    return to_team_state_dict(state)


def team_output(state: Mapping[str, Any] | TeamState) -> TeamRunOutput:
    """Summarise a validated team state for a caller."""
    team = validate_team_state(state)
    workflow, draft, final = team.workflow_state, team.procurement_draft, team.final_review
    errors = team.team_errors + tuple(
        TeamError(step=error.node, kind=error.kind, detail=error.detail) for error in workflow.errors)
    return TeamRunOutput(
        run_id=team.run_id, record_id=team.record_id, team_status=team.team_status, route=workflow.route,
        risk_reasons=workflow.risk_reasons, approval_status=workflow.approval_status, outcome=workflow.outcome,
        recommendation_hash=workflow.recommendation_hash,
        final_verdict=final.verdict if final else None, review_reason_codes=final.reason_codes if final else (),
        overlay_rules=team.overlay.rules if team.overlay else (),
        handoff_count=len(team.handoffs), revision_count=team.revision_count, draft_hash=team.draft_hash,
        draft_line_count=len(draft.lines) if draft else 0, draft_total_inr=draft.total_inr if draft else None,
        record_kind=draft.record_kind if draft else None,
        required_authorisation=draft.required_authorisation if draft else None,
        purchase_record=team.purchase_record, errors=errors[:MAX_LIST_ITEMS])
