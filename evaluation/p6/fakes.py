"""Offline stand-ins for the provider clients used by the P6 harness (no network, simulated usage).

``FakeCompletion`` and ``FakeEmbedding`` have the call signature and response shape of ``litellm.completion`` and
``litellm.embedding``, so the real adapter (``LiteLLMAnswerModel``) and the real ``LiteLLMEmbedder`` run unchanged in
the dry run. Answers come from the deterministic ``ExtractiveFakeModel``; vectors from ``FakeEmbedder``. Failures
(e.g. a rate limit) and a change of the resolved model can be injected at a given call number. Every call's keyword
arguments are recorded, so tests can prove what was (and was not) sent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from capstone.rag.answer_models import ExtractiveFakeModel
from capstone.rag.embeddings import FakeEmbedder


class RateLimitError(Exception):
    """Shaped like LiteLLM's rate-limit error (classified as kind "rate_limit")."""

    status_code = 429


class QuotaError(Exception):
    """A 429 whose body says the daily quota is exhausted (classified as "quota_exhausted")."""

    status_code = 429

    def __init__(self) -> None:
        super().__init__('RESOURCE_EXHAUSTED "quotaId": "GenerateRequestsPerDayPerProjectPerModel"')


class ServiceUnavailableError(Exception):
    """Shaped like LiteLLM's HTTP 503 (a provider SERVER error: kind "transient", ``server_error`` True)."""

    status_code = 503


class InternalServerError(Exception):
    """Shaped like LiteLLM's HTTP 500 (a provider SERVER error)."""

    status_code = 500


class Timeout(Exception):
    """Shaped like LiteLLM's request timeout (kind "transient" but NOT a server error: never retried)."""


class GatewayTimeoutError(Exception):
    """HTTP 504 (a timeout, not a server error: never retried)."""

    status_code = 504


class APIConnectionError(Exception):
    """A network/connection failure (kind "transient" but NOT a server error: never retried)."""


@dataclass
class FakeCompletion:
    resolved_model: str = "gemini-flash-lite-latest"
    switch_model_at: int | None = None  # from this call number on, a different resolved model is reported
    fail_at: dict[int, Exception] = field(default_factory=dict)
    reasoning_tokens: int = 0
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        number = len(self.calls)
        if number in self.fail_at:
            raise self.fail_at[number]
        reply = ExtractiveFakeModel().generate(kwargs["messages"]).text or ""
        chars = sum(len(m["content"]) for m in kwargs["messages"])
        model = (f"{self.resolved_model}-changed" if self.switch_model_at is not None and number >= self.switch_model_at
                 else self.resolved_model)
        usage = SimpleNamespace(prompt_tokens=math.ceil(chars / 4), completion_tokens=math.ceil(len(reply) / 4),
                                completion_tokens_details=SimpleNamespace(reasoning_tokens=self.reasoning_tokens))
        choice = SimpleNamespace(message=SimpleNamespace(content=reply), finish_reason="stop")
        return SimpleNamespace(model=model, choices=[choice], usage=usage)


@dataclass
class FakeEmbedding:
    dimension: int = 768
    fail_at: dict[int, Exception] = field(default_factory=dict)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if len(self.calls) in self.fail_at:
            raise self.fail_at[len(self.calls)]
        fake = FakeEmbedder(dimension=self.dimension)
        texts = kwargs["input"]
        return {"data": [{"index": i, "embedding": fake.embed_query(t)} for i, t in enumerate(texts)],
                "usage": {"prompt_tokens": sum(math.ceil(len(t) / 4) for t in texts)}}
