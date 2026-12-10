"""Unit tests for capstone.schemas.intake. No LLM calls; generated data is only read."""

import copy
import csv
import json
import logging

import pytest
from pydantic import ValidationError

from capstone import settings as cfg
from capstone.schemas import intake as s

# Asset classes with a pressure system (Data Sourcing Guide B.3). The data test below checks
# this against asset_classes.csv when the generated data is present.
PRESSURE_CLASSES = {"HYD-PRESS", "AIR-COMP", "PUMP-CENT", "CHILLER"}
LABEL_KEYS = {"ground_truth", "priority", "probable_fault", "safety_critical", "requires_permit", "missing_fields"}

CONFIG = cfg.load_settings(environ={}, use_env_file=False)


def make_rules(**intake_updates) -> s.IntakeRules:
    config = CONFIG.intake.model_copy(update=intake_updates)
    return s.IntakeRules.from_config(config, PRESSURE_CLASSES)


RULES = make_rules()


def record(**overrides) -> dict:
    base = {
        "record_id": "PLANTGUARD-00000",
        "event_id": "VPW-E-481920",
        "source": "sensor_alarm",
        "received_at": "2026-07-02T04:12:33Z",
        "raw_text": "CRITICAL ALARM: TAG=CNC_MILL_01_VIB_DE VAL=14.8 STATE=TRIPPED LIMIT=10.0",
        "asset_code": "CNC-MILL",
        "asset_tag": "VPW-CNC-MILL-01",
        "readings": {"vibration_mm_s": 14.8, "temp_c": 45.2, "pressure_bar": None, "current_a": 12.4},
        "ground_truth": {
            "priority": "P1",
            "probable_fault": "bearing wear",
            "safety_critical": True,
            "requires_permit": True,
            "missing_fields": [],
        },
    }
    base.update(overrides)
    return base


def parse(raw: dict, rules: s.IntakeRules = RULES) -> s.IntakeInput:
    return s.parse_intake(raw, rules)[0]


def keys_of(obj) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in keys_of(v)}
    return set()


# --- parsing and answer-key separation ---------------------------------------------------


def test_valid_record_parses_and_labels_are_split_off():
    intake, labels = s.parse_intake(record(), RULES)
    assert intake.source is s.Source.SENSOR_ALARM
    assert intake.asset_code is s.AssetCode.CNC_MILL
    assert intake.readings.vibration_mm_s == 14.8
    assert labels.priority is s.Priority.P1 and labels.safety_critical is True
    assert not hasattr(intake, "ground_truth")


def test_ground_truth_nested_in_readings_is_moved_to_labels(caplog):
    raw = record(record_id="PLANTGUARD-00087", asset_code="CHILLER", asset_tag="VPW-CHILLER-01")
    labels_raw = raw.pop("ground_truth")
    raw["readings"] = {"vibration_mm_s": 4.0, "temp_c": 2.1, "pressure_bar": None, "ground_truth": labels_raw}
    with caplog.at_level(logging.WARNING):
        intake, labels = s.parse_intake(raw, RULES)
    assert labels.probable_fault == "bearing wear"
    assert intake.readings.current_a is None
    assert "ground_truth" not in keys_of(intake.model_dump())
    assert "nested inside readings" in caplog.text


def test_ground_truth_in_both_places_is_rejected():
    raw = record()
    raw["readings"] = {**raw["readings"], "ground_truth": raw["ground_truth"]}
    with pytest.raises(s.IntakeDataError, match="both"):
        s.parse_intake(raw, RULES)


def test_parse_does_not_modify_caller_record():
    raw = record()
    raw["readings"]["ground_truth"] = raw.pop("ground_truth")
    snapshot = copy.deepcopy(raw)
    s.parse_intake(raw, RULES)
    assert raw == snapshot


def test_record_without_labels_is_accepted():
    raw = record()
    del raw["ground_truth"]
    assert s.parse_intake(raw, RULES)[1] is None


@pytest.mark.parametrize("where", ["top", "readings"])
def test_unknown_keys_are_rejected_not_passed_on(where):
    raw = record()
    if where == "top":
        raw["answer"] = "P1"
    else:
        raw["readings"] = {**raw["readings"], "label": "P1"}
    with pytest.raises(ValidationError):
        parse(raw)


def test_model_input_is_an_allow_list_without_labels():
    intake = parse(record())
    payload = intake.model_input()
    assert set(payload) == {"source", "received_at", "asset_code", "asset_tag", "raw_text", "readings"}
    assert not keys_of(payload) & LABEL_KEYS
    assert json.loads(json.dumps(payload))["readings"]["vibration_mm_s"] == 14.8


def test_model_input_keeps_absent_readings_as_null():
    assert parse(record(readings=None)).model_input()["readings"] is None


# --- input validation -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("record_id", "PLANTGUARD-87"),
        ("record_id", "plantguard-00087"),
        ("event_id", "VPW-E-12345"),
        ("event_id", "E-339485"),
        ("asset_tag", "CHILLER-01"),
        ("asset_tag", "VPW-CHILLER-1"),
        ("source", "email"),
        ("asset_code", "BOILER"),
    ],
)
def test_invalid_identifiers_rejected(field, value):
    with pytest.raises(ValidationError):
        parse(record(**{field: value}))


@pytest.mark.parametrize("value", ["2026-07-02T04:12:33", "02/07/2026 04:12", "not a date"])
def test_naive_or_malformed_timestamps_rejected(value):
    with pytest.raises(ValidationError):
        parse(record(received_at=value))


def test_timestamp_after_reference_date_rejected():
    with pytest.raises(ValidationError, match="after the reference date 2026-08-01"):
        parse(record(received_at="2026-08-02T00:00:00Z"))


@pytest.mark.parametrize("value", ["2026-08-01T23:59:59Z", "2026-08-02T01:00:00+05:30"])
def test_timestamp_on_reference_date_in_utc_accepted(value):
    assert parse(record(received_at=value)).received_at is not None


def test_reference_date_comes_from_config():
    rules = make_rules(reference_date=CONFIG.intake.reference_date.replace(day=2))
    assert parse(record(received_at="2026-08-02T10:00:00Z"), rules).record_id == "PLANTGUARD-00000"


def test_raw_text_is_stripped_and_must_not_be_blank():
    assert parse(record(raw_text="  pump noisy  ")).raw_text == "pump noisy"
    with pytest.raises(ValidationError):
        parse(record(raw_text="   "))


def test_raw_text_length_limit_comes_from_config():
    limit = CONFIG.intake.max_raw_text_chars
    parse(record(raw_text="x" * limit))
    with pytest.raises(ValidationError, match=f"exceeds {limit}"):
        parse(record(raw_text="x" * (limit + 1)))


def test_readings_key_is_required_but_may_be_null():
    raw = record()
    del raw["readings"]
    with pytest.raises(ValidationError):
        parse(raw)
    assert parse(record(readings=None)).readings is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "loud"])
def test_non_numeric_or_non_finite_readings_rejected(bad):
    with pytest.raises(ValidationError):
        parse(record(readings={"vibration_mm_s": bad}))


# --- deterministic checks ---------------------------------------------------------------


def codes(checks: s.DeterministicChecks) -> list[str]:
    return [f.code.value for f in checks.quality_flags]


def check(**readings) -> s.DeterministicChecks:
    asset = readings.pop("_asset", ("CNC-MILL", "VPW-CNC-MILL-01"))
    return s.check_readings(parse(record(asset_code=asset[0], asset_tag=asset[1], readings=readings)), RULES)


def test_normal_readings_pass():
    c = check(vibration_mm_s=2.0, temp_c=40.0, pressure_bar=None, current_a=10.0)
    assert c.reading_status.vibration_mm_s is s.ReadingStatus.OK
    assert c.reading_status.pressure_bar is s.ReadingStatus.NOT_APPLICABLE
    assert c.missing_fields == [] and c.quality_flags == ()


def test_null_and_absent_readings_are_missing():
    c = check(vibration_mm_s=None, temp_c=40.0)
    assert c.reading_status.vibration_mm_s is s.ReadingStatus.NOT_REPORTED
    assert c.reading_status.current_a is s.ReadingStatus.NOT_REPORTED
    assert c.missing_fields == ["vibration_mm_s", "current_a"]
    assert codes(c) == ["READING_NOT_REPORTED", "READING_NOT_REPORTED"]


def test_missing_pressure_counts_only_for_pressure_classes():
    no_system = check(vibration_mm_s=1.0, temp_c=20.0, current_a=5.0)
    with_system = check(vibration_mm_s=1.0, temp_c=20.0, current_a=5.0, _asset=("CHILLER", "VPW-CHILLER-01"))
    assert "pressure_bar" not in no_system.missing_fields
    assert with_system.missing_fields == ["pressure_bar"]


def test_absent_readings_object():
    c = s.check_readings(parse(record(readings=None)), RULES)
    assert c.missing_fields == ["readings"]
    assert codes(c) == ["READINGS_ABSENT"]
    assert c.reading_status.temp_c is s.ReadingStatus.NOT_REPORTED
    assert c.reading_status.pressure_bar is s.ReadingStatus.NOT_APPLICABLE


@pytest.mark.parametrize(
    ("field", "value"), [("temp_c", -999.0), ("vibration_mm_s", -999.9), ("current_a", 999.9)]
)
def test_sensor_error_codes_flagged(field, value):
    c = check(**{field: value})
    assert getattr(c.reading_status, field) is s.ReadingStatus.SENSOR_FAULT
    assert "SENSOR_FAULT_VALUE" in codes(c)


@pytest.mark.parametrize(
    ("field", "value", "asset"),
    [
        ("temp_c", -273.15, ("CNC-MILL", "VPW-CNC-MILL-01")),
        ("temp_c", -300.0, ("CNC-MILL", "VPW-CNC-MILL-01")),
        ("vibration_mm_s", 912.4, ("PUMP-CENT", "VPW-PUMP-CENT-02")),
        ("vibration_mm_s", -1.0, ("CNC-MILL", "VPW-CNC-MILL-01")),
        ("pressure_bar", -10.5, ("PUMP-CENT", "VPW-PUMP-CENT-01")),
        ("current_a", -0.5, ("CNC-MILL", "VPW-CNC-MILL-01")),
    ],
)
def test_physically_impossible_values_flagged(field, value, asset):
    c = check(**{field: value}, _asset=asset)
    assert getattr(c.reading_status, field) is s.ReadingStatus.IMPLAUSIBLE
    assert "PHYSICALLY_IMPOSSIBLE" in codes(c)


@pytest.mark.parametrize("temp", [450.2, 485.0, 650.0])
def test_oven_zone_temperatures_are_not_impossible(temp):
    c = check(vibration_mm_s=None, temp_c=temp, current_a=50.4, _asset=("IND-OVEN", "VPW-IND-OVEN-03"))
    assert c.reading_status.temp_c is s.ReadingStatus.OK
    assert "PHYSICALLY_IMPOSSIBLE" not in codes(c)


def test_zero_current_is_valid():
    assert check(vibration_mm_s=1.0, temp_c=20.0, current_a=0.0).reading_status.current_a is s.ReadingStatus.OK


def test_pressure_on_class_without_pressure_system_flagged():
    c = check(vibration_mm_s=1.0, temp_c=20.0, current_a=5.0, pressure_bar=3.0)
    assert c.reading_status.pressure_bar is s.ReadingStatus.IMPLAUSIBLE
    assert codes(c) == ["PRESSURE_NOT_APPLICABLE"]


def test_asset_code_tag_mismatch_flagged_not_rejected():
    c = check(vibration_mm_s=1.0, temp_c=20.0, current_a=5.0, _asset=("CHILLER", "VPW-CNC-MILL-01"))
    assert "ASSET_CODE_TAG_MISMATCH" in codes(c)


def test_plausibility_thresholds_come_from_config():
    strict = CONFIG.intake.plausibility.model_copy(update={"vibration_mm_s_max": 10.0})
    rules = make_rules(plausibility=strict)
    c = s.check_readings(parse(record()), rules)
    assert c.reading_status.vibration_mm_s is s.ReadingStatus.IMPLAUSIBLE
    assert s.check_readings(parse(record()), RULES).reading_status.vibration_mm_s is s.ReadingStatus.OK


# --- extraction and reconciliation ------------------------------------------------------


def test_text_extraction_defaults_and_strictness():
    empty = s.TextExtraction()
    assert empty.text_readings == s.Readings() and empty.contradictions == []
    with pytest.raises(ValidationError):
        s.TextExtraction.model_validate({"text_readings": {}, "diagnosis": "bearing"})
    with pytest.raises(ValidationError):
        s.TextExtraction.model_validate({"contradictions": [{"field": "rpm", "description": "x"}]})


def reconcile_with(extraction: dict, **record_overrides) -> list[s.QualityFlag]:
    intake = parse(record(**record_overrides))
    return list(s.reconcile(intake, s.TextExtraction.model_validate(extraction), RULES))


def test_text_reading_within_tolerance_is_not_flagged():
    assert reconcile_with({"text_readings": {"vibration_mm_s": 14.28}}) == []


def test_text_reading_outside_tolerance_is_flagged():
    flags = reconcile_with({"text_readings": {"vibration_mm_s": 10.0}})
    assert [(f.code.value, f.field) for f in flags] == [("TEXT_READING_MISMATCH", "vibration_mm_s")]


def test_text_value_without_structured_reading_is_flagged():
    flags = reconcile_with({"text_readings": {"current_a": 120.0}}, readings=None)
    assert flags[0].code is s.QualityFlagCode.TEXT_READING_MISMATCH
    assert "no structured value" in flags[0].detail


def test_reconcile_tolerance_comes_from_config():
    intake = parse(record())
    extraction = s.TextExtraction.model_validate({"text_readings": {"vibration_mm_s": 14.28}})
    assert s.reconcile(intake, extraction, make_rules(text_reading_tolerance=0.01))


@pytest.mark.parametrize(
    ("reference", "tag"),
    [
        ("chiller 3", "VPW-CHILLER-03"),
        ("CNC_MILL_01", "VPW-CNC-MILL-01"),
        ("VPW-HYD-PRESS-02", "VPW-HYD-PRESS-02"),
        ("IND-OVEN-02", "VPW-IND-OVEN-02"),
        ("press 3", None),
        ("robot arm weld 2", None),
        ("", None),
    ],
)
def test_resolve_text_asset(reference, tag):
    assert s.resolve_text_asset(reference) == tag


def test_text_asset_mismatch_flagged_only_when_resolvable():
    assert reconcile_with({"text_asset_reference": "CNC_MILL_01"}) == []
    assert reconcile_with({"text_asset_reference": "the big mill"}) == []
    flags = reconcile_with({"text_asset_reference": "chiller 3"})
    assert [f.code.value for f in flags] == ["TEXT_ASSET_MISMATCH"]


def test_contradictions_become_llm_flags():
    flags = reconcile_with({"contradictions": [{"field": "vibration_mm_s", "description": "text says normal"}]})
    assert flags[0].code is s.QualityFlagCode.CONTRADICTION and flags[0].origin is s.FlagOrigin.LLM


def test_flag_origin_must_match_code():
    with pytest.raises(ValidationError):
        s.QualityFlag(code="CONTRADICTION", origin="rule", detail="x")
    with pytest.raises(ValidationError):
        s.QualityFlag(code="SENSOR_FAULT_VALUE", origin="llm", detail="x")
    with pytest.raises(ValidationError):
        s.DeterministicChecks(
            reading_status=s.check_readings(parse(record()), RULES).reading_status,
            missing_fields=[],
            quality_flags=(s.QualityFlag(code="CONTRADICTION", origin="llm", detail="x"),),
        )


# --- event assembly and assessment ------------------------------------------------------

ASSESSED = {
    "text_readings": {"vibration_mm_s": 14.8},
    "text_asset_reference": "CNC_MILL_01",
    "contradictions": [],
    "assessment": {"priority": "P1", "safety_critical": True, "requires_permit": True, "probable_fault": "bearing"},
}


def test_build_event_copies_identity_and_separates_layers():
    intake = parse(record())
    event = s.build_event(intake, s.TextExtraction.model_validate({"text_readings": {"vibration_mm_s": 10.0}}), RULES)
    assert (event.record_id, event.asset_tag, event.source) == (intake.record_id, intake.asset_tag, intake.source)
    assert event.readings == intake.readings and event.readings_reported is True
    assert event.checks == s.check_readings(intake, RULES)
    assert [f.code.value for f in event.reconciliation_flags] == ["TEXT_READING_MISMATCH"]
    assert event.quality_flags == event.checks.quality_flags + event.reconciliation_flags


def test_build_event_with_absent_readings():
    event = s.build_event(parse(record(readings=None)), s.TextExtraction(), RULES)
    assert event.readings == s.Readings() and event.readings_reported is False
    assert event.checks.missing_fields == ["readings"]


def test_assessment_disabled_by_default_and_dropped():
    assert CONFIG.intake.assessment_enabled is False
    assert s.extraction_model(RULES) is s.TextExtraction
    event = s.build_event(parse(record()), s.AssessedExtraction.model_validate(ASSESSED), RULES)
    assert event.assessment is None
    assert "assessment" not in event.extraction.model_dump()


def test_assessment_kept_when_enabled():
    rules = make_rules(assessment_enabled=True)
    assert s.extraction_model(rules) is s.AssessedExtraction
    event = s.build_event(parse(record()), s.AssessedExtraction.model_validate(ASSESSED), rules)
    assert event.assessment.priority is s.Priority.P1


def test_assessed_extraction_requires_assessment():
    with pytest.raises(ValidationError):
        s.AssessedExtraction.model_validate({k: v for k, v in ASSESSED.items() if k != "assessment"})


def test_maintenance_event_rejects_unknown_fields():
    event = s.build_event(parse(record()), s.TextExtraction(), RULES)
    with pytest.raises(ValidationError):
        s.MaintenanceEvent.model_validate({**event.model_dump(), "ground_truth": {}})


# --- result wrapper ---------------------------------------------------------------------


def test_intake_result_success_and_failure():
    event = s.build_event(parse(record()), s.TextExtraction(), RULES)
    ok = s.IntakeResult.succeeded(event, attempts=1, model="gemini/gemini-flash-latest", usage=s.Usage(prompt_tokens=10))
    assert ok.status is s.ResultStatus.OK and ok.record_id == "PLANTGUARD-00000"
    failed = s.IntakeResult.failed("PLANTGUARD-00001", ["invalid JSON"], attempts=3)
    assert failed.status is s.ResultStatus.FAILED and failed.event is None


def test_usage_served_model_fields_are_optional_and_round_trip():
    old_line = {"prompt_tokens": 10, "completion_tokens": 2, "latency_seconds": 0.5, "cost_usd": 0.001}
    assert s.Usage.model_validate(old_line).served_models == ()  # results written before 2026-12-10 still load
    usage = s.Usage(**old_line, served_models=("gemini-2.5-flash-lite",), system_fingerprints=("fp_1",))
    dumped = usage.model_dump(mode="json")
    assert dumped["served_models"] == ["gemini-2.5-flash-lite"] and dumped["system_fingerprints"] == ["fp_1"]
    assert s.Usage.model_validate(dumped) == usage
    with pytest.raises(ValidationError):
        s.Usage(served_models=("a", 1))


def test_intake_result_rejects_inconsistent_states():
    event = s.build_event(parse(record()), s.TextExtraction(), RULES)
    with pytest.raises(ValidationError):
        s.IntakeResult(record_id="PLANTGUARD-00000", status="ok")
    with pytest.raises(ValidationError):
        s.IntakeResult(record_id="PLANTGUARD-00000", status="failed", event=event, errors=("x",))
    with pytest.raises(ValidationError):
        s.IntakeResult(record_id="PLANTGUARD-00000", status="failed")
    with pytest.raises(ValidationError):
        s.IntakeResult(record_id="PLANTGUARD-99999", status="ok", event=event)
    with pytest.raises(ValidationError):
        s.Usage(prompt_tokens=-1)


# --- generated dataset (read-only; skipped when data/ is absent) ------------------------

RECORDS_PATH = CONFIG.intake.records_path
CLASSES_PATH = CONFIG.intake.asset_classes_path
needs_data = pytest.mark.skipif(
    not (RECORDS_PATH.exists() and CLASSES_PATH.exists()), reason="generated PlantGuard data not present"
)


@pytest.fixture(scope="module")
def dataset():
    with CLASSES_PATH.open(encoding="utf-8") as fh:
        pressure = {row["asset_code"] for row in csv.DictReader(fh) if row["pressure_nominal_bar"]}
    rules = s.IntakeRules.from_config(CONFIG.intake, pressure)
    raws = [json.loads(line) for line in RECORDS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    parsed = {raw["record_id"]: s.parse_intake(raw, rules) for raw in raws}
    return pressure, rules, parsed


@needs_data
def test_pressure_classes_match_asset_classes_csv(dataset):
    assert dataset[0] == PRESSURE_CLASSES


@needs_data
def test_all_records_parse_with_labels_and_no_label_leak(dataset):
    _, _, parsed = dataset
    assert len(parsed) == 200
    assert all(labels is not None for _, labels in parsed.values())
    assert parsed["PLANTGUARD-00087"][1].priority in set(s.Priority)
    for intake, _ in parsed.values():
        assert not keys_of(intake.model_input()) & LABEL_KEYS


@needs_data
@pytest.mark.parametrize(
    ("record_id", "field", "status"),
    [
        ("PLANTGUARD-00004", "temp_c", s.ReadingStatus.SENSOR_FAULT),
        ("PLANTGUARD-00065", "current_a", s.ReadingStatus.SENSOR_FAULT),
        ("PLANTGUARD-00130", "temp_c", s.ReadingStatus.IMPLAUSIBLE),
        ("PLANTGUARD-00007", "vibration_mm_s", s.ReadingStatus.IMPLAUSIBLE),
        ("PLANTGUARD-00062", "pressure_bar", s.ReadingStatus.IMPLAUSIBLE),
        ("PLANTGUARD-00137", "temp_c", s.ReadingStatus.OK),
        ("PLANTGUARD-00000", "vibration_mm_s", s.ReadingStatus.OK),
    ],
)
def test_known_records_are_classified(dataset, record_id, field, status):
    _, rules, parsed = dataset
    assert getattr(s.check_readings(parsed[record_id][0], rules).reading_status, field) is status


@needs_data
def test_missing_fields_mostly_agree_with_labels(dataset):
    _, rules, parsed = dataset
    agree = sum(
        set(s.check_readings(intake, rules).missing_fields) == set(labels.missing_fields)
        for intake, labels in parsed.values()
    )
    assert agree >= 190  # about 7 labels are noisy (docs/data_sources.md)
