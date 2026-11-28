"""Unit tests for the M2 mock API row models (src/capstone/tools/repository.py).

The example rows are copied from the generated tables so their shapes are realistic; the
seed files themselves are never read here.
"""

import json
from datetime import date, datetime

import pytest
from pydantic import ValidationError

from capstone.schemas.intake import AssetCode, Priority
from capstone.tools import repository as repo

VALID = {
    "assets": {"asset_tag": "VPW-CNC-MILL-01", "asset_code": "CNC-MILL", "description": "Vertical CNC Machining Centre",
               "criticality": "B", "installed_on": "2023-10-08", "running_hours": 50717, "line": "LINE-2",
               "last_pm_on": "2026-05-25"},
    "asset_classes": {"asset_code": "HYD-PRESS", "description": "400-Tonne Hydraulic Press", "primary_skill": "Hydraulics",
                      "secondary_skill": "Mechanical", "vibration_warning_mm_s": 5.6, "vibration_trip_mm_s": 8.5,
                      "temp_warning_c": 78, "temp_trip_c": 92, "pm_interval_hours": 750,
                      "energy_sources": "hydraulic;electrical;gravity", "pressure_nominal_bar": 210.0,
                      "pressure_low_alarm_bar": 185.0},
    "asset_criticality": {"asset_tag": "VPW-CNC-MILL-01", "criticality": "B", "safety_risk": "LOW",
                          "environmental_impact": "MAJOR", "downtime_cost_per_hour_inr": 23000,
                          "governing_factor": "environmental_impact;downtime_cost"},
    "criticality_matrix": {"criticality": "B", "safety_risk": "MEDIUM", "environmental_impact": "MAJOR",
                           "downtime_cost_min_inr_per_hour": 10000, "downtime_cost_max_inr_per_hour": 29999,
                           "default_downtime_cost_inr_per_hour": 18000, "inspection_interval_days": 30},
    "telemetry": {"asset_tag": "VPW-CNC-MILL-04", "hour_index": 310, "vibration_mm_s": 2.679, "temp_c": 50.56,
                  "current_a": 44.67},
    "telemetry_pressure": {"asset_tag": "VPW-HYD-PRESS-01", "hour_index": 0, "pressure_bar": 211.94},
    "work_orders": {"work_order_id": "VPW-WO-00000", "asset_tag": "VPW-PUMP-CENT-03", "raised_on": "2024-08-22",
                    "type": "corrective", "priority": "P1", "status": "open", "downtime_minutes": 0,
                    "permit_required": False, "technician_id": "VPW-T-013"},
    "work_order_details": {"work_order_id": "VPW-WO-00011", "required_skill": "Robotics", "estimated_hours": 2,
                           "scheduled_date": "2026-08-03", "scheduled_shift": "C", "completed_on": None,
                           "actual_hours": None, "failure_mode": None, "permit_type": "high_voltage",
                           "part_number": "VPW-P-00267", "part_quantity": 1, "downtime_cost_inr": 0},
    "technicians": {"technician_id": "VPW-T-003", "name": "Gagan Sami", "primary_skill": "Robotics",
                    "secondary_skill": "Electrical", "skill_level": "L3", "years_experience": 15, "base_shift": "C",
                    "home_line": "LINE-2", "loto_authorised": True, "hot_work_certified": False,
                    "confined_space_certified": False, "work_at_height_certified": False,
                    "high_voltage_certified": True, "pressure_system_certified": False, "hourly_rate_inr": 670},
    "technician_calendar": {"technician_id": "VPW-T-001", "date": "2026-08-15", "shift": "C",
                            "shift_start": "2026-08-15T22:00", "shift_end": "2026-08-16T06:00", "status": "on_shift",
                            "booked_hours": 0, "available_hours": 8},
    "inventory": {"part_number": "VPW-P-00000", "description": "Show coupling", "asset_code": "ROBOT-WELD",
                  "on_hand": 3, "reorder_point": 11, "unit_cost_inr": 1200, "lead_time_days": 45,
                  "supplier_tier": "T2", "criticality": "B"},
    "part_suppliers": {"part_number": "VPW-P-00000", "supplier_id": "VPW-SUP-008", "quoted_lead_time_days": 45,
                       "unit_price_inr": 1200, "min_order_quantity": 5},
}
CLOSED_JOB = {**VALID["work_order_details"], "scheduled_date": None, "scheduled_shift": None,
              "completed_on": "2026-05-30", "actual_hours": 7.0, "failure_mode": "bearing_wear", "permit_type": None,
              "part_number": None, "part_quantity": 0}


def build(table, **changes):
    return repo.TABLE_MODELS[table].model_validate({**VALID[table], **changes})


def messages(exc_info) -> str:
    return " | ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc_info.value.errors())


# --- registry -------------------------------------------------------------------------------


def test_registry_covers_exactly_the_twelve_m2_tables():
    assert set(repo.TABLE_MODELS) == set(VALID)
    assert "suppliers" not in repo.TABLE_MODELS and "purchase_orders" not in repo.TABLE_MODELS  # M6


def test_models_are_strict_frozen_and_reject_unknown_columns():
    for model in repo.TABLE_MODELS.values():
        assert model.model_config["strict"] and model.model_config["frozen"]
        assert model.model_config["extra"] == "forbid"


# --- 1. valid rows --------------------------------------------------------------------------


@pytest.mark.parametrize("table", sorted(VALID))
def test_valid_rows_are_accepted(table):
    row = build(table)
    assert isinstance(row, repo.TABLE_MODELS[table])


def test_values_get_their_python_types():
    asset = build("assets")
    assert asset.asset_code is AssetCode.CNC_MILL and asset.installed_on == date(2023, 10, 8)
    assert build("work_orders").priority is Priority.P1
    slot = build("technician_calendar")
    assert slot.shift_start == datetime(2026, 8, 15, 22, 0) and slot.shift_end == datetime(2026, 8, 16, 6, 0)


def test_whole_number_in_a_float_column_is_accepted_without_loss():
    assert build("telemetry", temp_c=50).temp_c == 50.0


def test_rows_cannot_be_changed_after_validation():
    row = build("inventory")
    with pytest.raises(ValidationError):
        row.on_hand = 99


# --- 2. invalid types: no silent conversion -------------------------------------------------


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [
        ("assets", "running_hours", "50717"),           # text that looks like a number
        ("assets", "running_hours", 50717.0),           # float into an int column
        ("telemetry", "vibration_mm_s", "2.679"),
        ("telemetry", "hour_index", True),              # bool is not a number here
        ("work_orders", "permit_required", "false"),    # text is not a bool
        ("work_orders", "permit_required", 0),
        ("technician_calendar", "booked_hours", 1.5),
        ("inventory", "on_hand", None),                 # null where null is not allowed
        ("part_suppliers", "unit_price_inr", [1200]),
        ("asset_classes", "pressure_nominal_bar", "210"),
    ],
)
def test_wrong_types_are_rejected(table, field, value):
    with pytest.raises(ValidationError) as exc:
        build(table, **{field: value})
    assert field in messages(exc)


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [
        ("assets", "asset_code", "CNC_MILL"),
        ("assets", "criticality", "D"),
        ("work_orders", "priority", "P5"),
        ("work_orders", "status", "cancelled"),
        ("technicians", "primary_skill", "Plumbing"),
        ("technician_calendar", "status", "on_call"),
        ("inventory", "supplier_tier", "T4"),
        ("work_order_details", "permit_type", "electrical"),
    ],
)
def test_values_outside_the_documented_sets_are_rejected(table, field, value):
    with pytest.raises(ValidationError) as exc:
        build(table, **{field: value})
    assert field in messages(exc)


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [
        ("assets", "asset_tag", "PUMP-01"),
        ("work_orders", "work_order_id", "VPW-WO-42"),
        ("work_orders", "technician_id", "VPW-T-1"),
        ("inventory", "part_number", "VPW-P-123"),
        ("part_suppliers", "supplier_id", "SUP-008"),
        ("assets", "line", "LINE-9"),
        ("assets", "description", ""),
    ],
)
def test_malformed_identifiers_and_empty_text_are_rejected(table, field, value):
    with pytest.raises(ValidationError) as exc:
        build(table, **{field: value})
    assert field in messages(exc)


@pytest.mark.parametrize(
    ("field", "value"),
    [("installed_on", "08/10/2023"), ("installed_on", "20231008"), ("installed_on", "2026-02-30"),
     ("installed_on", 20231008), ("installed_on", datetime(2023, 10, 8))],
)
def test_dates_must_be_real_iso_dates(field, value):
    with pytest.raises(ValidationError) as exc:
        build("assets", **{field: value})
    assert field in messages(exc)


def test_shift_times_must_be_local_iso_date_times():
    with pytest.raises(ValidationError):
        build("technician_calendar", shift_start="2026-08-15 22:00")
    with pytest.raises(ValidationError):
        build("technician_calendar", shift_start="2026-08-15T22:00+05:30")


def test_negative_counts_and_money_are_rejected():
    for table, field in [("inventory", "on_hand"), ("asset_criticality", "downtime_cost_per_hour_inr"),
                         ("technician_calendar", "available_hours"), ("telemetry", "hour_index")]:
        with pytest.raises(ValidationError):
            build(table, **{field: -1})
    with pytest.raises(ValidationError):
        build("part_suppliers", min_order_quantity=0)


# --- 3. missing required fields -------------------------------------------------------------


@pytest.mark.parametrize("table", sorted(VALID))
def test_every_column_is_required(table):
    for field in VALID[table]:
        row = {k: v for k, v in VALID[table].items() if k != field}
        with pytest.raises(ValidationError) as exc:
            repo.TABLE_MODELS[table].model_validate(row)
        assert "Field required" in messages(exc) and field in messages(exc)


# --- 4. nullable columns --------------------------------------------------------------------


def test_nullable_columns_accept_none():
    assert build("asset_classes", pressure_nominal_bar=None, pressure_low_alarm_bar=None).pressure_nominal_bar is None
    assert build("criticality_matrix", downtime_cost_max_inr_per_hour=None).downtime_cost_max_inr_per_hour is None
    assert build("technicians", secondary_skill=None).secondary_skill is None
    closed = repo.WorkOrderDetailRow.model_validate(CLOSED_JOB)
    assert closed.scheduled_date is None and closed.part_number is None and closed.permit_type is None
    assert closed.completed_on == date(2026, 5, 30)


def test_nullable_columns_must_still_be_present():
    row = {k: v for k, v in VALID["technicians"].items() if k != "secondary_skill"}
    with pytest.raises(ValidationError) as exc:
        repo.TechnicianRow.model_validate(row)
    assert "secondary_skill: Field required" in messages(exc)


# --- 5. unknown columns ---------------------------------------------------------------------


@pytest.mark.parametrize("table", sorted(VALID))
def test_unknown_columns_are_rejected(table):
    with pytest.raises(ValidationError) as exc:
        build(table, unexpected_column=1)
    assert "Extra inputs are not permitted" in messages(exc)


# --- 6. seeded_fault never reaches model-facing data ----------------------------------------


def test_seeded_fault_is_a_hidden_column_of_telemetry():
    assert repo.HIDDEN_COLUMNS["telemetry"] == frozenset({"seeded_fault"})


def test_telemetry_rows_cannot_carry_seeded_fault():
    with pytest.raises(ValidationError) as exc:
        build("telemetry", seeded_fault=True)
    assert "seeded_fault: Extra inputs are not permitted" in messages(exc)


def test_no_model_exposes_a_hidden_column():
    hidden = set().union(*repo.HIDDEN_COLUMNS.values())
    for model in repo.TABLE_MODELS.values():
        assert not hidden & set(model.model_fields)
        # The whole schema, not just its properties: titles, descriptions (copied from
        # docstrings) and nested definitions must not name a hidden column either.
        schema_text = json.dumps(model.model_json_schema()).lower()
        for column in hidden:
            assert column.lower() not in schema_text, f"{model.__name__} schema mentions {column}"
        assert "ground truth" not in schema_text and "ground_truth" not in schema_text
    row = build("telemetry")
    assert "seeded_fault" not in row.model_dump() and "seeded_fault" not in row.model_dump_json()


# --- documented rules within a row ----------------------------------------------------------


@pytest.mark.parametrize(
    ("table", "changes", "message"),
    [
        ("asset_classes", {"pressure_low_alarm_bar": None}, "both be set or both be null"),
        ("asset_classes", {"vibration_warning_mm_s": 9.0}, "vibration_warning_mm_s must be below"),
        ("asset_classes", {"temp_warning_c": 92}, "temp_warning_c must be below"),
        ("criticality_matrix", {"downtime_cost_max_inr_per_hour": 9000}, "below downtime_cost_min"),
        ("technician_calendar", {"status": "leave"}, "available_hours must be 0 unless"),
        ("technician_calendar", {"shift_end": "2026-08-15T21:00"}, "shift_end must be after shift_start"),
        ("work_order_details", {"scheduled_shift": None}, "scheduled_date and scheduled_shift"),
        ("work_order_details", {"completed_on": "2026-05-30"}, "completed_on and actual_hours"),
        ("work_order_details", {"completed_on": "2026-05-30", "actual_hours": 2.0}, "either a scheduled_date"),
        ("work_order_details", {"part_number": None}, "part_quantity must be 0"),
    ],
)
def test_documented_row_rules_are_enforced(table, changes, message):
    with pytest.raises(ValidationError) as exc:
        build(table, **changes)
    assert message in messages(exc)


def test_off_shift_day_with_no_free_hours_is_valid():
    assert build("technician_calendar", status="rest_day", available_hours=0).status == "rest_day"


# --- Step 2: load_table ---------------------------------------------------------------------

TELEMETRY_IN_FILE = {**VALID["telemetry"], "seeded_fault": True}  # the file has the hidden column


def write_table(directory, table, rows):
    """Write rows as a table file; a str is written as-is (for broken files)."""
    path = directory / f"{table}.json"
    path.write_text(rows if isinstance(rows, str) else json.dumps(rows), encoding="utf-8")
    return path


def load_error(directory, table) -> repo.MockDataError:
    with pytest.raises(repo.MockDataError) as exc:
        repo.load_table(table, directory)
    return exc.value


def test_every_table_has_a_documented_key_made_of_its_own_columns():
    assert set(repo.TABLE_KEYS) == set(repo.TABLE_MODELS)
    for table, key in repo.TABLE_KEYS.items():
        assert key and set(key) <= set(repo.TABLE_MODELS[table].model_fields)


def test_loads_validated_rows_and_leaves_the_file_unchanged(tmp_path):
    second = {**VALID["assets"], "asset_tag": "VPW-CNC-MILL-02"}
    path = write_table(tmp_path, "assets", [VALID["assets"], second])
    before = path.read_bytes()
    rows = repo.load_table("assets", tmp_path)
    assert isinstance(rows, tuple) and [r.asset_tag for r in rows] == ["VPW-CNC-MILL-01", "VPW-CNC-MILL-02"]
    assert all(isinstance(r, repo.AssetRow) for r in rows)
    assert path.read_bytes() == before


def test_hidden_column_is_removed_before_validation(tmp_path):
    other_hour = {**TELEMETRY_IN_FILE, "hour_index": 311, "seeded_fault": False}
    write_table(tmp_path, "telemetry", [TELEMETRY_IN_FILE, other_hour])
    rows = repo.load_table("telemetry", tmp_path)
    assert len(rows) == 2
    for row in rows:
        assert not hasattr(row, "seeded_fault")
        assert "seeded_fault" not in row.model_dump() and "seeded_fault" not in row.model_dump_json()


def test_unknown_table_name(tmp_path):
    err = load_error(tmp_path, "suppliers")
    assert err.table == "suppliers" and err.path is None
    assert "unknown table" in str(err) and "telemetry" in str(err)


def test_missing_file(tmp_path):
    err = load_error(tmp_path, "inventory")
    assert err.path == tmp_path / "inventory.json" and err.row is None
    assert str(err) == "inventory (inventory.json): file not found; run scripts/seed_runtime.py to create the runtime copy"


def test_invalid_json_reports_line_and_column(tmp_path):
    write_table(tmp_path, "inventory", '[\n  {"part_number": "VPW-P-00000",}\n]')
    err = load_error(tmp_path, "inventory")
    assert str(err).startswith("inventory (inventory.json): not valid JSON (")
    assert "line 2" in str(err)


def test_file_that_is_not_utf8_text(tmp_path):
    (tmp_path / "inventory.json").write_bytes(b"\xff\xfe[]")
    assert "not valid UTF-8" in str(load_error(tmp_path, "inventory"))


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        ({"rows": []}, "expected a JSON list of rows, got object"),
        ("\"text\"", "expected a JSON list of rows, got string"),
        ([], "the table has no rows"),
    ],
)
def test_wrong_top_level_structure(tmp_path, content, problem):
    write_table(tmp_path, "assets", content)
    err = load_error(tmp_path, "assets")
    assert err.problem == problem and err.row is None


def test_a_row_that_is_not_an_object(tmp_path):
    write_table(tmp_path, "assets", [VALID["assets"], ["VPW-CNC-MILL-02"]])
    err = load_error(tmp_path, "assets")
    assert str(err) == "assets (assets.json) row 2: expected a JSON object, got list"


def test_missing_column(tmp_path):
    row = {k: v for k, v in VALID["inventory"].items() if k != "on_hand"}
    write_table(tmp_path, "inventory", [row])
    err = load_error(tmp_path, "inventory")
    assert (err.row, err.column, err.problem) == (1, "on_hand", "column is missing")
    assert str(err) == "inventory (inventory.json) row 1, column on_hand: column is missing"


def test_missing_hidden_column(tmp_path):
    write_table(tmp_path, "telemetry", [VALID["telemetry"]])  # no seeded_fault in the file
    err = load_error(tmp_path, "telemetry")
    assert (err.row, err.column, err.problem) == (1, "seeded_fault", "required hidden column is missing")


def test_unknown_column(tmp_path):
    write_table(tmp_path, "telemetry", [{**TELEMETRY_IN_FILE, "fault_label": "bearing"}])
    err = load_error(tmp_path, "telemetry")
    assert (err.row, err.column, err.problem) == (1, "fault_label", "unknown column")


def test_invalid_type_names_row_and_column(tmp_path):
    good = {**VALID["technician_calendar"], "date": "2026-08-14"}
    bad = {**VALID["technician_calendar"], "date": "2026-08-16", "booked_hours": "2"}
    write_table(tmp_path, "technician_calendar", [good, VALID["technician_calendar"], bad])
    err = load_error(tmp_path, "technician_calendar")
    assert (err.row, err.column) == (3, "booked_hours")
    assert str(err) == "technician_calendar (technician_calendar.json) row 3, column booked_hours: Input should be a valid integer"


def test_broken_row_rule_is_reported_without_a_column(tmp_path):
    write_table(tmp_path, "work_order_details", [{**VALID["work_order_details"], "part_number": None}])
    err = load_error(tmp_path, "work_order_details")
    assert err.row == 1 and err.column is None
    assert err.problem == "part_quantity must be 0 when part_number is null"


def test_duplicate_single_column_key(tmp_path):
    write_table(tmp_path, "assets", [VALID["assets"], {**VALID["assets"], "asset_tag": "VPW-CNC-MILL-02"}, VALID["assets"]])
    err = load_error(tmp_path, "assets")
    assert err.row == 3
    assert err.problem == "duplicate key (asset_tag='VPW-CNC-MILL-01'), first seen at row 1"


def test_duplicate_composite_key(tmp_path):
    same_hour_other_asset = {**TELEMETRY_IN_FILE, "asset_tag": "VPW-CNC-MILL-05"}
    write_table(tmp_path, "telemetry", [TELEMETRY_IN_FILE, same_hour_other_asset, {**TELEMETRY_IN_FILE, "seeded_fault": False}])
    err = load_error(tmp_path, "telemetry")
    assert err.row == 3
    assert err.problem == "duplicate key (asset_tag='VPW-CNC-MILL-04', hour_index=310), first seen at row 1"
