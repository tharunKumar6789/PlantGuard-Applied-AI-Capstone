"""Unit tests for the sensor-history lookup (get_sensor_history in src/capstone/tools/lookups.py).

Runs on a small temporary runtime copy with two machines and full 720-hour histories built from
designed series (e.g. a reading rising by exactly 0.01 per hour), through run_tool(). No LLM.
"""

import json
from functools import partial

import pytest

from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.tools.lookups import get_sensor_history
from capstone.tools.runner import run_tool
from test_mock_repository import VALID, write_table

MILL, PUMP = "VPW-CNC-MILL-01", "VPW-PUMP-CENT-02"
CLASSES = [
    {**VALID["asset_classes"], "asset_code": "CNC-MILL", "description": "Vertical CNC Machining Centre",
     "primary_skill": "Mechanical", "secondary_skill": "Electrical", "vibration_warning_mm_s": 4.5,
     "vibration_trip_mm_s": 7.1, "temp_warning_c": 72, "temp_trip_c": 86, "pressure_nominal_bar": None,
     "pressure_low_alarm_bar": None},
    {**VALID["asset_classes"], "asset_code": "PUMP-CENT", "description": "Centrifugal Process Pump",
     "primary_skill": "Mechanical", "secondary_skill": "Electrical", "vibration_warning_mm_s": 5.0,
     "vibration_trip_mm_s": 8.0, "temp_warning_c": 75, "temp_trip_c": 90, "pressure_nominal_bar": 4.2,
     "pressure_low_alarm_bar": 3.4},
]
ASSETS = [{**VALID["assets"], "asset_tag": MILL, "asset_code": "CNC-MILL", "criticality": "B"},
          {**VALID["assets"], "asset_tag": PUMP, "asset_code": "PUMP-CENT", "criticality": "A"}]
STEADY = {"vibration_mm_s": lambda h: 3.0, "temp_c": lambda h: 50.0, "current_a": lambda h: 30.0, "pressure_bar": lambda h: 4.2}


def write_histories(folder, mill=None, pump=None, *, skip=None, hidden=True):
    """Write 720 hours for both machines; `mill`/`pump` override STEADY series; `skip` drops (table, tag, hour)."""
    telemetry, pressure = [], []
    for tag, overrides in ((MILL, mill or {}), (PUMP, pump or {})):
        series = {**STEADY, **overrides}
        for hour in range(720):
            if skip != ("telemetry", tag, hour):
                row = {"asset_tag": tag, "hour_index": hour, "vibration_mm_s": series["vibration_mm_s"](hour),
                       "temp_c": series["temp_c"](hour), "current_a": series["current_a"](hour)}
                telemetry.append({**row, "seeded_fault": hour > 600} if hidden else row)
            if tag == PUMP and skip != ("telemetry_pressure", tag, hour):
                pressure.append({"asset_tag": tag, "hour_index": hour, "pressure_bar": series["pressure_bar"](hour)})
    write_table(folder, "telemetry", telemetry)
    write_table(folder, "telemetry_pressure", pressure)
    return repo.MockApiRepository(folder)


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    write_table(folder, "assets", ASSETS)
    write_table(folder, "asset_classes", CLASSES)
    return folder


@pytest.fixture
def store(folder):
    return write_histories(folder)


def call(store, arguments):
    return run_tool(t.GET_SENSOR_HISTORY, partial(get_sensor_history, repository=store), arguments)


def history(store, arguments) -> t.SensorHistoryResult:
    response = call(store, arguments)
    assert isinstance(response, ToolSuccess), response
    assert isinstance(response.result, t.SensorHistoryResult)
    return response.result


def reading(result, measure) -> t.ReadingSummary:
    return next(r for r in result.readings if r.measure == measure)


# --- machine, window, pressure applicability ------------------------------------------------


def test_valid_history_for_a_machine_without_pressure(store):
    result = history(store, {"asset_tag": MILL})
    assert (result.asset_tag, result.asset_code.value, result.criticality, result.pressure_monitored) == (MILL, "CNC-MILL", "B", False)
    assert [r.measure for r in result.readings] == ["vibration_mm_s", "temp_c", "current_a"]
    assert (result.window.first_hour_index, result.window.last_hour_index, result.window.hours) == (696, 719, 24)
    assert [r.unit for r in result.readings] == ["mm/s", "°C", "A"]


def test_pressure_is_reported_only_for_a_pressure_class(store):
    result = history(store, {"asset_tag": PUMP})
    assert result.pressure_monitored and [r.measure for r in result.readings][-1] == "pressure_bar"
    pressure = reading(result, "pressure_bar")
    assert (pressure.unit, pressure.nominal, pressure.low_alarm, pressure.warning_limit, pressure.trip_limit) == ("bar", 4.2, 3.4, None, None)


@pytest.mark.parametrize(("hours", "first"), [(1, 719), (24, 696), (168, 552), (720, 0)])
def test_window_is_the_last_n_hours(store, hours, first):
    window = history(store, {"asset_tag": MILL, "hours": hours}).window
    assert (window.first_hour_index, window.last_hour_index, window.hours) == (first, 719, hours)


def test_limits_come_from_the_machine_class(store):
    mill, pump = history(store, {"asset_tag": MILL}), history(store, {"asset_tag": PUMP})
    assert (reading(mill, "vibration_mm_s").warning_limit, reading(mill, "vibration_mm_s").trip_limit) == (4.5, 7.1)
    assert (reading(pump, "temp_c").warning_limit, reading(pump, "temp_c").trip_limit) == (75, 90)
    current = reading(mill, "current_a")
    assert (current.warning_limit, current.trip_limit, current.latest_status) == (None, None, "no_limit")
    assert (current.hours_at_or_above_warning, current.hours_at_or_above_trip, current.hours_below_low_alarm) == (None, None, None)


# --- statistics and trend -------------------------------------------------------------------


def test_minimum_maximum_mean_and_latest(folder):
    values = {716: 1.0, 717: 4.0, 718: 2.0, 719: 3.0}  # last four hours
    store = write_histories(folder, mill={"vibration_mm_s": lambda h: values.get(h, 3.0)})
    vib = reading(history(store, {"asset_tag": MILL, "hours": 4}), "vibration_mm_s")
    assert (vib.latest, vib.minimum, vib.maximum, vib.mean) == (3.0, 1.0, 4.0, 2.5)


@pytest.mark.parametrize(
    ("series", "per_24h"),
    [
        (lambda h: 2.0 + 0.01 * h, 0.24),     # rising 0.01 per hour
        (lambda h: 40.0 - 0.05 * h, -1.2),    # falling 0.05 per hour
        (lambda h: 30.0, 0.0),                # flat
    ],
    ids=["rising", "falling", "flat"],
)
def test_trend_is_the_least_squares_slope_per_24_hours(folder, series, per_24h):
    store = write_histories(folder, mill={"current_a": series})
    for hours in (2, 24, 720):
        assert reading(history(store, {"asset_tag": MILL, "hours": hours}), "current_a").change_per_24h == pytest.approx(per_24h)


def test_trend_uses_least_squares_not_first_and_last(folder):
    values = {716: 0.0, 717: 3.0, 718: 0.0, 719: 3.0}  # first-to-last would be +1/h; least squares is 0.6/h
    store = write_histories(folder, mill={"current_a": lambda h: values.get(h, 0.0)})
    assert reading(history(store, {"asset_tag": MILL, "hours": 4}), "current_a").change_per_24h == pytest.approx(0.6 * 24)


def test_one_hour_window_has_no_trend(store):
    result = history(store, {"asset_tag": PUMP, "hours": 1})
    assert all(r.change_per_24h is None for r in result.readings)
    assert all(r.latest == r.minimum == r.maximum == r.mean for r in result.readings)


def test_mean_stays_within_range_despite_rounding(folder):
    store = write_histories(folder, mill={"vibration_mm_s": lambda h: 0.1})  # fmean of 0.1s can drift a last digit
    vib = reading(history(store, {"asset_tag": MILL, "hours": 3}), "vibration_mm_s")
    assert vib.minimum <= vib.mean <= vib.maximum and vib.mean == pytest.approx(0.1)


# --- alarm status and hour counts -----------------------------------------------------------


@pytest.mark.parametrize(
    ("last", "status"),
    [(4.49, "normal"), (4.5, "warning"), (7.09, "warning"), (7.1, "trip"), (9.0, "trip")],
)
def test_upper_limit_boundaries(folder, last, status):
    store = write_histories(folder, mill={"vibration_mm_s": lambda h: last if h == 719 else 3.0})
    assert reading(history(store, {"asset_tag": MILL}), "vibration_mm_s").latest_status == status


@pytest.mark.parametrize(("last", "status"), [(3.4, "normal"), (3.39, "below_low_alarm"), (0.5, "below_low_alarm")])
def test_low_pressure_alarm_boundary(folder, last, status):
    store = write_histories(folder, pump={"pressure_bar": lambda h: last if h == 719 else 4.2})
    assert reading(history(store, {"asset_tag": PUMP}), "pressure_bar").latest_status == status


def test_hour_counts_beyond_limits(folder):
    # last 10 hours: vibration 3, 4.5 (warning), 7.1 (trip), ...; pressure below the 3.4 alarm in 4 of them
    vib = [3.0, 4.5, 7.1, 8.0, 4.6, 3.0, 4.5, 3.0, 7.5, 5.0]
    press = [4.2, 3.39, 3.4, 3.0, 4.2, 2.0, 4.2, 3.41, 3.3, 4.2]
    store = write_histories(folder, mill={"vibration_mm_s": lambda h: vib[h - 710] if h >= 710 else 3.0},
                            pump={"pressure_bar": lambda h: press[h - 710] if h >= 710 else 4.2})
    mill_vib = reading(history(store, {"asset_tag": MILL, "hours": 10}), "vibration_mm_s")
    assert (mill_vib.hours_at_or_above_warning, mill_vib.hours_at_or_above_trip, mill_vib.latest_status) == (7, 3, "warning")
    pump_p = reading(history(store, {"asset_tag": PUMP, "hours": 10}), "pressure_bar")
    assert (pump_p.hours_below_low_alarm, pump_p.latest_status) == (4, "normal")


def test_temperature_limits_are_whole_degrees_in_the_data(folder):
    store = write_histories(folder, mill={"temp_c": lambda h: 86.0 if h == 719 else 50.0})
    temp = reading(history(store, {"asset_tag": MILL}), "temp_c")
    assert (temp.latest_status, temp.hours_at_or_above_trip, temp.hours_at_or_above_warning) == ("trip", 1, 1)


# --- errors ---------------------------------------------------------------------------------


def test_unknown_machine_is_not_found(store):
    response = call(store, {"asset_tag": "VPW-PUMP-CENT-09"})
    assert (response.error.code, response.error.field) == (ToolErrorCode.NOT_FOUND, "asset_tag")
    assert response.error.message == "No machine with asset_tag VPW-PUMP-CENT-09 exists."


def test_missing_asset_class_is_data_unavailable(folder, store, caplog):
    write_table(folder, "asset_classes", [CLASSES[1]])  # the CNC-MILL class row is gone
    with caplog.at_level("ERROR", logger="capstone.tools.lookups"):
        response = call(repo.MockApiRepository(folder), {"asset_tag": MILL})
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert response.error.message == f"The sensor history of {MILL} is incomplete right now. Tell the user; do not guess the readings."
    assert "CNC-MILL of VPW-CNC-MILL-01 has no row in asset_classes" in caplog.text


@pytest.mark.parametrize(
    ("skip", "tag"),
    [(("telemetry", MILL, 719), MILL), (("telemetry", MILL, 700), MILL), (("telemetry_pressure", PUMP, 710), PUMP)],
)
def test_missing_hour_in_the_window_is_data_unavailable(folder, skip, tag, caplog):
    store = write_histories(folder, skip=skip)
    with caplog.at_level("ERROR", logger="capstone.tools.lookups"):
        response = call(store, {"asset_tag": tag})
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert f"{skip[0]} has no row for {tag} hour {skip[2]}" in caplog.text


def test_missing_hour_outside_the_window_does_not_matter(folder):
    store = write_histories(folder, skip=("telemetry", MILL, 10))
    assert history(store, {"asset_tag": MILL, "hours": 24}).window.hours == 24


@pytest.mark.parametrize(
    ("table", "content"),
    [("telemetry", None), ("telemetry", "[{broken"), ("telemetry_pressure", None), ("assets", None), ("asset_classes", "{}")],
)
def test_missing_or_malformed_tables_are_data_unavailable_without_details(folder, store, table, content):
    path = folder / f"{table}.json"
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")
    response = call(repo.MockApiRepository(folder), {"asset_tag": PUMP})
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    for detail in (f"{table}.json", "Traceback", " row ", str(folder)):
        assert detail not in response.error.message


def test_telemetry_without_its_hidden_column_is_data_unavailable(folder):
    store = write_histories(folder, hidden=False)  # the loader requires the hidden column to exist
    assert call(store, {"asset_tag": MILL}).error.code is ToolErrorCode.DATA_UNAVAILABLE


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"hours": 24},
        {"asset_tag": "pump 2"},
        {"asset_tag": MILL, "hours": 0},
        {"asset_tag": MILL, "hours": 721},
        {"asset_tag": MILL, "hours": "24"},
        {"asset_tag": MILL, "hours": 24.0},
        {"asset_tag": MILL, "measure": "vibration_mm_s"},
    ],
)
def test_invalid_arguments_are_rejected_before_any_lookup(store, arguments, monkeypatch):
    monkeypatch.setattr(store, "get", lambda *a: pytest.fail("the repository must not be queried"))
    response = call(store, arguments)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT


# --- no leakage, determinism, JSON, read-only -----------------------------------------------


def test_hidden_fault_column_never_reaches_the_result(store):
    text = call(store, {"asset_tag": PUMP, "hours": 720}).model_dump_json()
    assert "seeded_fault" not in text and "fault" not in text.lower()


def test_results_are_deterministic_and_round_trip_through_json(store):
    first = call(store, {"asset_tag": PUMP, "hours": 168})
    second = call(repo.MockApiRepository(store.runtime_dir), {"asset_tag": PUMP, "hours": 168})
    assert first == second and first.model_dump_json() == second.model_dump_json()
    assert ToolSuccess[t.SensorHistoryResult].model_validate_json(first.model_dump_json()) == first
    assert json.loads(first.model_dump_json())["result"]["readings"][3]["unit"] == "bar"


def test_lookup_never_writes_to_the_runtime_copy(store):
    before = {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()}
    for arguments in ({"asset_tag": MILL}, {"asset_tag": PUMP, "hours": 720}, {"asset_tag": "VPW-PUMP-CENT-09"}):
        call(store, arguments)
    assert {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()} == before
