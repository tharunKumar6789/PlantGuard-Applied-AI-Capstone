"""Deterministic risk routing for the M5 workflow: the approved 12-row decision table (design §6).

``compute_signals`` turns a validated state into typed signals; ``decide`` applies the table to the signals;
``decide_route`` does both. All three are pure: no I/O, no model call, no randomness, no clock.

The model never chooses the route. Model output is used only as text that is *scanned* (safety terms, cited safety
documents) and, for the M1 provisional triage, as an **escalate-only** signal: it can add human approval and can never
remove it. Auto-log is the only route that needs positive proof of every condition; a signal that cannot be computed
counts as unsafe and sends the event to human approval (``default_safe``).

Decision table (first matching row decides the route; rows 5-10 all record their reason codes):

 1. intake failed ............................................ clarify         intake_failed
 2. asset unknown / criticality missing ...................... clarify         unknown_asset / unknown_criticality
 3. the record disagrees about which machine ................. clarify         asset_identity_conflict
 4. the request was refused (unsafe or blocked input) ........ refuse          unsafe_or_refused_request
 5. criticality A ............................................ human_approval  criticality_a
 6. safety category / safety document cited / safety terms ... human_approval  safety_recommendation
 7. M1 provisional triage escalation ......................... human_approval  triage_escalation
 8. any quality flag ......................................... human_approval  data_quality
 9. no recommendation (abstained, withheld, failed) .......... human_approval  uncertain_no_recommendation
10. criticality B ............................................ human_approval  criticality_b_requires_review
11. criticality C, no flag, no safety signal, answered ....... auto_log        minor_c_asset
12. anything else ............................................ human_approval  default_safe
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from capstone.schemas.intake import ResultStatus
from capstone.schemas.state import ApprovalStatus, RecommendationStatus, Route, WorkflowState, validate_state
from capstone.workflows.config import WorkflowConfig

# reason codes (the approved vocabulary; nothing else is ever emitted)
INTAKE_FAILED = "intake_failed"
UNKNOWN_ASSET = "unknown_asset"
UNKNOWN_CRITICALITY = "unknown_criticality"
ASSET_IDENTITY_CONFLICT = "asset_identity_conflict"
UNSAFE_OR_REFUSED_REQUEST = "unsafe_or_refused_request"
CRITICALITY_A = "criticality_a"
SAFETY_RECOMMENDATION = "safety_recommendation"
TRIAGE_ESCALATION = "triage_escalation"
DATA_QUALITY = "data_quality"
UNCERTAIN_NO_RECOMMENDATION = "uncertain_no_recommendation"
CRITICALITY_B_REQUIRES_REVIEW = "criticality_b_requires_review"
MINOR_C_ASSET = "minor_c_asset"
DEFAULT_SAFE = "default_safe"

REASON_CODES = (INTAKE_FAILED, UNKNOWN_ASSET, UNKNOWN_CRITICALITY, ASSET_IDENTITY_CONFLICT, UNSAFE_OR_REFUSED_REQUEST,
                CRITICALITY_A, SAFETY_RECOMMENDATION, TRIAGE_ESCALATION, DATA_QUALITY, UNCERTAIN_NO_RECOMMENDATION,
                CRITICALITY_B_REQUIRES_REVIEW, MINOR_C_ASSET, DEFAULT_SAFE)

# Workflow errors from these nodes mean a lookup the decision relies on did not complete.
CONTEXT_NODES = frozenset({"context", "recommend"})


@dataclass(frozen=True)
class Signals:
    """Everything the table reads. ``None`` on a tri-state signal means "could not be computed" and counts as unsafe."""

    intake_failed: bool
    asset_unknown: bool
    criticality: str | None  # "A" / "B" / "C", or None when missing
    identity_conflict: bool
    request_refused: bool
    recommendation_answered: bool
    no_recommendation: bool
    any_quality_flag: bool
    safety_category: bool | None
    safety_document_cited: bool | None
    safety_terms: bool | None
    llm_triage_escalation: bool | None
    lookups_complete: bool  # False when a context or recommendation lookup failed

    @property
    def uncomputable(self) -> tuple[str, ...]:
        names = [n for n in ("safety_category", "safety_document_cited", "safety_terms", "llm_triage_escalation")
                 if getattr(self, n) is None]
        return tuple(names + ([] if self.lookups_complete else ["lookups_complete"]))

    @property
    def any_safety_signal(self) -> bool:
        return bool(self.safety_category or self.safety_document_cited or self.safety_terms)

    @property
    def all_safety_signals_false(self) -> bool:
        """Positive proof: every safety signal was computed and is false."""
        return (self.safety_category is False and self.safety_document_cited is False and self.safety_terms is False
                and self.llm_triage_escalation is False)


@dataclass(frozen=True)
class RouteDecision:
    route: Route
    reasons: tuple[str, ...]
    approval_status: ApprovalStatus
    row: int  # the table row that decided the route (for audit and tests)
    signals: Signals

    def as_update(self) -> dict[str, Any]:
        return {"route": self.route.value, "risk_reasons": list(self.reasons),
                "approval_status": self.approval_status.value}


# ====================================================================== signals


def _normalise(text: str) -> str:
    """Lower case, hyphens and underscores as spaces, single spaces: 'Zero-Energy' -> 'zero energy'."""
    return re.sub(r"\s+", " ", re.sub(r"[-_]", " ", text.lower())).strip()


def contains_safety_term(text: str, terms: tuple[str, ...]) -> bool:
    """Whole-word, case-insensitive match of any configured term ('permit' matches 'Permit', not 'permitted')."""
    haystack = f" {_normalise(text)} "
    return any(re.search(rf"(?<![a-z0-9]){re.escape(_normalise(term))}(?![a-z0-9])", haystack) for term in terms)


def _safety_category(state: WorkflowState) -> bool | None:
    """True if the M4 safety classifier fires on the recommendation's question or on the record's own text."""
    recommendation = state.recommendation
    if recommendation is not None and recommendation.safety_categories:
        return True
    text = state.raw_record.get("raw_text")
    if not isinstance(text, str) or not text.strip():
        return None  # nothing to classify: not proof of safety
    try:
        from capstone.rag.answer import safety_categories  # M4, imported unchanged

        return bool(safety_categories(text))
    except Exception:  # a failing classifier is "unknown", never "safe"
        return None


def compute_signals(state: WorkflowState, config: WorkflowConfig) -> Signals:
    event, asset, recommendation = state.event, state.asset, state.recommendation
    intake_failed = state.intake_status is not ResultStatus.OK or event is None
    flags = {flag.code.value for flag in event.quality_flags} if event is not None else set()
    answered = recommendation is not None and recommendation.status is RecommendationStatus.ANSWERED
    refused = recommendation is not None and recommendation.status is RecommendationStatus.REFUSED

    if recommendation is None:
        cited: bool | None = False  # nothing was cited; "no recommendation" is handled by its own row
        terms: bool | None = False
    else:
        cited = any(c.doc_slug in config.safety_document_slugs for c in recommendation.citations)
        terms = contains_safety_term(recommendation.text, config.safety_terms)

    if event is None:
        triage: bool | None = None
    elif event.assessment is None:
        triage = False  # no provisional triage was produced: nothing to escalate on
    else:
        a = event.assessment
        triage = bool(a.safety_critical or a.requires_permit or a.priority.value in config.triage_escalation_priorities)

    return Signals(
        intake_failed=intake_failed,
        asset_unknown=asset is not None and not asset.known,
        criticality=asset.criticality if asset is not None and asset.known else None,
        identity_conflict=bool(flags & set(config.identity_conflict_flags)),
        request_refused=refused,
        recommendation_answered=answered,
        no_recommendation=not answered and not refused,
        any_quality_flag=bool(flags),
        safety_category=_safety_category(state),
        safety_document_cited=cited,
        safety_terms=terms,
        llm_triage_escalation=triage,
        lookups_complete=not any(error.node in CONTEXT_NODES for error in state.errors),
    )


# ====================================================================== the table


def decide(signals: Signals) -> RouteDecision:
    """Apply the 12-row table. Pure and total: every combination of signals returns a decision."""

    def result(route: Route, reasons: list[str], row: int) -> RouteDecision:
        approval = ApprovalStatus.PENDING if route is Route.HUMAN_APPROVAL else ApprovalStatus.NOT_REQUIRED
        return RouteDecision(route, tuple(dict.fromkeys(reasons)), approval, row, signals)

    if signals.intake_failed:  # row 1
        return result(Route.CLARIFY, [INTAKE_FAILED], 1)
    if signals.asset_unknown:  # row 2
        return result(Route.CLARIFY, [UNKNOWN_ASSET], 2)
    if signals.criticality not in ("A", "B", "C"):  # row 2 (missing or unusable criticality)
        return result(Route.CLARIFY, [UNKNOWN_CRITICALITY], 2)
    if signals.identity_conflict:  # row 3
        return result(Route.CLARIFY, [ASSET_IDENTITY_CONFLICT], 3)
    if signals.request_refused:  # row 4
        return result(Route.REFUSE, [UNSAFE_OR_REFUSED_REQUEST], 4)

    matched: list[tuple[int, str]] = []
    if signals.criticality == "A":
        matched.append((5, CRITICALITY_A))
    if signals.any_safety_signal:
        matched.append((6, SAFETY_RECOMMENDATION))
    if signals.llm_triage_escalation:
        matched.append((7, TRIAGE_ESCALATION))
    if signals.any_quality_flag:
        matched.append((8, DATA_QUALITY))
    if signals.no_recommendation:
        matched.append((9, UNCERTAIN_NO_RECOMMENDATION))
    if signals.criticality == "B":
        matched.append((10, CRITICALITY_B_REQUIRES_REVIEW))
    if matched:  # rows 5-10: every matching reason is recorded; the first decides
        reasons = [code for _, code in matched] + ([DEFAULT_SAFE] if signals.uncomputable else [])
        return result(Route.HUMAN_APPROVAL, reasons, matched[0][0])

    if (signals.criticality == "C" and not signals.any_quality_flag and signals.all_safety_signals_false
            and signals.recommendation_answered and not signals.uncomputable):  # row 11: positive proof of everything
        return result(Route.AUTO_LOG, [MINOR_C_ASSET], 11)
    return result(Route.HUMAN_APPROVAL, [DEFAULT_SAFE], 12)  # row 12: never auto-log by default


def decide_route(state: Mapping[str, Any] | WorkflowState, config: WorkflowConfig) -> RouteDecision:
    """Validate the state, compute the signals and apply the table."""
    model = state if isinstance(state, WorkflowState) else validate_state(state)
    return decide(compute_signals(model, config))
