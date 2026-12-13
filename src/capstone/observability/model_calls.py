"""M7 model-call spans and request identity (evaluator feedback M7.C2, C3, C4).

Every model call made while a request is being traced becomes a span of kind ``model`` nested in that request's
trace: model, operation, attempt, prompt / completion / total tokens, cost, served model, duration and status. The
request span and every model span also carry a pseudonymous ``user_id`` and a ``session_id``, so one technician's
requests can be followed across runs without a name in the trace file.

How it is wired: the command line and the API open the request span and activate the request's tracer with
``use_tracer`` (a context variable). The model-call paths (``llm.client.complete_structured``, the M4 answer model, the
M2 agent loop) call ``model_span``. Without an active tracer ``model_span`` does nothing, so code that is not traced,
and every existing test, behaves exactly as before.

Nothing is invented: a token count or cost the provider did not report stays ``None`` (shown as "not reported"), and a
stand-in model is labelled by the caller (``stand_in=True``) so its zero cost is never read as a real price.
"""

from __future__ import annotations

import contextvars
import hashlib
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from capstone.observability.tracing import Tracer

USER_PREFIX = "user-"
SESSION_PREFIX = "sess-"
_PSEUDONYM_DOMAIN = "plantguard-trace-user-v1"  # fixed domain string: the same name always gives the same ID
_SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class RequestIdentity:
    """Who and which session a traced request belongs to. Never a raw name: see ``pseudonymous_user_id``."""

    user_id: str
    session_id: str

    def attributes(self) -> dict[str, str]:
        return {"user_id": self.user_id, "session_id": self.session_id}


def pseudonymous_user_id(name: str | None) -> str:
    """A stable pseudonym for an operator or approver name (case and spacing ignored): ``user-`` and 16 hex digits of
    SHA-256 over a fixed domain string and the name. ``user-unknown`` when no name was given. The trace never holds
    the name itself; whoever knows a name can recompute its pseudonym to find that person's requests."""
    text = " ".join(str(name or "").split()).casefold()
    if not text:
        return USER_PREFIX + "unknown"
    return USER_PREFIX + hashlib.sha256(f"{_PSEUDONYM_DOMAIN}\n{text}".encode()).hexdigest()[:16]


def session_identifier(value: str | None) -> str:
    """The caller's session ID when it is a short safe code; otherwise a new random one (``sess-`` + 16 hex)."""
    if isinstance(value, str) and _SESSION.fullmatch(value):
        return value
    return SESSION_PREFIX + uuid.uuid4().hex[:16]


def request_identity(user: str | None, session: str | None) -> RequestIdentity:
    return RequestIdentity(pseudonymous_user_id(user), session_identifier(session))


# ====================================================================== the active request tracer

_ACTIVE: contextvars.ContextVar[tuple[Tracer, RequestIdentity | None, bool] | None] = contextvars.ContextVar(
    "plantguard_model_tracer", default=None)


@contextmanager
def use_tracer(tracer: Tracer, identity: RequestIdentity | None = None, *,
               stand_in_models: bool = False) -> Iterator[None]:
    """Model calls made inside this block are traced with ``tracer`` and labelled with ``identity``.
    ``stand_in_models``: every model in this block is a deterministic offline stand-in (the M5-M8 command lines and
    API run no live model), so each model span is labelled ``stand_in`` unless the caller says otherwise."""
    token = _ACTIVE.set((tracer, identity, bool(stand_in_models)))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def active_tracer() -> Tracer | None:
    current = _ACTIVE.get()
    return current[0] if current is not None else None


class _NoSpan:
    """Stands in for a span when nothing is traced: every method does nothing."""

    def set(self, **attributes: Any) -> None:
        return None

    def event(self, name: str, **attributes: Any) -> None:
        return None

    def fail(self, error_type: str) -> None:
        return None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def usage_attributes(response: Any = None, *, prompt_tokens: Any = None, completion_tokens: Any = None,
                     cost_usd: Any = None) -> dict[str, Any]:
    """Token and cost attributes from a LiteLLM-style response (``response.usage``) or from explicit values. A value
    that is missing or not a non-negative number is ``None`` ("not reported"), never zero."""
    usage = getattr(response, "usage", None) if response is not None else None
    if isinstance(usage, dict):
        prompt = _count(usage.get("prompt_tokens")) if prompt_tokens is None else _count(prompt_tokens)
        completion = _count(usage.get("completion_tokens")) if completion_tokens is None else _count(completion_tokens)
    else:
        prompt = _count(getattr(usage, "prompt_tokens", None)) if prompt_tokens is None else _count(prompt_tokens)
        completion = (_count(getattr(usage, "completion_tokens", None)) if completion_tokens is None
                      else _count(completion_tokens))
    cost = cost_usd if isinstance(cost_usd, (int, float)) and not isinstance(cost_usd, bool) and cost_usd >= 0 else None
    served = getattr(response, "model", None) if response is not None else None
    return {"prompt_tokens": prompt, "completion_tokens": completion,
            "total_tokens": prompt + completion if prompt is not None and completion is not None else None,
            "cost_usd": round(float(cost), 8) if cost is not None else None,
            "served_model": re.sub(r"[^A-Za-z0-9._/:-]", "", served)[:80] if isinstance(served, str) else None}


@contextmanager
def model_span(operation: str, model: str | None, **attributes: Any) -> Iterator[Any]:
    """A ``model`` span around one model call, in the active request's trace; a do-nothing span when nothing is
    traced. The caller adds the reply's usage with ``span.set(**usage_attributes(...))``. An exception inside marks
    the span as an error and is re-raised unchanged."""
    current = _ACTIVE.get()
    if current is None or not current[0].enabled:
        yield _NoSpan()
        return
    tracer, identity, stand_in_models = current
    labels = identity.attributes() if identity is not None else {}
    if stand_in_models:
        attributes.setdefault("stand_in", True)
    name = "model." + re.sub(r"[^a-z0-9_]", "_", str(operation).lower())[:60]
    with tracer.span(name, "model", operation=operation, model=model, **labels, **attributes) as span:
        yield span


class TracedAnswerModel:
    """The M4 answer model with a ``model`` span around each ``generate`` call. The M4 pipeline and the model are
    unchanged (both are pinned by the M4 freeze); only the object handed to the workflow is this thin wrapper.
    ``stand_in`` marks the deterministic offline models, whose replies cost nothing and are not a real model's."""

    def __init__(self, inner: Any, *, stand_in: bool) -> None:
        if not callable(getattr(inner, "generate", None)):
            raise TypeError("an answer model with generate() is required")
        self._inner, self._stand_in = inner, bool(stand_in)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def generate(self, messages: Any) -> Any:
        model = getattr(self._inner, "model", None) or getattr(self._inner, "name", None) or type(self._inner).__name__
        with model_span("answer", str(model), stand_in=self._stand_in) as span:
            reply = self._inner.generate(messages)
            span.set(**usage_attributes(prompt_tokens=getattr(reply, "input_tokens", None),
                                        completion_tokens=getattr(reply, "output_tokens", None),
                                        cost_usd=0.0 if self._stand_in else None))
            return reply
