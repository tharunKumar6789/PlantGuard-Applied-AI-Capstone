"""Regression tests for incomplete requests (live finding: "How much will the downtime cost?" made
Gemini call calculate_downtime_cost with {} instead of asking for the missing values).

Two layers are tested offline: (1) the default instructions sent to the model ask it to request
missing values instead of calling a tool, and (2) whatever the model proposes, validation still
rejects incomplete calls, and only valid calls are offered for execution. Whether the model follows
the instructions can only be confirmed by the live test.
"""

import json
import types

import pytest

from capstone import settings as cfg
from capstone.llm import tool_calling as tc
from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure
from capstone.tools.registry import TOOLS
from capstone.tools.runner import run_tool

SETTINGS = cfg.load_settings(environ={}, use_env_file=False)
SCHEMAS = [entry.schema for entry in TOOLS.values()]
RULE = "give work_order_id alone, or downtime_hours with exactly one of asset_tag or criticality"


def model_proposes(arguments, name="calculate_downtime_cost", content=None, question="How much will the downtime cost?"):
    raw = types.SimpleNamespace(id="call_1", type="function",
                                function=types.SimpleNamespace(name=name, arguments=json.dumps(arguments)))
    message = types.SimpleNamespace(content=content, tool_calls=[raw])
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)], usage=None)
    return tc.request_tool_decision(question, SCHEMAS, settings=SETTINGS,
                                    completion=lambda **kw: reply, cost=lambda r: 0.0)


# --- layer 1: the instructions the model receives ------------------------------------------


def sent_messages(**kwargs):
    seen = {}

    def capture(**request):
        seen.update(request)
        raise RuntimeError("stop")

    tc.request_tool_decision("How much will the downtime cost?", SCHEMAS, settings=SETTINGS, completion=capture,
                             cost=lambda r: 0.0, **kwargs)
    return seen["messages"]


def test_default_instructions_are_sent_as_the_system_message():
    system, user = sent_messages()
    assert system == {"role": "system", "content": tc.default_system_prompt(SETTINGS)}
    assert user == {"role": "user", "content": "How much will the downtime cost?"}


def test_instructions_require_a_question_instead_of_an_incomplete_call():
    prompt = tc.default_system_prompt(SETTINGS)
    assert "If a needed value is missing or unclear, do not call the tool" in prompt
    assert "Never call a tool with empty arguments" in prompt
    assert "never guess or invent identifiers, hours, dates or other values" in prompt
    assert "one short question that names exactly what is missing and the accepted alternatives" in prompt
    assert "exactly one of two others" in prompt  # points the model at combination rules in descriptions


def test_instructions_set_today_and_keep_general_answers_and_defaults():
    prompt = tc.default_system_prompt(SETTINGS)
    assert f"Today's date is {SETTINGS.intake.reference_date.isoformat()}." in prompt
    assert "Answer general questions directly, without a tool" in prompt
    assert "leave out optional arguments so their defaults apply" in prompt


def test_instructions_are_general_not_routing_rules():
    prompt = tc.default_system_prompt(SETTINGS).lower()
    for routed in ("downtime", "vibration", "bearing", "pump", "electrical", "supervisor", *[s.name for s in SCHEMAS]):
        assert routed not in prompt
    for hidden in ("seeded_fault", "ground truth", "probable_fault"):
        assert hidden not in prompt


def test_the_downtime_rule_the_model_must_follow_is_in_the_tool_definition():
    (definition,) = tc.tool_definitions([t.CALCULATE_DOWNTIME_COST])
    assert "Give work_order_id alone, or downtime_hours with\nexactly one of asset_tag" in definition["function"]["parameters"]["description"]


def test_a_caller_prompt_replaces_the_default_and_empty_sends_none():
    assert sent_messages(system_prompt="Custom.")[0] == {"role": "system", "content": "Custom."}
    assert sent_messages(system_prompt="") == [{"role": "user", "content": "How much will the downtime cost?"}]


# --- layer 2: validation is unchanged and incomplete calls are never ready ------------------


@pytest.mark.parametrize(
    ("case", "arguments", "problem"),
    [
        ("completely ambiguous: empty arguments", {}, "no downtime given; " + RULE),
        ("machine but no downtime hours", {"asset_tag": "VPW-PUMP-CENT-02"}, "no downtime given; " + RULE),
        ("criticality but no downtime hours", {"criticality": "B"}, "no downtime given; " + RULE),
        ("hours but no asset tag or criticality", {"downtime_hours": 6}, "downtime_hours needs exactly one of asset_tag or criticality"),
        ("hours with both asset tag and criticality", {"downtime_hours": 6, "asset_tag": "VPW-PUMP-CENT-02", "criticality": "A"},
         "downtime_hours needs exactly one of asset_tag or criticality"),
        ("work order combined with hours", {"work_order_id": "VPW-WO-00042", "downtime_hours": 6}, "work_order_id cannot be combined"),
    ],
)
def test_incomplete_downtime_calls_are_rejected_and_not_ready(case, arguments, problem):
    decision = model_proposes(arguments)
    (call,) = decision.tool_calls
    assert call.problem.startswith("invalid arguments: ") and problem in call.problem, case
    assert decision.ready_calls == ()


@pytest.mark.parametrize(
    ("question", "arguments"),
    [
        ("What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?", {"downtime_hours": 6, "asset_tag": "VPW-PUMP-CENT-02"}),
        ("Cost of 1.5 hours of downtime on a criticality C machine?", {"downtime_hours": 1.5, "criticality": "C"}),
        ("What did the downtime of work order VPW-WO-00042 cost?", {"work_order_id": "VPW-WO-00042"}),
    ],
)
def test_valid_downtime_calls_are_ready(question, arguments):
    decision = model_proposes(arguments, question=question)
    assert [(c.name, c.arguments) for c in decision.ready_calls] == [("calculate_downtime_cost", arguments)]


def test_empty_arguments_are_rejected_for_every_tool_that_needs_values():
    expected = {
        "get_sensor_history": "asset_tag: Field required",
        "calculate_downtime_cost": "no downtime given",
        "find_spare_parts": "give at least one search criterion",
        "find_available_technicians": "trade: Field required",
        "request_human_review": "reason: Field required",
    }
    assert sorted(expected) == sorted(s.name for s in SCHEMAS)
    for schema in SCHEMAS:
        decision = model_proposes({}, name=schema.name)
        assert expected[schema.name] in decision.tool_calls[0].problem, schema.name
        assert decision.ready_calls == ()


def test_ready_calls_keep_only_the_valid_ones_in_order():
    calls = [
        types.SimpleNamespace(id="a", type="function", function=types.SimpleNamespace(name="calculate_downtime_cost", arguments="{}")),
        types.SimpleNamespace(id="b", type="function", function=types.SimpleNamespace(
            name="find_spare_parts", arguments='{"asset_code": "PUMP-CENT"}')),
    ]
    message = types.SimpleNamespace(content=None, tool_calls=calls)
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)], usage=None)
    decision = tc.request_tool_decision("Parts for PUMP-CENT?", SCHEMAS, settings=SETTINGS, completion=lambda **kw: reply,
                                        cost=lambda r: 0.0)
    assert [c.call_id for c in decision.tool_calls] == ["a", "b"]
    assert [c.call_id for c in decision.ready_calls] == ["b"]


def test_an_answer_or_error_has_no_ready_calls():
    message = types.SimpleNamespace(content="Which machine, and for how many hours?", tool_calls=None)
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)], usage=None)
    decision = tc.request_tool_decision("q", SCHEMAS, settings=SETTINGS, completion=lambda **kw: reply, cost=lambda r: 0.0)
    assert (decision.kind, decision.ready_calls) == ("answer", ())


def test_the_tool_runner_also_refuses_an_empty_downtime_call_without_running_the_tool():
    """Second barrier for Phase 6: even if an invalid call reached execution, the function never runs."""
    ran = []
    result = run_tool(t.CALCULATE_DOWNTIME_COST, lambda args: ran.append(args), {})
    assert isinstance(result, ToolFailure) and result.error.code is ToolErrorCode.INVALID_ARGUMENT
    assert ran == []
