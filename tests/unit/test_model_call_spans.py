"""M7 model-call spans, pseudonymous request identity and the per-run KPI table (offline, fake models)."""

from __future__ import annotations

import json
import types

import pytest
from pydantic import BaseModel

from capstone import settings as cfg
from capstone.llm import client
from capstone.observability import kpis
from capstone.observability.logging import NullWriter
from capstone.observability.model_calls import (TracedAnswerModel, active_tracer, model_span, pseudonymous_user_id,
                                                request_identity, session_identifier, usage_attributes, use_tracer)
from capstone.observability.tracing import Tracer

SETTINGS = cfg.load_settings(environ={}, use_env_file=False)


class ListWriter:
    def __init__(self) -> None:
        self.records: list[dict] = []

    def write(self, record) -> bool:
        self.records.append(json.loads(json.dumps(record)))
        return True

    def spans(self, kind=None):
        return [r for r in self.records if r.get("type") == "span" and (kind is None or r["kind"] == kind)]


class Answer(BaseModel):
    asset: str


def reply(content, prompt_tokens=11, completion_tokens=4, model="gemini-served-x"):
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=content))],
        usage=types.SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens), model=model)


def queued(*replies):
    items = list(replies)

    def completion(**kwargs):
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    return completion


# --- identity ------------------------------------------------------------------------------------------------------


def test_the_user_pseudonym_is_stable_case_insensitive_and_never_the_name():
    first = pseudonymous_user_id("Ravi Kumar")
    assert first == pseudonymous_user_id("  ravi   KUMAR ") and first.startswith("user-") and len(first) == 21
    assert "ravi" not in first.lower() and first != pseudonymous_user_id("Ravi Kumar2")
    assert pseudonymous_user_id(None) == pseudonymous_user_id("  ") == "user-unknown"


def test_a_safe_session_id_is_kept_and_an_unsafe_one_replaced():
    assert session_identifier("shift-A.2026-12-12") == "shift-A.2026-12-12"
    for bad in (None, "", "has space", "x" * 65, "../etc", "<script>"):
        value = session_identifier(bad)
        assert value.startswith("sess-") and len(value) == 21
    assert request_identity("op", "s1").attributes() == {"user_id": pseudonymous_user_id("op"), "session_id": "s1"}


# --- model spans ---------------------------------------------------------------------------------------------------


def test_without_an_active_tracer_nothing_is_traced_and_the_call_is_unchanged():
    assert active_tracer() is None
    with model_span("x", "m") as span:
        span.set(a=1)
        span.fail("e")
    result = client.complete_structured([{"role": "user", "content": "q"}], Answer, settings=SETTINGS,
                                        completion=queued(reply('{"asset": "P-1"}')), cost=lambda r: 0.002)
    assert result.value.asset == "P-1"


def test_a_null_writer_tracer_is_treated_as_switched_off():
    with use_tracer(Tracer(NullWriter())), model_span("x", "m") as span:
        assert type(span).__name__ == "_NoSpan"


def test_each_structured_attempt_is_a_model_span_with_model_tokens_cost_status_and_identity():
    writer = ListWriter()
    tracer = Tracer(writer, run_id="run-1")
    identity = request_identity("Operator One", "sess-test")
    with use_tracer(tracer, identity), tracer.span("request", "request"):
        result = client.complete_structured(
            [{"role": "user", "content": "q"}], Answer, settings=SETTINGS,
            completion=queued(reply("not json", 20, 3), reply('{"asset": "P-1"}', 30, 5)), cost=lambda r: 0.001)
    assert result.value.asset == "P-1"
    spans = writer.spans("model")
    assert [s["attributes"]["attempt"] for s in spans] == [1, 2]
    root = writer.spans("request")[0]
    for span, (p, c) in zip(spans, [(20, 3), (30, 5)]):
        a = span["attributes"]
        assert span["name"] == "model.structured_output" and span["parent_id"] == root["span_id"]
        assert a["model"] == SETTINGS.llm.model and a["operation"] == "structured_output" and a["schema"] == "Answer"
        assert (a["prompt_tokens"], a["completion_tokens"], a["total_tokens"]) == (p, c, p + c)
        assert a["cost_usd"] == pytest.approx(0.001) and a["served_model"] == "gemini-served-x"
        assert a["user_id"] == identity.user_id and a["session_id"] == "sess-test"
        assert span["status"] == "ok" and span["duration_ms"] >= 0
    assert "Operator" not in json.dumps(writer.records)


def test_a_failing_provider_call_gives_an_error_span_and_the_same_failed_result():
    writer = ListWriter()
    tracer = Tracer(writer)
    with use_tracer(tracer):
        result = client.complete_structured([{"role": "user", "content": "q"}], Answer, settings=SETTINGS,
                                            completion=queued(RuntimeError("provider down")), cost=lambda r: 0.0)
    assert not result.ok and result.value is None and "provider error" in result.errors[0]
    span = writer.spans("model")[0]
    assert span["status"] != "ok" and span["error_type"] == "RuntimeError"


def test_unreported_usage_stays_none_never_zero():
    assert usage_attributes(types.SimpleNamespace(usage=None)) == {
        "prompt_tokens": None, "completion_tokens": None, "total_tokens": None, "cost_usd": None, "served_model": None}
    partial = usage_attributes(types.SimpleNamespace(usage={"prompt_tokens": 5}), cost_usd=-1)
    assert partial["prompt_tokens"] == 5 and partial["total_tokens"] is None and partial["cost_usd"] is None
    assert usage_attributes(prompt_tokens=True, completion_tokens=2)["prompt_tokens"] is None


def test_the_answer_model_wrapper_labels_stand_ins_and_passes_the_reply_through():
    class Inner:
        model = "offline-extractive"

        def generate(self, messages):
            return types.SimpleNamespace(text="t", input_tokens=7, output_tokens=2)

    writer = ListWriter()
    with use_tracer(Tracer(writer)):
        out = TracedAnswerModel(Inner(), stand_in=True).generate([])
        TracedAnswerModel(Inner(), stand_in=False).generate([])
    assert out.text == "t" and TracedAnswerModel(Inner(), stand_in=True).model == "offline-extractive"
    stand_in, real = (s["attributes"] for s in writer.spans("model"))
    assert stand_in["stand_in"] is True and stand_in["cost_usd"] == 0.0 and stand_in["total_tokens"] == 9
    assert real["stand_in"] is False and real["cost_usd"] is None  # a real model's cost is never assumed
    with pytest.raises(TypeError):
        TracedAnswerModel(object(), stand_in=True)


# --- KPI table -----------------------------------------------------------------------------------------------------


def test_kpis_per_run_count_only_what_the_trace_holds(tmp_path):
    writer = ListWriter()
    for run_id, user in (("run-a", "alice"), ("run-b", "bob")):
        tracer = Tracer(writer, run_id=run_id)
        identity = request_identity(user, "s-" + run_id)
        with use_tracer(tracer, identity), tracer.span("request", "request", **identity.attributes()) as root:
            with model_span("structured_output", "m") as span:
                span.set(**usage_attributes(prompt_tokens=10, completion_tokens=5, cost_usd=0.01))
            if run_id == "run-b":
                with model_span("answer", "m", stand_in=True) as span:
                    span.set(**usage_attributes())
                with tracer.span("erp.find_spare_parts", "dependency") as dep:
                    dep.set(attempts=3)
                    dep.fail("unavailable")
                root.set(fallbacks=1)
    path = tmp_path / "traces.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in writer.records) + "\nnot json\n", encoding="utf-8")
    rows = {r["run_id"]: r for r in kpis.run_kpis(kpis.read_spans(path))}
    a, b = rows["run-a"], rows["run-b"]
    assert (a["requests"], a["requests_ok"], a["model_calls"], a["total_tokens"], a["cost_usd"]) == (1, 1, 1, 15, 0.01)
    assert a["users"] == [pseudonymous_user_id("alice")] and a["sessions"] == ["s-run-a"]
    assert b["model_calls"] == 2 and b["stand_in_model_calls"] == 1 and b["tokens_not_reported"] == 1
    assert b["cost_not_reported"] == 1 and b["cost_usd"] == 0.01
    assert (b["dependency_calls"], b["dependency_calls_failed"], b["retries"], b["fallbacks"]) == (1, 1, 2, 1)
    table = kpis.render_markdown(list(rows.values()), source="traces.jsonl")
    assert table.count("\n| run-") == 2 and all(column in table for column in kpis.KPI_COLUMNS)


def test_a_stand_in_context_labels_every_model_span_and_injection_is_recorded():
    writer = ListWriter()
    with use_tracer(Tracer(writer), stand_in_models=True):
        client.complete_structured([{"role": "user", "content": "q"}], Answer, settings=SETTINGS,
                                   completion=queued(reply('{"asset": "P-1"}')), cost=lambda r: 0.0)
        with model_span("answer", "m", stand_in=False):  # an explicit label is kept
            pass
    structured, explicit = (s["attributes"] for s in writer.spans("model"))
    assert structured["stand_in"] is True and structured["injected_completion"] is True
    assert explicit["stand_in"] is False
    plain = ListWriter()
    with use_tracer(Tracer(plain)):
        client.complete_structured([{"role": "user", "content": "q"}], Answer, settings=SETTINGS,
                                   completion=queued(reply('{"asset": "P-1"}')), cost=lambda r: 0.0)
    assert "stand_in" not in plain.spans("model")[0]["attributes"]
