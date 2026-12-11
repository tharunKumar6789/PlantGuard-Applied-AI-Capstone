"""M3 Phase 4a: the plant namespace seed (real runtime data, read-only; idempotent; supersede on change)."""

import hashlib
import json
import shutil
import sqlite3

import pytest

from capstone.memory.seed import LOTO_KEY, SeedError, load_registry, parse_loto, seed_plant
from capstone.memory.store import MemoryStore
from memory_helpers import ROOT
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed", "corpus")

MOCK = ROOT / "runtime" / "mock_api"
LOTO = ROOT / "data" / "plantguard" / "corpus" / "markdown" / "lockout-tagout.md"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def store(tmp_path):
    with MemoryStore(tmp_path / "m.sqlite3") as s:
        yield s


def test_loto_procedure_has_six_ordered_steps_with_source():
    procedure = parse_loto(LOTO)
    assert (procedure.document_id, procedure.source_ref) == ("VPW-SOP-ME-014", "lockout-tagout#s3-01")
    assert [s.title for s in procedure.steps] == [
        "Step 1: Preparation and Notification", "Step 2: Machine Shutdown", "Step 3: Machine Isolation",
        "Step 4: Lock and Tag Application", "Step 5: Stored-Energy Dissipation and Restraint",
        "Step 6: Isolation Verification (Zero-Energy Test)"]
    assert procedure.steps[5].text.startswith("Prior to commencing work")
    assert "**" not in "".join(s.text for s in procedure.steps)


def test_seed_copies_criticality_history_and_procedure(store):
    sources = {p: digest(p) for p in [*(MOCK / f"{t}.json" for t in ("asset_criticality", "work_orders",
                                                                      "work_order_details")), LOTO]}
    result = seed_plant(store, MOCK, LOTO)
    assert (result["created"], result["superseded"], result["unchanged"]) == (429, 0, 0)
    rows = {(r[0], r[1]): r[2] for r in store.conn.execute(
        "SELECT kind, attribute, count(*) FROM memory_records WHERE namespace = 'plant' GROUP BY 1, 2")}
    assert rows == {("semantic", "criticality"): 28, ("episodic", "work_order"): 400, ("procedural", LOTO_KEY): 1}
    assert {p: digest(p) for p in sources} == sources  # the sources were only read
    crit = store.conn.execute("SELECT data_json FROM memory_records WHERE source_ref = "
                              "'asset_criticality:VPW-PUMP-CENT-02'").fetchone()[0]
    assert json.loads(crit)["value"] in {"A", "B", "C"}
    triggers = {r[0] for r in store.conn.execute("SELECT task_type FROM procedure_triggers")}
    assert triggers == {"maintenance", "inspection", "repair", "isolation"}
    assert store.get_meta("plant_seed_sha256") == result["sources_sha256"]
    bearing = store.conn.execute("SELECT count(*) FROM memory_records WHERE attribute = 'work_order' AND "
                                 "json_extract(data_json, '$.failure_mode') = 'bearing_wear'").fetchone()[0]
    assert bearing == 22  # matches work_order_details (Phase 4 proposal §1)


def test_seeding_twice_changes_nothing(store):
    seed_plant(store, MOCK, LOTO)
    before = store.conn.execute("SELECT count(*) FROM memory_records").fetchone()[0]
    again = seed_plant(store, MOCK, LOTO)
    assert (again["created"], again["superseded"], again["unchanged"]) == (0, 0, 429)
    assert store.conn.execute("SELECT count(*) FROM memory_records").fetchone()[0] == before


def test_a_changed_source_supersedes_the_plant_record(store, tmp_path):
    copy = tmp_path / "mock_api"
    shutil.copytree(MOCK, copy)
    seed_plant(store, copy, LOTO)
    rows = json.loads((copy / "asset_criticality.json").read_text(encoding="utf-8"))
    rows[0]["downtime_cost_per_hour_inr"] += 1000
    (copy / "asset_criticality.json").write_text(json.dumps(rows), encoding="utf-8")
    result = seed_plant(store, copy, LOTO)
    assert (result["created"], result["superseded"]) == (0, 1)
    tag = rows[0]["asset_tag"]
    versions = [tuple(r) for r in store.conn.execute(
        "SELECT status, version FROM memory_records WHERE source_ref = ? ORDER BY version", (f"asset_criticality:{tag}",))]
    assert versions == [("superseded", 1), ("active", 2)]


def test_plant_records_cannot_be_deleted(store):
    seed_plant(store, MOCK, LOTO)
    with pytest.raises(sqlite3.IntegrityError):
        with store.transaction() as conn:
            conn.execute("DELETE FROM memory_records WHERE namespace = 'plant'")
    assert store.conn.execute("SELECT count(*) FROM memory_records WHERE namespace = 'plant'").fetchone()[0] == 429


def test_a_malformed_sop_is_refused_and_nothing_is_written(store, tmp_path):
    broken = tmp_path / "lockout-tagout.md"
    broken.write_text(LOTO.read_text(encoding="utf-8").replace("**Step 4: Lock and Tag Application**", "Step four"),
                      encoding="utf-8")
    with pytest.raises(SeedError, match="steps 1-6"):
        seed_plant(store, MOCK, broken)
    assert store.conn.execute("SELECT count(*) FROM memory_records").fetchone()[0] == 0


def test_registry_has_28_tags_in_8_classes():
    reg = load_registry(MOCK)
    assert len(reg.tags) == 28 and len(reg.classes) == 8
    assert reg.class_of("VPW-PUMP-CENT-02") == "PUMP-CENT"
