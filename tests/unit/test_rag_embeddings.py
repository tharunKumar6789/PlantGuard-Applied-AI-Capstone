"""M3 Phase 3: embedding configuration, fake embedder, LiteLLM embedder (offline; no API calls)."""

import math
import subprocess
import sys
from pathlib import Path

import pytest

from capstone.rag.embeddings import (
    EmbeddingConfig,
    EmbeddingError,
    FakeEmbedder,
    LiteLLMEmbedder,
    check_vectors,
    estimate_tokens,
    load_embedding_config,
)

ROOT = Path(__file__).resolve().parents[2]
FAKE_KEY = "AIza" + "x" * 35  # shaped like a Google key, used only to prove redaction


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


# ---------------------------------------------------------------- configuration

def test_repository_embedding_config_matches_the_approved_design():
    config = load_embedding_config()
    assert config == EmbeddingConfig(model="gemini/gemini-embedding-001", dimension=768, batch_size=20,
                                     document_task_type="RETRIEVAL_DOCUMENT", query_task_type="RETRIEVAL_QUERY",
                                     request_timeout_seconds=60, max_input_chars=6000, max_batch_tokens=8000,
                                     min_seconds_between_requests=21, max_retries=2, backoff_base_seconds=30,
                                     backoff_max_seconds=90)


@pytest.mark.parametrize("kwargs", [{"model": ""}, {"dimension": 7}, {"dimension": True}, {"batch_size": 101},
                                    {"batch_size": 0}, {"max_input_chars": 50}, {"request_timeout_seconds": 0}])
def test_invalid_embedding_config_is_rejected(kwargs):
    with pytest.raises(ValueError):
        EmbeddingConfig(**kwargs)


@pytest.mark.parametrize("text, message", [
    ("chunking: {max_chars: 1500}", "missing or has unknown keys"),
    ("embeddings: {model: m, dimension: 768, api_key: secret}", "missing or has unknown keys"),
    ("embeddings: {dimension: 3}", "invalid embeddings configuration"),
])
def test_bad_embedding_config_file(tmp_path, text, message):
    (tmp_path / "rag.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(EmbeddingError, match=message):
        load_embedding_config("rag.yaml", root=tmp_path)


def test_config_holds_no_api_key():
    import yaml

    text = (ROOT / "configs/rag.yaml").read_text(encoding="utf-8")

    def keys(node):
        if isinstance(node, dict):
            for key, value in node.items():
                yield str(key).lower()
                yield from keys(value)

    assert "AIza" not in text
    import re

    secret_name = re.compile(r"(?:key|token|secret|password|passwd|credentials?)$")  # as for .env names
    assert not [k for k in keys(yaml.safe_load(text)) if secret_name.search(k)]


# ---------------------------------------------------------------- fake embedder

def test_fake_embeddings_are_deterministic_normalised_and_sized():
    embedder = FakeEmbedder(dimension=64)
    first = embedder.embed_documents(["Lockout isolation steps", "Pump vibration"])
    assert first == FakeEmbedder(dimension=64).embed_documents(["Lockout isolation steps", "Pump vibration"])
    assert all(len(v) == 64 and abs(math.sqrt(sum(x * x for x in v)) - 1) < 1e-9 for v in first)
    assert embedder.embed_query("Pump vibration") == first[1]
    assert embedder.usage.requests == 2 and embedder.usage.texts == 3


def test_fake_embeddings_rank_shared_words_higher():
    embedder = FakeEmbedder()
    query = embedder.embed_query("lockout energy isolation")
    near, far = embedder.embed_documents(["energy isolation by lockout", "spare parts reorder point"])
    assert cosine(query, near) > cosine(query, far)


def test_fake_embedding_of_symbols_only_text_is_still_a_valid_vector():
    vector = FakeEmbedder(dimension=16).embed_query("***")
    assert len(vector) == 16 and any(vector)


@pytest.mark.parametrize("texts, message", [
    ([""], "text 0 is empty"), (["ok", "   "], "text 1 is empty"), ([None], "text 0 is empty"),
    (["x" * 6001], "limit 6000"), ("a single string", "not a single string"),
])
def test_bad_inputs_are_rejected_not_truncated(texts, message):
    with pytest.raises(EmbeddingError, match=message):
        FakeEmbedder().embed_documents(texts)


def test_empty_list_gives_no_vectors():
    assert FakeEmbedder().embed_documents([]) == []


# ---------------------------------------------------------------- vector validation

@pytest.mark.parametrize("vectors, message", [
    ([[0.1, 0.2]], "expected 2 vectors"), ("nope", "expected 2 vectors"),
    ([[0.1, 0.2], [0.1]], "vector 1 has dimension 1"), ([[0.1, float("nan")], [0.1, 0.2]], "non-finite"),
    ([[0.1, float("inf")], [0.1, 0.2]], "non-finite"), ([[True, 0.2], [0.1, 0.2]], "non-numeric"),
    ([["a", 0.2], [0.1, 0.2]], "non-numeric"), ([[0.0, 0.0], [0.1, 0.2]], "all zeros"),
    ([None, [0.1, 0.2]], "vector 0 has dimension"),
])
def test_invalid_vectors_are_rejected(vectors, message):
    with pytest.raises(EmbeddingError, match=message):
        check_vectors(vectors, 2, 2)


def test_valid_vectors_become_floats():
    assert check_vectors([[1, 2], (0.5, -1)], 2, 2) == [[1.0, 2.0], [0.5, -1.0]]


# ---------------------------------------------------------------- LiteLLM embedder (injected transport)

class FakeProvider:
    """Records each embedding(**kwargs) call and answers like LiteLLM's EmbeddingResponse."""

    def __init__(self, dimension=8, fail_on=None, shuffle=False, error=None):
        self.calls, self.dimension, self.fail_on, self.shuffle, self.error = [], dimension, fail_on, shuffle, error

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_on is not None and len(self.calls) == self.fail_on:
            raise self.error or RuntimeError("provider down")
        data = [{"object": "embedding", "index": i, "embedding": [float(i + 1)] * self.dimension}
                for i in range(len(kwargs["input"]))]
        if self.shuffle:
            data.reverse()
        return {"data": data, "usage": {"prompt_tokens": 10 * len(kwargs["input"])}}


def embedder(provider, **overrides):
    config = EmbeddingConfig(dimension=provider.dimension, **overrides)
    return LiteLLMEmbedder(config, embedding=provider, cost=lambda response: 0.001)


def test_request_arguments_use_the_configured_model_dimension_and_task_types():
    provider = FakeProvider()
    client = embedder(provider)
    client.embed_documents(["a", "b"])
    client.embed_query("q")
    document_call, query_call = provider.calls
    assert document_call == {"model": "gemini/gemini-embedding-001", "input": ["a", "b"], "dimensions": 8,
                             "timeout": 60, "task_type": "RETRIEVAL_DOCUMENT"}
    assert query_call["task_type"] == "RETRIEVAL_QUERY" and query_call["input"] == ["q"]
    assert not any("key" in name for call in provider.calls for name in call)


def test_texts_are_sent_in_batches_and_kept_in_order():
    provider = FakeProvider()
    vectors = embedder(provider, batch_size=100).embed_documents([f"t{i}" for i in range(250)])
    assert [len(c["input"]) for c in provider.calls] == [100, 100, 50]
    assert len(vectors) == 250 and vectors[0] == [1.0] * 8 and vectors[100] == [1.0] * 8


def test_response_order_follows_the_index_field():
    vectors = embedder(FakeProvider(shuffle=True)).embed_documents(["a", "b", "c"])
    assert vectors == [[1.0] * 8, [2.0] * 8, [3.0] * 8]


def test_usage_and_cost_are_accumulated():
    client = embedder(FakeProvider(), batch_size=2)
    client.embed_documents(["a", "b", "c"])
    assert (client.usage.requests, client.usage.texts, client.usage.input_tokens) == (2, 3, 30)
    assert client.usage.cost_usd == pytest.approx(0.002)


def test_unknown_cost_is_reported_as_unknown():
    client = LiteLLMEmbedder(EmbeddingConfig(dimension=8), embedding=FakeProvider(), cost=lambda r: None)
    client.embed_documents(["a"])
    assert client.usage.cost_usd is None


def test_provider_failure_gives_no_partial_result_and_redacts_secrets():
    provider = FakeProvider(fail_on=2, error=RuntimeError(f"401 invalid key {FAKE_KEY}"))
    with pytest.raises(EmbeddingError) as raised:
        embedder(provider, batch_size=1).embed_documents(["a", "b", "c"])
    assert "RuntimeError" in str(raised.value) and FAKE_KEY not in str(raised.value)
    assert len(provider.calls) == 2


@pytest.mark.parametrize("response, message", [
    ({"usage": {}}, "no data list"),
    ({"data": [{"index": 0, "embedding": [1.0] * 8}, {"index": 2, "embedding": [1.0] * 8}]}, "indexes"),
    ({"data": [{"index": 0, "embedding": [1.0] * 4}, {"index": 1, "embedding": [1.0] * 4}]}, "dimension 4"),
    ({"data": [{"index": 0, "embedding": [1.0] * 8}]}, "expected 2 vectors"),
])
def test_malformed_provider_responses_are_rejected(response, message):
    client = LiteLLMEmbedder(EmbeddingConfig(dimension=8), embedding=lambda **kw: response)
    with pytest.raises(EmbeddingError, match=message):
        client.embed_documents(["a", "b"])


def test_inputs_are_checked_before_any_request():
    provider = FakeProvider()
    with pytest.raises(EmbeddingError):
        embedder(provider).embed_documents(["fine", ""])
    assert provider.calls == []


def test_estimate_is_a_high_bound():
    assert estimate_tokens(["abcd", "abcdefg"]) == 2 + 3


def test_importing_and_building_the_embedder_does_not_import_litellm():
    code = ("import sys; from capstone.rag.embeddings import LiteLLMEmbedder, EmbeddingConfig; "
            "import capstone.rag.index; LiteLLMEmbedder(EmbeddingConfig()); "
            "print('litellm' in sys.modules)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert result.stdout.strip() == "False"


# ---------------------------------------------------------------- real LiteLLM, HTTP intercepted (offline)

def test_real_litellm_request_body_and_response_parsing(monkeypatch):
    """Runs the installed LiteLLM end to end with only the HTTP post replaced: no network."""
    import httpx
    import litellm
    from litellm.llms.custom_httpx.http_handler import HTTPHandler

    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    # Keep the test offline: the pinned LiteLLM (1.106.6) does not bundle the cl100k_base tokenizer and downloads it
    # in two places. (1) litellm.embedding() loads the default encoding eagerly via litellm.main._get_encoding()
    # and passes it to the Gemini handler, which does not use it: pre-fill that cache with a stub that fails the
    # test if it is ever used. (2) The Gemini response parser counts prompt tokens with token_counter(): switch it
    # off with the supported litellm.disable_token_counter flag (token counts are not asserted here).
    class _UnusedEncoding:
        def __getattr__(self, name):
            raise AssertionError(f"LiteLLM used the stub tokenizer ({name}); this test must stay offline")

    monkeypatch.setattr(litellm.main, "_encoding_cache", _UnusedEncoding())
    monkeypatch.setattr(litellm, "disable_token_counter", True)
    seen = {}

    def fake_post(self, url, data=None, json=None, params=None, headers=None, **kwargs):
        import json as json_module
        seen["url"], seen["headers"] = url, dict(headers or {})
        seen["body"] = json if json is not None else json_module.loads(data)
        count = len(seen["body"]["requests"])
        return httpx.Response(200, json={"embeddings": [{"values": [0.5] * 768} for _ in range(count)]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(HTTPHandler, "post", fake_post)
    client = LiteLLMEmbedder(EmbeddingConfig(), embedding=litellm.embedding)
    vectors = client.embed_documents(["Lockout steps", "Pump seal"])
    assert seen["url"].split("?")[0].endswith("/models/gemini-embedding-001:batchEmbedContents")
    assert FAKE_KEY not in seen["url"] and seen["headers"].get("x-goog-api-key") == FAKE_KEY
    assert [r["outputDimensionality"] for r in seen["body"]["requests"]] == [768, 768]
    assert [r["taskType"] for r in seen["body"]["requests"]] == ["RETRIEVAL_DOCUMENT"] * 2
    assert [r["content"]["parts"][0]["text"] for r in seen["body"]["requests"]] == ["Lockout steps", "Pump seal"]
    assert len(vectors) == 2 and all(len(v) == 768 for v in vectors)
    client.embed_query("which steps")
    assert seen["body"]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"
    assert client.usage.requests == 2


def test_cost_uses_litellm_price_and_falls_back_to_the_token_price():
    from capstone.rag.embeddings import _litellm_embedding_cost

    class Response:
        def __init__(self, hidden):
            self._hidden_params = hidden
            self.usage = {"prompt_tokens": 1000}

    class FakeLiteLLM:
        @staticmethod
        def cost_per_token(model, prompt_tokens, completion_tokens):
            assert model == "gemini/gemini-embedding-001" and completion_tokens == 0
            return prompt_tokens * 1.5e-07, 0.0

    cost = _litellm_embedding_cost(FakeLiteLLM, "gemini/gemini-embedding-001")
    assert cost(Response({"response_cost": 0.25})) == 0.25
    assert cost(Response({})) == pytest.approx(0.00015)


def test_rate_limit_errors_keep_the_quota_details_beyond_the_truncation():
    body = ("429 RESOURCE_EXHAUSTED " + "x" * 400 + ' "quotaMetric": "generativelanguage.googleapis.com/'
            'embed_content_free_tier_requests", "quotaId": "EmbedContentRequestsPerMinutePerProject", '
            '"quotaValue": "100", "retryDelay": "41s"')
    provider = FakeProvider(fail_on=1, error=RuntimeError(body))
    with pytest.raises(EmbeddingError) as raised:
        embedder(provider).embed_documents(["a"])
    message = str(raised.value)
    assert "quotaId=EmbedContentRequestsPerMinutePerProject" in message and "retryDelay=41s" in message
    assert "quotaValue=100" in message and "embed_content_free_tier_requests" in message


def test_missing_configuration_file_is_reported(tmp_path):
    with pytest.raises(EmbeddingError, match="cannot read configuration"):
        load_embedding_config("absent.yaml", root=tmp_path)
