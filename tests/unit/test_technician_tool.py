"""Unit tests for the technician availability lookup (find_available_technicians in tools/lookups.py).

Runs on a small temporary runtime copy (7 technicians x 3 calendar days) through run_tool(),
exactly as the agent will call it. Every expected order below follows from the FIXTURE rows. No LLM.
"""

from datetime import date, timedelta
from functools import partial

import pytest

from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.tools.lookups import find_available_technicians
from capstone.tools.runner import run_tool
from test_mock_repository import VALID, write_table

TODAY = date(2026, 8, 1)  # as configs/app.yaml reference_date
DAYS = [date(2026, 8, 1), date(2026, 8, 2), date(2026, 8, 3)]
SHIFT_START = {"A": 6, "B": 14, "C": 22}
NO_CERTS = {"hot_work_certified": False, "confined_space_certified": False, "work_at_height_certified": False,
            "high_voltage_certified": False, "pressure_system_certified": False}

# id: primary, secondary, level, LOTO, certifications
TECHNICIANS = {
    "VPW-T-001": ("Electrical", "Mechanical", "L2", True, {"hot_work", "high_voltage"}),
    "VPW-T-002": ("Mechanical", "Electrical", "L3", False, set()),
    "VPW-T-003": ("Electrical", None, "L3", True, {"high_voltage"}),
    "VPW-T-004": ("Robotics", "Electrical", "L1", True, {"work_at_height"}),
    "VPW-T-005": ("Electrical", "Electrical", "L2", True, {"high_voltage"}),  # both skills match
    "VPW-T-006": ("Hydraulics", None, "L2", True, {"pressure_system"}),
    "VPW-T-007": ("Electrical", None, "L2", False, set()),
}
# 2026-08-02, the main test day: (status, shift, booked hours). Every other day: on shift A, 0 booked.
DAY_2 = {
    "VPW-T-001": ("on_shift", "A", 2),  # 6 free
    "VPW-T-002": ("on_shift", "B", 0),  # 8 free
    "VPW-T-003": ("on_shift", "A", 2),  # 6 free
    "VPW-T-004": ("on_shift", "C", 2),  # 6 free
    "VPW-T-005": ("rest_day", "A", 0),  # not working
    "VPW-T-006": ("on_shift", "A", 0),  # 8 free, wrong trade
    "VPW-T-007": ("on_shift", "B", 2),  # 6 free
}
DAY_3_OVERRIDES = {"VPW-T-001": ("leave", "A", 0), "VPW-T-003": ("on_shift", "A", 8)}  # 08-03: T-001 away, T-003 full


def technician_row(tech_id, primary, secondary, level, loto, certs):
    return {**VALID["technicians"], "technician_id": tech_id, "name": f"Tech {tech_id[-3:]}", "primary_skill": primary,
            "secondary_skill": secondary, "skill_level": level, "loto_authorised": loto, **NO_CERTS,
            **{f"{c}_certified": True for c in certs}}


def calendar_row(tech_id, day, status, shift, booked):
    start = f"{day.isoformat()}T{SHIFT_START[shift]:02d}:00"
    end_day = day + timedelta(days=1) if shift == "C" else day
    end = f"{end_day.isoformat()}T{(SHIFT_START[shift] + 8) % 24:02d}:00"
    free = 8 - booked if status == "on_shift" else 0
    return {"technician_id": tech_id, "date": day.isoformat(), "shift": shift, "shift_start": start, "shift_end": end,
            "status": status, "booked_hours": booked if status == "on_shift" else 0, "available_hours": free}


def build_calendar(skip=None):
    rows = []
    for day in DAYS:
        for tech_id in TECHNICIANS:
            if (tech_id, day) == skip:
                continue
            spec = DAY_2.get(tech_id) if day == DAYS[1] else DAY_3_OVERRIDES.get(tech_id) if day == DAYS[2] else None
            rows.append(calendar_row(tech_id, day, *(spec or ("on_shift", "A", 0))))
    return rows


@pytest.fixture
def store(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    write_table(folder, "technicians", [technician_row(i, *spec) for i, spec in TECHNICIANS.items()])
    write_table(folder, "technician_calendar", build_calendar())
    return repo.MockApiRepository(folder)


def call(store, arguments, *, today=TODAY, context=None):
    tool = partial(find_available_technicians, repository=store, reference_date=today)
    return run_tool(t.FIND_AVAILABLE_TECHNICIANS, tool, arguments, context=context)


def found(store, arguments, **kwargs) -> t.FindAvailableTechniciansResult:
    response = call(store, arguments, **kwargs)
    assert isinstance(response, ToolSuccess), response
    assert isinstance(response.result, t.FindAvailableTechniciansResult)
    return response.result


def ids(result) -> list[str]:
    return [m.technician_id for m in result.matches]


ELECTRICAL_DAY_2 = {"trade": "Electrical", "date": "2026-08-02"}


# --- trade matching -------------------------------------------------------------------------


def test_primary_and_secondary_trade_matches(store):
    result = found(store, ELECTRICAL_DAY_2)
    by_id = {m.technician_id: m.matched_by for m in result.matches}
    assert by_id == {"VPW-T-002": "secondary", "VPW-T-003": "primary", "VPW-T-001": "primary",
                     "VPW-T-007": "primary", "VPW-T-004": "secondary"}


def test_technician_matching_both_skills_appears_once_as_primary(store):
    result = found(store, {"trade": "Electrical", "date": "2026-08-01", "max_results": 40})
    assert ids(result).count("VPW-T-005") == 1
    assert next(m for m in result.matches if m.technician_id == "VPW-T-005").matched_by == "primary"


def test_no_technician_with_the_trade_is_an_empty_success(store):
    result = found(store, {"trade": "Instrumentation", "date": "2026-08-02"})
    assert (result.matches, result.total_matches, result.truncated) == ((), 0, False)
    assert result.date == date(2026, 8, 2)


# --- calendar and availability --------------------------------------------------------------


def test_only_technicians_on_shift_that_day_are_returned(store):
    assert "VPW-T-005" not in ids(found(store, ELECTRICAL_DAY_2))  # rest day on 08-02
    assert "VPW-T-005" in ids(found(store, {"trade": "Electrical", "date": "2026-08-03"}))  # working on 08-03
    assert "VPW-T-001" not in ids(found(store, {"trade": "Electrical", "date": "2026-08-03"}))  # on leave


@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (6, ["VPW-T-002", "VPW-T-003", "VPW-T-001", "VPW-T-007", "VPW-T-004"]),  # 6 free is enough
        (7, ["VPW-T-002"]),                                                       # only 8 free is enough
        (8, ["VPW-T-002"]),
    ],
)
def test_free_hours_must_cover_the_hours_needed(store, hours, expected):
    assert ids(found(store, {**ELECTRICAL_DAY_2, "hours_needed": hours})) == expected


def test_fully_booked_technician_is_not_available(store):
    assert "VPW-T-003" not in ids(found(store, {"trade": "Electrical", "date": "2026-08-03"}))  # 8 of 8 booked


def test_booked_and_free_hours_come_from_the_calendar(store):
    item = next(m for m in found(store, ELECTRICAL_DAY_2).matches if m.technician_id == "VPW-T-001")
    assert (item.booked_hours, item.available_hours) == (2, 6)
    assert (item.shift, item.shift_start.isoformat(), item.shift_end.isoformat()) == ("A", "2026-08-02T06:00:00", "2026-08-02T14:00:00")
    night = next(m for m in found(store, ELECTRICAL_DAY_2).matches if m.technician_id == "VPW-T-004")
    assert night.shift == "C" and night.shift_end.date() == date(2026, 8, 3)  # shift C ends the next day


def test_technician_details_are_reported(store):
    item = next(m for m in found(store, ELECTRICAL_DAY_2).matches if m.technician_id == "VPW-T-001")
    assert (item.name, item.skill_level, item.loto_authorised, item.home_line) == ("Tech 001", "L2", True, "LINE-2")
    assert item.certifications == ("hot_work", "high_voltage")  # in the schema's certification order


# --- optional filters -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"shift": "B"}, ["VPW-T-002", "VPW-T-007"]),
        ({"shift": "C"}, ["VPW-T-004"]),
        ({"required_certification": "high_voltage"}, ["VPW-T-003", "VPW-T-001"]),
        ({"required_certification": "hot_work"}, ["VPW-T-001"]),
        ({"required_certification": "confined_space"}, []),
        ({"require_loto_authorised": True}, ["VPW-T-003", "VPW-T-001", "VPW-T-004"]),
        ({"require_loto_authorised": False}, ["VPW-T-002", "VPW-T-003", "VPW-T-001", "VPW-T-007", "VPW-T-004"]),
        ({"shift": "A", "required_certification": "high_voltage", "require_loto_authorised": True}, ["VPW-T-003", "VPW-T-001"]),
        ({"shift": "B", "require_loto_authorised": True}, []),
    ],
)
def test_optional_filters_alone_and_combined(store, extra, expected):
    result = found(store, {**ELECTRICAL_DAY_2, **extra})
    assert ids(result) == expected
    if extra.get("require_loto_authorised"):
        assert all(m.loto_authorised for m in result.matches)
    if "required_certification" in extra:
        assert all(extra["required_certification"] in m.certifications for m in result.matches)


# --- sorting and result limits --------------------------------------------------------------


def test_sorted_by_free_hours_then_skill_level_then_id(store):
    # T-002 has 8 free; the rest have 6: T-003 (L3), then L2 T-001 and T-007 by ID, then T-004 (L1)
    assert ids(found(store, ELECTRICAL_DAY_2)) == ["VPW-T-002", "VPW-T-003", "VPW-T-001", "VPW-T-007", "VPW-T-004"]


@pytest.mark.parametrize(("max_results", "returned", "truncated"), [(1, 1, True), (2, 2, True), (5, 5, False), (40, 5, False)])
def test_max_results_after_filtering_and_sorting(store, max_results, returned, truncated):
    result = found(store, {**ELECTRICAL_DAY_2, "max_results": max_results})
    assert (len(result.matches), result.total_matches, result.truncated) == (returned, 5, truncated)
    assert ids(result) == ["VPW-T-002", "VPW-T-003", "VPW-T-001", "VPW-T-007", "VPW-T-004"][:returned]


def test_default_limit_is_10(store):
    assert len(found(store, ELECTRICAL_DAY_2).matches) == 5  # all five fit under the default of 10


# --- date window ----------------------------------------------------------------------------


@pytest.mark.parametrize("day", ["2026-07-31", "2026-08-04", "2027-01-01"])
def test_dates_outside_the_calendar_are_out_of_range(store, day):
    response = call(store, {"trade": "Electrical", "date": day})
    assert isinstance(response, ToolFailure)
    assert (response.error.code, response.error.field) == (ToolErrorCode.OUT_OF_RANGE, "date")
    assert response.error.message == f"date {day} is outside the scheduling calendar; choose a date from 2026-08-01 to 2026-08-03"


def test_date_before_reference_date_is_out_of_range_even_inside_the_calendar(store):
    response = call(store, {"trade": "Electrical", "date": "2026-08-01"}, today=date(2026, 8, 2))
    assert response.error.code is ToolErrorCode.OUT_OF_RANGE
    assert "choose a date from 2026-08-02 to 2026-08-03" in response.error.message


def test_window_from_validation_context_rejects_before_the_tool_runs(store, monkeypatch):
    monkeypatch.setattr(store, "rows", lambda *a: pytest.fail("the tool must not run"))
    context = t.scheduling_window(TODAY, DAYS[0], DAYS[-1])
    response = call(store, {"trade": "Electrical", "date": "2026-08-09"}, context=context)
    assert response.error.code is ToolErrorCode.OUT_OF_RANGE


def test_calendar_ending_before_today_is_data_unavailable(store):
    response = call(store, ELECTRICAL_DAY_2, today=date(2026, 9, 1))
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE


# --- invalid arguments and data problems ----------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        {"date": "2026-08-02"},
        {"trade": "Electrical"},
        {"trade": "Plumbing", "date": "2026-08-02"},
        {**ELECTRICAL_DAY_2, "hours_needed": 0},
        {**ELECTRICAL_DAY_2, "hours_needed": 9},
        {**ELECTRICAL_DAY_2, "shift": "D"},
        {**ELECTRICAL_DAY_2, "required_certification": "electrical"},
        {**ELECTRICAL_DAY_2, "max_results": 41},
        {"trade": "Electrical", "date": "02/08/2026"},
        {**ELECTRICAL_DAY_2, "technician_id": "VPW-T-001"},
    ],
)
def test_invalid_arguments_are_rejected_before_any_lookup(store, arguments, monkeypatch):
    monkeypatch.setattr(store, "rows", lambda *a: pytest.fail("the repository must not be queried"))
    monkeypatch.setattr(store, "get", lambda *a: pytest.fail("the repository must not be queried"))
    response = call(store, arguments)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT


def test_missing_calendar_row_for_a_matching_technician_is_data_unavailable(store, caplog):
    write_table(store.runtime_dir, "technician_calendar", build_calendar(skip=("VPW-T-003", DAYS[1])))
    with caplog.at_level("ERROR", logger="capstone.tools.lookups"):
        response = call(repo.MockApiRepository(store.runtime_dir), ELECTRICAL_DAY_2)
    assert (response.error.code, response.error.field) == (ToolErrorCode.DATA_UNAVAILABLE, None)
    assert response.error.message == "The scheduling calendar for 2026-08-02 is incomplete. Tell the user; do not guess availability."
    assert "VPW-T-003 has no calendar row for 2026-08-02" in caplog.text


@pytest.mark.parametrize(
    ("table", "content"),
    [("technicians", None), ("technician_calendar", None), ("technician_calendar", "[{broken"), ("technicians", "[]")],
)
def test_missing_or_malformed_runtime_tables_are_data_unavailable(store, table, content):
    path = store.runtime_dir / f"{table}.json"
    if content is None:
        path.unlink()
    else:
        path.write_text(content, encoding="utf-8")
    response = call(repo.MockApiRepository(store.runtime_dir), ELECTRICAL_DAY_2)
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    for detail in (f"{table}.json", "Traceback", "row", str(store.runtime_dir)):  # the tool name itself may appear
        assert detail not in response.error.message


# --- envelope, determinism, read-only -------------------------------------------------------


def test_result_round_trips_through_the_envelope(store):
    response = call(store, ELECTRICAL_DAY_2)
    assert ToolSuccess[t.FindAvailableTechniciansResult].model_validate_json(response.model_dump_json()) == response


def test_results_are_deterministic(store):
    first, second = call(store, ELECTRICAL_DAY_2), call(repo.MockApiRepository(store.runtime_dir), ELECTRICAL_DAY_2)
    assert first == second and first.model_dump_json() == second.model_dump_json()


def test_lookup_never_changes_calendars_or_technicians(store):
    before = {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()}
    for arguments in (ELECTRICAL_DAY_2, {**ELECTRICAL_DAY_2, "hours_needed": 8}, {"trade": "Robotics", "date": "2026-08-03"}):
        call(store, arguments)
    assert {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()} == before
