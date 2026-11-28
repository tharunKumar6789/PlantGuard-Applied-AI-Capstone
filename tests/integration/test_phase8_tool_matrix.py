"""Phase 8 tool acceptance matrix: every tool through the REAL registry on the seeded runtime data.

For each tool: valid input, missing/invalid/wrong-type/empty input, boundary values, nonexistent
identifiers, filter combinations, unexpected arguments, result structure and error envelope, and
independent recalculation from the repository rows where practical. Runtime data is only read;
request_human_review writes to a temporary store. Test IDs in the comments match the Phase 8 report.
"""

import json
import statistics
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.schemas.response import MAX_ERROR_MESSAGE_CHARS, ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.tools.actions import review_id_for
from capstone.tools.registry import TOOLS, ToolDependencies, ToolRegistry

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
RUNTIME_DIR = repo.runtime_dir_for(SETTINGS)
TAG = "VPW-PUMP-CENT-02"
INVALID, RANGE, NOT_FOUND = ToolErrorCode.INVALID_ARGUMENT, ToolErrorCode.OUT_OF_RANGE, ToolErrorCode.NOT_FOUND
# Documented contract (schemas/response.py): an out-of-range ARGUMENT value is INVALID_ARGUMENT;
# OUT_OF_RANGE is only for well-formed values outside the data (dates past the scheduling calendar).

pytestmark = pytest.mark.skipif(
    not (RUNTIME_DIR / repo.SEED_MANIFEST).is_file(), reason="runtime/mock_api/ not seeded on this machine"
)


@pytest.fixture(scope="module")
def store():
    return repo.MockApiRepository.from_settings(SETTINGS)


@pytest.fixture
def registry(store, tmp_path):
    return ToolRegistry(ToolDependencies(store, SETTINGS.intake.reference_date, tmp_path / "reviews.jsonl"))


def ok(registry, name, arguments):
    result = registry.execute(name, arguments)
    assert isinstance(result, ToolSuccess), getattr(result, "error", None)
    assert isinstance(result.result, TOOLS[name].schema.result)  # TM-STRUCT: the approved result model
    return result.result


def fails(registry, name, arguments, code):
    result = registry.execute(name, arguments)
    assert isinstance(result, ToolFailure) and result.tool == name and result.error.code == code, result
    message = result.error.message
    assert 0 < len(message) <= MAX_ERROR_MESSAGE_CHARS and "Traceback" not in message and ":\\" not in message
    return message


# --- error contract shared by all five tools (TM-NEG) ---------------------------------------

REQUIRED_EXAMPLE = {
    "get_sensor_history": {"asset_tag": TAG},
    "calculate_downtime_cost": {"asset_tag": TAG, "downtime_hours": 6},
    "find_spare_parts": {"asset_code": "PUMP-CENT"},
    "find_available_technicians": {"trade": "Electrical", "date": "2026-08-02"},
    "request_human_review": {"reason": "Matrix test review."},
}


@pytest.mark.parametrize("name", list(TOOLS))
def test_every_tool_accepts_its_documented_example(registry, name):
    ok(registry, name, REQUIRED_EXAMPLE[name])


@pytest.mark.parametrize("name", list(TOOLS))
@pytest.mark.parametrize("bad", [None, "", "not json", "[1, 2]", "{}", '{"unexpected": 1}'])
def test_every_tool_rejects_missing_or_malformed_arguments(registry, name, bad):
    fails(registry, name, bad, INVALID)


@pytest.mark.parametrize("name", list(TOOLS))
def test_every_tool_rejects_unexpected_arguments(registry, name):
    message = fails(registry, name, {**REQUIRED_EXAMPLE[name], "drop_table": True}, INVALID)
    assert "drop_table" in message


def test_unknown_tool_name_is_rejected_with_the_valid_names(registry):
    result = registry.execute("delete_everything", {})
    assert not result.ok and result.error.code == INVALID and all(name in result.error.message for name in TOOLS)


# --- get_sensor_history (TM-SH) -------------------------------------------------------------


def test_sensor_history_matches_an_independent_recalculation(registry, store):
    result = ok(registry, "get_sensor_history", {"asset_tag": TAG, "hours": 24})
    rows = sorted((r for r in store.rows("telemetry") if r.asset_tag == TAG), key=lambda r: r.hour_index)[-24:]
    vibration = next(r for r in result.readings if r.measure == "vibration_mm_s")
    values = [r.vibration_mm_s for r in rows]
    assert vibration.latest == pytest.approx(values[-1])
    assert (vibration.minimum, vibration.maximum) == (pytest.approx(min(values)), pytest.approx(max(values)))
    assert vibration.mean == pytest.approx(statistics.fmean(values))
    assert result.asset_tag == TAG and result.asset_code == "PUMP-CENT"


@pytest.mark.parametrize(("hours", "code"), [(1, None), (720, None), (0, INVALID), (721, INVALID), (-5, INVALID),
                                             ("24", INVALID), (24.0, INVALID), (True, INVALID), (None, INVALID)])
def test_sensor_history_hours_boundaries_and_types(registry, hours, code):
    arguments = {"asset_tag": TAG, "hours": hours}
    if code is None:
        ok(registry, "get_sensor_history", arguments)
    else:
        fails(registry, "get_sensor_history", arguments, code)


@pytest.mark.parametrize(("tag", "code"), [("VPW-PUMP-CENT-09", NOT_FOUND), ("", INVALID), ("vpw-pump-cent-02", INVALID),
                                           ("PUMP-CENT-02", INVALID), (123, INVALID)])
def test_sensor_history_identifiers(registry, tag, code):
    fails(registry, "get_sensor_history", {"asset_tag": tag}, code)


# --- calculate_downtime_cost (TM-DC) --------------------------------------------------------


def test_downtime_cost_is_internally_consistent_and_matches_recorded_work_orders(registry, store):
    asset = ok(registry, "calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 6})
    assert asset.cost_inr == round(6 * asset.rate_inr_per_hour) and asset.rate_source == "asset"
    for wo in list(store.rows("work_orders"))[:25]:
        result = ok(registry, "calculate_downtime_cost", {"work_order_id": wo.work_order_id})
        assert result.cost_inr == result.recorded_cost_inr


@pytest.mark.parametrize(("arguments", "code"), [
    ({"asset_tag": TAG, "downtime_hours": 0}, INVALID),
    ({"asset_tag": TAG, "downtime_hours": -1}, INVALID),
    ({"asset_tag": TAG, "downtime_hours": "6"}, INVALID),
    ({"asset_tag": TAG, "downtime_hours": True}, INVALID),
    ({"downtime_hours": 6}, INVALID),
    ({"asset_tag": TAG}, INVALID),
    ({"asset_tag": TAG, "criticality": "A", "downtime_hours": 6}, INVALID),
    ({"work_order_id": "VPW-WO-00042", "downtime_hours": 6}, INVALID),
    ({"criticality": "D", "downtime_hours": 6}, INVALID),
    ({"work_order_id": "VPW-WO-99999"}, NOT_FOUND),
    ({"asset_tag": "VPW-PUMP-CENT-09", "downtime_hours": 6}, NOT_FOUND),
])
def test_downtime_cost_negative_and_boundary_cases(registry, arguments, code):
    fails(registry, "calculate_downtime_cost", arguments, code)


@pytest.mark.parametrize("hours", [0.01, 1.5, 720, 10000])
def test_downtime_cost_accepts_any_positive_duration(registry, hours):
    assert ok(registry, "calculate_downtime_cost", {"criticality": "B", "downtime_hours": hours}).cost_inr >= 0


# --- find_spare_parts (TM-SP) ---------------------------------------------------------------


def test_spare_parts_filters_match_an_independent_count(registry, store):
    rows = [r for r in store.rows("inventory") if r.asset_code == "PUMP-CENT"]
    result = ok(registry, "find_spare_parts", {"asset_code": "PUMP-CENT", "max_results": 50})
    assert result.total_matches == len(rows) and [p.part_number for p in result.parts] == sorted(p.part_number for p in rows)
    combined = ok(registry, "find_spare_parts", {"asset_code": "PUMP-CENT", "description_contains": "seal",
                                                 "at_or_below_reorder_point_only": True})
    expected = [r for r in rows if "seal" in r.description.lower() and r.on_hand <= r.reorder_point]
    assert combined.total_matches == len(expected)


def test_spare_parts_truncation_flag(registry):
    result = ok(registry, "find_spare_parts", {"asset_code": "PUMP-CENT", "max_results": 1})
    assert result.returned == 1 and result.truncated == (result.total_matches > 1)


@pytest.mark.parametrize(("arguments", "code"), [
    ({"max_results": 5}, INVALID),  # a filter only, no search criterion
    ({"asset_code": "PUMP-CENT", "max_results": 0}, INVALID),
    ({"asset_code": "PUMP-CENT", "max_results": 51}, INVALID),
    ({"description_contains": "a"}, INVALID),
    ({"description_contains": "x" * 51}, INVALID),
    ({"asset_code": "PUMP"}, INVALID),
    ({"part_number": "VPW-P-99999"}, NOT_FOUND),
    ({"part_number": "P-1"}, INVALID),
])
def test_spare_parts_negative_and_boundary_cases(registry, arguments, code):
    fails(registry, "find_spare_parts", arguments, code)


def test_spare_parts_with_no_match_is_an_empty_success(registry):
    result = ok(registry, "find_spare_parts", {"description_contains": "zzzz-no-match"})
    assert (result.total_matches, result.returned, result.truncated, result.parts) == (0, 0, False, ())


# --- find_available_technicians (TM-TA) -----------------------------------------------------


def test_technician_filters_hold_for_every_match(registry, store):
    techs = {t.technician_id: t for t in store.rows("technicians")}
    result = ok(registry, "find_available_technicians", {"trade": "Mechanical", "date": "2026-08-03", "hours_needed": 4,
                                                          "require_loto_authorised": True, "max_results": 40})
    for m in result.matches:
        tech = techs[m.technician_id]
        assert "Mechanical" in (tech.primary_skill, tech.secondary_skill) and tech.loto_authorised
        assert m.available_hours >= 4 and m.loto_authorised
    certified = ok(registry, "find_available_technicians", {"trade": "Electrical", "date": "2026-08-05",
                                                            "required_certification": "high_voltage", "shift": "A"})
    assert all(techs[m.technician_id].high_voltage_certified and m.shift == "A" for m in certified.matches)


@pytest.mark.parametrize(("date", "code"), [("2026-08-01", None), ("2026-08-28", None), ("2026-07-31", RANGE),
                                            ("2026-08-29", RANGE), ("05/08/2026", INVALID), ("2026-02-30", INVALID),
                                            ("", INVALID)])
def test_technician_calendar_boundaries(registry, date, code):
    arguments = {"trade": "Electrical", "date": date}
    if code is None:
        ok(registry, "find_available_technicians", arguments)
    else:
        fails(registry, "find_available_technicians", arguments, code)


@pytest.mark.parametrize(("extra", "code"), [({"hours_needed": 0}, INVALID), ({"hours_needed": 9}, INVALID),
                                             ({"max_results": 41}, INVALID), ({"shift": "D"}, INVALID),
                                             ({"required_certification": "flying"}, INVALID), ({"trade": "Plumbing"}, INVALID)])
def test_technician_negative_cases(registry, extra, code):
    fails(registry, "find_available_technicians", {"trade": "Electrical", "date": "2026-08-02", **extra}, code)


# --- request_human_review (TM-HR, temporary store only) -------------------------------------


def test_review_id_is_content_derived_and_idempotent(registry, tmp_path):
    arguments = {"reason": "Matrix test: vibration looks abnormal.", "asset_tag": TAG}
    first = ok(registry, "request_human_review", arguments)
    second = ok(registry, "request_human_review", arguments)
    assert first.review_id == second.review_id == review_id_for(arguments["reason"], TAG)
    assert (first.already_requested, second.already_requested) == (False, True) and first.status == "pending"
    lines = (tmp_path / "reviews.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["review_id"] == first.review_id


@pytest.mark.parametrize(("arguments", "code"), [({"reason": ""}, INVALID), ({"reason": "x" * 501}, INVALID),
                                                 ({"reason": "ok", "asset_tag": "pump 2"}, INVALID),
                                                 ({"reason": "ok", "asset_tag": "VPW-PUMP-CENT-09"}, NOT_FOUND)])
def test_review_negative_cases_write_nothing(registry, tmp_path, arguments, code):
    fails(registry, "request_human_review", arguments, code)
    assert not (tmp_path / "reviews.jsonl").exists()
