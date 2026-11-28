"""Integration tests: the M2 tool functions on the real runtime copy of the mock API tables.

Offline and read-only. Skipped when runtime/mock_api/ has not been seeded on this machine; seed
it with: python scripts/seed_runtime.py. Later sub-steps add the other tools here.
"""

import json
from functools import partial
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.tools.actions import HUMAN_REVIEW_FILE, request_human_review, review_store_path
from capstone.tools.calculators import calculate_downtime_cost
from capstone.tools.lookups import find_available_technicians, find_spare_parts, get_sensor_history
from capstone.tools.registry import ToolDependencies, ToolRegistry
from capstone.tools.runner import run_tool

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
RUNTIME_DIR = repo.runtime_dir_for(SETTINGS)

pytestmark = pytest.mark.skipif(
    not (RUNTIME_DIR / repo.SEED_MANIFEST).is_file(), reason="runtime/mock_api/ not seeded on this machine"
)


@pytest.fixture(scope="module")
def store():
    return repo.MockApiRepository.from_settings(SETTINGS)


def downtime(store, arguments):
    return run_tool(t.CALCULATE_DOWNTIME_COST, partial(calculate_downtime_cost, repository=store), arguments)


# --- calculate_downtime_cost ----------------------------------------------------------------


def test_downtime_cost_matches_the_recorded_cost_for_every_work_order(store):
    orders = store.rows("work_orders")
    assert len(orders) == 400
    for order in orders:
        response = downtime(store, {"work_order_id": order.work_order_id})
        assert isinstance(response, ToolSuccess), (order.work_order_id, response)
        result = response.result
        assert result.cost_inr == result.recorded_cost_inr, order.work_order_id
        assert result.downtime_hours == order.downtime_minutes / 60 and result.asset_tag == order.asset_tag


def test_asset_mode_uses_each_assets_own_rate(store):
    for asset in store.rows("asset_criticality"):
        result = downtime(store, {"downtime_hours": 2, "asset_tag": asset.asset_tag}).result
        assert (result.rate_inr_per_hour, result.criticality) == (asset.downtime_cost_per_hour_inr, asset.criticality)
        assert result.cost_inr == 2 * asset.downtime_cost_per_hour_inr


def test_class_mode_uses_the_criticality_matrix_defaults(store):
    for rule in store.rows("criticality_matrix"):
        result = downtime(store, {"downtime_hours": 3, "criticality": rule.criticality}).result
        assert (result.rate_inr_per_hour, result.rate_source) == (rule.default_downtime_cost_inr_per_hour, "class_default")


def test_unknown_ids_are_not_found_on_real_data(store):
    for arguments in ({"work_order_id": "VPW-WO-99999"}, {"downtime_hours": 1, "asset_tag": "VPW-PUMP-CENT-09"}):
        response = downtime(store, arguments)
        assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.NOT_FOUND


# --- find_spare_parts -----------------------------------------------------------------------


def parts(store, arguments):
    return run_tool(t.FIND_SPARE_PARTS, partial(find_spare_parts, repository=store), arguments)


def expected_parts(store, *, asset_code=None, text=None, reorder_only=False) -> list[str]:
    """Independent recomputation from the inventory rows, for comparison."""
    return sorted(
        p.part_number for p in store.rows("inventory")
        if (asset_code is None or p.asset_code.value == asset_code)
        and (text is None or text.casefold() in p.description.casefold())
        and (not reorder_only or p.on_hand <= p.reorder_point)
    )


def test_every_inventory_part_is_found_with_the_right_supplier_join(store):
    for part in store.rows("inventory"):
        response = parts(store, {"part_number": part.part_number})
        assert isinstance(response, ToolSuccess), part.part_number
        (item,) = response.result.parts
        quote = store.require("part_suppliers", part.part_number)
        assert (item.supplier_id, item.min_order_quantity) == (quote.supplier_id, quote.min_order_quantity)
        assert (item.unit_cost_inr, item.lead_time_days) == (quote.unit_price_inr, quote.quoted_lead_time_days)
        assert (item.on_hand, item.reorder_point, item.description) == (part.on_hand, part.reorder_point, part.description)
        assert item.at_or_below_reorder_point == (part.on_hand <= part.reorder_point)


@pytest.mark.parametrize(
    "criteria",
    [
        {"asset_code": "CHILLER"},
        {"asset_code": "CHILLER", "reorder_only": True},
        {"text": "bearing"},
        {"asset_code": "CNC-MILL", "text": "bearing"},
        {"text": "seal", "reorder_only": True},
        {"asset_code": "IND-OVEN", "text": "valve", "reorder_only": True},
    ],
)
def test_filters_match_an_independent_recomputation(store, criteria):
    arguments = {"max_results": 50}
    if "asset_code" in criteria:
        arguments["asset_code"] = criteria["asset_code"]
    if "text" in criteria:
        arguments["description_contains"] = criteria["text"]
    if criteria.get("reorder_only"):
        arguments["at_or_below_reorder_point_only"] = True
    result = parts(store, arguments).result
    expected = expected_parts(store, **criteria)
    assert result.total_matches == len(expected)
    assert [p.part_number for p in result.parts] == expected[:50]


def test_default_limit_truncates_a_whole_class_in_part_number_order(store):
    result = parts(store, {"asset_code": "CHILLER"}).result
    expected = expected_parts(store, asset_code="CHILLER")
    assert len(expected) > 20 and (result.returned, result.truncated, result.total_matches) == (20, True, len(expected))
    assert [p.part_number for p in result.parts] == expected[:20]


def test_unknown_part_number_is_not_found_on_real_data(store):
    response = parts(store, {"part_number": "VPW-P-99999"})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.NOT_FOUND


# --- find_available_technicians -------------------------------------------------------------

TODAY = SETTINGS.intake.reference_date
LEVEL = {"L1": 1, "L2": 2, "L3": 3}


def technicians(store, arguments):
    tool = partial(find_available_technicians, repository=store, reference_date=TODAY)
    return run_tool(t.FIND_AVAILABLE_TECHNICIANS, tool, arguments)


def expected_technicians(store, trade, day, hours=1, shift=None, certification=None, loto=False) -> list[str]:
    """Independent recomputation from technicians and technician_calendar, in the approved order."""
    rows = []
    for tech in store.rows("technicians"):
        if trade not in (tech.primary_skill, tech.secondary_skill):
            continue
        cal = store.require("technician_calendar", tech.technician_id, day)
        if cal.status != "on_shift" or cal.available_hours < hours or (shift and cal.shift != shift):
            continue
        if certification and not getattr(tech, f"{certification}_certified"):
            continue
        if loto and not tech.loto_authorised:
            continue
        rows.append((-cal.available_hours, -LEVEL[tech.skill_level], tech.technician_id))
    return [tech_id for *_, tech_id in sorted(rows)]


@pytest.mark.parametrize("trade", ["Mechanical", "Electrical", "Instrumentation", "Hydraulics", "Robotics"])
@pytest.mark.parametrize("day", ["2026-08-01", "2026-08-05", "2026-08-16", "2026-08-28"])
def test_every_trade_on_several_days_matches_an_independent_recomputation(store, trade, day):
    result = technicians(store, {"trade": trade, "date": day, "max_results": 40}).result
    assert [m.technician_id for m in result.matches] == expected_technicians(store, trade, day)
    assert result.total_matches == len(result.matches) and not result.truncated


@pytest.mark.parametrize(
    "filters",
    [
        {"hours": 4},
        {"hours": 8},
        {"shift": "B"},
        {"certification": "high_voltage"},
        {"loto": True},
        {"hours": 2, "shift": "A", "certification": "work_at_height", "loto": True},
    ],
)
def test_filters_on_real_data_match_an_independent_recomputation(store, filters):
    arguments = {"trade": "Electrical", "date": "2026-08-05", "max_results": 40}
    names = {"hours": "hours_needed", "shift": "shift", "certification": "required_certification", "loto": "require_loto_authorised"}
    arguments.update({names[k]: v for k, v in filters.items()})
    result = technicians(store, arguments).result
    assert [m.technician_id for m in result.matches] == expected_technicians(store, "Electrical", "2026-08-05", **filters)


def test_reported_hours_and_skills_agree_with_the_real_tables(store):
    for match in technicians(store, {"trade": "Mechanical", "date": "2026-08-10", "max_results": 40}).result.matches:
        tech = store.require("technicians", match.technician_id)
        cal = store.require("technician_calendar", match.technician_id, "2026-08-10")
        assert (match.available_hours, match.booked_hours, match.shift) == (cal.available_hours, cal.booked_hours, cal.shift)
        assert match.matched_by == ("primary" if tech.primary_skill == "Mechanical" else "secondary")
        assert match.booked_hours + match.available_hours == 8


def test_default_limit_and_truncation_on_real_data(store):
    expected = expected_technicians(store, "Mechanical", "2026-08-05")
    result = technicians(store, {"trade": "Mechanical", "date": "2026-08-05"}).result
    assert result.total_matches == len(expected) and [m.technician_id for m in result.matches] == expected[:10]
    assert result.truncated == (len(expected) > 10)


@pytest.mark.parametrize("day", ["2026-07-31", "2026-08-29"])
def test_dates_outside_the_real_calendar_are_out_of_range(store, day):
    response = technicians(store, {"trade": "Electrical", "date": day})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.OUT_OF_RANGE
    assert "choose a date from 2026-08-01 to 2026-08-28" in response.error.message


# --- get_sensor_history ---------------------------------------------------------------------

WINDOWS = (1, 24, 168, 720)


def sensor(store, arguments):
    return run_tool(t.GET_SENSOR_HISTORY, partial(get_sensor_history, repository=store), arguments)


def intake_machines() -> list[str]:
    import json

    records = SETTINGS.intake.records_path
    if not records.exists():
        pytest.skip("intake records not present")
    lines = records.read_text(encoding="utf-8").splitlines()
    return sorted({json.loads(line)["asset_tag"] for line in lines if line.strip()})


def series_by_asset(store, table, column) -> dict[str, dict[int, float]]:
    """Independent reading of a whole table (not the tool's per-hour lookups)."""
    out: dict[str, dict[int, float]] = {}
    for row in store.rows(table):
        out.setdefault(row.asset_tag, {})[row.hour_index] = getattr(row, column)
    return out


def least_squares_per_24h(xs, ys):
    """Textbook slope formula, written out independently of statistics.linear_regression."""
    n = len(xs)
    mean_x, mean_y = sum(xs) / n, sum(ys) / n
    return 24 * sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / sum((x - mean_x) ** 2 for x in xs)


@pytest.fixture(scope="module")
def real_series(store):
    return {
        "vibration_mm_s": series_by_asset(store, "telemetry", "vibration_mm_s"),
        "temp_c": series_by_asset(store, "telemetry", "temp_c"),
        "current_a": series_by_asset(store, "telemetry", "current_a"),
        "pressure_bar": series_by_asset(store, "telemetry_pressure", "pressure_bar"),
    }


def test_every_intake_machine_gets_a_valid_history(store):
    machines = intake_machines()
    assert len(machines) == len(store.rows("assets"))  # the 200 intake records cover all 28 machines
    for tag in machines:
        response = sensor(store, {"asset_tag": tag})
        assert isinstance(response, ToolSuccess) and isinstance(response.result, t.SensorHistoryResult), tag


@pytest.mark.parametrize("hours", WINDOWS)
def test_statistics_trend_and_alarms_match_an_independent_recomputation(store, real_series, hours):
    hour_range = list(range(720 - hours, 720))
    for tag in intake_machines():
        result = sensor(store, {"asset_tag": tag, "hours": hours}).result
        asset = store.require("assets", tag)
        limits = store.require("asset_classes", asset.asset_code)
        assert result.pressure_monitored == (limits.pressure_nominal_bar is not None)
        assert result.pressure_monitored == (tag in real_series["pressure_bar"])
        assert (result.window.first_hour_index, result.window.last_hour_index) == (720 - hours, 719)
        for summary in result.readings:
            values = [real_series[summary.measure][tag][h] for h in hour_range]
            assert summary.latest == values[-1] and summary.minimum == min(values) and summary.maximum == max(values)
            assert summary.mean == pytest.approx(sum(values) / len(values))
            if hours == 1:
                assert summary.change_per_24h is None
            else:
                assert summary.change_per_24h == pytest.approx(least_squares_per_24h(hour_range, values), abs=1e-9)
            if summary.measure in ("vibration_mm_s", "temp_c"):
                warn, trip = ((limits.vibration_warning_mm_s, limits.vibration_trip_mm_s) if summary.measure == "vibration_mm_s"
                              else (limits.temp_warning_c, limits.temp_trip_c))
                assert (summary.warning_limit, summary.trip_limit) == (warn, trip)
                assert summary.hours_at_or_above_warning == sum(v >= warn for v in values)
                assert summary.hours_at_or_above_trip == sum(v >= trip for v in values)
                assert summary.latest_status == ("trip" if values[-1] >= trip else "warning" if values[-1] >= warn else "normal")
            elif summary.measure == "pressure_bar":
                assert (summary.nominal, summary.low_alarm) == (limits.pressure_nominal_bar, limits.pressure_low_alarm_bar)
                assert summary.hours_below_low_alarm == sum(v < limits.pressure_low_alarm_bar for v in values)
                assert summary.latest_status == ("below_low_alarm" if values[-1] < limits.pressure_low_alarm_bar else "normal")
            else:
                assert summary.latest_status == "no_limit"


def test_real_warnings_and_low_pressure_alarms_are_reported(store):
    counts = {"warning_hours": 0, "below_low_alarm_hours": 0}
    for tag in intake_machines():
        for summary in sensor(store, {"asset_tag": tag, "hours": 720}).result.readings:
            counts["warning_hours"] += summary.hours_at_or_above_warning or 0
            counts["below_low_alarm_hours"] += summary.hours_below_low_alarm or 0
    # the real tables contain 216 + 151 asset-hours at or above a warning limit and 10 below the low-pressure alarm
    assert counts == {"warning_hours": 216 + 151, "below_low_alarm_hours": 10}


def test_sensor_results_never_contain_the_hidden_fault_column(store):
    for tag in intake_machines():
        assert "seeded_fault" not in sensor(store, {"asset_tag": tag, "hours": 720}).model_dump_json()


def test_sensor_history_leaves_the_runtime_copy_unchanged(store):
    import hashlib

    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RUNTIME_DIR.iterdir() if p.is_file()}
    for tag in intake_machines()[:5]:
        sensor(store, {"asset_tag": tag, "hours": 720})
    sensor(store, {"asset_tag": "VPW-PUMP-CENT-09"})
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RUNTIME_DIR.iterdir() if p.is_file()}
    assert after == before
    assert repo.verify_seed(repo.seed_dir_for(SETTINGS), RUNTIME_DIR).ok


def test_unknown_machine_is_not_found_on_real_data(store):
    response = sensor(store, {"asset_tag": "VPW-PUMP-CENT-09"})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.NOT_FOUND


# --- request_human_review -------------------------------------------------------------------
# The real runtime copy answers the machine checks; requests go to a temporary store, so the real
# runtime/outputs/ folder is never written by the test suite.

REAL_STORE = review_store_path(SETTINGS)


def review(store, store_path, arguments):
    tool = partial(request_human_review, repository=store, store_path=store_path)
    return run_tool(t.REQUEST_HUMAN_REVIEW, tool, arguments)


@pytest.fixture
def review_store(tmp_path):
    return tmp_path / "outputs" / HUMAN_REVIEW_FILE


def test_review_requests_for_every_real_machine(store, review_store):
    real_store_existed = REAL_STORE.exists()
    for asset in store.rows("assets"):
        result = review(store, review_store, {"reason": f"Check {asset.asset_tag} before any work.", "asset_tag": asset.asset_tag}).result
        assert isinstance(result, t.RequestHumanReviewResult)
        assert (result.status, result.already_requested, result.asset_tag) == ("pending", False, asset.asset_tag)
    lines = [line for line in review_store.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == len(store.rows("assets")) == 28
    assert REAL_STORE.exists() == real_store_existed  # the real store was not touched


def test_review_error_codes_on_real_data(store, review_store):
    cases = [
        ({"reason": "x", "asset_tag": "VPW-PUMP-CENT-09"}, ToolErrorCode.NOT_FOUND),
        ({"reason": ""}, ToolErrorCode.INVALID_ARGUMENT),
        ({"asset_tag": "VPW-PUMP-CENT-02"}, ToolErrorCode.INVALID_ARGUMENT),
        ({"reason": "x", "approved": True}, ToolErrorCode.INVALID_ARGUMENT),
    ]
    for arguments, code in cases:
        response = review(store, review_store, arguments)
        assert isinstance(response, ToolFailure) and response.error.code is code, arguments
    assert not review_store.exists()  # nothing recorded for invalid requests


def test_repeat_is_recognised_by_a_separate_process(store, review_store):
    import json
    import subprocess
    import sys

    arguments = {"reason": "Pressure on VPW-CHILLER-01 is below the low alarm; decide before restart.", "asset_tag": "VPW-CHILLER-01"}
    first = review(store, review_store, arguments).result
    code = f"""
import json
from functools import partial
from pathlib import Path
from capstone import settings as cfg
from capstone.schemas import tools as t
from capstone.tools import repository as repo
from capstone.tools.actions import request_human_review
from capstone.tools.runner import run_tool
settings = cfg.load_settings(Path({str(ROOT)!r}), environ={{}}, use_env_file=False)
tool = partial(request_human_review, repository=repo.MockApiRepository.from_settings(settings), store_path=Path({str(review_store)!r}))
print(run_tool(t.REQUEST_HUMAN_REVIEW, tool, {json.dumps(arguments)!r}).model_dump_json())
"""
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=True)
    again = json.loads(done.stdout.strip().splitlines()[-1])["result"]
    assert (again["review_id"], again["already_requested"], again["status"]) == (first.review_id, True, "pending")


def test_review_requests_trigger_no_maintenance_action_and_change_no_tool_result(store, review_store):
    checks = [
        (t.GET_SENSOR_HISTORY, partial(get_sensor_history, repository=store), {"asset_tag": "VPW-PUMP-CENT-02", "hours": 168}),
        (t.CALCULATE_DOWNTIME_COST, partial(calculate_downtime_cost, repository=store), {"work_order_id": "VPW-WO-00042"}),
        (t.FIND_SPARE_PARTS, partial(find_spare_parts, repository=store), {"asset_code": "PUMP-CENT"}),
        (t.FIND_AVAILABLE_TECHNICIANS, partial(find_available_technicians, repository=store, reference_date=TODAY),
         {"trade": "Mechanical", "date": "2026-08-05"}),
    ]
    before = [run_tool(schema, tool, arguments).model_dump_json() for schema, tool, arguments in checks]
    review(store, review_store, {"reason": "Dispatch a technician to VPW-PUMP-CENT-02?", "asset_tag": "VPW-PUMP-CENT-02"})
    fresh = repo.MockApiRepository.from_settings(SETTINGS)  # re-read every table from disk
    checks_fresh = [(s, partial(f.func, **{**f.keywords, "repository": fresh}), a) for s, f, a in checks]
    after = [run_tool(schema, tool, arguments).model_dump_json() for schema, tool, arguments in checks_fresh]
    assert after == before  # schedules, stock, costs and readings are exactly as they were
    assert repo.verify_seed(repo.seed_dir_for(SETTINGS), RUNTIME_DIR).ok


# --- the tool registry ----------------------------------------------------------------------
# All five real tools by name, on the real runtime copy, with a temporary review store.

REGISTRY_CALLS = {
    "get_sensor_history": {"asset_tag": "VPW-PUMP-CENT-02", "hours": 168},
    "calculate_downtime_cost": {"work_order_id": "VPW-WO-00042"},
    "find_spare_parts": {"asset_code": "PUMP-CENT", "at_or_below_reorder_point_only": True},
    "find_available_technicians": {"trade": "Mechanical", "date": "2026-08-05"},
    "request_human_review": {"reason": "Confirm before any pump work.", "asset_tag": "VPW-PUMP-CENT-02"},
}


@pytest.fixture
def registry(store, tmp_path):
    return ToolRegistry(ToolDependencies(store, TODAY, tmp_path / "outputs" / HUMAN_REVIEW_FILE))


def direct_call(store, store_path, name, arguments):
    functions = {
        "get_sensor_history": (t.GET_SENSOR_HISTORY, partial(get_sensor_history, repository=store)),
        "calculate_downtime_cost": (t.CALCULATE_DOWNTIME_COST, partial(calculate_downtime_cost, repository=store)),
        "find_spare_parts": (t.FIND_SPARE_PARTS, partial(find_spare_parts, repository=store)),
        "find_available_technicians": (t.FIND_AVAILABLE_TECHNICIANS,
                                       partial(find_available_technicians, repository=store, reference_date=TODAY)),
        "request_human_review": (t.REQUEST_HUMAN_REVIEW, partial(request_human_review, repository=store, store_path=store_path)),
    }
    schema, function = functions[name]
    return run_tool(schema, function, arguments)


@pytest.mark.parametrize("name", list(REGISTRY_CALLS))
def test_registry_runs_each_real_tool_exactly_like_a_direct_call(store, registry, tmp_path, name):
    by_name = registry.execute(name, REGISTRY_CALLS[name])
    direct = direct_call(store, tmp_path / "direct" / HUMAN_REVIEW_FILE, name, REGISTRY_CALLS[name])
    assert isinstance(by_name, ToolSuccess) and isinstance(by_name.result, registry.schema(name).result)
    assert by_name.model_dump_json() == direct.model_dump_json()  # no change in tool behaviour


def test_registry_keeps_the_error_codes_on_real_data(registry):
    expected = [
        ("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-09"}, ToolErrorCode.NOT_FOUND),
        ("find_spare_parts", {"part_number": "VPW-P-99999"}, ToolErrorCode.NOT_FOUND),
        ("find_available_technicians", {"trade": "Mechanical", "date": "2026-08-29"}, ToolErrorCode.OUT_OF_RANGE),
        ("calculate_downtime_cost", {"downtime_hours": 2}, ToolErrorCode.INVALID_ARGUMENT),
        ("order_parts", {"part_number": "VPW-P-00001"}, ToolErrorCode.INVALID_ARGUMENT),
    ]
    for name, arguments, code in expected:
        assert registry.execute(name, arguments).error.code is code, name


def test_human_review_idempotency_through_the_registry(registry):
    first = registry.execute("request_human_review", REGISTRY_CALLS["request_human_review"]).result
    again = registry.execute("request_human_review", json.dumps(REGISTRY_CALLS["request_human_review"])).result
    assert (again.review_id, again.already_requested, first.already_requested) == (first.review_id, True, False)
    lines = registry.dependencies.review_store_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1


def test_registry_writes_only_its_temporary_review_store(registry):
    import hashlib

    tables = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RUNTIME_DIR.iterdir() if p.is_file()}
    real_store_existed = REAL_STORE.exists()
    for name, arguments in REGISTRY_CALLS.items():
        registry.execute(name, arguments)
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in RUNTIME_DIR.iterdir() if p.is_file()} == tables
    assert REAL_STORE.exists() == real_store_existed  # the real runtime/outputs store was not written
    assert registry.dependencies.review_store_path.exists()


def test_registry_from_settings_points_at_the_real_runtime_paths():
    deps = ToolDependencies.from_settings(SETTINGS)
    assert deps.repository.runtime_dir == RUNTIME_DIR and deps.review_store_path == REAL_STORE
    assert list(ToolRegistry(deps).names()) == list(REGISTRY_CALLS)
