"""Unit tests for LLM tool selection (src/capstone/llm/tool_calling.py). Offline: fake responses, no keys.

Shapes follow the installed LiteLLM 1.106.6: message.tool_calls[i] has .id, .type == "function",
.function.name and .function.arguments (JSON text); content is None when only tools are called.
"""

import ast
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.llm import tool_calling as tc
from capstone.schemas import tools as t
from capstone.tools.registry import TOOLS

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(environ={}, use_env_file=False)
SCHEMAS = [entry.schema for entry in TOOLS.values()]
NAMES = [s.name for s in SCHEMAS]
FAKE_KEY = "fake-provider-key-0123456789"
# A user message that states every value the valid calls below use (grounding needs the user's words).
STATED = ("Pump VPW-PUMP-CENT-02 has abnormal vibration; please check the pump. I need the last 24 hours of readings, "
          "the cost of 6 hours of downtime, PUMP-CENT and CHILLER bearing parts, and an Electrical technician on 2026-08-02.")


def tool_call(name, arguments, call_id="call_1", kind="function"):
    text = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return types.SimpleNamespace(id=call_id, type=kind, function=types.SimpleNamespace(name=name, arguments=text))


def response(content=None, tool_calls=None, prompt_tokens=200, completion_tokens=20):
    message = types.SimpleNamespace(role="assistant", content=content, tool_calls=tool_calls)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)],
                                 usage=types.SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens))


class FakeCompletion:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply


def decide(reply, conversation="question", **kwargs):
    fake = FakeCompletion(reply)
    decision = tc.request_tool_decision(conversation, SCHEMAS, settings=SETTINGS, completion=fake, cost=lambda r: 0.0001, **kwargs)
    return decision, fake


# --- schema conversion ----------------------------------------------------------------------


def test_all_five_tools_are_converted_in_registry_order():
    definitions = tc.tool_definitions(SCHEMAS)
    assert [d["function"]["name"] for d in definitions] == NAMES
    assert all(d["type"] == "function" and set(d["function"]) == {"name", "description", "parameters"} for d in definitions)


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_definitions_pass_the_approved_schema_through_unchanged(schema):
    (definition,) = tc.tool_definitions([schema])
    assert definition["function"]["description"] == schema.description  # not rewritten
    assert definition["function"]["parameters"] == schema.arguments.model_json_schema()  # not redefined
    assert definition["function"]["parameters"]["additionalProperties"] is False


def test_required_fields_and_constraints_survive_conversion():
    params = {d["function"]["name"]: d["function"]["parameters"] for d in tc.tool_definitions(SCHEMAS)}
    assert params["get_sensor_history"]["required"] == ["asset_tag"]
    hours = params["get_sensor_history"]["properties"]["hours"]
    assert (hours["minimum"], hours["maximum"], hours["default"]) == (1, 720, 24)
    assert params["find_available_technicians"]["required"] == ["trade", "date"]
    assert params["find_available_technicians"]["properties"]["trade"]["enum"] == [
        "Mechanical", "Electrical", "Instrumentation", "Hydraulics", "Robotics"]
    assert params["request_human_review"]["required"] == ["reason"]
    assert "required" not in params["calculate_downtime_cost"]  # the combination rule is in the description
    assert params["find_spare_parts"]["$defs"]["AssetCode"]["enum"][0] == "CNC-MILL"
    for name, schema in params.items():
        for prop in schema["properties"].values():
            assert prop.get("description") or "$ref" in prop, name


def test_definitions_expose_no_hidden_data_or_implementation_details():
    text = json.dumps(tc.tool_definitions(SCHEMAS)).lower()
    for forbidden in ("seeded_fault", "ground_truth", "ground truth", "probable_fault", "repository", "runtime",
                      ".json", "jsonl", "def ", "lookups", "calculators", "actions.py", "python"):
        assert forbidden not in text


def test_duplicate_definitions_are_refused():
    with pytest.raises(ValueError, match="defined twice"):
        tc.tool_definitions([t.FIND_SPARE_PARTS, t.FIND_SPARE_PARTS])


def test_installed_litellm_gemini_adapter_accepts_the_definitions():
    from litellm.llms.vertex_ai.gemini.vertex_and_google_ai_studio_gemini import VertexGeminiConfig

    mapped = VertexGeminiConfig().map_openai_params(
        non_default_params={"tools": tc.tool_definitions(SCHEMAS), "tool_choice": "auto"},
        optional_params={}, model="gemini-flash-lite-latest", drop_params=False)
    assert [d["name"] for d in mapped["tools"][0]["function_declarations"]] == NAMES


# --- the request sent to LiteLLM ------------------------------------------------------------


def test_request_carries_model_settings_tools_and_auto_choice():
    _, fake = decide(response(content="Hello."))
    (call,) = fake.calls
    assert call["model"] == SETTINGS.llm.model and call["temperature"] == SETTINGS.llm.temperature
    assert call["timeout"] == SETTINGS.llm.request_timeout_seconds and call["num_retries"] == 0
    assert call["tool_choice"] == "auto"  # the model may also answer without a tool
    assert call["tools"] == tc.tool_definitions(SCHEMAS)
    assert call["messages"] == [{"role": "system", "content": tc.default_system_prompt(SETTINGS)},
                                {"role": "user", "content": "question"}]
    assert "response_format" not in call


def test_system_prompt_and_message_lists():
    conversation = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "next"}]
    snapshot = json.loads(json.dumps(conversation))
    _, fake = decide(response(content="Hi."), conversation, system_prompt="Today is 2026-08-01.")
    assert fake.calls[0]["messages"] == [{"role": "system", "content": "Today is 2026-08-01."}, *snapshot]
    assert conversation == snapshot  # the caller's list is not modified


# --- tool-call responses --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-02", "hours": 24}),
        ("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": "VPW-PUMP-CENT-02"}),
        ("find_spare_parts", {"asset_code": "PUMP-CENT", "description_contains": "bearing"}),
        ("find_available_technicians", {"trade": "Electrical", "date": "2026-08-02"}),
        ("request_human_review", {"reason": "Abnormal vibration on Pump 02.", "asset_tag": "VPW-PUMP-CENT-02"}),
    ],
)
def test_valid_tool_call_for_each_tool(name, arguments):
    decision, _ = decide(response(tool_calls=[tool_call(name, arguments)]), STATED)
    assert decision.kind == "tool_calls" and decision.text is None and decision.error is None
    (call,) = decision.tool_calls
    assert (call.call_id, call.name, call.arguments, call.problem) == ("call_1", name, arguments, None)
    assert json.loads(call.arguments_text) == arguments


def test_multiple_tool_calls_are_kept_in_order():
    calls = [tool_call("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-02"}, "a"),
             tool_call("find_spare_parts", {"asset_code": "PUMP-CENT"}, "b")]
    decision, _ = decide(response(content="Checking both.", tool_calls=calls), STATED)
    assert [(c.call_id, c.name, c.problem) for c in decision.tool_calls] == [("a", "get_sensor_history", None), ("b", "find_spare_parts", None)]
    assert decision.text == "Checking both."


@pytest.mark.parametrize(
    ("raw", "problem"),
    [
        (tool_call("order_parts", {"part_number": "VPW-P-00001"}), "unknown tool; use one of: get_sensor_history"),
        (tool_call("get_sensor_history", '{"asset_tag": '), "arguments are not valid JSON"),
        (tool_call("get_sensor_history", '["VPW-PUMP-CENT-02"]'), "arguments must be a JSON object"),
        (tool_call("get_sensor_history", {"asset_tag": "pump 2"}), "invalid arguments: asset_tag: String should match pattern"),
        (tool_call("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-02", "hours": "24"}), "hours: Input should be a valid integer"),
        (tool_call("calculate_downtime_cost", {"downtime_hours": 6}), "exactly one of asset_tag or criticality"),
        (tool_call("find_spare_parts", {"asset_code": "PUMP-CENT", "supplier": "x"}), "supplier: Extra inputs are not permitted"),
        (tool_call("find_available_technicians", {"trade": "Plumbing", "date": "2026-08-02"}), "trade: Input should be"),
        (tool_call("request_human_review", {}), "reason: Field required"),
        (tool_call("", {"x": 1}), "the tool call has no tool name"),
        (tool_call(None, {"x": 1}), "the tool call has no tool name"),
        (tool_call("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-02"}, kind="code_interpreter"), "unsupported tool-call format"),
        (types.SimpleNamespace(id="x", type="function", function=None), "unsupported tool-call format"),
    ],
)
def test_problem_calls_are_reported_not_executed(raw, problem):
    decision, _ = decide(response(tool_calls=[raw]))
    assert decision.kind == "tool_calls"
    (call,) = decision.tool_calls
    assert call.problem is not None and problem in call.problem


def test_empty_arguments_text_means_an_empty_object():
    decision, _ = decide(response(tool_calls=[tool_call("request_human_review", "")]))
    (call,) = decision.tool_calls
    assert call.arguments == {} and "reason: Field required" in call.problem


def test_arguments_given_as_an_object_are_accepted():
    raw = types.SimpleNamespace(id="c", type="function",
                                function=types.SimpleNamespace(name="find_spare_parts", arguments={"asset_code": "CHILLER"}))
    (call,) = decide(response(tool_calls=[raw]), STATED)[0].tool_calls
    assert call.arguments == {"asset_code": "CHILLER"} and call.problem is None


def test_parser_reads_a_real_litellm_model_response():
    import litellm

    real = litellm.ModelResponse(choices=[{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_9", "type": "function",
         "function": {"name": "find_spare_parts", "arguments": '{"asset_code": "PUMP-CENT"}'}}]}, "finish_reason": "tool_calls"}])
    decision, _ = decide(real, STATED)
    assert decision.kind == "tool_calls"
    (call,) = decision.tool_calls
    assert (call.call_id, call.name, call.arguments, call.problem) == ("call_9", "find_spare_parts", {"asset_code": "PUMP-CENT"}, None)


# --- normal answers and invalid responses ---------------------------------------------------


def test_normal_answer_without_a_tool():
    decision, _ = decide(response(content="  LOTO means lockout/tagout.  "))
    assert (decision.kind, decision.text, decision.tool_calls, decision.error) == ("answer", "LOTO means lockout/tagout.", (), None)


@pytest.mark.parametrize("tool_calls", [None, []])
def test_answer_when_the_tool_call_list_is_missing_or_empty(tool_calls):
    assert decide(response(content="Need the asset tag.", tool_calls=tool_calls))[0].kind == "answer"


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (response(content=None), "no answer and no tool call"),
        (response(content="   "), "no answer and no tool call"),
        (types.SimpleNamespace(choices=[]), "no message"),
        (types.SimpleNamespace(), "no message"),
        (None, "no message"),
        (response(content="x", tool_calls="get_sensor_history"), "unsupported tool-call format"),
    ],
)
def test_invalid_model_responses_are_errors(reply, error):
    decision, _ = decide(reply)
    assert decision.kind == "error" and error in decision.error and decision.tool_calls == ()


# --- provider errors and security -----------------------------------------------------------


def test_provider_errors_are_returned_safely_with_the_key_redacted(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    decision, fake = decide(PermissionError(f"invalid key {FAKE_KEY} for model"))
    assert decision.kind == "error" and len(fake.calls) == 1  # not retried
    assert FAKE_KEY not in decision.error and "[REDACTED]" in decision.error
    assert decision.error.startswith("provider error: PermissionError:")


def test_long_provider_errors_are_truncated():
    decision, _ = decide(RuntimeError("x" * 5000))
    assert len(decision.error) < 400


def test_usage_and_cost_are_recorded():
    decision, _ = decide(response(content="ok", prompt_tokens=1200, completion_tokens=30))
    assert (decision.usage.prompt_tokens, decision.usage.completion_tokens, decision.usage.cost_usd) == (1200, 30, 0.0001)
    assert decision.model == SETTINGS.llm.model


def test_the_client_cannot_execute_tools():
    tree = ast.parse((ROOT / "src" / "capstone" / "llm" / "tool_calling.py").read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    imported |= {a.name for node in ast.walk(tree) if isinstance(node, ast.Import) for a in node.names}
    assert not {m for m in imported if m and m.startswith("capstone.tools")}  # no registry, no tool functions
    assert not any(isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"eval", "exec"} for node in ast.walk(tree))


def test_a_proposed_review_request_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    decision, _ = decide(response(tool_calls=[tool_call("request_human_review", {"reason": "Check pump."})]), STATED)
    assert decision.tool_calls[0].problem is None and list(tmp_path.iterdir()) == []


def test_importing_the_module_does_not_import_litellm():
    code = "import sys, capstone.llm.tool_calling; print('litellm' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
