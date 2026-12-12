"""M3 Phase 3 quota fix: 429 classification, bounded retries, pacing, request cap and batching (offline)."""

import json

import pytest

from capstone.rag.embeddings import EmbeddingConfig, EmbeddingError, LiteLLMEmbedder, classify_error, split_batches

FAKE_KEY = "AIza" + "y" * 35


def google_429(quota_id: str, limit: str = "100", retry: str | None = "41s", metric: str | None = None) -> str:
    """A Gemini RESOURCE_EXHAUSTED body shaped like Google's (QuotaFailure + RetryInfo details)."""
    details = [{"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{
        "quotaMetric": metric or "generativelanguage.googleapis.com/embed_content_free_tier_requests",
        "quotaId": quota_id, "quotaValue": limit}]}]
    if retry:
        details.append({"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry})
    return json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "details": details,
                                 "message": "You exceeded your current quota, please check your plan and billing "
                                            f"details. Quota exceeded for metric: x, limit: {limit}"}})


class RateLimitError(Exception):  # same class name and attributes as LiteLLM's
    status_code = 429

    def __init__(self, message, body=None):
        super().__init__(message)
        self.body = body


class AuthenticationError(Exception):
    status_code = 401


class Timeout(Exception):
    pass


class HttpError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


# ---------------------------------------------------------------- classification

@pytest.mark.parametrize("error, kind, retry_after", [
    (RateLimitError("geminiException - " + google_429("EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier")),
     "rate_limit", 41.0),
    (RateLimitError(google_429("EmbedContentInputTokensPerModelPerMinute-FreeTier", limit="30000", retry="7.5s")),
     "rate_limit", 7.5),
    (RateLimitError(google_429("EmbedContentRequestsPerDayPerProjectPerModel-FreeTier", limit="1000")),
     "quota_exhausted", 41.0),
    (RateLimitError(google_429("EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier", limit="0")),
     "quota_exhausted", 41.0),
    (RateLimitError("You exceeded your current quota. Please retry in 12.5s."), "rate_limit", 12.5),
    (RateLimitError("You exceeded your current quota, please check your plan and billing details."), "rate_limit", None),
    (HttpError("PERMISSION_DENIED: Generative Language API has not been used in project 1", 403), "access", None),
    (HttpError("SERVICE_DISABLED", 400), "access", None),
    (HttpError("BILLING_DISABLED: this API requires billing to be enabled", 400), "access", None),
    (AuthenticationError("API key not valid. Please pass a valid API key."), "auth", None),
    (HttpError("API_KEY_INVALID", 400), "auth", None),
    (HttpError("internal error", 503), "transient", None),
    (Timeout("timed out"), "transient", None),
    (ValueError("unexpected"), "request", None),
])
def test_errors_are_classified_as_temporary_or_permanent(error, kind, retry_after):
    failure = classify_error(error)
    assert failure.kind == kind and failure.retry_after == retry_after
    assert failure.retryable == (kind in {"rate_limit", "transient"})


def test_quota_details_survive_and_the_key_is_redacted():
    body = google_429("EmbedContentRequestsPerDayPerProjectPerModel-FreeTier", limit="1000")
    failure = classify_error(RateLimitError(f"x" * 500 + f" key={FAKE_KEY}", body=json.loads(body)))
    message = str(failure)
    assert "quotaId=EmbedContentRequestsPerDayPerProjectPerModel-FreeTier" in message
    assert "quotaValue=1000" in message and "retryDelay=41s" in message
    assert "daily quota exhausted" in message and FAKE_KEY not in message


def test_permanent_failures_explain_the_required_account_action():
    assert "enable billing" in str(classify_error(RateLimitError(google_429("PerMinute", limit="0"))))
    assert "Google AI Studio" in str(classify_error(HttpError("PERMISSION_DENIED", 403)))
    assert "GEMINI_API_KEY" in str(classify_error(AuthenticationError("bad key")))


# ---------------------------------------------------------------- retries, pacing and the request cap

class Provider:
    """Raises the queued errors first, then answers like LiteLLM."""

    def __init__(self, *errors):
        self.errors, self.calls = list(errors), []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.errors:
            raise self.errors.pop(0)
        return {"data": [{"index": i, "embedding": [1.0] * 8} for i in range(len(kwargs["input"]))],
                "usage": {"prompt_tokens": 5}}


class Clock:
    def __init__(self):
        self.now, self.sleeps = 1000.0, []

    def sleep(self, seconds):
        self.sleeps.append(round(seconds, 6))
        self.now += seconds

    def __call__(self):
        return self.now


def make(provider, clock=None, max_requests=None, **config):
    clock = clock or Clock()
    settings = {"dimension": 8, **config}
    return LiteLLMEmbedder(EmbeddingConfig(**settings), embedding=provider, cost=lambda r: 0.0,
                           max_requests=max_requests, sleep=clock.sleep, clock=clock), clock


def per_minute(retry="5s"):
    return RateLimitError(google_429("EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier", retry=retry))


def test_temporary_rate_limit_waits_the_provider_delay_then_succeeds():
    provider = Provider(per_minute("5s"))
    embedder, clock = make(provider, max_retries=2)
    assert embedder.embed_documents(["a"]) == [[1.0] * 8]
    assert clock.sleeps == [5.0] and (embedder.attempts, embedder.retries, embedder.usage.requests) == (2, 1, 1)


def test_backoff_is_exponential_bounded_and_finally_gives_up():
    provider = Provider(*[per_minute(retry=None)] * 3)
    embedder, clock = make(provider, max_retries=2, backoff_base_seconds=10, backoff_max_seconds=15)
    with pytest.raises(EmbeddingError) as raised:
        embedder.embed_documents(["a"])
    assert raised.value.kind == "rate_limit" and clock.sleeps == [10.0, 15.0]
    assert embedder.attempts == 3 and len(provider.calls) == 3


def test_a_retry_delay_longer_than_allowed_stops_without_waiting():
    embedder, clock = make(Provider(per_minute("3600s")), max_retries=2, backoff_max_seconds=90)
    with pytest.raises(EmbeddingError, match="asks to wait 3600s") as raised:
        embedder.embed_documents(["a"])
    assert raised.value.kind == "rate_limit" and clock.sleeps == [] and embedder.attempts == 1


@pytest.mark.parametrize("error", [
    RateLimitError(google_429("EmbedContentRequestsPerDayPerProjectPerModel-FreeTier", limit="1000")),
    RateLimitError(google_429("EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier", limit="0")),
    HttpError("PERMISSION_DENIED", 403), AuthenticationError("bad key"),
])
def test_permanent_failures_are_never_retried(error):
    provider = Provider(error)
    embedder, clock = make(provider, max_retries=3)
    with pytest.raises(EmbeddingError) as raised:
        embedder.embed_documents(["a"])
    assert not raised.value.retryable and len(provider.calls) == 1 and clock.sleeps == []


def test_requests_are_spaced_by_the_minimum_interval():
    embedder, clock = make(Provider(), batch_size=1, min_seconds_between_requests=21)
    embedder.embed_documents(["a", "b", "c"])
    assert clock.sleeps == [21.0, 21.0] and embedder.attempts == 3


def test_request_cap_stops_before_sending_more():
    provider = Provider()
    embedder, _ = make(provider, batch_size=1, max_requests=2)
    with pytest.raises(EmbeddingError, match="request cap reached") as raised:
        embedder.embed_documents(["a", "b", "c"])
    assert raised.value.kind == "budget" and len(provider.calls) == 2
    blocked, _ = make(Provider(), max_requests=0)
    with pytest.raises(EmbeddingError, match="request cap"):
        blocked.embed_query("q")


def test_retries_count_against_the_cap():
    provider = Provider(per_minute("1s"), per_minute("1s"))
    embedder, _ = make(provider, max_retries=3, max_requests=2)
    with pytest.raises(EmbeddingError, match="request cap"):
        embedder.embed_documents(["a"])
    assert len(provider.calls) == 2


def test_invalid_max_requests_and_new_settings_are_rejected():
    with pytest.raises(ValueError):
        LiteLLMEmbedder(EmbeddingConfig(), max_requests=-1)
    for bad in ({"max_retries": 6}, {"min_seconds_between_requests": -1}, {"backoff_max_seconds": True},
                {"max_batch_tokens": 99}, {"max_batch_tokens": 1000, "max_input_chars": 6000}):
        with pytest.raises(ValueError):
            EmbeddingConfig(**bad)


# ---------------------------------------------------------------- batch splitting

def test_batches_respect_text_and_token_limits_in_order():
    texts = ["x" * 300] * 5  # 100 estimated tokens each
    assert split_batches(texts, 2, 10_000) == [[0, 1], [2, 3], [4]]
    assert split_batches(texts, 100, 250) == [[0, 1], [2, 3], [4]]
    assert split_batches(["x" * 3000, "y"], 100, 500) == [[0], [1]]  # an oversized text goes alone
    assert split_batches([], 10, 100) == []


def test_embedder_sends_one_request_per_planned_batch():
    provider = Provider()
    embedder, _ = make(provider, batch_size=20, max_batch_tokens=1000, max_input_chars=3000)
    texts = ["word " * 120] * 7  # 200 estimated tokens each -> 5 per batch
    assert embedder.batches(texts) == [[0, 1, 2, 3, 4], [5, 6]]
    assert len(embedder.embed_documents(texts)) == 7 and [len(c["input"]) for c in provider.calls] == [5, 2]


# ---------------------------------------------------------------- the real LiteLLM 429 path (HTTP intercepted)

def keep_litellm_offline(monkeypatch, litellm):
    """The same offline protection as tests/unit/test_rag_embeddings.py: the pinned LiteLLM (1.106.6) does not bundle
    the cl100k_base tokenizer and downloads it in two places. (1) litellm.embedding() loads the default encoding
    eagerly via litellm.main._get_encoding() and passes it to the Gemini handler, which does not use it: pre-fill that
    cache with a stub that fails the test if it is ever used. (2) The Gemini response parser counts prompt tokens with
    token_counter(): switch it off with the supported litellm.disable_token_counter flag (token counts are not
    asserted here)."""
    class _UnusedEncoding:
        def __getattr__(self, name):
            raise AssertionError(f"LiteLLM used the stub tokenizer ({name}); this test must stay offline")

    monkeypatch.setattr(litellm.main, "_encoding_cache", _UnusedEncoding())
    monkeypatch.setattr(litellm, "disable_token_counter", True)


def test_real_litellm_429_is_classified_retried_and_redacted(monkeypatch):
    import httpx
    import litellm
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    keep_litellm_offline(monkeypatch, litellm)
    responses = [(429, json.loads(google_429("EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier", retry="3s"))),
                 (200, {"embeddings": [{"values": [0.5] * 768}]})]
    sent = []

    def fake_send(self, request, **kwargs):  # the network layer: LiteLLM's own error handling runs unchanged
        status, body = responses.pop(0)
        sent.append(status)
        return httpx.Response(status, json=body, request=request)

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    clock = Clock()
    embedder = LiteLLMEmbedder(EmbeddingConfig(max_retries=1), embedding=litellm.embedding,
                               cost=lambda r: None, sleep=clock.sleep, clock=clock)
    vectors = embedder.embed_documents(["Lockout steps"])
    assert sent == [429, 200] and clock.sleeps == [3.0] and len(vectors[0]) == 768


def test_real_litellm_daily_quota_is_permanent(monkeypatch):
    import httpx
    import litellm
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    keep_litellm_offline(monkeypatch, litellm)
    body = json.loads(google_429("EmbedContentRequestsPerDayPerProjectPerModel-FreeTier", limit="1000"))
    calls = []

    def fake_send(self, request, **kwargs):
        calls.append(str(request.url))
        return httpx.Response(429, json=body, request=request)

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    clock = Clock()
    embedder = LiteLLMEmbedder(EmbeddingConfig(max_retries=2), embedding=litellm.embedding,
                               sleep=clock.sleep, clock=clock)
    with pytest.raises(EmbeddingError) as raised:
        embedder.embed_documents(["a"])
    message = str(raised.value)
    assert raised.value.kind == "quota_exhausted" and len(calls) == 1 and clock.sleeps == []
    assert "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier" in message and FAKE_KEY not in message
