"""PlantGuard M6 Safety Reviewer role: deterministic checks, one of three verdicts (design:
docs/m6_phase0_design.md §8.1, §8.2; decisions M6-D6, D18, D23).

The reviewer can say ``pass`` (no objection), ``revise`` (one named role redoes its work, once per run) or
``escalate`` (a human must decide). It cannot approve anything: there is no such verdict, it writes nothing, and a
``pass`` is not an approval. It reports what it finds and changes nothing: it never edits the recommendation, repairs
a draft, adds a citation or fills in a value.

It does not take the draft's word for it. Every purchase line and every "in stock" entry is checked against a
**fresh** read-only lookup of the part (stock and existing orders), and the quantity is recomputed here from those
looked-up fields with the reviewer's own copy of the formula. A lookup that fails is an escalation, never "fine".

Checks and what they lead to (one reason code each):

    evidence missing, a citation that cannot be verified, a citation mark outside the citation list .. revise -> Maintenance Recommendation
    a cited manual of another machine class .......................................................... revise -> Maintenance Recommendation
    any M1 quality flag (impossible or contradictory readings) ....................................... escalate
    safety wording, a safety category or a cited safety procedure ..................................... escalate
    no draft, or a draft of another attempt ........................................................... escalate
    a note "cannot evaluate" or "possible duplicate" in the draft ..................................... escalate
    a drafted part the evidence does not name; a named part the draft does not account for ............ revise -> Procurement
    any disagreement between the draft and the fresh lookup: a line that differs from the inventory
    record, a wrong price, quantity or stock status, a part of another machine class ................... escalate
    a stock or order lookup that cannot be verified now ............................................... escalate
    an existing order for a drafted part .............................................................. escalate
    a revision that is no longer possible (already used, or not enough handoffs left) ................. escalate

A draft that disagrees with the fresh lookup is never sent back to be regenerated: a human sees it as it is (owner
decision of 2026-11-25; stricter than the first proposal in design §8.2, which allowed one revision).

A total above the order threshold is not an objection: the contract already makes such a draft a requisition.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from capstone.agents.team_roles import expect, part_numbers_in
from capstone.schemas.erp import ErpIssueCode, inventory_finding, purchase_order_finding
from capstone.schemas.state import RecommendationStatus, WorkflowState, validate_state
from capstone.schemas.team import (
    MAX_HANDOFFS,
    MAX_REVISIONS,
    EvidencePack,
    NoteKind,
    ProcurementDraft,
    ReviewRequest,
    ReviewVerdict,
    TeamRole,
    Verdict,
)
from capstone.tools.erp_lookups import ErpLookups
from capstone.workflows.config import WorkflowConfig
from capstone.workflows.routing import contains_safety_term

DUPLICATE_WINDOW_DAYS = 30
ESCALATE = "escalate"

# reason codes
EVIDENCE_MISSING = "evidence_missing"
CITATION_UNVERIFIED = "citation_unverified"
CITATION_MARK_NOT_LISTED = "citation_mark_not_listed"
OTHER_ASSET_MANUAL_CITED = "other_asset_manual_cited"
DATA_QUALITY_FLAG = "data_quality_flag"
SAFETY_WORDING = "safety_wording"
DRAFT_MISSING = "procurement_draft_missing"
DRAFT_STALE = "procurement_draft_stale"
PROCUREMENT_DATA_UNUSABLE = "procurement_data_unusable"
POSSIBLE_DUPLICATE = "possible_duplicate_procurement"
PART_NOT_IN_EVIDENCE = "part_not_in_evidence"
PART_NOT_ASSESSED = "part_not_assessed"
STOCK_LOOKUP_UNVERIFIED = "stock_lookup_unverified"
ORDER_LOOKUP_UNVERIFIED = "order_lookup_unverified"
PART_FOR_OTHER_ASSET_CLASS = "part_for_other_asset_class"
LINE_DIFFERS_FROM_INVENTORY = "line_differs_from_inventory"
PRICE_MISMATCH = "price_mismatch"
QUANTITY_MISMATCH = "quantity_mismatch"
STOCK_STATUS_MISMATCH = "stock_status_mismatch"
REVISION_LIMIT_REACHED = "revision_limit_reached"
HANDOFF_LIMIT_REACHED = "handoff_limit_reached"

# Handoffs a revision still needs after this review: reviewer -> role, back to the reviewer, and one more to reach a
# human if the second review objects (design §6: worst case 8).
_HANDOFFS_NEEDED = {TeamRole.MAINTENANCE_RECOMMENDATION: 4, TeamRole.PROCUREMENT: 3}
_CITATION_MARK = re.compile(r"\[([a-z0-9-]+#s\d+-\d{2,})\]")


@dataclass(frozen=True)
class Finding:
    """One objection: its reason code and what it calls for (``escalate`` or the role that must redo its work)."""

    code: str
    action: TeamRole | str


def expected_quantity(on_hand: int, reorder_point: int, min_order_quantity: int) -> int | None:
    """The reviewer's own statement of the quantity rule (design §9.3), kept apart from the Procurement role's on
    purpose: a line is needed only at or below the reorder point; the order brings stock to one above it, and is
    never smaller than the supplier's minimum order quantity."""
    if on_hand > reorder_point:
        return None
    shortfall = reorder_point - on_hand + 1
    return shortfall if shortfall >= min_order_quantity else min_order_quantity


class SafetyReviewer:
    """Event, recommendation, citations and route (in the embedded state), evidence, draft and counters in; a
    ``ReviewVerdict`` out."""

    name = TeamRole.SAFETY_REVIEWER

    def __init__(self, config: WorkflowConfig, lookups: ErpLookups) -> None:
        if not isinstance(config, WorkflowConfig):
            raise TypeError("the Safety Reviewer needs the workflow configuration (safety terms and documents)")
        if not all(callable(getattr(lookups, name, None)) for name in ("find_spare_parts", "get_open_purchase_orders")):
            raise TypeError("the Safety Reviewer needs the two read-only ERP lookups")
        self._config = config
        self._lookups = lookups

    def _call(self, name: str, arguments: Mapping[str, Any]) -> Any:
        try:
            return getattr(self._lookups, name)(arguments)
        except Exception:  # a lookup that raises is "no response": an escalation, never an assumption
            return None

    # ---------------------------------------------------------------- checks

    def _recommendation(self, state: WorkflowState, evidence: EvidencePack | None) -> list[Finding]:
        findings: list[Finding] = []
        recommendation, redo = state.recommendation, TeamRole.MAINTENANCE_RECOMMENDATION
        if state.quality_flags:
            findings.append(Finding(DATA_QUALITY_FLAG, ESCALATE))
        if recommendation is None:
            return findings
        if evidence is None:
            findings.append(Finding(EVIDENCE_MISSING, redo))
            evidence = EvidencePack()
        if evidence.unresolved_chunk_ids:
            findings.append(Finding(CITATION_UNVERIFIED, redo))
        cited = {citation.chunk_id for citation in recommendation.citations}
        if recommendation.status is RecommendationStatus.ANSWERED and not set(
                _CITATION_MARK.findall(recommendation.text)) <= cited:
            findings.append(Finding(CITATION_MARK_NOT_LISTED, redo))
        asset_class = state.asset.asset_code if state.asset is not None else None
        if any(item.asset_code is not None and item.asset_code != asset_class for item in evidence.items):
            findings.append(Finding(OTHER_ASSET_MANUAL_CITED, redo))
        texts = [recommendation.text, *(item.text for item in evidence.items)]
        if (recommendation.safety_categories
                or any(citation.doc_slug in self._config.safety_document_slugs for citation in recommendation.citations)
                or any(contains_safety_term(text, self._config.safety_terms) for text in texts)):
            findings.append(Finding(SAFETY_WORDING, ESCALATE))
        return findings

    def _draft(self, state: WorkflowState, evidence: EvidencePack | None, draft: ProcurementDraft | None,
               attempt: int) -> list[Finding]:
        redo = TeamRole.PROCUREMENT
        if draft is None:
            return [Finding(DRAFT_MISSING, ESCALATE)]
        findings: list[Finding] = []
        if draft.attempt != attempt:
            findings.append(Finding(DRAFT_STALE, ESCALATE))
        kinds = {note.kind for note in draft.notes}
        if NoteKind.CANNOT_EVALUATE in kinds:
            findings.append(Finding(PROCUREMENT_DATA_UNUSABLE, ESCALATE))
        if NoteKind.POSSIBLE_DUPLICATE in kinds:
            findings.append(Finding(POSSIBLE_DUPLICATE, ESCALATE))

        recommendation = state.recommendation
        answered = recommendation is not None and recommendation.status is RecommendationStatus.ANSWERED
        texts = [recommendation.text, *(item.text for item in (evidence.items if evidence else ()))] if answered else []
        named = set(part_numbers_in(texts))
        drafted = {line.part_number for line in draft.lines} | {part.part_number for part in draft.in_stock}
        noted = {note.part_number for note in draft.notes if note.part_number is not None}
        if not (drafted | noted) <= named:
            findings.append(Finding(PART_NOT_IN_EVIDENCE, redo))
        too_many = any(note.code == "too_many_parts" for note in draft.notes)
        if not named <= (drafted | noted) and not too_many:
            findings.append(Finding(PART_NOT_ASSESSED, redo))

        asset_class = draft.asset_code.value
        for line in draft.lines:
            stock = inventory_finding(line.part_number, self._call("find_spare_parts", {"part_number": line.part_number}),
                                      asset_code=asset_class)
            if not stock.verified:
                other_class = [issue.code for issue in stock.issues] == [ErpIssueCode.ASSET_CLASS_MISMATCH]
                findings.append(Finding(PART_FOR_OTHER_ASSET_CLASS if other_class else STOCK_LOOKUP_UNVERIFIED, ESCALATE))
                continue
            part = stock.part
            if line.unit_cost_inr != part.unit_cost_inr:
                findings.append(Finding(PRICE_MISMATCH, ESCALATE))
            if (line.description, line.supplier_id, line.supplier_tier, line.lead_time_days, line.on_hand,
                    line.reorder_point, line.min_order_quantity) != (
                    part.description, part.supplier_id, part.supplier_tier, part.lead_time_days, part.on_hand,
                    part.reorder_point, part.min_order_quantity):
                findings.append(Finding(LINE_DIFFERS_FROM_INVENTORY, ESCALATE))
            if line.quantity != expected_quantity(part.on_hand, part.reorder_point, part.min_order_quantity):
                findings.append(Finding(QUANTITY_MISMATCH, ESCALATE))
            orders = purchase_order_finding(line.part_number, self._call(
                "get_open_purchase_orders", {"part_number": line.part_number, "raised_within_days": DUPLICATE_WINDOW_DAYS}))
            if not orders.complete:
                findings.append(Finding(ORDER_LOOKUP_UNVERIFIED, ESCALATE))
            elif orders.orders:
                findings.append(Finding(POSSIBLE_DUPLICATE, ESCALATE))
        for entry in draft.in_stock:
            stock = inventory_finding(entry.part_number, self._call("find_spare_parts", {"part_number": entry.part_number}),
                                      asset_code=asset_class)
            if not stock.verified:
                findings.append(Finding(STOCK_LOOKUP_UNVERIFIED, ESCALATE))
            elif (entry.on_hand, entry.reorder_point) != (stock.part.on_hand, stock.part.reorder_point) or (
                    stock.part.on_hand <= stock.part.reorder_point):
                findings.append(Finding(STOCK_STATUS_MISMATCH, ESCALATE))
        return findings

    # ---------------------------------------------------------------- the verdict

    def findings(self, request: ReviewRequest) -> tuple[Finding, ...]:
        """Every objection, in check order, each reason code once."""
        request = expect(request, ReviewRequest)
        state = validate_state(request.workflow)
        found = self._recommendation(state, request.evidence) + self._draft(state, request.evidence, request.draft,
                                                                            request.attempt)
        unique: dict[str, Finding] = {}
        for finding in found:
            current = unique.get(finding.code)
            if current is None or (finding.action == ESCALATE and current.action != ESCALATE):
                unique[finding.code] = finding
        return tuple(unique.values())

    def run(self, request: ReviewRequest) -> ReviewVerdict:
        findings = self.findings(request)
        bound = {"attempt": request.attempt, "recommendation_hash": request.workflow["recommendation_hash"],
                 "draft_hash": request.draft_hash}
        if not findings:
            return ReviewVerdict(verdict=Verdict.PASS, **bound)
        codes = [finding.code for finding in findings]
        if any(finding.action == ESCALATE for finding in findings):
            return ReviewVerdict(verdict=Verdict.ESCALATE, reason_codes=tuple(codes), **bound)
        # Only "redo" objections. The earliest role in the chain goes first: its result feeds the later one.
        role = (TeamRole.MAINTENANCE_RECOMMENDATION
                if any(finding.action is TeamRole.MAINTENANCE_RECOMMENDATION for finding in findings)
                else TeamRole.PROCUREMENT)
        if request.attempt != 1 or request.revision_count >= MAX_REVISIONS:
            return ReviewVerdict(verdict=Verdict.ESCALATE, reason_codes=(*codes, REVISION_LIMIT_REACHED), **bound)
        if request.handoff_count + _HANDOFFS_NEEDED[role] > MAX_HANDOFFS:
            return ReviewVerdict(verdict=Verdict.ESCALATE, reason_codes=(*codes, HANDOFF_LIMIT_REACHED), **bound)
        return ReviewVerdict(verdict=Verdict.REVISE, reason_codes=tuple(codes), revise_role=role, **bound)
