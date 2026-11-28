"""PlantGuard M6 specialist roles built directly on M5: Log Intake and Maintenance Recommendation, plus what the five
roles share (design: docs/m6_phase0_design.md §5, §6; decisions M6-D1, D5, D18).

Every role is a class with ``run(request) -> result`` over the frozen typed models of ``schemas/team.py``. A role is
deterministic for a given request and stand-in model, never calls another role, opens no file or database of its own
and takes no action. The two roles here add no rule: they call the unchanged, public M5 node functions on the embedded
M5 state and wrap the result.

- **Log Intake** — M1 ``IntakeAgent`` through M5 ``intake_node``, then the asset register, sensor summary and plant
  history through M5 ``context_node``.
- **Maintenance Recommendation** — the recommendation record formed by M5 ``recommend_node`` (already in the state
  when the Manual RAG role has run) and the route from M5 ``risk_route_node`` (the approved decision table).

Also here: ``part_numbers_in`` (how part numbers are found in text) and ``record_handoff`` (the only way a handoff is
appended to a team state; bounds and transitions are enforced by the P2 contract).
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol

from capstone.schemas.team import (
    HUMAN,
    PERMITTED_TRANSITIONS,
    HandoffPurpose,
    LogIntakeRequest,
    LogIntakeResult,
    RecommendationRequest,
    RecommendationResult,
    TeamRole,
    TeamStateDict,
    TeamStateError,
    to_team_state_dict,
    validate_team_state,
)
from capstone.workflows.nodes import WorkflowDeps, context_node, intake_node, merge, recommend_node, risk_route_node

# A part number as it is written in the plant documents and the inventory: VPW-P- and five digits, on its own.
_PART_NUMBER = re.compile(r"(?<![A-Za-z0-9-])VPW-P-\d{5}(?![A-Za-z0-9-])")


class Role(Protocol):
    """The common contract of the five specialist roles."""

    name: TeamRole

    def run(self, request: Any) -> Any: ...


def expect(request: Any, model: type) -> Any:
    """A role only accepts its own typed request. Anything else is a programming error, refused before any work."""
    if type(request) is not model and not isinstance(request, model):
        raise TypeError(f"expected a {model.__name__}, got {type(request).__name__}")
    return request


def part_numbers_in(texts: Iterable[str]) -> tuple[str, ...]:
    """Part numbers in their standard written form, in order of first appearance, each once. Nothing is inferred:
    a description without a part number names no part."""
    found: dict[str, None] = {}
    for text in texts:
        for match in _PART_NUMBER.finditer(text):
            found.setdefault(match.group(0))
    return tuple(found)


# ====================================================================== Log Intake


class LogIntakeRole:
    """Raw record in; intake status, typed event, asset, quality flags, sensor summary and plant history out."""

    name = TeamRole.LOG_INTAKE

    def __init__(self, deps: WorkflowDeps) -> None:
        self._deps = deps

    def run(self, request: LogIntakeRequest) -> LogIntakeResult:
        from capstone.schemas.state import initial_state

        request = expect(request, LogIntakeRequest)
        state = initial_state(request.raw_record)
        state = merge(state, intake_node(state, self._deps))  # M1 intake, unchanged
        state = merge(state, context_node(state, self._deps))  # M2 register and sensor tool, M3 plant history: read-only
        return LogIntakeResult(run_id=request.run_id, record_id=request.record_id, workflow=state)


# ====================================================================== Maintenance Recommendation


class ManualRagNotRun(RuntimeError):
    """The recommendation step was asked to retrieve evidence. Only the Manual RAG role does that."""


class _NoRetrieval:
    """Stands in for the M4 retriever, reranker and model inside this role: they must never be used here."""

    name = "not-available-in-the-recommendation-role"

    def __getattr__(self, item: str) -> Any:
        raise ManualRagNotRun("the Manual RAG role has not produced an answer for this run")


class MaintenanceRecommendationRole:
    """State and evidence in; recommendation, hash, route and reason codes out (in the embedded M5 state).

    ``recommend_node`` is M5's own code for forming the recommendation record. When the Manual RAG role has run, the
    record is already in the state and the node changes nothing. If it has not run, this role does **not** call the
    M4 pipeline a second time behind the Manual RAG role's back: the node is given dependencies without a retriever
    or a model, records ``recommendation_failed`` and the decision table sends the run to a human.
    """

    name = TeamRole.MAINTENANCE_RECOMMENDATION

    def __init__(self, deps: WorkflowDeps) -> None:
        self._deps = deps
        unavailable = _NoRetrieval()
        self._no_model = dataclasses.replace(deps, retriever=unavailable, reranker=unavailable, answer_model=unavailable)

    def run(self, request: RecommendationRequest) -> RecommendationResult:
        request = expect(request, RecommendationRequest)
        state: Mapping[str, Any] = request.workflow
        state = merge(state, recommend_node(state, self._no_model))  # M5, unchanged; a no-op after the Manual RAG role
        state = merge(state, risk_route_node(state, self._deps))  # M5 decision table, unchanged
        return RecommendationResult(run_id=request.run_id, record_id=request.record_id, attempt=request.attempt,
                                    workflow=state)


# ====================================================================== handoffs


def record_handoff(state: Mapping[str, Any], from_role: TeamRole | str, to_role: TeamRole | str,
                   reason_codes: Sequence[str] = ()) -> TeamStateDict:
    """Append one handoff to a team state and return the new, validated state.

    Sequence number, purpose and attempt are derived, never supplied. A transition that is not one of the seven
    permitted ones, a ninth handoff, a second revision or a broken chain raises ``TeamStateError`` and the given state
    is left unchanged. A revision handoff moves the run to attempt 2.
    """
    team = validate_team_state(state)
    source = getattr(from_role, "value", from_role)
    target = getattr(to_role, "value", to_role)
    purpose = PERMITTED_TRANSITIONS.get((source, target))
    if purpose is None:
        raise TeamStateError(f"handoff {source} -> {target} is not a permitted transition")
    if target != HUMAN and target not in {role.value for role in TeamRole}:  # defensive: the table has no such row
        raise TeamStateError(f"unknown handoff target {target}")
    revision = purpose is HandoffPurpose.REVISION
    handoff = {"seq": len(team.handoffs) + 1, "from_role": source, "to_role": target, "purpose": purpose.value,
               "reason_codes": list(reason_codes), "attempt": team.attempt}
    plain = to_team_state_dict(team)
    plain["handoffs"] = [*plain["handoffs"], handoff]
    if revision:
        plain["revision_count"] = team.revision_count + 1
        plain["attempt"] = team.attempt + 1
    return to_team_state_dict(validate_team_state(plain))
