"""Unit tests for the M2 tool schemas (src/capstone/schemas/tools.py)."""

import json
from datetime import date

import pytest
from pydantic import BaseModel, ValidationError

from capstone.schemas import tools as t
from capstone.schemas.intake import AssetCode
from capstone.schemas.response import ToolSuccess
from capstone.tools.repository import HIDDEN_COLUMNS

SCHEMAS = [
    t.GET_SENSOR_HISTORY,
    t.CALCULATE_DOWNTIME_COST,
    t.FIND_SPARE_PARTS,
    t.FIND_AVAILABLE_TECHNICIANS,
    t.REQUEST_HUMAN_REVIEW,
]


def messages(exc_info) -> str:
    return " | ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc_info.value.errors())


def all_models(model: type[BaseModel]) -> list[dict]:
    """The model's own schema plus every nested model definition in it."""
    schema = model.model_json_schema()
    return [schema, *schema.get("$defs", {}).values()]


def description_of(prop: dict, defs: dict) -> str:
    """A field's description. Pydantic omits a field description next to a $ref when it equals
    the referenced model's docstring, so then the docstring is what the reader sees."""
    if "$ref" in prop and "description" not in prop:
        return defs[prop["$ref"].rsplit("/", 1)[-1]].get("description", "")
    return prop.get("description", "")


# --- shared checks for every tool schema ----------------------------------------------------


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_every_argument_and_result_field_has_a_description(schema):
    for model in (schema.arguments, schema.result):
        defs = model.model_json_schema().get("$defs", {})
        for definition in all_models(model):
            if definition.get("type") == "object":  # enum definitions are described by their fields
                assert definition.get("description", "").strip(), f"{definition.get('title')} has no docstring"
            for name, prop in definition.get("properties", {}).items():
                assert description_of(prop, defs).strip(), f"{definition.get('title')}.{name} has no description"


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_models_are_strict_closed_and_frozen(schema):
    for model in (schema.arguments, schema.result):
        assert model.model_config["strict"] and model.model_config["frozen"] and model.model_config["extra"] == "forbid"
    assert schema.parameters_schema()["additionalProperties"] is False


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_no_hidden_data_or_fault_labels_in_any_schema(schema):
    texts = [json.dumps(schema.arguments.model_json_schema()), json.dumps(schema.result.model_json_schema()), schema.description]
    text = " ".join(texts).lower()
    for column in set().union(*HIDDEN_COLUMNS.values()):
        assert column.lower() not in text
    for phrase in ("ground truth", "ground_truth", "probable_fault", "fault label"):
        assert phrase not in text


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_no_field_is_named_after_an_intake_answer_key(schema):
    from evaluation.intake_eval import LABEL_KEYS  # the evaluator's own list of answer-key names

    forbidden = set(LABEL_KEYS) | {"missing_fields"}
    for model in (schema.arguments, schema.result):
        for definition in all_models(model):
            assert not forbidden & set(definition.get("properties", {})), definition.get("title")


@pytest.mark.parametrize("schema", SCHEMAS, ids=lambda s: s.name)
def test_description_explains_the_tool_and_says_when_not_to_use_it(schema):
    assert len(schema.description) >= 100  # says what the tool does, not just its name
    assert "Do not use" in schema.description  # and which questions belong to other tools (M2.C2)


def test_tool_schema_rejects_bad_names_and_empty_descriptions():
    with pytest.raises(ValueError, match="verb_noun"):
        t.ToolSchema("SensorHistory", "x", t.GetSensorHistoryArgs, t.SensorHistoryResult)
    with pytest.raises(ValueError, match="needs a description"):
        t.ToolSchema("get_sensor_history", "  ", t.GetSensorHistoryArgs, t.SensorHistoryResult)


# --- get_sensor_history: arguments ----------------------------------------------------------


def test_sensor_history_schema_bundle():
    assert t.GET_SENSOR_HISTORY.name == "get_sensor_history"
    assert t.GET_SENSOR_HISTORY.arguments is t.GetSensorHistoryArgs
    assert t.GET_SENSOR_HISTORY.result is t.SensorHistoryResult
    params = t.GET_SENSOR_HISTORY.parameters_schema()
    assert params["required"] == ["asset_tag"]
    hours = params["properties"]["hours"]
    assert (hours["minimum"], hours["maximum"], hours["default"], hours["type"]) == (1, 720, 24, "integer")
    assert params["properties"]["asset_tag"]["pattern"]


def test_hours_defaults_to_24():
    args = t.GetSensorHistoryArgs(asset_tag="VPW-PUMP-CENT-02")
    assert args.hours == 24


@pytest.mark.parametrize("hours", [1, 24, 168, 720])
def test_hours_within_range_are_accepted(hours):
    assert t.GetSensorHistoryArgs(asset_tag="VPW-PUMP-CENT-02", hours=hours).hours == hours


def test_arguments_parse_from_the_json_a_model_sends():
    args = t.GetSensorHistoryArgs.model_validate_json('{"asset_tag": "VPW-CNC-MILL-01", "hours": 168}')
    assert (args.asset_tag, args.hours) == ("VPW-CNC-MILL-01", 168)


@pytest.mark.parametrize(
    ("arguments", "field"),
    [
        ({"asset_tag": "VPW-PUMP-CENT-02", "hours": 0}, "hours"),
        ({"asset_tag": "VPW-PUMP-CENT-02", "hours": 721}, "hours"),
        ({"asset_tag": "VPW-PUMP-CENT-02", "hours": -5}, "hours"),
        ({"asset_tag": "VPW-PUMP-CENT-02", "hours": "24"}, "hours"),
        ({"asset_tag": "VPW-PUMP-CENT-02", "hours": 24.0}, "hours"),
        ({"asset_tag": "VPW-PUMP-CENT-02", "hours": True}, "hours"),
        ({"asset_tag": "pump 2"}, "asset_tag"),
        ({"asset_tag": "VPW-PUMP-CENT-2"}, "asset_tag"),
        ({"asset_tag": 2}, "asset_tag"),
        ({"hours": 24}, "asset_tag"),
        ({"asset_tag": "VPW-PUMP-CENT-02", "measure": "vibration_mm_s"}, "measure"),
    ],
)
def test_invalid_arguments_are_rejected(arguments, field):
    with pytest.raises(ValidationError) as exc:
        t.GetSensorHistoryArgs.model_validate(arguments)
    assert field in messages(exc)


# --- get_sensor_history: results ------------------------------------------------------------

WINDOW = {"first_hour_index": 552, "last_hour_index": 719, "hours": 168}
VIBRATION = {
    "measure": "vibration_mm_s", "unit": "mm/s", "latest": 4.29, "minimum": 3.9, "maximum": 4.6, "mean": 4.2,
    "change_per_24h": 0.05, "warning_limit": 5.0, "trip_limit": 8.0, "nominal": None, "low_alarm": None,
    "latest_status": "normal", "hours_at_or_above_warning": 0, "hours_at_or_above_trip": 0, "hours_below_low_alarm": None,
}
TEMPERATURE = {**VIBRATION, "measure": "temp_c", "unit": "°C", "latest": 61.0, "minimum": 55.0, "maximum": 64.0,
               "mean": 60.0, "warning_limit": 75.0, "trip_limit": 90.0}
CURRENT = {**VIBRATION, "measure": "current_a", "unit": "A", "latest": 30.0, "minimum": 28.0, "maximum": 33.0,
           "mean": 30.5, "warning_limit": None, "trip_limit": None, "latest_status": "no_limit",
           "hours_at_or_above_warning": None, "hours_at_or_above_trip": None}
PRESSURE = {**CURRENT, "measure": "pressure_bar", "unit": "bar", "latest": 3.2, "minimum": 3.0, "maximum": 3.5,
            "mean": 3.3, "nominal": 3.4, "low_alarm": 2.4, "latest_status": "normal", "hours_below_low_alarm": 0}
PUMP_RESULT = {"asset_tag": "VPW-PUMP-CENT-02", "asset_code": "PUMP-CENT", "criticality": "B",
               "pressure_monitored": True, "window": WINDOW, "readings": [VIBRATION, TEMPERATURE, CURRENT, PRESSURE]}
MILL_RESULT = {**PUMP_RESULT, "asset_tag": "VPW-CNC-MILL-01", "asset_code": "CNC-MILL", "pressure_monitored": False,
               "readings": [VIBRATION, TEMPERATURE, CURRENT]}


def summary(**changes):
    return t.ReadingSummary.model_validate({**VIBRATION, **changes})


def test_result_for_a_machine_with_a_pressure_system():
    result = t.SensorHistoryResult.model_validate(PUMP_RESULT)
    assert result.asset_code is AssetCode.PUMP_CENT and result.pressure_monitored
    assert [r.measure for r in result.readings] == ["vibration_mm_s", "temp_c", "current_a", "pressure_bar"]
    pressure = result.readings[3]
    assert (pressure.nominal, pressure.low_alarm, pressure.warning_limit) == (3.4, 2.4, None)


def test_result_for_a_machine_without_a_pressure_system():
    result = t.SensorHistoryResult.model_validate(MILL_RESULT)
    assert not result.pressure_monitored and "pressure_bar" not in [r.measure for r in result.readings]


def test_result_fits_the_success_envelope():
    response = ToolSuccess[t.SensorHistoryResult](tool="get_sensor_history", result=PUMP_RESULT)
    dumped = json.loads(response.model_dump_json())
    assert dumped["ok"] is True and dumped["result"]["readings"][0]["unit"] == "mm/s"


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ({**PUMP_RESULT, "readings": [VIBRATION, TEMPERATURE, CURRENT]}, "readings must be exactly"),
        ({**MILL_RESULT, "readings": [VIBRATION, TEMPERATURE, CURRENT, PRESSURE]}, "readings must be exactly"),
        ({**MILL_RESULT, "readings": [VIBRATION, TEMPERATURE]}, "readings must be exactly"),
        ({**MILL_RESULT, "readings": [VIBRATION, VIBRATION, TEMPERATURE, CURRENT]}, "only once"),
        ({**MILL_RESULT, "window": {"first_hour_index": 700, "last_hour_index": 719, "hours": 20},
          "readings": [{**VIBRATION, "hours_at_or_above_warning": 21}, TEMPERATURE, CURRENT]}, "exceeds the window"),
        ({**MILL_RESULT, "criticality": "D"}, "criticality"),
        ({**MILL_RESULT, "asset_code": "PUMP"}, "asset_code"),
    ],
)
def test_inconsistent_results_are_rejected(result, message):
    with pytest.raises(ValidationError) as exc:
        t.SensorHistoryResult.model_validate(result)
    assert message in messages(exc)


@pytest.mark.parametrize(
    "window",
    [
        {"first_hour_index": 552, "last_hour_index": 719, "hours": 24},  # count does not match the range
        {"first_hour_index": 0, "last_hour_index": 720, "hours": 721},  # beyond the 720-hour history
        {"first_hour_index": -1, "last_hour_index": 22, "hours": 24},
    ],
)
def test_invalid_windows_are_rejected(window):
    with pytest.raises(ValidationError):
        t.HistoryWindow.model_validate(window)


@pytest.mark.parametrize(
    ("latest", "maximum", "status"),
    [(4.99, 5.5, "normal"), (5.0, 5.5, "warning"), (7.99, 8.0, "warning"), (8.0, 9.0, "trip"), (9.5, 9.5, "trip")],
)
def test_upper_limit_status_matches_the_latest_value(latest, maximum, status):
    reading = summary(latest=latest, maximum=maximum, latest_status=status, hours_at_or_above_warning=1)
    assert reading.latest_status == status


def test_pressure_status_is_below_low_alarm_only_under_the_limit():
    assert t.ReadingSummary.model_validate({**PRESSURE, "latest": 2.4, "minimum": 2.4}).latest_status == "normal"
    low = {**PRESSURE, "latest": 2.3, "minimum": 2.3, "latest_status": "below_low_alarm", "hours_below_low_alarm": 3}
    assert t.ReadingSummary.model_validate(low).latest_status == "below_low_alarm"


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"unit": "°C"}, "unit for vibration_mm_s must be mm/s"),
        ({"latest": 5.0, "latest_status": "normal", "maximum": 5.5}, "latest_status must be 'warning'"),
        ({"latest_status": "trip"}, "latest_status must be 'normal'"),
        ({"latest": 4.7}, "between minimum and maximum"),
        ({"mean": 3.0}, "between minimum and maximum"),
        ({"warning_limit": 9.0}, "warning_limit must be below trip_limit"),
        ({"trip_limit": None}, "has warning/trip limits"),
        ({"low_alarm": 1.0}, "no pressure limits"),
        ({"hours_at_or_above_trip": 3, "hours_at_or_above_warning": 1}, "cannot exceed"),
        ({"hours_at_or_above_warning": -1}, "hours_at_or_above_warning"),
        ({"latest_status": "critical"}, "latest_status"),
        ({"measure": "rpm"}, "measure"),
        ({"latest": "4.29"}, "latest"),
    ],
)
def test_inconsistent_reading_summaries_are_rejected(changes, message):
    with pytest.raises(ValidationError) as exc:
        summary(**changes)
    assert message in messages(exc)


def test_measurements_without_limits_must_say_no_limit():
    with pytest.raises(ValidationError, match="latest_status must be 'no_limit'"):
        t.ReadingSummary.model_validate({**CURRENT, "latest_status": "normal"})
    with pytest.raises(ValidationError, match="no alarm limits"):
        t.ReadingSummary.model_validate({**CURRENT, "warning_limit": 40.0})


def test_pressure_cannot_carry_warning_or_trip_limits():
    with pytest.raises(ValidationError, match="no warning/trip limits"):
        t.ReadingSummary.model_validate({**PRESSURE, "trip_limit": 9.0})


def test_readings_inside_a_result_are_still_validated_strictly():
    bad = {**MILL_RESULT, "readings": [{**VIBRATION, "latest": "4.29"}, TEMPERATURE, CURRENT]}
    with pytest.raises(ValidationError) as exc:
        t.SensorHistoryResult.model_validate(bad)
    assert "readings.0.latest" in messages(exc)
    result = t.SensorHistoryResult.model_validate(MILL_RESULT)
    assert isinstance(result.readings, tuple)  # a JSON list becomes an unchangeable tuple


def test_trend_may_be_null_for_a_one_hour_window():
    one_hour = {**MILL_RESULT, "window": {"first_hour_index": 719, "last_hour_index": 719, "hours": 1},
                "readings": [{**r, "change_per_24h": None, "minimum": r["latest"], "maximum": r["latest"],
                              "mean": r["latest"], **({"hours_at_or_above_warning": 0, "hours_at_or_above_trip": 0}
                                                      if r["warning_limit"] is not None else {})}
                             for r in (VIBRATION, TEMPERATURE, CURRENT)]}
    assert t.SensorHistoryResult.model_validate(one_hour).window.hours == 1


# --- calculate_downtime_cost: bundle and parameter schema -----------------------------------

APPROVED_DOWNTIME_DESCRIPTION = (
    "Calculate production downtime cost in INR using recorded work-order downtime or supplied "
    "downtime hours. Use an asset-specific hourly rate when the machine is known, or a "
    "criticality-class default rate when the machine is unknown. Do not use this tool for "
    "spare-part or labour costs, and do not estimate costs yourself."
)


def test_downtime_cost_schema_bundle():
    schema = t.CALCULATE_DOWNTIME_COST
    assert schema.name == "calculate_downtime_cost"
    assert schema.description == APPROVED_DOWNTIME_DESCRIPTION
    assert schema.arguments is t.CalculateDowntimeCostArgs and schema.result is t.CalculateDowntimeCostResult


def test_downtime_cost_parameters_are_all_optional_with_documented_constraints():
    params = t.CALCULATE_DOWNTIME_COST.parameters_schema()
    assert "required" not in params  # every argument is optional; the combination rule decides
    assert set(params["properties"]) == {"work_order_id", "downtime_hours", "asset_tag", "criticality"}
    assert "work_order_id alone" in params["description"]  # the model sees the combination rule
    hours = next(o for o in params["properties"]["downtime_hours"]["anyOf"] if o["type"] == "number")
    assert hours["exclusiveMinimum"] == 0
    work_order = next(o for o in params["properties"]["work_order_id"]["anyOf"] if o["type"] == "string")
    assert work_order["pattern"] == r"^VPW-WO-\d{5}$"
    criticality = next(o for o in params["properties"]["criticality"]["anyOf"] if o.get("enum"))
    assert criticality["enum"] == ["A", "B", "C"]
    for name, prop in params["properties"].items():
        assert prop["default"] is None and prop["description"], name


# --- calculate_downtime_cost: arguments -----------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        {"work_order_id": "VPW-WO-00042"},
        {"downtime_hours": 6, "asset_tag": "VPW-HYD-PRESS-02"},
        {"downtime_hours": 1.5, "criticality": "A"},
    ],
)
def test_the_three_valid_argument_combinations(arguments):
    args = t.CalculateDowntimeCostArgs.model_validate(arguments)
    assert {k: v for k, v in args.model_dump().items() if v is not None} == arguments


def test_whole_hours_are_accepted_as_a_number_without_loss():
    assert t.CalculateDowntimeCostArgs(downtime_hours=6, asset_tag="VPW-HYD-PRESS-02").downtime_hours == 6.0


def test_downtime_arguments_parse_from_the_json_a_model_sends():
    args = t.CalculateDowntimeCostArgs.model_validate_json('{"downtime_hours": 6, "criticality": "B"}')
    assert (args.downtime_hours, args.criticality, args.asset_tag) == (6.0, "B", None)


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ({}, "no downtime given"),
        ({"work_order_id": None}, "no downtime given"),
        ({"work_order_id": "VPW-WO-00042", "downtime_hours": 6}, "cannot be combined"),
        ({"work_order_id": "VPW-WO-00042", "asset_tag": "VPW-HYD-PRESS-02"}, "cannot be combined"),
        ({"work_order_id": "VPW-WO-00042", "criticality": "A"}, "cannot be combined"),
        ({"downtime_hours": 6}, "exactly one of asset_tag or criticality"),
        ({"downtime_hours": 6, "asset_tag": "VPW-HYD-PRESS-02", "criticality": "A"}, "exactly one of asset_tag or criticality"),
        ({"asset_tag": "VPW-HYD-PRESS-02"}, "no downtime given"),
        ({"criticality": "A"}, "no downtime given"),
    ],
)
def test_invalid_argument_combinations_are_rejected(arguments, message):
    with pytest.raises(ValidationError) as exc:
        t.CalculateDowntimeCostArgs.model_validate(arguments)
    text = messages(exc)
    assert message in text and t.COMBINATION_HELP in text  # the model is told how to fix the call


@pytest.mark.parametrize(
    ("arguments", "field"),
    [
        ({"downtime_hours": 0, "criticality": "A"}, "downtime_hours"),
        ({"downtime_hours": -2, "criticality": "A"}, "downtime_hours"),
        ({"downtime_hours": float("nan"), "criticality": "A"}, "downtime_hours"),
        ({"downtime_hours": float("inf"), "criticality": "A"}, "downtime_hours"),
        ({"downtime_hours": "6", "criticality": "A"}, "downtime_hours"),
        ({"downtime_hours": True, "criticality": "A"}, "downtime_hours"),
        ({"downtime_hours": [6], "criticality": "A"}, "downtime_hours"),
        ({"work_order_id": "VPW-WO-42"}, "work_order_id"),
        ({"work_order_id": "WO-00042"}, "work_order_id"),
        ({"work_order_id": 42}, "work_order_id"),
        ({"downtime_hours": 6, "asset_tag": "press 2"}, "asset_tag"),
        ({"downtime_hours": 6, "criticality": "D"}, "criticality"),
        ({"downtime_hours": 6, "criticality": "a"}, "criticality"),
        ({"downtime_hours": 6, "criticality": "A", "currency": "USD"}, "currency"),
    ],
)
def test_wrong_types_and_values_are_rejected_strictly(arguments, field):
    with pytest.raises(ValidationError) as exc:
        t.CalculateDowntimeCostArgs.model_validate(arguments)
    assert field in messages(exc)


@pytest.mark.parametrize("raw", ['{"downtime_hours": NaN, "criticality": "A"}', '{"downtime_hours": Infinity, "criticality": "A"}'])
def test_nan_and_infinity_in_model_json_are_rejected(raw):
    with pytest.raises(ValidationError) as exc:
        t.CalculateDowntimeCostArgs.model_validate_json(raw)
    assert "downtime_hours" in messages(exc)


# --- calculate_downtime_cost: results -------------------------------------------------------

WORK_ORDER_RESULT = {
    "downtime_hours": 4.0, "rate_inr_per_hour": 23000, "rate_source": "asset", "criticality": "B",
    "asset_tag": "VPW-CNC-MILL-01", "work_order_id": "VPW-WO-00042", "cost_inr": 92000,
    "recorded_cost_inr": 92000, "calculation": "4.0 h x 23,000 INR/h = 92,000 INR",
}
ASSET_RESULT = {**WORK_ORDER_RESULT, "downtime_hours": 6.0, "work_order_id": None, "recorded_cost_inr": None,
                "cost_inr": 138000, "calculation": "6.0 h x 23,000 INR/h = 138,000 INR"}
CLASS_RESULT = {**ASSET_RESULT, "rate_source": "class_default", "asset_tag": None, "criticality": "A",
                "rate_inr_per_hour": 40000, "downtime_hours": 1.5, "cost_inr": 60000,
                "calculation": "1.5 h x 40,000 INR/h (class A default) = 60,000 INR"}


@pytest.mark.parametrize("result", [WORK_ORDER_RESULT, ASSET_RESULT, CLASS_RESULT], ids=["work_order", "asset", "class_default"])
def test_valid_results_for_each_mode(result):
    parsed = t.CalculateDowntimeCostResult.model_validate(result)
    assert parsed.cost_inr == result["cost_inr"]


def test_work_order_with_no_recorded_downtime_costs_nothing():
    zero = {**WORK_ORDER_RESULT, "downtime_hours": 0.0, "cost_inr": 0, "recorded_cost_inr": 0,
            "calculation": "0.0 h x 23,000 INR/h = 0 INR"}
    assert t.CalculateDowntimeCostResult.model_validate(zero).cost_inr == 0


@pytest.mark.parametrize(
    ("hours", "rate", "cost"),
    [(6.0, 23000, 138000), (0.5, 23000, 11500), (1.5, 18000, 27000), (0.0001, 5000, 1),
     (0.0003, 5000, 2), (1 / 3, 2000, 667), (0.1, 5, 1), (0.3, 5, 2)],
)
def test_cost_is_hours_times_rate_rounded_half_up(hours, rate, cost):
    assert t.downtime_cost_inr(hours, rate) == cost
    result = {**ASSET_RESULT, "downtime_hours": hours, "rate_inr_per_hour": rate, "cost_inr": cost}
    assert t.CalculateDowntimeCostResult.model_validate(result).cost_inr == cost


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ({**ASSET_RESULT, "cost_inr": 138001}, "cost_inr must be downtime_hours x rate_inr_per_hour"),
        ({**CLASS_RESULT, "cost_inr": 59999}, "cost_inr must be"),
        ({**WORK_ORDER_RESULT, "recorded_cost_inr": None}, "needs recorded_cost_inr"),
        ({**WORK_ORDER_RESULT, "asset_tag": None, "rate_source": "class_default"}, "asset_tag"),
        ({**ASSET_RESULT, "recorded_cost_inr": 138000}, "only for work-order results"),
        ({**CLASS_RESULT, "recorded_cost_inr": 60000}, "only for work-order results"),
        ({**ASSET_RESULT, "rate_source": "class_default"}, "rate_source is 'asset' exactly when"),
        ({**CLASS_RESULT, "rate_source": "asset"}, "rate_source is 'asset' exactly when"),
        ({**ASSET_RESULT, "downtime_hours": 0.0, "cost_inr": 0}, "more than 0 unless it comes from a work order"),
        ({**ASSET_RESULT, "downtime_hours": -1.0}, "downtime_hours"),
        ({**ASSET_RESULT, "rate_inr_per_hour": 0, "cost_inr": 0}, "rate_inr_per_hour"),
        ({**ASSET_RESULT, "downtime_hours": float("inf")}, "downtime_hours"),
        ({**ASSET_RESULT, "cost_inr": 138000.0}, "cost_inr"),
        ({**ASSET_RESULT, "calculation": ""}, "calculation"),
        ({**ASSET_RESULT, "rate_source": "estimate"}, "rate_source"),
        ({**ASSET_RESULT, "work_order_id": "VPW-WO-1"}, "work_order_id"),
    ],
)
def test_invalid_or_contradictory_results_are_rejected(result, message):
    with pytest.raises(ValidationError) as exc:
        t.CalculateDowntimeCostResult.model_validate(result)
    assert message in messages(exc)


def test_nullable_result_fields_must_still_be_present():
    result = {k: v for k, v in CLASS_RESULT.items() if k != "work_order_id"}
    with pytest.raises(ValidationError) as exc:
        t.CalculateDowntimeCostResult.model_validate(result)
    assert "work_order_id: Field required" in messages(exc)


def test_downtime_result_fits_the_success_envelope():
    response = ToolSuccess[t.CalculateDowntimeCostResult](tool="calculate_downtime_cost", result=WORK_ORDER_RESULT)
    dumped = json.loads(response.model_dump_json())
    assert dumped["ok"] is True and dumped["tool"] == "calculate_downtime_cost"
    assert dumped["result"]["cost_inr"] == 92000 and dumped["result"]["rate_source"] == "asset"


# --- find_spare_parts: bundle and parameter schema ------------------------------------------

APPROVED_SPARE_PARTS_DESCRIPTION = (
    "Find spare parts in PlantGuard inventory by exact part number, asset class, or description. "
    "Multiple search criteria are combined using AND filtering. Optionally return only parts at "
    "or below their reorder point. Results include stock quantity, reorder point, unit cost, "
    "supplier lead time, supplier tier, and minimum order quantity. This is a read-only lookup; "
    "it does not order, reserve, or issue parts. Do not use for sensor readings, downtime costs "
    "or technician availability."
)


def test_spare_parts_schema_bundle():
    schema = t.FIND_SPARE_PARTS
    assert schema.name == "find_spare_parts"
    assert schema.description == APPROVED_SPARE_PARTS_DESCRIPTION
    assert schema.arguments is t.FindSparePartsArgs and schema.result is t.FindSparePartsResult


def test_spare_parts_parameter_schema_defaults_limits_and_and_semantics():
    params = t.FIND_SPARE_PARTS.parameters_schema()
    assert "required" not in params  # the at-least-one-criterion rule is checked by the model validator
    assert set(params["properties"]) == {
        "part_number", "asset_code", "description_contains", "at_or_below_reorder_point_only", "max_results"}
    assert "AND" in params["description"] and "at least one of" in params["description"]
    props = params["properties"]
    assert (props["max_results"]["minimum"], props["max_results"]["maximum"], props["max_results"]["default"]) == (1, 50, 20)
    assert props["at_or_below_reorder_point_only"]["default"] is False
    text = next(o for o in props["description_contains"]["anyOf"] if o["type"] == "string")
    assert (text["minLength"], text["maxLength"]) == (2, 50)
    part = next(o for o in props["part_number"]["anyOf"] if o["type"] == "string")
    assert part["pattern"] == r"^VPW-P-\d{5}$"
    assert "AND" in props["asset_code"]["description"] and "AND" in props["description_contains"]["description"]


def test_supplier_names_are_not_part_of_the_result():
    fields = set(t.SparePartItem.model_fields)
    assert "supplier_name" not in fields and "supplier_id" in fields  # names arrive with the M6 ERP server


# --- find_spare_parts: arguments ------------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        {"part_number": "VPW-P-00123"},
        {"asset_code": "PUMP-CENT"},
        {"description_contains": "bearing"},
        {"asset_code": "CNC-MILL", "description_contains": "Bearing"},
        {"part_number": "VPW-P-00123", "asset_code": "CHILLER", "description_contains": "valve"},
    ],
)
def test_valid_search_criteria_alone_and_combined(arguments):
    args = t.FindSparePartsArgs.model_validate(arguments)
    for name, value in arguments.items():
        assert getattr(args, name) == value
    assert args.at_or_below_reorder_point_only is False and args.max_results == 20


def test_reorder_point_filter_can_be_switched_on():
    args = t.FindSparePartsArgs(asset_code="CHILLER", at_or_below_reorder_point_only=True)
    assert args.at_or_below_reorder_point_only is True


@pytest.mark.parametrize("max_results", [1, 20, 50])
def test_max_results_boundaries_are_accepted(max_results):
    assert t.FindSparePartsArgs(asset_code="CHILLER", max_results=max_results).max_results == max_results


def test_spare_parts_arguments_parse_from_the_json_a_model_sends():
    args = t.FindSparePartsArgs.model_validate_json(
        '{"asset_code": "IND-OVEN", "description_contains": "seal", "at_or_below_reorder_point_only": true, "max_results": 5}')
    assert (args.asset_code.value, args.description_contains, args.at_or_below_reorder_point_only, args.max_results) == (
        "IND-OVEN", "seal", True, 5)


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"at_or_below_reorder_point_only": True},
        {"max_results": 10},
        {"at_or_below_reorder_point_only": True, "max_results": 50},
        {"part_number": None, "asset_code": None, "description_contains": None},
    ],
)
def test_a_search_criterion_is_required(arguments):
    with pytest.raises(ValidationError) as exc:
        t.FindSparePartsArgs.model_validate(arguments)
    assert "give at least one search criterion" in messages(exc)


@pytest.mark.parametrize(
    ("arguments", "field"),
    [
        ({"asset_code": "CHILLER", "max_results": 0}, "max_results"),
        ({"asset_code": "CHILLER", "max_results": 51}, "max_results"),
        ({"asset_code": "CHILLER", "max_results": "20"}, "max_results"),
        ({"asset_code": "CHILLER", "max_results": 20.0}, "max_results"),
        ({"asset_code": "CHILLER", "max_results": True}, "max_results"),
        ({"part_number": "VPW-P-123"}, "part_number"),
        ({"part_number": "P-00123"}, "part_number"),
        ({"part_number": 123}, "part_number"),
        ({"asset_code": "PUMP"}, "asset_code"),
        ({"asset_code": "pump-cent"}, "asset_code"),
        ({"description_contains": "b"}, "description_contains"),
        ({"description_contains": "x" * 51}, "description_contains"),
        ({"description_contains": "  "}, "description_contains"),
        ({"description_contains": 42}, "description_contains"),
        ({"asset_code": "CHILLER", "at_or_below_reorder_point_only": "true"}, "at_or_below_reorder_point_only"),
        ({"asset_code": "CHILLER", "at_or_below_reorder_point_only": 1}, "at_or_below_reorder_point_only"),
        ({"asset_code": "CHILLER", "supplier_name": "Acme"}, "supplier_name"),
    ],
)
def test_invalid_spare_part_arguments_are_rejected(arguments, field):
    with pytest.raises(ValidationError) as exc:
        t.FindSparePartsArgs.model_validate(arguments)
    assert field in messages(exc)


def test_description_lengths_at_the_limits_are_accepted():
    assert t.FindSparePartsArgs(description_contains="ab").description_contains == "ab"
    assert len(t.FindSparePartsArgs(description_contains="x" * 50).description_contains) == 50


# --- find_spare_parts: results --------------------------------------------------------------

PART = {
    "part_number": "VPW-P-00000", "description": "Show coupling", "asset_code": "ROBOT-WELD", "on_hand": 3,
    "reorder_point": 11, "at_or_below_reorder_point": True, "unit_cost_inr": 1200, "lead_time_days": 45,
    "supplier_tier": "T2", "criticality": "B", "supplier_id": "VPW-SUP-008", "min_order_quantity": 5,
}
PART_IN_STOCK = {**PART, "part_number": "VPW-P-00001", "description": "Road seal", "on_hand": 20,
                 "at_or_below_reorder_point": False, "min_order_quantity": 1}


def parts_result(parts, total=None, **changes):
    total = len(parts) if total is None else total
    return {"parts": parts, "total_matches": total, "returned": len(parts), "truncated": total > len(parts), **changes}


def test_valid_result_with_several_parts():
    result = t.FindSparePartsResult.model_validate(parts_result([PART, PART_IN_STOCK]))
    assert result.returned == 2 and not result.truncated
    assert [p.at_or_below_reorder_point for p in result.parts] == [True, False]
    assert isinstance(result.parts, tuple)


def test_empty_result_is_a_valid_successful_result():
    result = t.FindSparePartsResult.model_validate(parts_result([]))
    assert (result.parts, result.total_matches, result.returned, result.truncated) == ((), 0, 0, False)
    response = ToolSuccess[t.FindSparePartsResult](tool="find_spare_parts", result=result)
    assert response.ok is True


def test_truncated_result():
    result = t.FindSparePartsResult.model_validate(parts_result([PART, PART_IN_STOCK], total=37))
    assert result.truncated and result.total_matches == 37 and result.returned == 2


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (parts_result([PART], returned=2), "returned must equal the number of parts"),
        (parts_result([PART, PART_IN_STOCK], total=1), "total_matches cannot be less than returned"),
        (parts_result([PART], total=5, truncated=False), "truncated must be true exactly when"),
        (parts_result([PART], truncated=True), "truncated must be true exactly when"),
        (parts_result([PART, PART]), "each part may appear only once"),
        (parts_result([], total=-1), "total_matches"),
        (parts_result([PART], returned=51, total=60), "returned"),
        (parts_result([PART], returned="1"), "returned"),
        (parts_result([PART], truncated="no"), "truncated"),
    ],
)
def test_inconsistent_counts_are_rejected(result, message):
    with pytest.raises(ValidationError) as exc:
        t.FindSparePartsResult.model_validate(result)
    assert message in messages(exc)


@pytest.mark.parametrize(
    ("on_hand", "reorder_point", "flag"),
    [(3, 11, True), (11, 11, True), (0, 2, True), (12, 11, False), (40, 15, False)],
)
def test_reorder_flag_must_match_the_stock_comparison(on_hand, reorder_point, flag):
    item = {**PART, "on_hand": on_hand, "reorder_point": reorder_point, "at_or_below_reorder_point": flag}
    assert t.SparePartItem.model_validate(item).at_or_below_reorder_point is flag
    with pytest.raises(ValidationError, match="at_or_below_reorder_point must equal"):
        t.SparePartItem.model_validate({**item, "at_or_below_reorder_point": not flag})


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"on_hand": -1}, "on_hand"),
        ({"reorder_point": -1, "at_or_below_reorder_point": False}, "reorder_point"),
        ({"unit_cost_inr": -450}, "unit_cost_inr"),
        ({"lead_time_days": -2}, "lead_time_days"),
        ({"min_order_quantity": 0}, "min_order_quantity"),
        ({"supplier_tier": "T4"}, "supplier_tier"),
        ({"criticality": "D"}, "criticality"),
        ({"supplier_id": "SUP-008"}, "supplier_id"),
        ({"part_number": "VPW-P-1"}, "part_number"),
        ({"asset_code": "PUMP"}, "asset_code"),
        ({"description": ""}, "description"),
        ({"on_hand": "3"}, "on_hand"),
        ({"unit_cost_inr": 1200.0}, "unit_cost_inr"),
        ({"supplier_name": "Acme"}, "supplier_name"),
    ],
)
def test_invalid_part_fields_are_rejected(changes, field):
    with pytest.raises(ValidationError) as exc:
        t.SparePartItem.model_validate({**PART, **changes})
    assert field in messages(exc)


def test_parts_inside_a_result_are_still_validated_strictly():
    with pytest.raises(ValidationError) as exc:
        t.FindSparePartsResult.model_validate(parts_result([{**PART, "on_hand": "3"}]))
    assert "parts.0.on_hand" in messages(exc)


def test_spare_parts_result_fits_the_success_envelope():
    response = ToolSuccess[t.FindSparePartsResult](tool="find_spare_parts", result=parts_result([PART], total=3))
    dumped = json.loads(response.model_dump_json())
    assert dumped["ok"] is True and dumped["result"]["truncated"] is True
    assert dumped["result"]["parts"][0]["part_number"] == "VPW-P-00000"


# --- find_available_technicians: bundle and parameter schema --------------------------------

APPROVED_TECHNICIANS_DESCRIPTION = (
    "Find technicians available for a job on a specified date. Match the required trade against "
    "primary or secondary skills, check shift and free hours, and filter by required "
    "certifications and LOTO authorisation when specified. Results are read-only availability "
    "information; this tool does not book, assign or dispatch technicians. Human approval is "
    "required before any dispatch. Do not use for sensor readings, downtime costs or "
    "spare-parts inventory. "
    'Use for questions such as "Who can do 4 hours of electrical work on 5 August?"'
)
WINDOW_CONTEXT = t.scheduling_window(date(2026, 8, 1), date(2026, 8, 1), date(2026, 8, 28))  # app.yaml + calendar


def technician_args(**arguments):
    return t.FindAvailableTechniciansArgs.model_validate(arguments, context=WINDOW_CONTEXT)


def test_technicians_schema_bundle():
    schema = t.FIND_AVAILABLE_TECHNICIANS
    assert schema.name == "find_available_technicians"
    assert schema.description == APPROVED_TECHNICIANS_DESCRIPTION
    assert schema.arguments is t.FindAvailableTechniciansArgs and schema.result is t.FindAvailableTechniciansResult


def test_technicians_parameter_schema_required_fields_defaults_and_limits():
    params = t.FIND_AVAILABLE_TECHNICIANS.parameters_schema()
    assert params["required"] == ["trade", "date"]
    props = params["properties"]
    assert props["trade"]["enum"] == ["Mechanical", "Electrical", "Instrumentation", "Hydraulics", "Robotics"]
    assert (props["date"]["type"], props["date"]["format"]) == ("string", "date")
    assert (props["hours_needed"]["minimum"], props["hours_needed"]["maximum"], props["hours_needed"]["default"]) == (1, 8, 1)
    assert (props["max_results"]["minimum"], props["max_results"]["maximum"], props["max_results"]["default"]) == (1, 40, 10)
    assert props["require_loto_authorised"]["default"] is False
    shift = next(o for o in props["shift"]["anyOf"] if o.get("enum"))
    certification = next(o for o in props["required_certification"]["anyOf"] if o.get("enum"))
    assert shift["enum"] == ["A", "B", "C"]
    assert certification["enum"] == ["hot_work", "confined_space", "work_at_height", "high_voltage", "pressure_system"]


def test_certifications_match_the_technician_table_columns():
    from typing import get_args

    from capstone.tools.repository import TechnicianRow

    columns = {name.removesuffix("_certified") for name in TechnicianRow.model_fields if name.endswith("_certified")}
    assert set(get_args(t.Certification)) == columns


# --- find_available_technicians: arguments --------------------------------------------------


def test_valid_trade_and_date_with_defaults():
    args = technician_args(trade="Electrical", date="2026-08-05")
    assert (args.trade, args.date) == ("Electrical", date(2026, 8, 5))
    assert (args.hours_needed, args.shift, args.required_certification, args.require_loto_authorised, args.max_results) == (
        1, None, None, False, 10)


@pytest.mark.parametrize("trade", ["Mechanical", "Electrical", "Instrumentation", "Hydraulics", "Robotics"])
def test_every_trade_is_accepted(trade):
    assert technician_args(trade=trade, date="2026-08-05").trade == trade


@pytest.mark.parametrize("shift", ["A", "B", "C"])
def test_every_shift_is_accepted(shift):
    assert technician_args(trade="Mechanical", date="2026-08-05", shift=shift).shift == shift


@pytest.mark.parametrize("certification", ["hot_work", "confined_space", "work_at_height", "high_voltage", "pressure_system"])
def test_every_certification_is_accepted(certification):
    args = technician_args(trade="Mechanical", date="2026-08-05", required_certification=certification)
    assert args.required_certification == certification


@pytest.mark.parametrize(("field", "value"), [("hours_needed", 1), ("hours_needed", 8), ("max_results", 1), ("max_results", 40),
                                              ("require_loto_authorised", True), ("require_loto_authorised", False)])
def test_boundaries_and_loto_filter_are_accepted(field, value):
    assert getattr(technician_args(trade="Mechanical", date="2026-08-05", **{field: value}), field) == value


@pytest.mark.parametrize("day", ["2026-08-01", "2026-08-28"])
def test_first_and_last_day_of_the_window_are_accepted(day):
    assert technician_args(trade="Mechanical", date=day).date.isoformat() == day


def test_technician_arguments_parse_from_the_json_a_model_sends():
    raw = '{"trade": "Hydraulics", "date": "2026-08-10", "hours_needed": 4, "shift": "B", "required_certification": "pressure_system"}'
    args = t.FindAvailableTechniciansArgs.model_validate_json(raw, context=WINDOW_CONTEXT)
    assert (args.trade, args.date, args.hours_needed, args.shift, args.required_certification) == (
        "Hydraulics", date(2026, 8, 10), 4, "B", "pressure_system")


@pytest.mark.parametrize("day", ["2026-07-31", "2026-08-29", "2025-08-05"])
def test_dates_outside_the_scheduling_window_are_rejected_as_out_of_range(day):
    with pytest.raises(ValidationError) as exc:
        technician_args(trade="Mechanical", date=day)
    error = exc.value.errors()[0]
    assert error["type"] == "date_out_of_range"  # Phase 3 maps this to the OUT_OF_RANGE error code
    assert "choose a date from 2026-08-01 to 2026-08-28" in error["msg"]


def test_window_starts_at_reference_date_when_the_calendar_starts_earlier():
    context = t.scheduling_window(date(2026, 8, 5), date(2026, 8, 1), date(2026, 8, 28))
    with pytest.raises(ValidationError, match="from 2026-08-05 to 2026-08-28"):
        t.FindAvailableTechniciansArgs.model_validate({"trade": "Mechanical", "date": "2026-08-04"}, context=context)
    with pytest.raises(ValueError, match="ends on 2026-08-28"):
        t.scheduling_window(date(2026, 9, 1), date(2026, 8, 1), date(2026, 8, 28))


def test_without_context_the_window_is_left_to_the_caller():
    args = t.FindAvailableTechniciansArgs.model_validate({"trade": "Mechanical", "date": "2030-01-01"})
    assert args.date == date(2030, 1, 1)  # same convention as M1 IntakeInput: rules arrive as context


@pytest.mark.parametrize(
    ("arguments", "field"),
    [
        ({"date": "2026-08-05"}, "trade"),
        ({"trade": "Mechanical"}, "date"),
        ({"trade": "Plumbing", "date": "2026-08-05"}, "trade"),
        ({"trade": "electrical", "date": "2026-08-05"}, "trade"),
        ({"trade": "Mechanical", "date": "05/08/2026"}, "date"),
        ({"trade": "Mechanical", "date": "2026-8-5"}, "date"),
        ({"trade": "Mechanical", "date": "2026-02-30"}, "date"),
        ({"trade": "Mechanical", "date": "2026-08-05T06:00"}, "date"),
        ({"trade": "Mechanical", "date": 20260805}, "date"),
        ({"trade": "Mechanical", "date": "2026-08-05", "shift": "D"}, "shift"),
        ({"trade": "Mechanical", "date": "2026-08-05", "shift": "a"}, "shift"),
        ({"trade": "Mechanical", "date": "2026-08-05", "required_certification": "electrical"}, "required_certification"),
        ({"trade": "Mechanical", "date": "2026-08-05", "required_certification": "hot_work_certified"}, "required_certification"),
        ({"trade": "Mechanical", "date": "2026-08-05", "hours_needed": 0}, "hours_needed"),
        ({"trade": "Mechanical", "date": "2026-08-05", "hours_needed": 9}, "hours_needed"),
        ({"trade": "Mechanical", "date": "2026-08-05", "hours_needed": "4"}, "hours_needed"),
        ({"trade": "Mechanical", "date": "2026-08-05", "hours_needed": 4.0}, "hours_needed"),
        ({"trade": "Mechanical", "date": "2026-08-05", "hours_needed": True}, "hours_needed"),
        ({"trade": "Mechanical", "date": "2026-08-05", "max_results": 0}, "max_results"),
        ({"trade": "Mechanical", "date": "2026-08-05", "max_results": 41}, "max_results"),
        ({"trade": "Mechanical", "date": "2026-08-05", "require_loto_authorised": "true"}, "require_loto_authorised"),
        ({"trade": "Mechanical", "date": "2026-08-05", "require_loto_authorised": 1}, "require_loto_authorised"),
        ({"trade": "Mechanical", "date": "2026-08-05", "technician_id": "VPW-T-001"}, "technician_id"),
    ],
)
def test_invalid_technician_arguments_are_rejected(arguments, field):
    with pytest.raises(ValidationError) as exc:
        t.FindAvailableTechniciansArgs.model_validate(arguments, context=WINDOW_CONTEXT)
    assert field in messages(exc)


# --- find_available_technicians: results ----------------------------------------------------

TECHNICIAN = {
    "technician_id": "VPW-T-013", "name": "Aryan Maharaj", "matched_by": "primary", "skill_level": "L2",
    "shift": "A", "shift_start": "2026-08-05T06:00", "shift_end": "2026-08-05T14:00", "available_hours": 5,
    "booked_hours": 3, "certifications": ["hot_work", "work_at_height"], "loto_authorised": True, "home_line": "LINE-2",
}
NIGHT_SECONDARY = {**TECHNICIAN, "technician_id": "VPW-T-021", "name": "Gagan Sami", "matched_by": "secondary",
                   "skill_level": "L3", "shift": "C", "shift_start": "2026-08-05T22:00", "shift_end": "2026-08-06T06:00",
                   "available_hours": 8, "booked_hours": 0, "certifications": [], "loto_authorised": False}


def technicians_result(matches, total=None, **changes):
    total = len(matches) if total is None else total
    return {"date": "2026-08-05", "matches": matches, "total_matches": total, "truncated": total > len(matches), **changes}


def test_valid_primary_and_secondary_skill_matches():
    result = t.FindAvailableTechniciansResult.model_validate(technicians_result([TECHNICIAN, NIGHT_SECONDARY]))
    first, second = result.matches
    assert (first.matched_by, second.matched_by) == ("primary", "secondary")
    assert first.certifications == ("hot_work", "work_at_height") and first.loto_authorised
    assert second.certifications == () and not second.loto_authorised
    assert second.shift_end.date() == date(2026, 8, 6)  # shift C ends the next day


def test_empty_matches_are_a_valid_successful_result():
    result = t.FindAvailableTechniciansResult.model_validate(technicians_result([]))
    assert (result.matches, result.total_matches, result.truncated) == ((), 0, False)
    assert ToolSuccess[t.FindAvailableTechniciansResult](tool="find_available_technicians", result=result).ok


def test_truncated_technician_result():
    result = t.FindAvailableTechniciansResult.model_validate(technicians_result([TECHNICIAN], total=7))
    assert result.truncated and result.total_matches == 7


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (technicians_result([TECHNICIAN, NIGHT_SECONDARY], total=1), "total_matches cannot be less"),
        (technicians_result([TECHNICIAN], total=4, truncated=False), "truncated must be true exactly when"),
        (technicians_result([TECHNICIAN], truncated=True), "truncated must be true exactly when"),
        (technicians_result([TECHNICIAN, TECHNICIAN]), "each technician may appear only once"),
        (technicians_result([TECHNICIAN], date="2026-08-06"), "starts on the searched date"),
        (technicians_result([TECHNICIAN], total=-1), "total_matches"),
        (technicians_result([TECHNICIAN], date="05/08/2026"), "date"),
        (technicians_result([{**TECHNICIAN, "technician_id": f"VPW-T-{n:03d}"} for n in range(1, 42)]), "at most 40"),
    ],
)
def test_inconsistent_technician_results_are_rejected(result, message):
    with pytest.raises(ValidationError) as exc:
        t.FindAvailableTechniciansResult.model_validate(result)
    assert message in messages(exc)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"shift": "B"}, "shift B starts at 14:00"),
        ({"shift_end": "2026-08-05T15:00"}, "a shift lasts 8 hours"),
        ({"available_hours": 6}, "booked_hours + available_hours must equal"),
        ({"certifications": ["hot_work", "hot_work"]}, "each certification may appear only once"),
        ({"certifications": ["electrical"]}, "certifications"),
        ({"shift": "D"}, "shift"),
        ({"matched_by": "tertiary"}, "matched_by"),
        ({"skill_level": "L4"}, "skill_level"),
        ({"shift_start": "2026-08-05 06:00"}, "shift_start"),
        ({"shift_start": "2026-08-05T06:00+05:30"}, "shift_start"),
        ({"available_hours": 0, "booked_hours": 8}, "available_hours"),
        ({"available_hours": 9, "booked_hours": -1}, "available_hours"),
        ({"booked_hours": -1, "available_hours": 9}, "booked_hours"),
        ({"available_hours": "5"}, "available_hours"),
        ({"loto_authorised": "yes"}, "loto_authorised"),
        ({"technician_id": "T-013"}, "technician_id"),
        ({"home_line": "LINE-9"}, "home_line"),
        ({"name": ""}, "name"),
        ({"hourly_rate_inr": 500}, "hourly_rate_inr"),
    ],
)
def test_invalid_or_impossible_technician_items_are_rejected(changes, message):
    with pytest.raises(ValidationError) as exc:
        t.AvailableTechnicianItem.model_validate({**TECHNICIAN, **changes})
    assert message in messages(exc)


def test_technician_result_fits_the_success_envelope_and_round_trips():
    response = ToolSuccess[t.FindAvailableTechniciansResult](
        tool="find_available_technicians", result=technicians_result([TECHNICIAN, NIGHT_SECONDARY], total=5))
    dumped = json.loads(response.model_dump_json())
    assert dumped["ok"] is True and dumped["result"]["date"] == "2026-08-05" and dumped["result"]["truncated"] is True
    assert dumped["result"]["matches"][1]["shift_end"].startswith("2026-08-06T06:00")
    again = t.FindAvailableTechniciansResult.model_validate(dumped["result"])
    assert again == response.result


def test_technician_description_now_says_when_to_use_it():
    assert t.FIND_AVAILABLE_TECHNICIANS.description.endswith(
        'Use for questions such as "Who can do 4 hours of electrical work on 5 August?"')


# --- request_human_review: bundle and parameter schema --------------------------------------


def test_human_review_schema_bundle():
    schema = t.REQUEST_HUMAN_REVIEW
    assert schema.name == "request_human_review"
    assert schema.arguments is t.RequestHumanReviewArgs and schema.result is t.RequestHumanReviewResult
    text = schema.description
    assert "Use when a human decision or sign-off is needed" in text and "Do not use for" in text
    for promise in ("does not book, assign or dispatch", "order parts", "perform any maintenance action"):
        assert promise in text  # simulated hand-off only (approved Phase 2 decision)
    assert "Repeating the same request returns the existing request" in text  # idempotent


def test_human_review_parameter_schema():
    params = t.REQUEST_HUMAN_REVIEW.parameters_schema()
    assert params["required"] == ["reason"]
    assert set(params["properties"]) == {"reason", "asset_tag"}
    reason = params["properties"]["reason"]
    assert (reason["type"], reason["minLength"], reason["maxLength"]) == ("string", 1, 500)
    asset = params["properties"]["asset_tag"]
    assert asset["default"] is None and next(o for o in asset["anyOf"] if o["type"] == "string")["pattern"]


def test_human_review_result_schema_fields():
    props = t.RequestHumanReviewResult.model_json_schema()["properties"]
    assert set(props) == {"review_id", "status", "already_requested", "reason", "asset_tag"}
    assert props["status"]["const"] == "pending"


# --- request_human_review: arguments --------------------------------------------------------

REASON = "Vibration on VPW-PUMP-CENT-02 is rising towards the trip limit; replacing the bearing is safety-critical work."


def test_reason_alone_is_enough():
    args = t.RequestHumanReviewArgs(reason="Readings contradict each other.")
    assert (args.reason, args.asset_tag) == ("Readings contradict each other.", None)


def test_reason_with_asset_tag():
    args = t.RequestHumanReviewArgs(reason=REASON, asset_tag="VPW-PUMP-CENT-02")
    assert args.asset_tag == "VPW-PUMP-CENT-02"


@pytest.mark.parametrize("reason", ["x", "x" * 500, "  two spaces then text  "])
def test_reason_length_boundaries_are_accepted(reason):
    assert t.RequestHumanReviewArgs(reason=reason).reason == reason  # kept exactly as given


def test_human_review_arguments_parse_from_the_json_a_model_sends():
    args = t.RequestHumanReviewArgs.model_validate_json('{"reason": "Dispatch needs sign-off.", "asset_tag": "VPW-CNC-MILL-01"}')
    assert (args.reason, args.asset_tag) == ("Dispatch needs sign-off.", "VPW-CNC-MILL-01")


@pytest.mark.parametrize(
    ("arguments", "field"),
    [
        ({}, "reason"),
        ({"asset_tag": "VPW-PUMP-CENT-02"}, "reason"),
        ({"reason": ""}, "reason"),
        ({"reason": "   "}, "reason"),
        ({"reason": "x" * 501}, "reason"),
        ({"reason": None}, "reason"),
        ({"reason": 42}, "reason"),
        ({"reason": ["approve"]}, "reason"),
        ({"reason": "ok", "asset_tag": "pump 2"}, "asset_tag"),
        ({"reason": "ok", "asset_tag": 2}, "asset_tag"),
        ({"reason": "ok", "approved": True}, "approved"),
        ({"reason": "ok", "safety_critical": True}, "safety_critical"),
        ({"reason": "ok", "technician_id": "VPW-T-001"}, "technician_id"),
    ],
)
def test_invalid_human_review_arguments_are_rejected(arguments, field):
    with pytest.raises(ValidationError) as exc:
        t.RequestHumanReviewArgs.model_validate(arguments)
    assert field in messages(exc)


# --- request_human_review: results ----------------------------------------------------------

REVIEW = {"review_id": "HR-1A2B3C4D5E6F", "status": "pending", "already_requested": False,
          "reason": REASON, "asset_tag": "VPW-PUMP-CENT-02"}


def test_valid_new_and_repeated_review_requests():
    first = t.RequestHumanReviewResult.model_validate(REVIEW)
    repeat = t.RequestHumanReviewResult.model_validate({**REVIEW, "already_requested": True})
    assert (first.status, first.already_requested, repeat.already_requested) == ("pending", False, True)
    assert first.review_id == repeat.review_id


def test_review_without_a_machine():
    assert t.RequestHumanReviewResult.model_validate({**REVIEW, "asset_tag": None}).asset_tag is None


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"review_id": "HR-1a2b3c4d5e6f"}, "review_id"),
        ({"review_id": "HR-123"}, "review_id"),
        ({"review_id": "1A2B3C4D5E6F"}, "review_id"),
        ({"status": "approved"}, "status"),
        ({"status": "rejected"}, "status"),
        ({"status": "PENDING"}, "status"),
        ({"already_requested": "false"}, "already_requested"),
        ({"already_requested": 0}, "already_requested"),
        ({"reason": ""}, "reason"),
        ({"reason": "x" * 501}, "reason"),
        ({"asset_tag": "pump 2"}, "asset_tag"),
        ({"dispatched": False}, "dispatched"),
    ],
)
def test_invalid_review_results_are_rejected(changes, field):
    with pytest.raises(ValidationError) as exc:
        t.RequestHumanReviewResult.model_validate({**REVIEW, **changes})
    assert field in messages(exc)


@pytest.mark.parametrize("missing", ["review_id", "status", "already_requested", "reason", "asset_tag"])
def test_every_review_result_field_is_required(missing):
    with pytest.raises(ValidationError) as exc:
        t.RequestHumanReviewResult.model_validate({k: v for k, v in REVIEW.items() if k != missing})
    assert f"{missing}: Field required" in messages(exc)


def test_review_result_fits_the_success_envelope_and_round_trips():
    response = ToolSuccess[t.RequestHumanReviewResult](tool="request_human_review", result=REVIEW)
    dumped = json.loads(response.model_dump_json())
    assert dumped == {"ok": True, "tool": "request_human_review", "result": REVIEW}
    assert ToolSuccess[t.RequestHumanReviewResult].model_validate_json(response.model_dump_json()) == response


def test_review_results_cannot_be_changed():
    result = t.RequestHumanReviewResult.model_validate(REVIEW)
    with pytest.raises(ValidationError):
        result.status = "approved"
