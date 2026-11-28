"""Configurable text embeddings for the document index (M3 Phase 3).

``LiteLLMEmbedder`` calls the configured provider through the existing LiteLLM integration (the API key
comes from ``.env`` via ``capstone.settings``; it is never passed or stored here). ``FakeEmbedder`` is a
deterministic, offline stand-in for tests: hashed bag-of-words vectors, so texts that share words are
similar and retrieval tests stay meaningful without any API call.

Every vector is checked: the count matches the inputs, the length matches the configured dimension, and all
values are finite. Inputs that are empty or longer than ``max_input_chars`` are rejected, never truncated.

Rate limits: texts are batched by count and by estimated tokens, requests can be spaced out, and failures
are classified. Temporary ones (per-minute quota, server errors, timeouts) are retried a bounded number of
times, waiting for the provider's retry delay when it gives one; permanent ones (daily or zero quota,
disabled API, invalid key, permission or billing errors) are never retried. ``max_requests`` caps every
attempt in a run, so an approved request budget cannot be exceeded.
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

from capstone.guardrails.redaction import redact

DEFAULT_RAG_CONFIG = Path("configs/rag.yaml")
WORD = re.compile(r"[a-z0-9]+")


class EmbeddingError(RuntimeError):
    """Embeddings could not be produced or failed validation; nothing partial is returned.

    ``kind`` says why: "rate_limit" (temporary), "quota_exhausted" (daily or zero quota), "access" (API not
    enabled, permission or billing), "auth" (invalid key), "transient" (server error or timeout),
    "budget" (the run's request cap), "invalid_input", "invalid_response" or "request".
    """

    def __init__(self, message: str, *, kind: str = "request", retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.kind in {"rate_limit", "transient"}


@dataclass(frozen=True)
class EmbeddingConfig:
    model: str = "gemini/gemini-embedding-001"
    dimension: int = 768
    batch_size: int = 100
    document_task_type: str | None = "RETRIEVAL_DOCUMENT"
    query_task_type: str | None = "RETRIEVAL_QUERY"
    request_timeout_seconds: int = 60
    max_input_chars: int = 6000
    # Estimated tokens (characters / 3, a high estimate) per request; batches stop at either limit.
    max_batch_tokens: int = 1_000_000
    # Minimum pause between the start of two requests (spreads usage under per-minute quotas).
    min_seconds_between_requests: float = 0.0
    # Retries per request for temporary failures only; 0 disables retries.
    max_retries: int = 0
    backoff_base_seconds: float = 10.0
    # Longest wait for one retry; a provider retry delay above this stops the run instead of waiting.
    backoff_max_seconds: float = 120.0

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("model must be a non-empty string")
        for name, low, high in (("dimension", 8, 4096), ("batch_size", 1, 100),
                                ("request_timeout_seconds", 1, 600), ("max_input_chars", 100, 100_000),
                                ("max_batch_tokens", 100, 1_000_000), ("max_retries", 0, 5)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise ValueError(f"{name} must be an integer between {low} and {high}")
        for name, low, high in (("min_seconds_between_requests", 0.0, 600.0), ("backoff_base_seconds", 0.0, 600.0),
                                ("backoff_max_seconds", 0.0, 3600.0)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
                raise ValueError(f"{name} must be a number between {low} and {high}")
        if self.max_batch_tokens * 3 < self.max_input_chars:
            raise ValueError("max_batch_tokens must allow at least one text of max_input_chars")


def load_embedding_config(path: Path | str = DEFAULT_RAG_CONFIG, root: Path | None = None) -> EmbeddingConfig:
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        block = data["embeddings"]
        if not isinstance(block, dict):
            raise TypeError
        return EmbeddingConfig(**block)
    except OSError as error:
        raise EmbeddingError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    except (KeyError, TypeError) as error:
        raise EmbeddingError("configuration section 'embeddings' is missing or has unknown keys") from error
    except ValueError as error:
        raise EmbeddingError(f"invalid embeddings configuration: {error}") from error


@dataclass
class EmbeddingUsage:
    requests: int = 0
    texts: int = 0
    input_tokens: int = 0
    cost_usd: float | None = 0.0

    def add(self, texts: int, tokens: int | None, cost: float | None) -> None:
        self.requests += 1
        self.texts += texts
        self.input_tokens += tokens or 0
        self.cost_usd = None if cost is None or self.cost_usd is None else self.cost_usd + cost


class Embedder(Protocol):
    model: str
    dimension: int
    usage: EmbeddingUsage

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def _check_inputs(texts: Sequence[str], limit: int) -> list[str]:
    if isinstance(texts, str):
        raise EmbeddingError("expected a list of texts, not a single string", kind="invalid_input")
    items = list(texts)
    for position, text in enumerate(items):
        if not isinstance(text, str) or not text.strip():
            raise EmbeddingError(f"text {position} is empty", kind="invalid_input")
        if len(text) > limit:
            raise EmbeddingError(f"text {position} has {len(text)} characters (limit {limit}); not truncated",
                                 kind="invalid_input")
    return items


def split_batches(texts: Sequence[str], max_texts: int, max_tokens: int) -> list[list[int]]:
    """Consecutive index groups with at most ``max_texts`` texts and ``max_tokens`` estimated tokens."""
    batches: list[list[int]] = []
    current: list[int] = []
    tokens = 0
    for index, text in enumerate(texts):
        cost = estimate_tokens([text])
        if current and (len(current) >= max_texts or tokens + cost > max_tokens):
            batches.append(current)
            current, tokens = [], 0
        current.append(index)
        tokens += cost
    if current:
        batches.append(current)
    return batches


def check_vectors(vectors: Any, count: int, dimension: int) -> list[list[float]]:
    """Validate a provider response: one finite vector of the right length per input."""
    if not isinstance(vectors, list) or len(vectors) != count:
        got = len(vectors) if isinstance(vectors, list) else type(vectors).__name__
        raise EmbeddingError(f"expected {count} vectors, got {got}", kind="invalid_response")
    checked = []
    for position, vector in enumerate(vectors):
        if not isinstance(vector, (list, tuple)) or len(vector) != dimension:
            size = len(vector) if isinstance(vector, (list, tuple)) else type(vector).__name__
            raise EmbeddingError(f"vector {position} has dimension {size}, expected {dimension}",
                                 kind="invalid_response")
        values = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise EmbeddingError(f"vector {position} contains a non-finite or non-numeric value",
                                     kind="invalid_response")
            values.append(float(value))
        if not any(values):
            raise EmbeddingError(f"vector {position} is all zeros", kind="invalid_response")
        checked.append(values)
    return checked


@dataclass
class FakeEmbedder:
    """Deterministic offline embeddings (tests and dry runs only; never written to the real index)."""

    dimension: int = 768
    model: str = "fake/hashed-bag-of-words"
    max_input_chars: int = 6000
    usage: EmbeddingUsage = field(default_factory=EmbeddingUsage)

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for word in WORD.findall(text.lower()) or [text]:
            digest = hashlib.sha256(word.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimension
            vector[index] += 1.0 if digest[4] % 2 == 0 else -1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        if not any(vector):  # all words cancelled out: fall back to one fixed component
            vector[0], norm = 1.0, 1.0
        return [v / norm for v in vector]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        items = _check_inputs(texts, self.max_input_chars)
        self.usage.add(len(items), 0, 0.0)
        return [self._vector(t) for t in items]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    def batches(self, texts: Sequence[str]) -> list[list[int]]:
        return split_batches(texts, 100, 1_000_000)


EmbeddingFn = Callable[..., Any]


class LiteLLMEmbedder:
    """Embeddings through LiteLLM (``litellm.embedding``): batched, paced, retried within bounds, validated."""

    def __init__(self, config: EmbeddingConfig, *, embedding: EmbeddingFn | None = None,
                 cost: Callable[[Any], float | None] | None = None, max_requests: int | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        if max_requests is not None and (isinstance(max_requests, bool) or not isinstance(max_requests, int)
                                         or max_requests < 0):
            raise ValueError("max_requests must be a non-negative integer or None")
        self.config = config
        self.model = config.model
        self.dimension = config.dimension
        self.usage = EmbeddingUsage()
        self.attempts = 0  # every request sent, including failed ones (usage counts successes)
        self.retries = 0
        self.waited_seconds = 0.0
        self.max_requests = max_requests
        self._embedding = embedding
        self._cost = cost
        self._sleep = sleep
        self._clock = clock
        self._last_start: float | None = None

    def _call(self) -> tuple[EmbeddingFn, Callable[[Any], float | None]]:
        if self._embedding is None:
            from capstone.llm.client import _load_litellm  # prepares .env and truststore first

            litellm = _load_litellm()
            self._embedding = litellm.embedding
            if self._cost is None:
                self._cost = _litellm_embedding_cost(litellm, self.model)
        return self._embedding, self._cost or (lambda response: None)

    def batches(self, texts: Sequence[str]) -> list[list[int]]:
        return split_batches(texts, self.config.batch_size, self.config.max_batch_tokens)

    def _wait(self, seconds: float) -> None:
        if seconds > 0:
            self._sleep(seconds)
            self.waited_seconds += seconds

    def _send(self, embedding: EmbeddingFn, kwargs: dict[str, Any]) -> Any:
        """One request with pacing and bounded retries for temporary failures."""
        for attempt in range(self.config.max_retries + 1):
            if self.max_requests is not None and self.attempts >= self.max_requests:
                raise EmbeddingError(f"request cap reached ({self.max_requests} requests this run); "
                                     "nothing more was sent", kind="budget")
            if self._last_start is not None:
                self._wait(self.config.min_seconds_between_requests - (self._clock() - self._last_start))
            self._last_start = self._clock()
            self.attempts += 1
            try:
                return embedding(**kwargs)
            except Exception as error:  # provider, network or auth failure: never partial results
                failure = classify_error(error)
            if not failure.retryable or attempt == self.config.max_retries:
                raise failure
            delay = failure.retry_after if failure.retry_after is not None else min(
                self.config.backoff_base_seconds * 2 ** attempt, self.config.backoff_max_seconds)
            if delay > self.config.backoff_max_seconds:
                raise EmbeddingError(f"{failure} (the provider asks to wait {delay:.0f}s, more than "
                                     f"backoff_max_seconds={self.config.backoff_max_seconds:.0f}; stopping)",
                                     kind=failure.kind, retry_after=delay)
            self.retries += 1
            self._wait(delay)
            self._last_start = self._clock()
        raise AssertionError("unreachable")  # pragma: no cover

    def _embed(self, texts: Sequence[str], task_type: str | None) -> list[list[float]]:
        items = _check_inputs(texts, self.config.max_input_chars)
        embedding, cost = self._call()
        vectors: list[list[float]] = []
        for group in self.batches(items):
            batch = [items[i] for i in group]
            kwargs: dict[str, Any] = {"model": self.model, "input": batch, "dimensions": self.dimension,
                                      "timeout": self.config.request_timeout_seconds}
            if task_type:
                kwargs["task_type"] = task_type
            response = self._send(embedding, kwargs)
            vectors.extend(check_vectors(_response_vectors(response), len(batch), self.dimension))
            usage = _get(response, "usage")
            tokens = _get(usage, "prompt_tokens") or _get(usage, "total_tokens")
            try:
                price = cost(response)
            except Exception:
                price = None
            self.usage.add(len(batch), tokens if isinstance(tokens, int) else None, price)
        return vectors

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed(texts, self.config.document_task_type)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], self.config.query_task_type)[0]


QUOTA_FIELD = re.compile(r'"(quotaMetric|quotaId|quotaValue|retryDelay)"\s*:\s*"([^"]{1,200})"')
LIMIT_TEXT = re.compile(r"limit:\s*(\d+)")
RETRY_TEXT = re.compile(r"(?:retry in|retryDelay\W+)\s*(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)
AUTH_MARKERS = ("API_KEY_INVALID", "API key not valid")
ACCESS_MARKERS = ("PERMISSION_DENIED", "SERVICE_DISABLED", "has not been used in project", "BILLING_DISABLED",
                  "billing to be enabled")
TRANSIENT_ERRORS = {"APIConnectionError", "Timeout", "ServiceUnavailableError", "InternalServerError",
                    "APIError", "BadGatewayError"}


def _error_text(error: Exception) -> str:
    """The exception message plus any provider body LiteLLM kept (it holds Google's quota details)."""
    parts = [str(error)]
    body = getattr(error, "body", None)
    if body is not None and str(body) not in parts[0]:
        import json

        try:
            parts.append(json.dumps(body))
        except (TypeError, ValueError):
            parts.append(str(body))
    return redact(" ".join(parts))


def classify_error(error: Exception) -> EmbeddingError:
    """Turn a provider exception into an EmbeddingError with a kind, retry delay and quota details.

    Only per-minute rate limits, server errors and timeouts are temporary. A daily quota, a quota limit of 0
    (no quota for this project or tier), a disabled API, billing, permission or key problem is permanent:
    retrying or batching differently cannot fix it.
    """
    name = type(error).__name__
    status = getattr(error, "status_code", None)
    text = _error_text(error)
    fields = QUOTA_FIELD.findall(text)
    quota_ids = " ".join(v for k, v in fields if k in {"quotaId", "quotaMetric"}).lower()
    limits = [v for k, v in fields if k == "quotaValue"] + LIMIT_TEXT.findall(text)
    retry = RETRY_TEXT.search(text)
    retry_after = float(retry.group(1)) if retry else None
    summary = f"embedding request failed ({name}{f', HTTP {status}' if status else ''}): {text[:300]}{quota_details(text)}"

    if name == "AuthenticationError" or status == 401 or any(marker in text for marker in AUTH_MARKERS):
        return EmbeddingError(summary + " -> invalid or missing API key; check GEMINI_API_KEY in .env", kind="auth")
    if status == 403 or any(marker in text for marker in ACCESS_MARKERS):
        return EmbeddingError(summary + " -> API access, permission or billing problem; the account owner must "
                              "enable it in Google AI Studio / Cloud console", kind="access")
    if name == "RateLimitError" or status == 429 or "RESOURCE_EXHAUSTED" in text:
        if "perday" in quota_ids.replace("_", "") or "per_day" in quota_ids or "daily" in quota_ids:
            return EmbeddingError(summary + " -> daily quota exhausted; wait for the daily reset or raise the "
                                  "quota (billing) in Google AI Studio", kind="quota_exhausted", retry_after=retry_after)
        if any(value.strip() == "0" for value in limits):
            return EmbeddingError(summary + " -> this project has no quota (limit 0) for this model; enable "
                                  "billing or check the project's rate limits in Google AI Studio",
                                  kind="quota_exhausted", retry_after=retry_after)
        return EmbeddingError(summary + " -> rate limited (temporary)", kind="rate_limit", retry_after=retry_after)
    if name in TRANSIENT_ERRORS or (isinstance(status, int) and status >= 500):
        return EmbeddingError(summary + " -> temporary provider or network error", kind="transient",
                              retry_after=retry_after)
    return EmbeddingError(summary, kind="request")


def quota_details(message: str) -> str:
    """The quota fields of a provider rate-limit error (which limit, its value, retry delay), if present."""
    found: list[str] = []
    for name, value in QUOTA_FIELD.findall(message):
        if f"{name}={value}" not in found:
            found.append(f"{name}={value}")
    return f" [quota: {'; '.join(found[:12])}]" if found else ""


def _get(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _response_vectors(response: Any) -> Any:
    data = _get(response, "data")
    if not isinstance(data, list):
        raise EmbeddingError("embedding response has no data list", kind="invalid_response")
    items = sorted(data, key=lambda item: _get(item, "index") if isinstance(_get(item, "index"), int) else 0)
    indexes = [_get(item, "index") for item in items]
    if all(isinstance(i, int) for i in indexes) and indexes != list(range(len(items))):
        raise EmbeddingError("embedding response indexes are not 0..n-1", kind="invalid_response")
    return [_get(item, "embedding") for item in items]


def _litellm_embedding_cost(litellm: Any, model: str) -> Callable[[Any], float | None]:
    def cost(response: Any) -> float | None:
        hidden = getattr(response, "_hidden_params", None) or {}
        if isinstance(hidden.get("response_cost"), (int, float)):
            return float(hidden["response_cost"])
        usage = _get(response, "usage")
        tokens = _get(usage, "prompt_tokens") or 0
        prompt_cost, _ = litellm.cost_per_token(model=model, prompt_tokens=tokens, completion_tokens=0)
        return prompt_cost

    return cost


def estimate_tokens(texts: Sequence[str]) -> int:
    """A deliberately high estimate (characters / 3, rounded up) for cost previews before any call."""
    return sum(-(-len(t) // 3) for t in texts)
