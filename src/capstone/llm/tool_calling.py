"""LLM tool selection through LiteLLM (M2 Phase 5). The model chooses; Python executes elsewhere.

tool_definitions() turns the approved ToolSchemas into the tool format LiteLLM expects
({"type": "function", "function": {"name", "description", "parameters"}}), passing each
schema's name, description and JSON argument schema through unchanged.

request_tool_decision() sends one chat request with those tools and tool_choice="auto", so the
model may also answer without a tool, and returns a ToolDecision: the tool calls the model
proposed (name, raw and parsed arguments, and why a call cannot run as is), a normal answer, or a
safe error. A call is ready (problem None) only when its arguments pass the approved schema AND
every supplied value is stated in the user's own messages (capstone.llm.grounding); schema-valid
but invented values, such as hours the user never gave, are rejected.
Nothing is executed here: this module receives schemas only, never tool functions or
the registry. Running a proposed call is ToolRegistry.execute()'s job.

It follows the M1 gateway in capstone.llm.client and reuses its helpers: settings decide the
model, temperature and timeout; LiteLLM is imported lazily after the runtime is prepared;
provider errors are not retried; API keys are redacted from every error message.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from pydantic import ValidationError

from capstone.llm.client import (
    CompletionFn,
    CostFn,
    LLMUsage,
    Message,
    _litellm_cost,
    _load_litellm,
    _safe_cost,
    _safe_exception,
    _truncate,
    _UsageTally,
)
from capstone.llm.grounding import Evidence, unsupported_arguments
from capstone.schemas.tools import ToolSchema
from capstone.settings import Settings, get_settings

logger = logging.getLogger(__name__)

MAX_REPORTED_PROBLEMS = 3

# Sent as the system message unless the caller passes its own. Some argument rules cannot be
# expressed as JSON-schema "required" fields (calculate_downtime_cost: work_order_id alone, or
# downtime_hours with exactly one of asset_tag or criticality), so every argument is optional in
# the schema and an empty call is schema-valid to the model. These instructions tell it to ask
# for missing values instead. Validation is unchanged: a call that slips through is still rejected.
TOOL_CALLING_PROMPT = """\
You are PlantGuard, a maintenance assistant for a manufacturing plant. Today's date is {today}.

You can call tools that look up plant data or record a request for human review. Follow these rules:
1. Call a tool only when the request needs plant data or a review request that a tool provides. \
Answer general questions directly, without a tool.
2. Before calling a tool, read its description and argument descriptions to see which values it \
needs, including rules such as "give one value alone, or another value with exactly one of two \
others". Use only values the user has given in this conversation. You may turn relative dates such \
as "tomorrow" into calendar dates using today's date, and you may leave out optional arguments so \
their defaults apply.
3. If a needed value is missing or unclear, do not call the tool. Never call a tool with empty \
arguments, and never guess or invent identifiers, hours, dates or other values. Instead, reply \
with one short question that names exactly what is missing and the accepted alternatives.
4. Do not calculate costs or invent plant data yourself; the tools provide those results.
5. In free-text arguments such as a review reason, restate only what the user said, in the user's \
words; do not add causes, readings or other facts."""


def default_system_prompt(settings: Settings) -> str:
    """The tool-calling instructions, with "today" set to the configured reference date."""
    return TOOL_CALLING_PROMPT.format(today=settings.intake.reference_date.isoformat())


def tool_definitions(schemas: Iterable[ToolSchema]) -> list[dict[str, Any]]:
    """The approved tool schemas in LiteLLM's (OpenAI-style) tool format, unchanged."""
    definitions, seen = [], set()
    for schema in schemas:
        if schema.name in seen:
            raise ValueError(f"tool {schema.name!r} is defined twice")
        seen.add(schema.name)
        definitions.append(
            {
                "type": "function",
                "function": {
                    "name": schema.name,
                    "description": schema.description,
                    "parameters": schema.parameters_schema(),
                },
            }
        )
    return definitions


@dataclass(frozen=True)
class ProposedToolCall:
    """One tool call the model asked for. problem is None when it can be executed as proposed."""

    call_id: str | None
    name: str
    arguments_text: str
    arguments: Mapping[str, Any] | None
    problem: str | None
    # Opaque provider data (e.g. Gemini's thought signature) to send back unchanged when the call
    # is replayed in a later request; never shown to the model as content and never evidence.
    provider_fields: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ToolDecision:
    """What the model decided: call tools, answer directly, or nothing usable (error)."""

    kind: Literal["tool_calls", "answer", "error"]
    model: str
    tool_calls: tuple[ProposedToolCall, ...] = ()
    text: str | None = None
    error: str | None = None
    usage: LLMUsage = field(default_factory=LLMUsage)

    @property
    def ready_calls(self) -> tuple[ProposedToolCall, ...]:
        """Only the calls that passed validation; a call with a problem must never be executed."""
        return tuple(call for call in self.tool_calls if call.problem is None)


def request_tool_decision(
    conversation: str | Sequence[Message],
    schemas: Iterable[ToolSchema],
    *,
    system_prompt: str | None = None,
    settings: Settings | None = None,
    completion: CompletionFn | None = None,
    cost: CostFn | None = None,
    evidence_messages: Sequence[Message] | None = None,
) -> ToolDecision:
    """Ask the configured model which tool, if any, to call. Never raises for provider problems.

    `conversation` is a user question or a list of chat messages (not modified). `evidence_messages`
    is the history whose USER messages ground the proposed arguments; it defaults to the messages
    sent. The agent passes its full history here while sending the model a bounded window (Phase 8
    DEF-04), so trimming never removes grounding evidence. `system_prompt`
    defaults to default_system_prompt(settings); pass "" to send no system message. `completion`
    and `cost` replace litellm.completion and the default cost function (tests).
    """
    settings = settings or get_settings()
    if system_prompt is None:
        system_prompt = default_system_prompt(settings)
    if completion is None or cost is None:
        litellm = _load_litellm()
        completion = completion or litellm.completion
        cost = cost or _litellm_cost(litellm, settings.llm.model)

    schema_list = list(schemas)
    by_name = {schema.name: schema for schema in schema_list}
    messages = _messages(conversation, system_prompt)
    llm = settings.llm
    tally = _UsageTally()
    started = time.perf_counter()
    try:
        response = completion(
            model=llm.model,
            messages=messages,
            tools=tool_definitions(schema_list),
            tool_choice="auto",
            temperature=llm.temperature,
            timeout=llm.request_timeout_seconds,
            num_retries=0,
            # LiteLLM 1.106.6 routes any request with tools through its MCP-gateway check, which
            # imports the optional `mcp` package (not installed; we use no MCP tools). Skip it.
            _skip_mcp_handler=True,
        )
    except Exception as exc:  # provider, network or auth failure
        tally.latency += time.perf_counter() - started
        logger.warning("tool decision failed: model=%s error=%s", llm.model, type(exc).__name__)
        return ToolDecision("error", llm.model, error=f"provider error: {_safe_exception(exc)}", usage=tally.usage())

    tally.add(response, time.perf_counter() - started, _safe_cost(cost, response))
    message = _first_message(response)
    if message is None:
        logger.warning("tool decision: model=%s returned no message", llm.model)
        return ToolDecision("error", llm.model, error="invalid model response: no message", usage=tally.usage())

    text = _text(getattr(message, "content", None))
    raw_calls = getattr(message, "tool_calls", None) or []
    if not isinstance(raw_calls, (list, tuple)):
        return ToolDecision("error", llm.model, error="invalid model response: unsupported tool-call format", usage=tally.usage())
    if raw_calls:
        evidence_source = messages if evidence_messages is None else evidence_messages
        evidence = Evidence.from_messages(evidence_source, settings.intake.reference_date)  # user messages only
        calls = tuple(_proposed_call(raw, by_name, evidence) for raw in raw_calls)
        logger.info("tool decision: model=%s tools=%s", llm.model, [c.name for c in calls])
        return ToolDecision("tool_calls", llm.model, tool_calls=calls, text=text, usage=tally.usage())
    if text is not None:
        logger.info("tool decision: model=%s answered without a tool", llm.model)
        return ToolDecision("answer", llm.model, text=text, usage=tally.usage())
    return ToolDecision("error", llm.model, error="invalid model response: no answer and no tool call", usage=tally.usage())


def _messages(conversation: str | Sequence[Message], system_prompt: str | None) -> list[Message]:
    turns = [{"role": "user", "content": conversation}] if isinstance(conversation, str) else [dict(m) for m in conversation]
    return ([{"role": "system", "content": system_prompt}] if system_prompt else []) + turns


def _first_message(response: Any) -> Any:
    try:
        return response.choices[0].message
    except (AttributeError, IndexError, KeyError, TypeError):
        return None


def _text(content: Any) -> str | None:
    return content.strip() if isinstance(content, str) and content.strip() else None


def _proposed_call(raw: Any, by_name: Mapping[str, ToolSchema], evidence: Evidence) -> ProposedToolCall:
    """Read one tool call and say whether it could be executed as proposed."""
    call = _checked_call(raw, by_name, evidence)
    fields = _provider_fields(raw)
    return replace(call, provider_fields=fields) if fields else call


def _provider_fields(raw: Any) -> dict[str, Any] | None:
    """provider_specific_fields of the call and of its function (LiteLLM reads both on replay)."""
    merged: dict[str, Any] = {}
    for source in (getattr(getattr(raw, "function", None), "provider_specific_fields", None),
                   getattr(raw, "provider_specific_fields", None)):
        if isinstance(source, Mapping):
            merged.update(source)
    return merged or None


def _checked_call(raw: Any, by_name: Mapping[str, ToolSchema], evidence: Evidence) -> ProposedToolCall:
    call_id = getattr(raw, "id", None)
    function = getattr(raw, "function", None)
    name = getattr(function, "name", None)
    arguments_text = getattr(function, "arguments", None)
    if getattr(raw, "type", "function") != "function" or function is None:
        return ProposedToolCall(call_id, name if isinstance(name, str) else "", "", None, "unsupported tool-call format")
    if not isinstance(name, str) or not name:
        return ProposedToolCall(call_id, "", _as_text(arguments_text), None, "the tool call has no tool name")
    arguments_text = _as_text(arguments_text)
    try:
        arguments = json.loads(arguments_text) if arguments_text.strip() else {}
    except json.JSONDecodeError as exc:
        return ProposedToolCall(call_id, name, arguments_text, None, f"arguments are not valid JSON ({exc.msg})")
    if not isinstance(arguments, dict):
        return ProposedToolCall(call_id, name, arguments_text, None, "arguments must be a JSON object")
    schema = by_name.get(name)
    if schema is None:
        return ProposedToolCall(call_id, name, arguments_text, arguments, f"unknown tool; use one of: {', '.join(by_name)}")
    try:
        validated = schema.arguments.model_validate(arguments)  # the approved argument model; nothing is executed
    except ValidationError as exc:
        return ProposedToolCall(call_id, name, arguments_text, arguments, _validation_problem(exc))
    unsupported = unsupported_arguments(validated, arguments, evidence)  # well-formed, but did the user say it?
    if unsupported:
        problem = "unsupported arguments: " + "; ".join(unsupported) + ". Ask the user instead of guessing."
        return ProposedToolCall(call_id, name, arguments_text, arguments, _truncate(problem))
    return ProposedToolCall(call_id, name, arguments_text, arguments, None)


def _as_text(arguments: Any) -> str:
    """LiteLLM gives arguments as JSON text; some providers give an already parsed object."""
    if isinstance(arguments, str):
        return arguments
    if arguments is None:
        return ""
    return json.dumps(arguments)


def _validation_problem(exc: ValidationError) -> str:
    errors = exc.errors(include_input=False, include_url=False)
    parts = [
        (f"{'.'.join(str(p) for p in e['loc'])}: " if e["loc"] else "") + e["msg"].removeprefix("Value error, ")
        for e in errors[:MAX_REPORTED_PROBLEMS]
    ]
    more = len(errors) - MAX_REPORTED_PROBLEMS
    return _truncate("invalid arguments: " + "; ".join(parts) + (f" (+{more} more)" if more > 0 else ""))
