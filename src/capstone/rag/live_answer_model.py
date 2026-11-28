"""Real answer-model adapter for the P4 pipeline (M4 P6.0; decision D10).

``LiteLLMAnswerModel`` implements the P4 ``AnswerModel`` interface (``name``, ``generate(messages) -> ModelReply``) with
ONE provider call per question:

* the configured model identifier only (``settings.model``; no substitution);
* JSON output (``response_format={"type": "json_object"}``), temperature 0, ``max_tokens`` 400 by default;
* thinking disabled (``reasoning_effort="disable"`` -> Gemini thinking budget 0, LiteLLM >= 1.7x);
* ``num_retries=0`` and no answer "repair": ``llm.client.complete_structured`` is deliberately NOT used, because it
  re-asks the model after invalid output. Invalid output is left to P4's strict parser (it abstains);
* each call is recorded as a ``CallRecord``: requested and resolved model, prompt/completion/reasoning tokens,
  latency, finish reason and, on failure, a classified error kind with a redacted message. No API key is ever
  read or stored here; LiteLLM takes it from the environment.

A provider failure raises ``AnswerProviderError`` (the P4 pipeline turns it into a ``model_error`` abstention; the
P6 harness then stops the run, except that it may repeat a request ONCE after a server error — CP4, approved
2026-11-20; this adapter itself never retries). ``completion`` is injectable, so tests use a fake client and never touch the network.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from capstone.guardrails.redaction import redact
from capstone.rag.answer_models import Message, ModelReply

CompletionFn = Callable[..., Any]


class AnswerProviderError(RuntimeError):
    """The provider call failed; ``kind`` as in ``rag.embeddings.classify_error`` (rate_limit, quota_exhausted,
    access, auth, transient, request). ``server_error`` is True only for a provider-side server error (see
    ``is_server_error``); timeouts, connection failures, rate limits and every other failure are False."""

    def __init__(self, message: str, *, kind: str, record: CallRecord, server_error: bool = False):
        super().__init__(message)
        self.kind = kind
        self.record = record
        self.server_error = server_error


SERVER_ERROR_TYPES = frozenset({"InternalServerError", "ServiceUnavailableError", "BadGatewayError"})
TIMEOUT_STATUSES = frozenset({408, 504})


def http_status(error: Exception) -> int | None:
    status = getattr(error, "status_code", None)
    return status if isinstance(status, int) and not isinstance(status, bool) else None


def is_server_error(error: Exception, kind: str) -> bool:
    """A provider-side server error (CP4, approved 2026-11-20: the only failure that may be retried, once).

    True only when the failure is classified ``transient`` AND it is an HTTP 5xx status other than 504 (gateway
    timeout) or, without a status, one of LiteLLM's server-error types. Anything that names a timeout, a connection
    failure (``APIConnectionError``), a generic ``APIError`` without a status, rate limits, quota, auth, access and
    request errors are never server errors here."""
    if kind != "transient":
        return False
    name = type(error).__name__
    if "timeout" in name.lower():
        return False
    status = http_status(error)
    if status is not None:
        return 500 <= status <= 599 and status not in TIMEOUT_STATUSES
    return name in SERVER_ERROR_TYPES


@dataclass(frozen=True)
class LiveModelSettings:
    model: str
    temperature: float = 0.0
    max_tokens: int = 400
    timeout_seconds: float = 60.0
    disable_thinking: bool = True
    seed: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not re.fullmatch(r"[^\s/]+/\S+", self.model):
            raise ValueError('model must be a LiteLLM "provider/model" string')
        if not (isinstance(self.temperature, (int, float)) and not isinstance(self.temperature, bool)
                and math.isfinite(self.temperature) and 0 <= self.temperature <= 2):
            raise ValueError("temperature must be between 0 and 2")
        if isinstance(self.max_tokens, bool) or not isinstance(self.max_tokens, int) or not 1 <= self.max_tokens <= 4096:
            raise ValueError("max_tokens must be an integer from 1 to 4096")
        if not (isinstance(self.timeout_seconds, (int, float)) and 0 < self.timeout_seconds <= 600):
            raise ValueError("timeout_seconds must be in (0, 600]")
        if not isinstance(self.disable_thinking, bool):
            raise ValueError("disable_thinking must be true or false")
        if self.seed is not None and (isinstance(self.seed, bool) or not isinstance(self.seed, int)):
            raise ValueError("seed must be an integer or None")


@dataclass(frozen=True)
class CallRecord:
    requested_model: str
    resolved_model: str | None
    input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    latency_s: float
    finish_reason: str | None
    error_kind: str | None = None
    error_message: str | None = None
    error_type: str | None = None
    http_status: int | None = None
    server_error: bool = False

    @property
    def ok(self) -> bool:
        return self.error_kind is None


def _get(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


@dataclass
class LiteLLMAnswerModel:
    settings: LiveModelSettings
    completion: CompletionFn | None = None
    clock: Callable[[], float] = time.perf_counter
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.settings.model

    @property
    def last_call(self) -> CallRecord | None:
        return self.calls[-1] if self.calls else None

    def request_kwargs(self, messages: Sequence[Message]) -> dict[str, Any]:
        """Exactly what is sent (no API key: LiteLLM reads it from the environment)."""
        s = self.settings
        kwargs: dict[str, Any] = {
            "model": s.model, "messages": [dict(m) for m in messages], "temperature": s.temperature,
            "max_tokens": s.max_tokens, "timeout": s.timeout_seconds, "response_format": {"type": "json_object"},
            "num_retries": 0}
        if s.disable_thinking:
            kwargs["reasoning_effort"] = "disable"
        if s.seed is not None:
            kwargs["seed"] = s.seed
        return kwargs

    def _completion(self) -> CompletionFn:
        if self.completion is None:  # live use only; prepares .env, the local price map and truststore first
            from capstone.llm.client import _load_litellm

            self.completion = _load_litellm().completion
        return self.completion

    def generate(self, messages: Sequence[Message]) -> ModelReply:
        kwargs = self.request_kwargs(messages)
        completion = self._completion()
        started = self.clock()
        try:
            response = completion(**kwargs)
        except Exception as error:  # one attempt only: classify, record, re-raise as a provider error
            from capstone.rag.embeddings import classify_error

            failure = classify_error(error)
            server = is_server_error(error, failure.kind)
            message = redact(f"answer request failed ({type(error).__name__}): {str(error)[:300]}")
            record = CallRecord(self.settings.model, None, None, None, None, self.clock() - started, None,
                                failure.kind, message, error_type=type(error).__name__, http_status=http_status(error),
                                server_error=server)
            self.calls.append(record)
            raise AnswerProviderError(message, kind=failure.kind, record=record, server_error=server) from None
        latency = self.clock() - started
        usage = _get(response, "usage")
        details = _get(usage, "completion_tokens_details")
        choices = _get(response, "choices") or []
        first = choices[0] if choices else None
        message = _get(first, "message")
        content = _get(message, "content")
        record = CallRecord(
            requested_model=self.settings.model, resolved_model=_get(response, "model"),
            input_tokens=_int(_get(usage, "prompt_tokens")), output_tokens=_int(_get(usage, "completion_tokens")),
            reasoning_tokens=_int(_get(details, "reasoning_tokens")), latency_s=latency,
            finish_reason=_get(first, "finish_reason"))
        self.calls.append(record)
        return ModelReply(text=content if isinstance(content, str) else None, model=self.settings.model,
                          input_tokens=record.input_tokens or 0, output_tokens=record.output_tokens or 0)
