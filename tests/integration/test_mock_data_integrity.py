"""Integration test: the real runtime copy of the M2 mock API tables, through MockApiRepository.

Offline and read-only. Skipped when runtime/mock_api/ has not been seeded on this machine
(it is git-ignored); seed it with: python scripts/seed_runtime.py
"""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from capstone import settings as cfg
from capstone.tools import repository as repo

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
RUNTIME_DIR = repo.runtime_dir_for(SETTINGS)
SEED_DIR = repo.seed_dir_for(SETTINGS)

pytestmark = pytest.mark.skipif(
    not (RUNTIME_DIR / repo.SEED_MANIFEST).is_file(), reason="runtime/mock_api/ not seeded on this machine"
)

# Row counts documented in the Data Sourcing Guide, Appendix B.3.
EXPECTED_ROWS = {
    "assets": 28, "asset_classes": 8, "asset_criticality": 28, "criticality_matrix": 3,
    "telemetry": 20_160, "telemetry_pressure": 8_640, "work_orders": 400, "work_order_details": 400,
    "technicians": 40, "technician_calendar": 1_120, "inventory": 280, "part_suppliers": 280,
}


@pytest.fixture(scope="module")
def store():
    return repo.MockApiRepository.from_settings(SETTINGS)


def test_runtime_copy_and_seed_still_match_the_manifest():
    check = repo.verify_seed(SEED_DIR, RUNTIME_DIR)
    assert check.seed_changed == () and check.missing == ()
    assert check.runtime_changed == ()  # M2 never writes to the runtime copy


def test_repository_reads_the_runtime_copy_never_the_seed_folder(store):
    assert store.runtime_dir == RUNTIME_DIR
    with pytest.raises(repo.SeedError):
        repo.MockApiRepository(SEED_DIR)


@pytest.mark.parametrize("table", sorted(EXPECTED_ROWS))
def test_every_m2_table_loads_with_its_documented_row_count(store, table):
    rows = store.rows(table)
    assert len(rows) == EXPECTED_ROWS[table]
    assert all(isinstance(r, repo.TABLE_MODELS[table]) for r in rows)
    first = rows[0]
    assert store.get(table, *(getattr(first, c) for c in repo.TABLE_KEYS[table])) is first


def test_seeded_fault_is_never_exposed(store):
    for table in repo.TABLE_MODELS:
        for row in store.rows(table):
            assert "seeded_fault" not in row.model_dump()


def test_asset_relationships_resolve(store):
    for asset in store.rows("assets"):
        assert store.require("asset_classes", asset.asset_code)
        assert store.require("criticality_matrix", asset.criticality)
        assert store.require("asset_criticality", asset.asset_tag).criticality == asset.criticality


def test_telemetry_has_720_hours_per_asset_and_pressure_only_for_pressure_classes(store):
    for asset in store.rows("assets"):
        assert store.require("telemetry", asset.asset_tag, 0) and store.require("telemetry", asset.asset_tag, 719)
        assert store.get("telemetry", asset.asset_tag, 720) is None
        has_pressure = store.require("asset_classes", asset.asset_code).pressure_nominal_bar is not None
        assert (store.get("telemetry_pressure", asset.asset_tag, 0) is not None) == has_pressure


def test_work_order_relationships_resolve(store):
    for order in store.rows("work_orders"):
        assert store.require("assets", order.asset_tag)
        assert store.require("technicians", order.technician_id)
        detail = store.require("work_order_details", order.work_order_id)
        if detail.part_number is not None:
            assert store.require("inventory", detail.part_number)


def test_calendar_covers_every_technician_for_28_days(store):
    first_day = date(2026, 8, 1)  # the reference "today" (Data Sourcing Guide 4.5.3)
    for tech in store.rows("technicians"):
        for offset in range(28):
            assert store.require("technician_calendar", tech.technician_id, first_day + timedelta(days=offset))
        assert store.get("technician_calendar", tech.technician_id, "2026-08-29") is None


def test_every_part_has_its_supplier_quote(store):
    for part in store.rows("inventory"):
        quote = store.require("part_suppliers", part.part_number)
        assert quote.unit_price_inr == part.unit_cost_inr


def test_every_m1_intake_record_names_a_known_asset(store):
    records = SETTINGS.intake.records_path
    if not records.exists():
        pytest.skip("intake records not present")
    tags = {json.loads(line)["asset_tag"] for line in records.read_text(encoding="utf-8").splitlines() if line.strip()}
    assert tags and all(store.get("assets", tag) is not None for tag in tags)
