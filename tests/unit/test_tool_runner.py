"""Unit tests for the shared tool wrapper (src/capstone/tools/runner.py).

The tool functions here are small fakes: the wrapper is tested on its own, with the real
approved schemas. No repository data, no LLM.
"""

import json
import logging
from datetime import date
from pathlib import Path

import pytest

from capstone.schemas import tools as t
from capstone.schemas.response import MAX_ERROR_MESSAGE_CHARS, ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.guardrails import redaction as rd
from capstone.tools.runner import ToolCallError, run_tool

CLASS_RESULT = {
    "downtime_hours": 1.5, "rate_inr_per_hour": 40000, "rate_source": "class_default", "criticality": "A",
    "asset_tag": None, "work_order_id": None, "cost_inr": 60000, "recorded_cost_inr": None,
    "calculation": "1.5 h x 40,000 INR/h = 60,000 INR",
}
VALID_ARGS = {"downtime_hours": 1.5, "criticality": "A"}
WINDOW = t.scheduling_window(date(2026, 8, 1), date(2026, 8, 1), date(2026, 8, 28))


class Recorder:
    """A fake tool function that records its calls and returns or raises what it is given."""

    def __init__(self, outcome):
        self.outcome, self.calls = outcome, []

    def __call__(self, args):
        self.calls.append(args)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


def run_downtime(outcome, arguments=VALID_ARGS):
    fake = Recorder(outcome)
    return run_tool(t.CALCULATE_DOWNTIME_COST, fake, arguments), fake


def assert_failure(response, code, *, field=None):
    assert isinstance(response, ToolFailure) and response.ok is False
    assert response.tool == "calculate_downtime_cost" or response.tool in {s.name for s in (
        t.GET_SENSOR_HISTORY, t.FIND_SPARE_PARTS, t.FIND_AVAILABLE_TECHNICIANS, t.REQUEST_HUMAN_REVIEW)}
    assert response.error.code is code and response.error.field == field
    assert 0 < len(response.error.message) <= MAX_ERROR_MESSAGE_CHARS


# --- success --------------------------------------------------------------------------------


def test_success_with_a_result_model():
    result = t.CalculateDowntimeCostResult.model_validate(CLASS_RESULT)
    response, fake = run_downtime(result)
    assert isinstance(response, ToolSuccess) and response.ok and response.tool == "calculate_downtime_cost"
    assert response.result is result
    assert isinstance(fake.calls[0], t.CalculateDowntimeCostArgs)  # the function gets validated, typed arguments
    assert (fake.calls[0].downtime_hours, fake.calls[0].criticality) == (1.5, "A")


def test_success_with_a_dict_result_is_validated_into_the_result_model():
    response, _ = run_downtime(dict(CLASS_RESULT))
    assert isinstance(response.result, t.CalculateDowntimeCostResult) and response.result.cost_inr == 60000


def test_success_envelope_json_shape():
    response, _ = run_downtime(CLASS_RESULT)
    dumped = json.loads(response.model_dump_json())
    assert dumped["ok"] is True and dumped["tool"] == "calculate_downtime_cost" and dumped["result"] == CLASS_RESULT


def test_arguments_as_json_text_from_a_model():
    response, fake = run_downtime(CLASS_RESULT, '{"downtime_hours": 1.5, "criticality": "A"}')
    assert response.ok and fake.calls[0].downtime_hours == 1.5


def test_context_reaches_argument_validation():
    fake = Recorder({"date": "2026-08-05", "matches": [], "total_matches": 0, "truncated": False})
    inside = run_tool(t.FIND_AVAILABLE_TECHNICIANS, fake, {"trade": "Electrical", "date": "2026-08-05"}, context=WINDOW)
    assert inside.ok
    outside = run_tool(t.FIND_AVAILABLE_TECHNICIANS, fake, {"trade": "Electrical", "date": "2026-09-01"}, context=WINDOW)
    assert_failure(outside, ToolErrorCode.OUT_OF_RANGE)
    assert "choose a date from 2026-08-01 to 2026-08-28" in outside.error.message
    assert len(fake.calls) == 1  # the function never ran for the out-of-range date


# --- argument errors: the function is never called -----------------------------------------


@pytest.mark.parametrize(
    ("arguments", "field", "text"),
    [
        ({"downtime_hours": "6", "criticality": "A"}, "downtime_hours", "downtime_hours: Input should be a valid number"),
        ({"downtime_hours": 6, "criticality": "D"}, "criticality", "criticality: Input should be 'A', 'B' or 'C'"),
        ({"downtime_hours": 6, "criticality": "A", "currency": "USD"}, "currency", "currency: Extra inputs are not permitted"),
        ({"downtime_hours": 6}, None, "give work_order_id alone"),
        ({}, None, "no downtime given"),
        (None, None, "Invalid arguments"),
        (["work_order_id"], None, "Invalid arguments"),
        ('{"downtime_hours": 6, "criticality": ', None, "Invalid JSON"),
        ('"just text"', None, "Invalid arguments"),
        ('{"downtime_hours": NaN, "criticality": "A"}', "downtime_hours", "downtime_hours"),
    ],
)
def test_invalid_arguments_become_invalid_argument_and_skip_the_function(arguments, field, text):
    response, fake = run_downtime(CLASS_RESULT, arguments)
    assert_failure(response, ToolErrorCode.INVALID_ARGUMENT, field=field)
    assert text in response.error.message
    assert fake.calls == []


def test_several_argument_problems_are_summarised():
    response, _ = run_downtime(CLASS_RESULT, {"work_order_id": 1, "downtime_hours": "x", "asset_tag": 2, "criticality": "Z"})
    assert response.error.message.startswith("Invalid arguments: ")
    assert response.error.message.endswith("(+1 more)")  # 4 problems, 3 listed


# --- errors raised by the tool function -----------------------------------------------------


@pytest.mark.parametrize("code", list(ToolErrorCode))
def test_tool_call_error_passes_its_code_message_and_field_through(code):
    response, _ = run_downtime(ToolCallError(code, "Hour 900 is beyond the 720-hour history.", field="hours"))
    assert_failure(response, code, field="hours")
    assert response.error.message == "Hour 900 is beyond the 720-hour history."


def test_tool_call_error_accepts_the_plain_code_text():
    assert ToolCallError("OUT_OF_RANGE", "m").code is ToolErrorCode.OUT_OF_RANGE


def test_tool_call_error_with_an_empty_message_still_gives_a_valid_envelope():
    response, _ = run_downtime(ToolCallError(ToolErrorCode.NOT_FOUND, "  "))
    assert_failure(response, ToolErrorCode.NOT_FOUND)
    assert response.error.message == "calculate_downtime_cost failed (NOT_FOUND)."


def test_record_not_found_becomes_not_found():
    response, _ = run_downtime(repo.RecordNotFoundError("assets", ("VPW-PUMP-CENT-09",)))
    assert_failure(response, ToolErrorCode.NOT_FOUND)
    assert response.error.message == "assets: no row with asset_tag='VPW-PUMP-CENT-09'"


def test_invalid_lookup_key_becomes_invalid_argument():
    response, _ = run_downtime(repo.InvalidKeyError("telemetry key hour_index='310': Input should be a valid integer"))
    assert_failure(response, ToolErrorCode.INVALID_ARGUMENT)
    assert "hour_index" in response.error.message


@pytest.fixture
def redacted_logging():
    """Run with the start-up log redaction installed (Phase 1 fix C-02), restoring the previous
    record factory afterwards so the test is deterministic in any order."""
    previous_factory, previous_flag = logging.getLogRecordFactory(), rd._installed
    rd.install_log_redaction()
    yield
    logging.setLogRecordFactory(previous_factory)
    rd._installed = previous_flag


@pytest.mark.parametrize(
    "error",
    [
        repo.MockDataError("telemetry", Path("C:/secret/runtime/mock_api/telemetry.json"), "not valid JSON", row=7),
        repo.SeedError("no seeded runtime copy in C:/secret/runtime/mock_api; run scripts/seed_runtime.py first"),
        FileNotFoundError(2, "No such file", "C:/secret/runtime/outputs/human_review_requests.jsonl"),
        PermissionError(13, "Permission denied", "C:/secret/file"),
    ],
)
def test_data_problems_become_data_unavailable_without_details(error, caplog, redacted_logging):
    with caplog.at_level(logging.ERROR, logger="capstone.tools.runner"):
        response, _ = run_downtime(error)
    assert_failure(response, ToolErrorCode.DATA_UNAVAILABLE)
    assert "secret" not in response.error.message and ".json" not in response.error.message
    assert "do not guess" in response.error.message
    # Details are logged, not shown. Since Phase 1 fix C-02 the process-wide log redaction is
    # installed at start-up, so the operator log keeps the exception type and message but file
    # paths (and any secret) are masked; the raw path must never reach the log.
    assert "data unavailable" in caplog.text and type(error).__name__ in caplog.text
    assert rd.redact(str(error)) in caplog.text
    assert "C:/secret" not in caplog.text


@pytest.mark.parametrize("error", [ValueError("boom C:/secret"), KeyError("rate"), ZeroDivisionError(), RuntimeError("x" * 2000)])
def test_unexpected_errors_become_internal_error_without_details(error, caplog):
    with caplog.at_level(logging.ERROR, logger="capstone.tools.runner"):
        response, _ = run_downtime(error)
    assert_failure(response, ToolErrorCode.INTERNAL_ERROR)
    assert response.error.message == "calculate_downtime_cost failed unexpectedly. Tell the user; do not guess the answer."
    assert "Traceback" in caplog.text  # the full traceback goes to the log only


def test_keyboard_interrupt_is_not_swallowed():
    with pytest.raises(KeyboardInterrupt):
        run_downtime(KeyboardInterrupt())


# --- invalid results from the tool function -------------------------------------------------


@pytest.mark.parametrize(
    "bad_result",
    [
        {**CLASS_RESULT, "cost_inr": 59999},  # breaks the result model's own consistency rule
        {**CLASS_RESULT, "seeded_fault": True},  # unknown field
        {"cost_inr": 60000},  # incomplete
        None,
        "60000",
        ["not", "a", "result"],
        t.FindSparePartsResult(parts=(), total_matches=0, returned=0, truncated=False),  # another tool's result
    ],
)
def test_an_invalid_result_becomes_internal_error(bad_result, caplog):
    with caplog.at_level(logging.ERROR, logger="capstone.tools.runner"):
        response, _ = run_downtime(bad_result)
    assert_failure(response, ToolErrorCode.INTERNAL_ERROR)
    assert "returned an invalid result" in caplog.text


# --- messages -------------------------------------------------------------------------------


def test_long_messages_are_cut_to_the_limit():
    response, _ = run_downtime(ToolCallError(ToolErrorCode.OUT_OF_RANGE, "y" * 2000))
    assert len(response.error.message) == MAX_ERROR_MESSAGE_CHARS and response.error.message.endswith("...")


def test_every_failure_round_trips_through_json():
    for outcome in (ToolCallError("OUT_OF_RANGE", "m", field="hours"), repo.SeedError("x"), ValueError("x")):
        response, _ = run_downtime(outcome)
        assert ToolFailure.model_validate_json(response.model_dump_json()) == response


@pytest.mark.parametrize(
    "schema", [t.GET_SENSOR_HISTORY, t.CALCULATE_DOWNTIME_COST, t.FIND_SPARE_PARTS, t.FIND_AVAILABLE_TECHNICIANS, t.REQUEST_HUMAN_REVIEW],
    ids=lambda s: s.name,
)
def test_works_for_every_approved_tool_schema(schema):
    response = run_tool(schema, Recorder(ValueError("x")), {})  # empty arguments are invalid for every tool
    assert response.tool == schema.name and response.error.code in {ToolErrorCode.INVALID_ARGUMENT}
