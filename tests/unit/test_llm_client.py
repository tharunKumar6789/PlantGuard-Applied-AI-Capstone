"""Unit tests for capstone.llm.client with mocked completions. No network, no real keys."""

import json
import os
import subprocess
import sys
import types

import pytest
from pydantic import BaseModel

from capstone import settings as cfg
from capstone.llm import client
from capstone.schemas.intake import TextExtraction

GEMINI = cfg.load_settings(environ={}, use_env_file=False)
GROQ_MODEL = "groq/openai/gpt-oss-20b"
GROQ = cfg.load_settings(environ={"LLM_MODEL": GROQ_MODEL}, use_env_file=False)
FAKE_KEY = "fake-provider-key-0123456789"


class Answer(BaseModel):
    asset: str
    vibration_mm_s: float | None = None


def response(content, prompt_tokens=10, completion_tokens=5, **message_extra):
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=content, **message_extra))],
        usage=types.SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
    )


class BadRequestError(Exception):
    """Stands in for litellm.BadRequestError; str() has the same shape (provider body included)."""


def groq_rejected_json(failed_generation='{"asset": "A", "vibration_mm_s": 7.9'):
    body = json.dumps({"error": {
        "message": "Failed to generate JSON. Please adjust your prompt. See 'failed_generation' for more details.",
        "type": "invalid_request_error", "code": "json_validate_failed", "failed_generation": failed_generation}})
    return BadRequestError(f"litellm.BadRequestError: GroqException - {body}")


class FakeCompletion:
    """Returns queued replies (or raises queued exceptions) and records every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(copy_kwargs(kwargs))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply if not isinstance(reply, str) else response(reply)


def copy_kwargs(kwargs):
    return {**kwargs, "messages": [dict(m) for m in kwargs["messages"]]}


def run(fake, model=Answer, settings=GEMINI, cost=lambda r: 0.001, messages=None):
    messages = messages or [{"role": "user", "content": "pump P-101 vibrating at 7.9 mm/s"}]
    return client.complete_structured(messages, model, settings=settings, completion=fake, cost=cost)


# --- laziness and runtime order ---------------------------------------------------------


def test_importing_client_does_not_import_litellm():
    code = "import sys, capstone.llm.client; print('litellm' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_settings_prepared_before_litellm_import(monkeypatch):
    order = []
    fake_litellm = types.SimpleNamespace(
        completion=FakeCompletion('{"asset": "VPW-PUMP-CENT-01"}'), completion_cost=lambda **kw: 0.0
    )
    monkeypatch.setattr(client, "get_settings", lambda: order.append("settings") or GEMINI)
    monkeypatch.setattr(client.importlib, "import_module", lambda name: order.append(f"import {name}") or fake_litellm)
    result = client.complete_structured([{"role": "user", "content": "x"}], Answer)
    assert result.ok
    assert "import litellm" in order
    assert order.index("settings") < order.index("import litellm")


def test_injected_backend_never_imports_litellm(monkeypatch):
    monkeypatch.setattr(client.importlib, "import_module", lambda name: pytest.fail("litellm imported"))
    assert run(FakeCompletion('{"asset": "A"}')).ok


# --- request built from configuration ---------------------------------------------------


def test_request_uses_configured_model_and_parameters():
    fake = FakeCompletion('{"asset": "A"}')
    run(fake)
    call = fake.calls[0]
    assert call["model"] == "gemini/gemini-flash-latest"
    assert call["temperature"] == GEMINI.llm.temperature
    assert call["timeout"] == GEMINI.llm.request_timeout_seconds
    assert call["response_format"] == {"type": "json_object"}
    assert call["num_retries"] == 0


@pytest.mark.parametrize(("settings", "model"), [(GEMINI, "gemini/gemini-flash-latest"), (GROQ, GROQ_MODEL)])
def test_provider_selected_by_configuration_only(settings, model):
    fake = FakeCompletion('{"asset": "A"}')
    result = run(fake, settings=settings)
    assert fake.calls[0]["model"] == model and result.model == model


def test_schema_instruction_added_and_caller_messages_untouched():
    messages = [{"role": "system", "content": "You read maintenance logs."}, {"role": "user", "content": "log"}]
    snapshot = json.loads(json.dumps(messages))
    fake = FakeCompletion('{"asset": "A"}')
    run(fake, messages=messages)
    sent = fake.calls[0]["messages"]
    assert sent[0]["role"] == "system" and "JSON schema" in sent[0]["content"]
    assert json.loads(sent[0]["content"].split("schema: ", 1)[1]) == Answer.model_json_schema()
    assert sent[1:] == messages and messages == snapshot


# --- success ----------------------------------------------------------------------------


def test_valid_reply_returns_typed_value_and_usage():
    result = run(FakeCompletion(response('{"asset": "VPW-PUMP-CENT-01", "vibration_mm_s": 7.9}', 120, 30)))
    assert result.ok and result.errors == () and result.attempts == 1
    assert isinstance(result.value, Answer) and result.value.vibration_mm_s == 7.9
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (120, 30)
    assert result.usage.cost_usd == pytest.approx(0.001)
    assert result.usage.latency_seconds >= 0


@pytest.mark.parametrize("content", ['```json\n{"asset": "A"}\n```', '```\n{"asset": "A"}\n```', '  {"asset": "A"}  '])
def test_code_fences_and_whitespace_tolerated(content):
    assert run(FakeCompletion(content)).value == Answer(asset="A")


def test_text_extraction_schema_round_trip():
    reply = json.dumps({"text_readings": {"vibration_mm_s": 14.8}, "text_asset_reference": "CNC_MILL_01", "contradictions": []})
    result = run(FakeCompletion(reply), model=TextExtraction)
    assert result.ok and result.value.text_readings.vibration_mm_s == 14.8


# --- repair loop ------------------------------------------------------------------------


def test_invalid_json_is_repaired():
    fake = FakeCompletion("not json at all", '{"asset": "A"}')
    result = run(fake)
    assert result.ok and result.attempts == 2
    assert result.errors[0].startswith("attempt 1: invalid JSON")
    repair = fake.calls[1]["messages"]
    assert repair[-2] == {"role": "assistant", "content": "not json at all"}
    assert repair[-1]["role"] == "user" and "rejected: invalid JSON" in repair[-1]["content"]


def test_schema_violation_is_repaired():
    fake = FakeCompletion('{"vibration_mm_s": 7.9}', '{"asset": "A", "vibration_mm_s": 7.9}')
    result = run(fake)
    assert result.ok and result.attempts == 2
    assert "schema validation failed: asset: Field required" in result.errors[0]


def test_extra_keys_from_llm_trigger_repair():
    bad = json.dumps({"text_readings": {}, "diagnosis": "bearing wear"})
    result = run(FakeCompletion(bad, "{}"), model=TextExtraction)
    assert result.ok and result.attempts == 2 and "diagnosis" in result.errors[0]


@pytest.mark.parametrize("content", [None, "", "   "])
def test_empty_reply_is_treated_as_invalid(content):
    result = run(FakeCompletion(response(content), '{"asset": "A"}'))
    assert result.ok and "empty response" in result.errors[0]


def test_repair_loop_is_bounded_and_fails_explicitly():
    attempts = 1 + GEMINI.llm.max_repair_attempts
    fake = FakeCompletion(*["nope"] * attempts)
    result = run(fake)
    assert not result.ok and result.value is None
    assert result.attempts == attempts == len(fake.calls)
    assert len(result.errors) == attempts


def test_zero_repair_attempts_means_single_try():
    settings = GEMINI.model_copy(update={"llm": GEMINI.llm.model_copy(update={"max_repair_attempts": 0})})
    fake = FakeCompletion("nope")
    result = run(fake, settings=settings)
    assert not result.ok and result.attempts == 1 and len(fake.calls) == 1


def test_usage_and_cost_summed_across_attempts():
    fake = FakeCompletion(response("nope", 100, 20), response('{"asset": "A"}', 150, 25))
    result = run(fake, cost=lambda r: 0.002)
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (250, 45)
    assert result.usage.cost_usd == pytest.approx(0.004)


def test_served_model_and_fingerprint_are_kept_per_reply_when_the_provider_sends_them():
    first = response("nope", 100, 20)
    first.model = "gemini-2.5-flash-lite"
    second = response('{"asset": "A"}', 150, 25)
    second.model, second.system_fingerprint = "gemini-2.5-flash-lite", "fp_abc"
    result = run(FakeCompletion(first, second))
    assert result.ok and result.usage.served_models == ("gemini-2.5-flash-lite", "gemini-2.5-flash-lite")
    assert result.usage.system_fingerprints == ("fp_abc",)  # only replies that carried one


def test_served_model_is_never_invented_when_the_provider_sends_none():
    result = run(FakeCompletion(response('{"asset": "A"}')))  # no model attribute on the reply
    assert result.ok and result.usage.served_models == () and result.usage.system_fingerprints == ()
    blank = response('{"asset": "A"}')
    blank.model, blank.system_fingerprint = "  ", None
    result = run(FakeCompletion(blank))
    assert result.usage.served_models == () and result.usage.system_fingerprints == ()
    # a rejected reply (Groq JSON mode) has no response object and therefore adds nothing
    repaired = response('{"asset": "A"}')
    repaired.model = "openai/gpt-oss-20b"
    result = run(FakeCompletion(groq_rejected_json(), repaired), settings=GROQ)
    assert result.ok and result.attempts == 2 and result.usage.served_models == ("openai/gpt-oss-20b",)


def test_llm_usage_keeps_its_positional_shape_for_older_callers():
    usage = client.LLMUsage(10, 5, 0.5, 0.001)
    assert (usage.prompt_tokens, usage.completion_tokens, usage.latency_seconds, usage.cost_usd) == (10, 5, 0.5, 0.001)
    assert usage.served_models == () and usage.system_fingerprints == ()


def test_long_error_messages_are_truncated():
    huge = '{"asset": ' + '"' + "x" * 5000
    result = run(FakeCompletion(huge, '{"asset": "A"}'))
    assert len(result.errors[0]) <= len("attempt 1: ") + 300


# --- provider failures and safe errors --------------------------------------------------


def test_provider_error_fails_immediately_without_repair():
    fake = FakeCompletion(TimeoutError("read timed out"), '{"asset": "A"}')
    result = run(fake)
    assert not result.ok and result.attempts == 1 and len(fake.calls) == 1
    assert result.errors == ("attempt 1: provider error: TimeoutError: read timed out",)


def test_provider_error_after_repair_keeps_earlier_errors():
    result = run(FakeCompletion("nope", ConnectionError("reset")))
    assert not result.ok and result.attempts == 2
    assert "invalid JSON" in result.errors[0] and "ConnectionError" in result.errors[1]


def test_api_keys_are_redacted_from_provider_errors(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    result = run(FakeCompletion(PermissionError(f"invalid key {FAKE_KEY} for model")))
    assert FAKE_KEY not in " ".join(result.errors)
    assert "[REDACTED]" in result.errors[0]


# --- cost tracking ----------------------------------------------------------------------


def test_unknown_cost_is_none_not_an_error():
    def no_price(_):
        raise ValueError("model not mapped")

    result = run(FakeCompletion('{"asset": "A"}'), cost=no_price)
    assert result.ok and result.usage.cost_usd is None


def test_cost_unknown_if_any_attempt_unknown():
    costs = iter([0.001, None])
    result = run(FakeCompletion("nope", '{"asset": "A"}'), cost=lambda r: next(costs))
    assert result.ok and result.usage.cost_usd is None


def test_missing_usage_counts_as_zero_tokens():
    reply = types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content='{"asset": "A"}'))], usage=None
    )
    result = run(FakeCompletion(reply))
    assert result.ok and (result.usage.prompt_tokens, result.usage.completion_tokens) == (0, 0)


# --- Groq (groq/openai/gpt-oss-20b) -----------------------------------------------------


def test_groq_model_name_is_accepted_and_selects_groq():
    assert GROQ.llm.model == GROQ_MODEL and GROQ.llm.provider == "groq"


def test_groq_request_uses_json_object_mode_and_mentions_json():
    fake = FakeCompletion('{"asset": "A"}')
    run(fake, settings=GROQ)
    call = fake.calls[0]
    assert call["model"] == GROQ_MODEL and call["response_format"] == {"type": "json_object"}
    assert call["num_retries"] == 0
    assert "JSON" in call["messages"][0]["content"]  # Groq JSON mode requires the word in the prompt


def test_groq_rejected_json_is_repaired_not_a_provider_error():
    secret_output = '{"asset": "SECRET-PARTIAL-OUTPUT"'
    fake = FakeCompletion(groq_rejected_json(secret_output), '{"asset": "A"}')
    result = run(fake, settings=GROQ)
    assert result.ok and result.attempts == 2 and len(fake.calls) == 2
    assert result.errors == ("attempt 1: invalid JSON: the provider rejected the generated JSON (json_validate_failed)",)
    repair = fake.calls[1]["messages"]
    assert repair[:-1] == fake.calls[0]["messages"]  # only the repair request is added
    assert repair[-1]["role"] == "user" and "json_validate_failed" in repair[-1]["content"]
    assert secret_output not in json.dumps(repair) and secret_output not in " ".join(result.errors)


def test_groq_rejected_json_every_time_fails_as_invalid_reply():
    attempts = 1 + GROQ.llm.max_repair_attempts
    fake = FakeCompletion(*[groq_rejected_json() for _ in range(attempts)])
    result = run(fake, settings=GROQ)
    assert not result.ok and result.value is None
    assert result.attempts == attempts == len(fake.calls) == len(result.errors)
    assert all("invalid JSON" in e and "provider error" not in e for e in result.errors)
    assert result.usage.cost_usd is None  # token use of a rejected generation is not reported


def test_groq_rejected_json_then_invalid_reply_then_success():
    settings = GROQ.model_copy(update={"llm": GROQ.llm.model_copy(update={"max_repair_attempts": 2})})
    fake = FakeCompletion(groq_rejected_json(), "nope", '{"asset": "A"}')
    result = run(fake, settings=settings)
    assert result.ok and result.attempts == 3
    assert "json_validate_failed" in result.errors[0] and "invalid JSON: Expecting value" in result.errors[1]


@pytest.mark.parametrize(
    "exc",
    [
        BadRequestError('litellm.BadRequestError: GroqException - {"error":{"code":"model_not_found"}}'),
        BadRequestError("litellm.RateLimitError: GroqException - Rate limit reached for model openai/gpt-oss-20b"),
    ],
)
def test_other_groq_errors_stay_provider_errors_without_retry(exc):
    fake = FakeCompletion(exc, '{"asset": "A"}')
    result = run(fake, settings=GROQ)
    assert not result.ok and result.attempts == 1 and len(fake.calls) == 1
    assert result.errors[0].startswith("attempt 1: provider error: BadRequestError:")


def test_groq_key_is_redacted_from_provider_errors(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", FAKE_KEY)
    result = run(FakeCompletion(PermissionError(f"Invalid API Key {FAKE_KEY}")), settings=GROQ)
    assert FAKE_KEY not in " ".join(result.errors) and "[REDACTED]" in result.errors[0]


def test_groq_reasoning_text_is_ignored():
    reply = response('{"asset": "A"}', reasoning_content="maybe pump 4", reasoning='{"asset": "B"}')
    result = run(FakeCompletion(reply), settings=GROQ)
    assert result.ok and result.value == Answer(asset="A") and result.attempts == 1


def test_pinned_litellm_supports_the_groq_request_offline():
    """Pinned LiteLLM with its bundled price map (no network, no keys): parameters and price."""
    code = (
        "import json, os\n"
        "os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'\n"
        "import litellm\n"
        f"provider, name = {GROQ_MODEL!r}.split('/', 1)\n"
        "params = litellm.get_supported_openai_params(model=name, custom_llm_provider=provider)\n"
        f"price = litellm.model_cost.get({GROQ_MODEL!r}, {{}})\n"
        "print(json.dumps({'params': params, 'in': price.get('input_cost_per_token'),"
        " 'out': price.get('output_cost_per_token')}))\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.endswith(cfg.API_KEY_SUFFIX)}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, env=env, check=True)
    info = json.loads(done.stdout.strip().splitlines()[-1])
    assert {"response_format", "temperature"} <= set(info["params"])
    assert info["in"] and info["out"]  # priced, so cost_usd is known for successful calls


# --- default LiteLLM pricing ------------------------------------------------------------


class FakeLiteLLM:
    """completion_cost knows only the listed response models; cost_per_token records its model."""

    def __init__(self, priced_response_models):
        self.priced = priced_response_models
        self.per_token_models = []

    def completion_cost(self, completion_response):
        if completion_response.model not in self.priced:
            raise Exception("This model isn't mapped yet.")
        return 0.5

    def cost_per_token(self, model, prompt_tokens, completion_tokens):
        self.per_token_models.append(model)
        return prompt_tokens * 0.001, completion_tokens * 0.01


def test_default_cost_prices_the_configured_model_when_the_response_model_is_unpriced():
    fake = FakeLiteLLM(priced_response_models=set())
    reply = response('{"asset": "A"}', 100, 20)
    reply.model = "openai/gpt-oss-20b"  # what Groq returns: no "groq/" prefix
    assert client._litellm_cost(fake, GROQ_MODEL)(reply) == pytest.approx(0.3)
    assert fake.per_token_models == [GROQ_MODEL]


def test_default_cost_uses_litellm_response_pricing_when_it_works():
    fake = FakeLiteLLM(priced_response_models={"gemini-flash-latest"})
    reply = response('{"asset": "A"}', 100, 20)
    reply.model = "gemini-flash-latest"
    assert client._litellm_cost(fake, "gemini/gemini-flash-latest")(reply) == 0.5
    assert fake.per_token_models == []  # Gemini path unchanged: no fallback


def test_real_litellm_prices_groq_and_gemini_responses_offline():
    """Pinned LiteLLM, bundled price map, no keys, no network: the regression from the Groq batch."""
    code = (
        "import json, os\n"
        "os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'True'\n"
        "import litellm\n"
        "from capstone.llm.client import _litellm_cost\n"
        "def reply(model, provider, p, c):\n"
        "    r = litellm.ModelResponse(model=model, choices=[{'message': {'role': 'assistant', 'content': '{}'}}],\n"
        "                              usage={'prompt_tokens': p, 'completion_tokens': c, 'total_tokens': p + c})\n"
        "    r._hidden_params['custom_llm_provider'] = provider\n"
        "    return r\n"
        "groq = reply('openai/gpt-oss-20b', None, 1304, 383)\n"
        "gem = reply('gemini-flash-lite-latest', 'gemini', 1309, 67)\n"
        "try:\n"
        "    litellm.completion_cost(completion_response=groq); before = 'priced'\n"
        "except Exception as exc:\n"
        "    before = type(exc).__name__\n"
        "print(json.dumps({'before': before,\n"
        f"    'groq': _litellm_cost(litellm, {GROQ_MODEL!r})(groq),\n"
        "    'price': litellm.model_cost['groq/openai/gpt-oss-20b'],\n"
        "    'gemini_direct': litellm.completion_cost(completion_response=gem),\n"
        "    'gemini': _litellm_cost(litellm, 'gemini/gemini-flash-lite-latest')(gem)}, default=str))\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.endswith(cfg.API_KEY_SUFFIX)}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, env=env, check=True)
    info = json.loads(done.stdout.strip().splitlines()[-1])
    assert info["before"] == "ModelNotMappedError"  # the bug: the response model alone is unpriced
    price = info["price"]
    assert info["groq"] == pytest.approx(1304 * price["input_cost_per_token"] + 383 * price["output_cost_per_token"])
    assert info["groq"] > 0
    assert info["gemini"] == info["gemini_direct"] == pytest.approx(0.0005602)  # stored value for PLANTGUARD-00000
