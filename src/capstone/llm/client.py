"""Provider-agnostic LLM gateway. The only module that talks to LiteLLM.

complete_structured() sends chat messages, asks for a JSON object matching a Pydantic model,
validates every reply, repairs invalid replies a bounded number of times
(llm.max_repair_attempts) and returns an explicit StructuredResult instead of raising.

The model, temperature and timeout come from Settings; switching provider means changing
LLM_MODEL (for example gemini/... or groq/...) and supplying that provider's API key.
LiteLLM is imported lazily, after get_settings() has prepared the runtime (.env exports,
LITELLM_LOCAL_MODEL_COST_MAP, optional truststore). Provider errors are not retried here,
except Groq's json_validate_failed rejection, which is an invalid reply and goes to repair.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from capstone.observability.model_calls import model_span, usage_attributes
from capstone.settings import API_KEY_SUFFIX, Settings, get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

Message = dict[str, str]
CompletionFn = Callable[..., Any]
CostFn = Callable[[Any], float]

_MAX_ERROR_CHARS = 300
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)
# Groq's JSON mode answers HTTP 400 with this error code when the model's output is not valid JSON.
_JSON_REJECTED_CODE = "json_validate_failed"
_REJECTED_JSON = "invalid JSON: the provider rejected the generated JSON (json_validate_failed)"


@dataclass(frozen=True)
class LLMUsage:
    """Totals across every attempt of one structured call. cost_usd is None when unknown.

    served_models and system_fingerprints hold, per received reply in attempt order, the model
    identifier and fingerprint the provider put in its response (LiteLLM's response.model and
    response.system_fingerprint), when it sent one. A rejected or failed attempt has no reply and
    adds nothing. Older callers that never look at these fields are unaffected.
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_seconds: float = 0.0
    cost_usd: float | None = None
    served_models: tuple[str, ...] = ()
    system_fingerprints: tuple[str, ...] = ()


@dataclass(frozen=True)
class StructuredResult(Generic[T]):
    """Outcome of complete_structured(): a validated value, or errors and no value."""

    ok: bool
    value: T | None
    errors: tuple[str, ...]
    attempts: int
    model: str
    usage: LLMUsage = field(default_factory=LLMUsage)


def complete_structured(
    messages: Sequence[Message],
    response_model: type[T],
    *,
    settings: Settings | None = None,
    completion: CompletionFn | None = None,
    cost: CostFn | None = None,
) -> StructuredResult[T]:
    """Call the configured model and return a validated `response_model` instance.

    `completion` and `cost` replace litellm.completion and litellm.completion_cost (tests).
    The caller's `messages` are not modified.
    """
    settings = settings or get_settings()
    injected = completion is not None  # a caller-supplied completion (tests, offline stand-ins), not litellm's
    if completion is None or cost is None:
        litellm = _load_litellm()
        completion = completion or litellm.completion
        cost = cost or _litellm_cost(litellm, settings.llm.model)

    llm = settings.llm
    conversation: list[Message] = [_schema_instruction(response_model), *(dict(m) for m in messages)]
    max_attempts = 1 + llm.max_repair_attempts
    errors: list[str] = []
    tally = _UsageTally()

    for attempt in range(1, max_attempts + 1):
        started = time.perf_counter()
        try:
            # M7.C2: one model span per attempt in the active request's trace (a no-op when nothing is traced).
            with model_span("structured_output", llm.model, schema=response_model.__name__, attempt=attempt,
                            injected_completion=injected) as span:
                response = completion(
                    model=llm.model,
                    messages=conversation,
                    temperature=llm.temperature,
                    timeout=llm.request_timeout_seconds,
                    response_format={"type": "json_object"},
                    num_retries=0,
                )
                call_cost = _safe_cost(cost, response)
                span.set(**usage_attributes(response, cost_usd=call_cost))
        except Exception as exc:
            tally.latency += time.perf_counter() - started
            if _is_rejected_json(exc):
                # Groq JSON mode refused the model's own invalid JSON: an invalid reply, so repair.
                # Token use is not reported for it, so the call's cost becomes unknown.
                tally.costs.append(None)
                errors.append(f"attempt {attempt}: {_REJECTED_JSON}")
                logger.info("LLM reply rejected by provider: model=%s attempt=%d/%d", llm.model, attempt, max_attempts)
                if attempt < max_attempts:
                    # The rejected text is never echoed back; only the fixed repair request is sent.
                    conversation.append({"role": "user", "content": _repair_request(_REJECTED_JSON)})
                continue
            # provider, network or auth failure: no repair possible
            errors.append(f"attempt {attempt}: provider error: {_safe_exception(exc)}")
            logger.warning("LLM call failed: model=%s attempt=%d error=%s", llm.model, attempt, type(exc).__name__)
            return StructuredResult(False, None, tuple(errors), attempt, llm.model, tally.usage())

        tally.add(response, time.perf_counter() - started, call_cost)
        content = _content(response)
        try:
            value = response_model.model_validate(json.loads(_strip_fence(content)))
        except json.JSONDecodeError as exc:
            problem = f"invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})"
        except ValidationError as exc:
            problem = "schema validation failed: " + "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['msg']}"
                for e in exc.errors(include_input=False, include_url=False)
            )
        else:
            logger.info("LLM call ok: model=%s attempts=%d", llm.model, attempt)
            return StructuredResult(True, value, tuple(errors), attempt, llm.model, tally.usage())

        errors.append(f"attempt {attempt}: {_truncate(problem)}")
        logger.info("LLM reply invalid: model=%s attempt=%d/%d", llm.model, attempt, max_attempts)
        if attempt < max_attempts:
            conversation += [
                {"role": "assistant", "content": content or ""},
                {"role": "user", "content": _repair_request(problem)},
            ]

    return StructuredResult(False, None, tuple(errors), max_attempts, llm.model, tally.usage())


def _load_litellm() -> Any:
    """Prepare settings and truststore, then import LiteLLM (in that order)."""
    get_settings()
    return importlib.import_module("litellm")


def _litellm_cost(litellm: Any, model: str) -> CostFn:
    """LiteLLM's price for a response, falling back to the configured model's price per token.

    LiteLLM prices by the model name inside the response. Groq returns "openai/gpt-oss-20b"
    without its "groq/" prefix, which LiteLLM looks up as an (unpriced) OpenAI model; the
    configured name ("groq/openai/gpt-oss-20b") is priced. Gemini is priced by the first call.
    """

    def cost(response: Any) -> float:
        try:
            return litellm.completion_cost(completion_response=response)
        except Exception:  # response model not in the price map: price the configured model
            usage = getattr(response, "usage", None)
            prompt_cost, completion_cost = litellm.cost_per_token(
                model=model,
                prompt_tokens=getattr(usage, "prompt_tokens", None) or 0,
                completion_tokens=getattr(usage, "completion_tokens", None) or 0,
            )
            return prompt_cost + completion_cost

    return cost


def _schema_instruction(response_model: type[BaseModel]) -> Message:
    schema = json.dumps(response_model.model_json_schema(), separators=(",", ":"))
    return {
        "role": "system",
        "content": (
            "Respond with one JSON object only, no markdown and no commentary. "
            f"It must validate against this JSON schema: {schema}"
        ),
    }


def _repair_request(problem: str) -> str:
    return (
        f"Your previous reply was rejected: {_truncate(problem)}. "
        "Reply again with one corrected JSON object that matches the schema exactly."
    )


def _content(response: Any) -> str | None:
    try:
        return response.choices[0].message.content
    except (AttributeError, IndexError, KeyError, TypeError):
        return None


def _strip_fence(content: str | None) -> str:
    text = (content or "").strip()
    if not text:
        raise json.JSONDecodeError("empty response", content or "", 0)
    match = _FENCE.match(text)
    return match.group(1) if match else text


@dataclass
class _UsageTally:
    """Running totals over attempts. Cost is unknown if any reply's cost is unknown."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency: float = 0.0
    costs: list[float | None] = field(default_factory=list)
    served_models: list[str] = field(default_factory=list)
    system_fingerprints: list[str] = field(default_factory=list)

    def add(self, response: Any, latency: float, cost_usd: float | None) -> None:
        raw = getattr(response, "usage", None)
        self.prompt_tokens += getattr(raw, "prompt_tokens", None) or 0
        self.completion_tokens += getattr(raw, "completion_tokens", None) or 0
        self.latency += latency
        self.costs.append(cost_usd)
        # the provider's own identifiers, exactly as returned; absent attributes are not invented
        served = getattr(response, "model", None)
        if isinstance(served, str) and served.strip():
            self.served_models.append(served.strip())
        fingerprint = getattr(response, "system_fingerprint", None)
        if isinstance(fingerprint, str) and fingerprint.strip():
            self.system_fingerprints.append(fingerprint.strip())

    def usage(self) -> LLMUsage:
        known = self.costs and all(c is not None for c in self.costs)
        return LLMUsage(
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            latency_seconds=self.latency,
            cost_usd=sum(self.costs) if known else None,
            served_models=tuple(self.served_models),
            system_fingerprints=tuple(self.system_fingerprints),
        )


def _safe_cost(cost: CostFn, response: Any) -> float | None:
    try:
        value = cost(response)
    except Exception:  # unknown model price or missing usage: cost stays unknown
        return None
    return float(value) if value is not None else None


def _is_rejected_json(exc: Exception) -> bool:
    return _JSON_REJECTED_CODE in str(exc)


def _safe_exception(exc: Exception) -> str:
    return f"{type(exc).__name__}: {_truncate(_redact(str(exc)))}"


def _redact(text: str) -> str:
    for name, value in os.environ.items():
        if name.endswith(API_KEY_SUFFIX) and len(value) >= 8:
            text = text.replace(value, "[REDACTED]")
    return text


def _truncate(text: str) -> str:
    return text if len(text) <= _MAX_ERROR_CHARS else text[: _MAX_ERROR_CHARS - 3] + "..."
