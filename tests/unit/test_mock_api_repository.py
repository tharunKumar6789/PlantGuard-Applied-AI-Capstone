"""Unit tests for MockApiRepository on small temporary runtime folders."""

import hashlib
from datetime import date

import pytest

from capstone import settings as cfg
from capstone.schemas.intake import AssetCode
from capstone.tools import repository as repo
from test_mock_repository import TELEMETRY_IN_FILE, VALID, write_table

SECOND_ASSET = {**VALID["assets"], "asset_tag": "VPW-CNC-MILL-02"}


@pytest.fixture
def runtime_dir(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    write_table(folder, "assets", [VALID["assets"], SECOND_ASSET])
    write_table(folder, "asset_classes", [VALID["asset_classes"]])
    write_table(folder, "telemetry", [TELEMETRY_IN_FILE, {**TELEMETRY_IN_FILE, "hour_index": 311, "seeded_fault": False}])
    write_table(folder, "technician_calendar", [VALID["technician_calendar"]])
    return folder


@pytest.fixture
def load_calls(monkeypatch):
    """Counts load_table calls per table while still loading for real."""
    calls: list[str] = []
    real = repo.load_table

    def counting(table, directory):
        calls.append(table)
        return real(table, directory)

    monkeypatch.setattr(repo, "load_table", counting)
    return calls


def snapshot(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


# --- reading only the runtime copy ----------------------------------------------------------


def test_only_a_seeded_runtime_copy_is_accepted(tmp_path):
    seed_like = tmp_path / "data" / "plantguard" / "mock_api"  # a seed folder has no manifest
    seed_like.mkdir(parents=True)
    write_table(seed_like, "assets", [VALID["assets"]])
    with pytest.raises(repo.SeedError, match="no seeded runtime copy .*run scripts/seed_runtime.py"):
        repo.MockApiRepository(seed_like)


def test_from_settings_uses_runtime_root(tmp_path, runtime_dir):
    settings = cfg.load_settings(environ={}, use_env_file=False)
    settings = settings.model_copy(update={"runtime_root": runtime_dir.parent})
    assert repo.MockApiRepository.from_settings(settings).runtime_dir == runtime_dir


def test_repository_never_writes(runtime_dir):
    before = snapshot(runtime_dir)
    store = repo.MockApiRepository(runtime_dir)
    store.rows("assets")
    store.get("telemetry", "VPW-CNC-MILL-04", 310)
    store.get("assets", "VPW-NONE-01")
    assert snapshot(runtime_dir) == before


# --- lazy loading and caching ---------------------------------------------------------------


def test_creating_the_repository_reads_no_table(runtime_dir, load_calls):
    repo.MockApiRepository(runtime_dir)
    assert load_calls == []


def test_tables_load_on_first_use_and_are_cached(runtime_dir, load_calls):
    store = repo.MockApiRepository(runtime_dir)
    first = store.rows("assets")
    assert store.rows("assets") is first
    store.get("assets", "VPW-CNC-MILL-01")
    store.require("assets", "VPW-CNC-MILL-02")
    store.get("telemetry", "VPW-CNC-MILL-04", 310)
    assert load_calls == ["assets", "telemetry"]  # each table read exactly once


def test_cached_table_is_served_without_rereading_the_file(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    store.rows("assets")
    (runtime_dir / "assets.json").unlink()
    assert store.get("assets", "VPW-CNC-MILL-02").asset_tag == "VPW-CNC-MILL-02"


def test_a_table_that_failed_to_load_is_not_cached(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    write_table(runtime_dir, "inventory", "{broken")
    with pytest.raises(repo.MockDataError, match="not valid JSON"):
        store.rows("inventory")
    write_table(runtime_dir, "inventory", [VALID["inventory"]])
    assert len(store.rows("inventory")) == 1


# --- rows and lookups -----------------------------------------------------------------------


def test_rows_are_validated_models_in_file_order(runtime_dir):
    rows = repo.MockApiRepository(runtime_dir).rows("assets")
    assert isinstance(rows, tuple) and all(isinstance(r, repo.AssetRow) for r in rows)
    assert [r.asset_tag for r in rows] == ["VPW-CNC-MILL-01", "VPW-CNC-MILL-02"]


def test_lookup_by_single_key(runtime_dir):
    asset = repo.MockApiRepository(runtime_dir).get("assets", "VPW-CNC-MILL-02")
    assert isinstance(asset, repo.AssetRow) and asset.asset_tag == "VPW-CNC-MILL-02"


def test_lookup_by_composite_key(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    hour = store.get("telemetry", "VPW-CNC-MILL-04", 311)
    assert isinstance(hour, repo.TelemetryRow) and hour.hour_index == 311
    assert store.get("telemetry", "VPW-CNC-MILL-04", 312) is None


def test_date_key_accepts_iso_text_or_a_date(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    by_text = store.get("technician_calendar", "VPW-T-001", "2026-08-15")
    assert by_text is not None and by_text is store.get("technician_calendar", "VPW-T-001", date(2026, 8, 15))


def test_enum_key_accepts_the_plain_value(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    assert store.get("asset_classes", "HYD-PRESS") is store.get("asset_classes", AssetCode.HYD_PRESS)


def test_rows_never_carry_seeded_fault(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    for row in store.rows("telemetry"):
        assert "seeded_fault" not in row.model_dump() and not hasattr(row, "seeded_fault")


# --- missing records ------------------------------------------------------------------------


def test_missing_record_returns_none_from_get(runtime_dir):
    assert repo.MockApiRepository(runtime_dir).get("assets", "VPW-PUMP-CENT-09") is None


def test_missing_record_raises_from_require(runtime_dir):
    store = repo.MockApiRepository(runtime_dir)
    assert store.require("assets", "VPW-CNC-MILL-01").asset_tag == "VPW-CNC-MILL-01"
    with pytest.raises(repo.RecordNotFoundError) as exc:
        store.require("telemetry", "VPW-CNC-MILL-04", 999)
    assert str(exc.value) == "telemetry: no row with asset_tag='VPW-CNC-MILL-04', hour_index=999"
    assert exc.value.table == "telemetry" and exc.value.key == ("VPW-CNC-MILL-04", 999)
    assert isinstance(exc.value, LookupError)


# --- unknown tables, bad keys and broken files ----------------------------------------------


@pytest.mark.parametrize("call", ["rows", "get", "require"])
def test_unknown_table(runtime_dir, call):
    store = repo.MockApiRepository(runtime_dir)
    args = ("suppliers",) if call == "rows" else ("suppliers", "VPW-SUP-001")
    with pytest.raises(repo.MockDataError, match="unknown table"):
        getattr(store, call)(*args)


@pytest.mark.parametrize(
    ("key", "message"),
    [
        (("VPW-CNC-MILL-04",), "telemetry key is (asset_tag, hour_index): expected 2 value(s), got 1"),
        (("VPW-CNC-MILL-04", 310, "extra"), "expected 2 value(s), got 3"),
        (("VPW-CNC-MILL-04", "310"), "telemetry key hour_index='310': Input should be a valid integer"),
        (("pump 2", 310), "telemetry key asset_tag='pump 2': String should match pattern"),
    ],
)
def test_malformed_keys_are_rejected(runtime_dir, key, message):
    with pytest.raises(repo.InvalidKeyError) as exc:
        repo.MockApiRepository(runtime_dir).get("telemetry", *key)
    assert message in str(exc.value)


def test_malformed_date_key_is_rejected(runtime_dir):
    with pytest.raises(repo.InvalidKeyError, match="date='15/08/2026': expected a date as YYYY-MM-DD"):
        repo.MockApiRepository(runtime_dir).get("technician_calendar", "VPW-T-001", "15/08/2026")


def test_duplicate_keys_in_the_runtime_copy_are_reported(runtime_dir):
    write_table(runtime_dir, "assets", [VALID["assets"], VALID["assets"]])
    with pytest.raises(repo.MockDataError, match=r"row 2: duplicate key \(asset_tag='VPW-CNC-MILL-01'\)"):
        repo.MockApiRepository(runtime_dir).get("assets", "VPW-CNC-MILL-01")


def test_missing_table_file_names_the_seed_script(runtime_dir):
    with pytest.raises(repo.MockDataError, match="inventory.json.*run scripts/seed_runtime.py"):
        repo.MockApiRepository(runtime_dir).get("inventory", "VPW-P-00000")
