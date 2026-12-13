"""M5 workflow node functions as plain Python (design §5). No LangGraph import, no checkpoint, no action, no approval.

Each node takes the current graph state (a ``WorkflowStateDict``) and its dependencies and returns a PARTIAL update
(only the fields it sets). ``merge`` applies an update and validates the result. Nodes never raise for bad data, a
failing lookup or a failing model: they record a ``WorkflowError`` (node, kind, short redacted detail) and leave the
decision to the routing table, where anything unknown or incomplete can only lead to clarification or human approval.

A node whose result is already in the state returns ``{}``: re-running it after a crash costs nothing and cannot
change a decision. No node writes anything outside the returned update: no memory record, no review request, no log
entry (idempotent actions are phase P4; graph wiring is P5).

Reused unchanged: M1 ``IntakeAgent.process``; M2 ``MockApiRepository`` and ``ToolRegistry`` (``get_sensor_history``);
M3 plant history through a read-only connection; M4 ``answer_question``.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from capstone.guardrails.redaction import redact
from capstone.schemas.intake import IntakeResult, ResultStatus
from capstone.schemas.state import (
    MAX_DETAIL_CHARS,
    MAX_LIST_ITEMS,
    AssetInfo,
    Recommendation,
    RecommendationStatus,
    WorkflowState,
    WorkflowStateDict,
    recommendation_hash,
    apply_update,
    to_graph_state,
    validate_state,
)
from capstone.workflows.config import WorkflowConfig
from capstone.workflows.history import HistoryUnavailable, PlantHistoryReader
from capstone.workflows.routing import RouteDecision, decide_route

SENSOR_TOOL = "get_sensor_history"
QUESTION_TAIL = "What are the probable causes and the recommended corrective actions for this equipment?"
_CODE = re.compile(r"[^a-z0-9_]+")


class IntakeProcessor(Protocol):
    def process(self, raw: Mapping[str, Any]) -> IntakeResult: ...


@dataclass(frozen=True)
class WorkflowDeps:
    """Everything the nodes call. Built once by the caller; tests inject fakes for the model-backed parts."""

    config: WorkflowConfig
    intake_agent: IntakeProcessor  # M1
    repository: Any  # M2 MockApiRepository (read-only tables)
    tools: Any  # M2 ToolRegistry
    history: PlantHistoryReader  # M3, read-only
    retriever: Any  # M4 HybridRetriever
    reranker: Any  # M4 Reranker
    answer_model: Any  # M4 AnswerModel
    answer_config: Any = None  # M4 AnswerConfig (None = M4 defaults)
    answer_prompt: Any = None  # M4 RagPrompt (None = loaded by M4)


# ====================================================================== helpers


def merge(state: Mapping[str, Any], update: Mapping[str, Any]) -> WorkflowStateDict:
    """Apply a node's update as the graph's channels do (reducers for ``actions`` and ``errors``) and validate the
    whole state (raises ``StateError`` for a contradictory result)."""
    return to_graph_state(validate_state(apply_update(state, update)))


def _code(value: Any, default: str = "unknown") -> str:
    """A reason/issue code in the state's vocabulary shape: 'model_error:TimeoutError' -> 'model_error_timeouterror'."""
    text = _CODE.sub("_", str(value).lower()).strip("_")[:64]
    return text if text and text[0].isalpha() else default


def _detail(value: Any) -> str | None:
    text = re.sub(r"\s+", " ", redact(str(value))).strip()[:MAX_DETAIL_CHARS]
    return text or None


def _entry(node: str, kind: str, detail: Any = None) -> dict[str, Any]:
    """One error entry: where and what kind, plus a short redacted detail (never secrets or raw provider text)."""
    return {"node": node, "kind": _code(kind), "detail": _detail(detail) if detail is not None else None}


def _error(state: WorkflowState, node: str, kind: str, detail: Any = None, *more: dict[str, Any]) -> list[dict[str, Any]]:
    """The new error entries of this node (the ``errors`` reducer appends them to the state's errors)."""
    return [_entry(node, kind, detail), *more][-MAX_LIST_ITEMS:]


def _usage(state: WorkflowState, *, calls: int = 0, prompt: int | None = 0, completion: int | None = 0,
           cost: float | None = None) -> dict[str, Any]:
    usage = state.usage
    total_cost = usage.cost_usd
    if cost is not None:
        total_cost = (total_cost or 0.0) + max(0.0, float(cost))
    return {"model_calls": usage.model_calls + max(0, int(calls)),
            "prompt_tokens": usage.prompt_tokens + max(0, int(prompt or 0)),
            "completion_tokens": usage.completion_tokens + max(0, int(completion or 0)), "cost_usd": total_cost}


# ====================================================================== 1. intake (M1)


def intake_node(state: Mapping[str, Any], deps: WorkflowDeps) -> dict[str, Any]:
    """Validate the incoming record with M1 intake. A record M1 rejects, or an M1 failure, becomes a failed intake
    (clarify route). The M1 provisional triage, when present, is kept inside the event and is escalate-only."""
    current = validate_state(state)
    if current.intake_status is not None:
        return {}
    try:
        result = deps.intake_agent.process(copy.deepcopy(current.raw_record))
    except Exception as error:  # M1 never raises for bad input; a provider or code failure still must not escape
        return {"intake_status": ResultStatus.FAILED.value, "event": None,
                "intake_errors": [f"intake could not be completed ({type(error).__name__})"],
                "errors": _error(current, "intake", "intake_exception", type(error).__name__)}
    usage = result.usage
    update: dict[str, Any] = {"usage": _usage(
        current, calls=result.attempts, prompt=getattr(usage, "prompt_tokens", 0),
        completion=getattr(usage, "completion_tokens", 0), cost=getattr(usage, "cost_usd", None))}
    event = result.event
    if result.status is ResultStatus.OK and event is not None and event.record_id == current.record_id:
        update.update(intake_status=ResultStatus.OK.value, event=event.model_dump(mode="json"), event_id=event.event_id,
                      intake_errors=[])
        return update
    messages = [m for m in (_detail(e) for e in result.errors) if m][:MAX_LIST_ITEMS]
    if result.status is ResultStatus.OK:  # an event for a different record is never accepted
        messages = ["intake returned an event for a different record"]
    update.update(intake_status=ResultStatus.FAILED.value, event=None,
                  intake_errors=messages or ["intake failed without a stated reason"])
    return update


# ====================================================================== 2. context / root cause (M2, M3 read-only)


def _sensor_summary(deps: WorkflowDeps, asset_tag: str) -> tuple[dict[str, Any], str | None]:
    """(summary, error code). The M2 tool validates its own arguments and never raises for a failing call."""
    try:
        outcome = deps.tools.execute(SENSOR_TOOL, {"asset_tag": asset_tag, "hours": deps.config.sensor_history_hours})
    except Exception as error:
        return {"available": False, "error_code": "tool_exception"}, type(error).__name__
    if getattr(outcome, "ok", False):
        result = outcome.result.model_dump(mode="json")
        return {"available": True, "hours": deps.config.sensor_history_hours, "window": result.get("window"),
                "readings": result.get("readings")}, None
    code = getattr(getattr(outcome, "error", None), "code", "unknown")
    return {"available": False, "error_code": _code(getattr(code, "value", code))}, _code(getattr(code, "value", code))


def context_node(state: Mapping[str, Any], deps: WorkflowDeps) -> dict[str, Any]:
    """Asset record and criticality, quality flags, sensor history and plant history. Read-only everywhere.
    Unknown, missing, contradictory or unavailable information is recorded, never guessed."""
    current = validate_state(state)
    event = current.event
    if event is None or current.asset is not None:
        return {}
    if any(e.node == "context" and e.kind == "asset_lookup_failed" for e in current.errors):
        return {}  # already attempted and failed: routing clarifies (criticality unknown)
    try:
        row = deps.repository.get("assets", event.asset_tag)
    except Exception as error:
        return {"errors": _error(current, "context", "asset_lookup_failed", type(error).__name__)}
    flags = sorted({flag.code.value for flag in event.quality_flags})
    if row is None:
        asset = AssetInfo(asset_tag=event.asset_tag, known=False)
        return {"asset": asset.model_dump(mode="json"), "quality_flags": flags}

    new_errors: list[dict[str, Any]] = []
    criticality = getattr(row, "criticality", None)
    criticality = getattr(criticality, "value", criticality)
    if criticality not in ("A", "B", "C"):
        new_errors.append(_entry("context", "criticality_unusable"))
        criticality = None
    code = getattr(getattr(row, "asset_code", None), "value", getattr(row, "asset_code", None))
    if code != event.asset_code.value:  # the register and the record disagree about the machine's class
        new_errors.append(_entry("context", "asset_code_conflict", f"register {code}, record {event.asset_code.value}"))
    try:
        asset = AssetInfo(asset_tag=event.asset_tag, asset_code=code, known=True, criticality=criticality)
    except ValueError:  # a class code outside the known vocabulary is not copied into the state
        asset = AssetInfo(asset_tag=event.asset_tag, asset_code=None, known=True, criticality=criticality)
    update: dict[str, Any] = {"asset": asset.model_dump(mode="json"), "quality_flags": flags}

    summary, sensor_error = _sensor_summary(deps, event.asset_tag)
    update["sensor_summary"] = summary
    if sensor_error is not None:
        new_errors.append(_entry("context", "sensor_history_unavailable", sensor_error))
    try:
        history = deps.history.read(event.asset_tag, code if isinstance(code, str) else None,
                                    limit=deps.config.history_limit)
        update["history"] = [dict(item) for item in history]
    except HistoryUnavailable as error:
        update["history"] = []
        new_errors.append(_entry("context", "plant_history_unavailable", error))
    except Exception as error:
        update["history"] = []
        new_errors.append(_entry("context", "plant_history_unavailable", type(error).__name__))
    if new_errors:
        update["errors"] = new_errors[-MAX_LIST_ITEMS:]
    return update


# ====================================================================== 3. recommendation (M4)


def build_question(asset_tag: str, raw_text: str, max_symptom_chars: int) -> str:
    """Deterministic question for the M4 pipeline: the machine's tag plus the record's own words (bounded)."""
    symptom = re.sub(r"\s+", " ", raw_text).strip()[:max_symptom_chars].rstrip()
    if symptom and symptom[-1] not in ".!?":
        symptom += "."
    return f"{asset_tag}: {symptom} {QUESTION_TAIL}"


def to_recommendation(result: Any) -> Recommendation:
    """M4 ``AnswerResult`` -> the workflow's ``Recommendation``. Citations and wording are preserved exactly; nothing
    is added. An 'answered' result without text or citations is not accepted as an answer."""
    status = RecommendationStatus(result.status)
    citations = [{"chunk_id": c.chunk_id, "doc_slug": c.doc_slug, "source": (c.source_reference or None)}
                 for c in result.citations][:MAX_LIST_ITEMS]
    issues = list(dict.fromkeys(_code(i) for i in result.issues))[:MAX_LIST_ITEMS]
    categories = list(dict.fromkeys(_code(c) for c in result.safety_categories))[:MAX_LIST_ITEMS]
    text = result.text if isinstance(result.text, str) else ""
    if status is RecommendationStatus.ANSWERED and (not text.strip() or not citations):
        return Recommendation(status=RecommendationStatus.ABSTAINED, reason="ungrounded_answer_rejected", text="",
                              citations=(), safety_categories=tuple(categories), issues=tuple(issues))
    reason = None if status is RecommendationStatus.ANSWERED else _code(result.reason or "unspecified")
    return Recommendation.model_validate({"status": status.value, "reason": reason, "text": text, "citations": citations,
                                          "safety_categories": categories, "issues": issues})


def recommend_node(state: Mapping[str, Any], deps: WorkflowDeps) -> dict[str, Any]:
    """Ask the unchanged M4 ``answer_question`` for a cited recommendation. Skipped (no model call) when routing will
    clarify anyway: failed intake, unknown asset, missing criticality or an identity conflict."""
    current = validate_state(state)
    event, asset = current.event, current.asset
    if current.question is not None or event is None or asset is None or not asset.known or asset.criticality is None:
        return {}
    if {flag.code.value for flag in event.quality_flags} & set(deps.config.identity_conflict_flags):
        return {}
    raw_text = current.raw_record.get("raw_text")
    if not isinstance(raw_text, str) or not raw_text.strip():
        return {"errors": _error(current, "recommend", "record_text_missing")}
    question = build_question(event.asset_tag, raw_text, deps.config.max_symptom_chars)
    try:
        from capstone.rag.answer import answer_question  # M4, called unchanged

        kwargs: dict[str, Any] = {"retriever": deps.retriever, "reranker": deps.reranker, "model": deps.answer_model}
        if deps.answer_config is not None:
            kwargs["config"] = deps.answer_config
        if deps.answer_prompt is not None:
            kwargs["prompt"] = deps.answer_prompt
        result = answer_question(question, **kwargs)
        recommendation = to_recommendation(result)
    except Exception as error:  # broken retrieval setup, unreadable prompt, unmappable result: no recommendation
        return {"question": question, "errors": _error(current, "recommend", "recommendation_failed",
                                                       type(error).__name__)}
    dumped = recommendation.model_dump(mode="json")
    update: dict[str, Any] = {
        "question": question, "recommendation": dumped, "recommendation_hash": recommendation_hash(recommendation),
        "usage": _usage(current, calls=1 if getattr(result, "model_called", False) else 0,
                        prompt=getattr(result, "input_tokens", 0), completion=getattr(result, "output_tokens", 0))}
    problems: list[str] = []
    if recommendation.reason in ("ungrounded_answer_rejected", "model_error"):
        problems.append(recommendation.reason)
    if getattr(result, "input_notice", None):
        # M4's input guard removed instruction-like sentences from the record's text and answered the rest. The
        # recommendation is then based on a modified question, so it is never treated as complete: routing sends the
        # event to human approval (default_safe) and it can never be auto-logged.
        problems.append("input_sanitised")
    if problems:
        update["errors"] = _error(current, "recommend", problems[0], None,
                                  *(_entry("recommend", kind) for kind in problems[1:]))
    return update


# ====================================================================== 4. risk route (deterministic)


def risk_route_node(state: Mapping[str, Any], deps: WorkflowDeps) -> dict[str, Any]:
    """Apply the approved decision table. Pure: the same state always gives the same route and reasons."""
    current = validate_state(state)
    if current.route is not None:
        return {}
    return route_decision(current, deps.config).as_update()


def route_decision(state: Mapping[str, Any] | WorkflowState, config: WorkflowConfig) -> RouteDecision:
    return decide_route(state, config)
