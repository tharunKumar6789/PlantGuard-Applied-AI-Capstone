"""Unit tests for the downtime-cost calculator (src/capstone/tools/calculators.py).

Runs on a small temporary runtime copy built from the Phase 1 example rows, through the shared
run_tool() wrapper, exactly as the agent will call it. No LLM.
"""

from functools import partial

import pytest

from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.tools.calculators import calculate_downtime_cost
from capstone.tools.runner import run_tool
from test_mock_repository import VALID, write_table

MILL, PRESS = "VPW-CNC-MILL-01", "VPW-HYD-PRESS-02"
MILL_RATE, PRESS_RATE = 23_001, 45_000  # an odd rate makes half-rupee results possible


def work_order(number, asset_tag, minutes):
    return {**VALID["work_orders"], "work_order_id": f"VPW-WO-{number:05d}", "asset_tag": asset_tag,
            "downtime_minutes": minutes}


def details(number, recorded):
    return {**VALID["work_order_details"], "work_order_id": f"VPW-WO-{number:05d}", "downtime_cost_inr": recorded}


@pytest.fixture
def store(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    write_table(folder, "assets", [{**VALID["assets"], "asset_tag": MILL, "criticality": "B"},
                                   {**VALID["assets"], "asset_tag": PRESS, "asset_code": "HYD-PRESS", "criticality": "A"}])
    write_table(folder, "asset_criticality", [
        {**VALID["asset_criticality"], "asset_tag": MILL, "criticality": "B", "downtime_cost_per_hour_inr": MILL_RATE},
        {**VALID["asset_criticality"], "asset_tag": PRESS, "criticality": "A", "safety_risk": "HIGH",
         "environmental_impact": "CRITICAL", "downtime_cost_per_hour_inr": PRESS_RATE},
    ])
    write_table(folder, "criticality_matrix", [
        {"criticality": "A", "safety_risk": "HIGH", "environmental_impact": "CRITICAL", "downtime_cost_min_inr_per_hour": 30000,
         "downtime_cost_max_inr_per_hour": None, "default_downtime_cost_inr_per_hour": 40000, "inspection_interval_days": 7},
        VALID["criticality_matrix"],  # B: default 18,000
        {"criticality": "C", "safety_risk": "LOW", "environmental_impact": "MINOR", "downtime_cost_min_inr_per_hour": 0,
         "downtime_cost_max_inr_per_hour": 9999, "default_downtime_cost_inr_per_hour": 5000, "inspection_interval_days": 90},
    ])
    write_table(folder, "work_orders", [work_order(42, MILL, 90), work_order(43, PRESS, 0), work_order(44, MILL, 30)])
    write_table(folder, "work_order_details", [details(42, 34_502), details(43, 0), details(44, 11_501)])
    return repo.MockApiRepository(folder)


def call(store, arguments):
    return run_tool(t.CALCULATE_DOWNTIME_COST, partial(calculate_downtime_cost, repository=store), arguments)


def ok(store, arguments) -> t.CalculateDowntimeCostResult:
    response = call(store, arguments)
    assert isinstance(response, ToolSuccess), response
    assert isinstance(response.result, t.CalculateDowntimeCostResult)
    return response.result


# --- the three modes ------------------------------------------------------------------------


def test_work_order_mode_uses_recorded_minutes_and_the_asset_rate(store):
    result = ok(store, {"work_order_id": "VPW-WO-00042"})
    assert (result.downtime_hours, result.rate_inr_per_hour, result.rate_source) == (1.5, MILL_RATE, "asset")
    assert (result.asset_tag, result.work_order_id, result.criticality) == (MILL, "VPW-WO-00042", "B")
    assert result.cost_inr == 34_502  # 1.5 h x 23,001 = 34,501.50 -> rounds half up
    assert result.recorded_cost_inr == 34_502  # copied from work_order_details, not recomputed
    assert result.calculation == "90 min = 1.5 h x 23,001 INR/h (VPW-CNC-MILL-01 rate) = 34,502 INR"


def test_work_order_mode_reports_the_recorded_cost_as_stored(store, tmp_path):
    write_table(store.runtime_dir, "work_order_details", [details(42, 99_999), details(43, 0), details(44, 11_501)])
    fresh = repo.MockApiRepository(store.runtime_dir)
    result = ok(fresh, {"work_order_id": "VPW-WO-00042"})
    assert (result.cost_inr, result.recorded_cost_inr) == (34_502, 99_999)  # shown side by side, never overwritten


def test_asset_mode_uses_the_assets_own_rate(store):
    result = ok(store, {"downtime_hours": 6, "asset_tag": PRESS})
    assert (result.downtime_hours, result.rate_inr_per_hour, result.rate_source, result.criticality) == (6.0, PRESS_RATE, "asset", "A")
    assert (result.cost_inr, result.asset_tag, result.work_order_id, result.recorded_cost_inr) == (270_000, PRESS, None, None)
    assert result.calculation == "6 h x 45,000 INR/h (VPW-HYD-PRESS-02 rate) = 270,000 INR"


@pytest.mark.parametrize(("criticality", "rate"), [("A", 40_000), ("B", 18_000), ("C", 5_000)])
def test_class_mode_uses_the_class_default_rate(store, criticality, rate):
    result = ok(store, {"downtime_hours": 2.5, "criticality": criticality})
    assert (result.rate_inr_per_hour, result.rate_source, result.criticality) == (rate, "class_default", criticality)
    assert (result.asset_tag, result.work_order_id, result.recorded_cost_inr) == (None, None, None)
    assert result.cost_inr == int(2.5 * rate)
    assert f"(class {criticality} default rate)" in result.calculation


def test_known_machine_never_uses_a_class_default(store):
    # Same class B as the matrix row, but the asset's own 23,001 rate wins over the 18,000 default.
    assert ok(store, {"downtime_hours": 1, "asset_tag": MILL}).rate_inr_per_hour == MILL_RATE


# --- zero minutes, rounding, units ----------------------------------------------------------


def test_zero_minute_work_order_costs_nothing(store):
    result = ok(store, {"work_order_id": "VPW-WO-00043"})
    assert (result.downtime_hours, result.cost_inr, result.recorded_cost_inr) == (0.0, 0, 0)
    assert result.calculation.startswith("0 min = 0 h x 45,000 INR/h")


@pytest.mark.parametrize(
    ("arguments", "cost"),
    [
        ({"work_order_id": "VPW-WO-00044"}, 11_501),            # 0.5 h x 23,001 = 11,500.50 -> 11,501
        ({"downtime_hours": 0.5, "asset_tag": MILL}, 11_501),
        ({"downtime_hours": 1.5, "asset_tag": MILL}, 34_502),   # 34,501.50 -> 34,502
        ({"downtime_hours": 0.0001, "criticality": "C"}, 1),    # 0.50 -> 1
        ({"downtime_hours": 0.00009, "criticality": "C"}, 0),   # 0.45 -> 0
        ({"downtime_hours": 1 / 3, "criticality": "B"}, 6_000),
    ],
)
def test_costs_round_half_up_to_whole_rupees(store, arguments, cost):
    result = ok(store, arguments)
    assert result.cost_inr == cost and isinstance(result.cost_inr, int)
    assert result.cost_inr == t.downtime_cost_inr(result.downtime_hours, result.rate_inr_per_hour)


def test_units_are_hours_and_rupees_per_hour(store):
    result = ok(store, {"work_order_id": "VPW-WO-00044"})
    assert result.downtime_hours == 30 / 60  # minutes converted to hours
    assert "min = 0.5 h" in result.calculation and "INR/h" in result.calculation and result.calculation.endswith(" INR")


# --- unknown records and invalid arguments --------------------------------------------------


@pytest.mark.parametrize(
    ("arguments", "field", "message"),
    [
        ({"work_order_id": "VPW-WO-99999"}, "work_order_id", "No work order VPW-WO-99999 exists."),
        ({"downtime_hours": 2, "asset_tag": "VPW-PUMP-CENT-09"}, "asset_tag", "No machine with asset_tag VPW-PUMP-CENT-09 exists."),
    ],
)
def test_unknown_work_orders_and_machines_are_not_found(store, arguments, field, message):
    response = call(store, arguments)
    assert isinstance(response, ToolFailure)
    assert (response.error.code, response.error.field, response.error.message) == (ToolErrorCode.NOT_FOUND, field, message)


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"downtime_hours": 2},
        {"downtime_hours": 2, "asset_tag": MILL, "criticality": "B"},
        {"work_order_id": "VPW-WO-00042", "downtime_hours": 2},
        {"downtime_hours": 0, "criticality": "A"},
        {"downtime_hours": -1, "criticality": "A"},
        {"downtime_hours": "2", "criticality": "A"},
        {"work_order_id": "WO-42"},
        '{"downtime_hours": Infinity, "criticality": "A"}',
    ],
)
def test_invalid_arguments_are_rejected_before_any_lookup(store, arguments, monkeypatch):
    monkeypatch.setattr(store, "get", lambda *a: pytest.fail("the repository must not be queried"))
    response = call(store, arguments)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT


def test_missing_runtime_table_is_data_unavailable(store):
    (store.runtime_dir / "criticality_matrix.json").unlink()
    response = call(store, {"downtime_hours": 1, "criticality": "A"})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert "criticality_matrix" not in response.error.message  # file details go to the log only


def test_work_order_without_details_is_reported_not_crashed(store):
    write_table(store.runtime_dir, "work_order_details", [details(43, 0), details(44, 11_501)])  # 42 removed
    response = call(repo.MockApiRepository(store.runtime_dir), {"work_order_id": "VPW-WO-00042"})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.NOT_FOUND


# --- envelope and determinism ---------------------------------------------------------------


def test_success_envelope_round_trips_through_json(store):
    response = call(store, {"work_order_id": "VPW-WO-00042"})
    parsed = ToolSuccess[t.CalculateDowntimeCostResult].model_validate_json(response.model_dump_json())
    assert parsed == response and parsed.tool == "calculate_downtime_cost"


def test_results_are_deterministic(store):
    for arguments in ({"work_order_id": "VPW-WO-00044"}, {"downtime_hours": 1 / 3, "criticality": "B"}, {"downtime_hours": 6, "asset_tag": PRESS}):
        first, second = call(store, arguments), call(repo.MockApiRepository(store.runtime_dir), arguments)
        assert first == second and first.model_dump_json() == second.model_dump_json()


def test_the_calculator_never_writes_to_the_runtime_copy(store):
    before = {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()}
    for arguments in ({"work_order_id": "VPW-WO-00042"}, {"downtime_hours": 1, "asset_tag": MILL}, {"downtime_hours": 1, "criticality": "C"}):
        call(store, arguments)
    assert {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()} == before
