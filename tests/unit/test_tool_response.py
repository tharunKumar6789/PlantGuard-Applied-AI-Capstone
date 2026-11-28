"""Unit tests for the shared tool response envelope (src/capstone/schemas/response.py)."""

import json

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from capstone.schemas.response import (
    MAX_ERROR_MESSAGE_CHARS,
    ToolError,
    ToolErrorCode,
    ToolFailure,
    ToolSuccess,
)

PLANNED_TOOLS = [
    "get_sensor_history",
    "calculate_downtime_cost",
    "find_spare_parts",
    "find_available_technicians",
    "request_human_review",
]


class StockResult(BaseModel):
    """A stand-in for a tool's result model."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    part_number: str
    on_hand: int


class OtherResult(BaseModel):
    value: int


def messages(exc_info) -> str:
    return " | ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc_info.value.errors())


# --- successful responses -------------------------------------------------------------------


def test_success_envelope_has_the_agreed_json_shape():
    response = ToolSuccess[StockResult](tool="find_spare_parts", result=StockResult(part_number="VPW-P-00123", on_hand=4))
    assert response.ok is True
    assert json.loads(response.model_dump_json()) == {
        "ok": True,
        "tool": "find_spare_parts",
        "result": {"part_number": "VPW-P-00123", "on_hand": 4},
    }


def test_success_result_is_validated_against_its_model():
    response = ToolSuccess[StockResult](tool="find_spare_parts", result={"part_number": "VPW-P-00123", "on_hand": 4})
    assert isinstance(response.result, StockResult)
    with pytest.raises(ValidationError):
        ToolSuccess[StockResult](tool="find_spare_parts", result={"part_number": "VPW-P-00123", "on_hand": "4"})
    with pytest.raises(ValidationError):
        ToolSuccess[StockResult](tool="find_spare_parts", result=OtherResult(value=1))


def test_success_cannot_claim_failure_or_carry_an_error():
    result = StockResult(part_number="VPW-P-00123", on_hand=4)
    with pytest.raises(ValidationError) as exc:
        ToolSuccess[StockResult](tool="find_spare_parts", ok=False, result=result)
    assert "ok: Input should be True" in messages(exc)
    with pytest.raises(ValidationError) as exc:
        ToolSuccess[StockResult](tool="find_spare_parts", result=result, error={"code": "NOT_FOUND", "message": "x"})
    assert "Extra inputs are not permitted" in messages(exc)


def test_success_requires_a_result():
    with pytest.raises(ValidationError) as exc:
        ToolSuccess[StockResult](tool="find_spare_parts")
    assert "result: Field required" in messages(exc)


# --- error responses ------------------------------------------------------------------------


def test_failure_envelope_has_the_agreed_json_shape():
    response = ToolFailure(
        tool="get_sensor_history",
        error=ToolError(code=ToolErrorCode.NOT_FOUND, message="No machine with asset_tag 'VPW-PUMP-CENT-09'.", field="asset_tag"),
    )
    assert response.ok is False
    assert json.loads(response.model_dump_json()) == {
        "ok": False,
        "tool": "get_sensor_history",
        "error": {"code": "NOT_FOUND", "message": "No machine with asset_tag 'VPW-PUMP-CENT-09'.", "field": "asset_tag"},
    }


def test_failure_shorthand_builds_the_same_response():
    long_form = ToolFailure(tool="find_spare_parts", error=ToolError(code="NOT_FOUND", message="No part.", field="part_number"))
    assert ToolFailure.of("find_spare_parts", ToolErrorCode.NOT_FOUND, "No part.", field="part_number") == long_form


def test_field_is_optional_and_shown_as_null():
    response = ToolFailure.of("get_sensor_history", "DATA_UNAVAILABLE", "Sensor history is unavailable right now.")
    assert response.error.field is None
    assert json.loads(response.model_dump_json())["error"]["field"] is None


def test_failure_cannot_claim_success_or_carry_a_result():
    error = ToolError(code="INTERNAL_ERROR", message="Unexpected error.")
    with pytest.raises(ValidationError) as exc:
        ToolFailure(tool="find_spare_parts", ok=True, error=error)
    assert "ok: Input should be False" in messages(exc)
    with pytest.raises(ValidationError):
        ToolFailure(tool="find_spare_parts", error=error, result={"part_number": "VPW-P-00123"})


@pytest.mark.parametrize("message", ["", "x" * (MAX_ERROR_MESSAGE_CHARS + 1)])
def test_error_message_must_be_present_and_short(message):
    with pytest.raises(ValidationError) as exc:
        ToolError(code="INTERNAL_ERROR", message=message)
    assert "message" in messages(exc)


def test_error_message_at_the_limit_is_accepted():
    assert len(ToolError(code="INTERNAL_ERROR", message="x" * MAX_ERROR_MESSAGE_CHARS).message) == MAX_ERROR_MESSAGE_CHARS


# --- the five error codes -------------------------------------------------------------------


def test_there_are_exactly_the_five_agreed_error_codes():
    assert [c.value for c in ToolErrorCode] == [
        "INVALID_ARGUMENT",
        "NOT_FOUND",
        "OUT_OF_RANGE",
        "DATA_UNAVAILABLE",
        "INTERNAL_ERROR",
    ]


@pytest.mark.parametrize("code", list(ToolErrorCode))
def test_every_error_code_round_trips_through_json(code):
    response = ToolFailure.of("find_available_technicians", code, f"Example message for {code.value}.")
    parsed = ToolFailure.model_validate_json(response.model_dump_json())
    assert parsed == response and parsed.error.code is code


@pytest.mark.parametrize("code", ["NOT_FOUND", "OUT_OF_RANGE"])
def test_error_code_accepts_its_plain_text_value(code):
    assert ToolError(code=code, message="m").code is ToolErrorCode(code)


@pytest.mark.parametrize("code", ["not_found", "TIMEOUT", "", 404])
def test_unknown_error_codes_are_rejected(code):
    with pytest.raises(ValidationError) as exc:
        ToolError(code=code, message="m")
    assert "code" in messages(exc)


# --- tool names -----------------------------------------------------------------------------


@pytest.mark.parametrize("tool", PLANNED_TOOLS)
def test_planned_tool_names_are_valid_verb_noun_names(tool):
    assert ToolFailure.of(tool, "INTERNAL_ERROR", "m").tool == tool


@pytest.mark.parametrize("tool", ["getSensorHistory", "history", "get-sensor-history", "get_sensor_history_2", "", "_get_history"])
def test_tool_names_that_are_not_verb_noun_are_rejected(tool):
    with pytest.raises(ValidationError) as exc:
        ToolFailure.of(tool, "INTERNAL_ERROR", "m")
    assert "tool" in messages(exc)


def test_envelopes_cannot_be_changed_after_creation():
    response = ToolFailure.of("find_spare_parts", "NOT_FOUND", "No part.")
    with pytest.raises(ValidationError):
        response.tool = "get_sensor_history"
    with pytest.raises(ValidationError):
        response.error.message = "changed"
