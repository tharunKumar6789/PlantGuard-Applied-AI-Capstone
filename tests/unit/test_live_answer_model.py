"""M4 P6.0 unit tests: the real answer-model adapter with a fake client (no network)."""

import inspect
import json
from pathlib import Path

import pytest

from capstone.rag import live_answer_model as lam
from capstone.rag.answer_models import reply_json
from evaluation.p6.fakes import FakeCompletion, QuotaError, RateLimitError

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = lam.LiveModelSettings("gemini/gemini-flash-lite-latest")
MESSAGES = [{"role": "system", "content": "prompt"},
            {"role": "user", "content": 'Answer.\n{"question": "q?", "evidence": []}'}]


def ticking_clock():
    times = iter([10.0, 10.25, 20.0, 20.5, 30.0, 30.75])
    return lambda: next(times)


def test_request_is_one_json_call_with_temperature_0_400_tokens_no_thinking_no_retries():
    kwargs = lam.LiteLLMAnswerModel(SETTINGS).request_kwargs(MESSAGES)
    assert kwargs["model"] == "gemini/gemini-flash-lite-latest" and kwargs["temperature"] == 0.0
    assert kwargs["max_tokens"] == 400 and kwargs["num_retries"] == 0
    assert kwargs["response_format"] == {"type": "json_object"} and kwargs["reasoning_effort"] == "disable"
    assert kwargs["messages"] == MESSAGES and kwargs["messages"] is not MESSAGES
    assert not {k for k in kwargs if "key" in k.lower() or "token" in k.lower() and k != "max_tokens"}
    no_thinking = lam.LiteLLMAnswerModel(lam.LiveModelSettings("gemini/x", disable_thinking=False, seed=7))
    assert "reasoning_effort" not in no_thinking.request_kwargs(MESSAGES)
    assert no_thinking.request_kwargs(MESSAGES)["seed"] == 7


def test_generate_returns_the_reply_and_records_usage_latency_and_models():
    fake = FakeCompletion(resolved_model="gemini-2.5-flash-lite", reasoning_tokens=3)
    fake_reply = reply_json("x [a#s1-01].", ["a#s1-01"])
    model = lam.LiteLLMAnswerModel(SETTINGS, completion=lambda **kw: _response(fake, kw, fake_reply),
                                   clock=ticking_clock())
    reply = model.generate(MESSAGES)
    assert reply.text == fake_reply and reply.model == SETTINGS.model and reply.input_tokens > 0
    record = model.last_call
    assert (record.requested_model, record.resolved_model) == ("gemini/gemini-flash-lite-latest",
                                                               "gemini-2.5-flash-lite")
    assert record.reasoning_tokens == 3 and record.latency_s == pytest.approx(0.25) and record.ok
    assert record.finish_reason == "stop" and len(fake.calls) == 1
    assert model.name == SETTINGS.model


def _response(fake, kwargs, text):
    response = fake(**kwargs)
    response.choices[0].message.content = text
    return response


@pytest.mark.parametrize("error, kind", [(RateLimitError("429 rate limited"), "rate_limit"),
                                         (QuotaError(), "quota_exhausted"),
                                         (TimeoutError("timed out"), "request")])
def test_provider_errors_are_classified_recorded_and_never_retried(error, kind):
    fake = FakeCompletion(fail_at={1: error})
    model = lam.LiteLLMAnswerModel(SETTINGS, completion=fake, clock=ticking_clock())
    with pytest.raises(lam.AnswerProviderError) as raised:
        model.generate(MESSAGES)
    assert raised.value.kind == kind and len(fake.calls) == 1  # one attempt, no retry
    assert model.last_call.error_kind == kind and not model.last_call.ok
    assert raised.value.record is model.last_call


def test_error_messages_are_redacted():
    secret = "AIza" + "x" * 35

    def failing(**kwargs):
        raise RuntimeError(f"bad request with key {secret} at C:\\Users\\someone\\file")

    model = lam.LiteLLMAnswerModel(SETTINGS, completion=failing)
    with pytest.raises(lam.AnswerProviderError) as raised:
        model.generate(MESSAGES)
    assert secret not in str(raised.value) and "Users" not in str(raised.value)


def test_missing_usage_and_content_are_reported_as_unknown_not_invented():
    model = lam.LiteLLMAnswerModel(SETTINGS, completion=lambda **kw: {"model": "m", "choices": [{"message": {}}]})
    reply = model.generate(MESSAGES)
    assert reply.text is None and reply.input_tokens == 0
    assert model.last_call.input_tokens is None and model.last_call.output_tokens is None


@pytest.mark.parametrize("kwargs", [{"model": "no-provider"}, {"model": "gemini/x", "temperature": 3},
                                    {"model": "gemini/x", "max_tokens": 0}, {"model": "gemini/x", "max_tokens": True},
                                    {"model": "gemini/x", "timeout_seconds": 0},
                                    {"model": "gemini/x", "disable_thinking": "yes"},
                                    {"model": "gemini/x", "seed": 1.5}])
def test_invalid_settings_are_rejected(kwargs):
    with pytest.raises(ValueError):
        lam.LiveModelSettings(**kwargs)


def test_adapter_never_uses_answer_repair():
    source = inspect.getsource(lam)
    assert "complete_structured(" not in source.replace("``llm.client.complete_structured``", "")
    assert "max_repair_attempts" not in source


def test_adapter_works_with_the_p4_pipeline():
    from capstone.rag import answer as an
    from capstone.rag import rerank as rr
    from capstone.rag import retrieval as rt
    from test_rag_answer import CHUNKS, REGISTRY  # the P4 fixture corpus (reused, not modified)

    retriever = rt.HybridRetriever(CHUNKS, config=rt.RetrievalConfig(dense=rt.DenseConfig(enabled=False)),
                                   registry=REGISTRY)
    reranker = rr.Reranker(rr.RerankConfig(), lexical=retriever.config.lexical)
    fake = FakeCompletion()
    model = lam.LiteLLMAnswerModel(SETTINGS, completion=fake)
    config = an.AnswerConfig(min_lexical_score=0.5, prompt_path=ROOT / "prompts/rag.md")
    result = an.answer_question("What torque do the M16 casing bolts on VPW-PUMP-CENT-02 need?", retriever=retriever,
                                reranker=reranker, model=model, config=config)
    assert result.status == "answered" and result.model == SETTINGS.model and len(fake.calls) == 1
    sent = json.loads(fake.calls[0]["messages"][1]["content"].split("\n", 1)[1])
    assert set(sent) == {"question", "evidence"}
    failing = lam.LiteLLMAnswerModel(SETTINGS, completion=FakeCompletion(fail_at={1: RateLimitError("429")}))
    error = an.answer_question("What torque do the M16 casing bolts on VPW-PUMP-CENT-02 need?", retriever=retriever,
                               reranker=reranker, model=failing, config=config)
    assert error.status == "abstained" and error.reason == "model_error"
    assert error.issues == ("model_error:AnswerProviderError",)
