"""M5 P3: read-only plant-history reader (src/capstone/workflows/history.py). Offline. Uses small temporary SQLite
files with the memory table's relevant columns, plus one read of the real memory database (skipped when absent) that
asserts the file is byte-identical afterwards."""

import hashlib
import sqlite3
from pathlib import Path

import pytest

from capstone.workflows.history import HistoryUnavailable, PlantHistoryReader

ROOT = Path(__file__).resolve().parents[2]
REAL_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"

SCHEMA = """CREATE TABLE memory_records (rid INTEGER PRIMARY KEY AUTOINCREMENT, namespace TEXT, owner_user_id TEXT,
  kind TEXT, subject_kind TEXT, subject_id TEXT, attribute TEXT, content TEXT, occurred_at TEXT, source_ref TEXT,
  status TEXT)"""
ROWS = [
    ("plant", None, "episodic", "asset_tag", "VPW-CONV-BELT-01", "work_order", "WO-1 closed", "2026-03-10", "WO-1", "active"),
    ("plant", None, "episodic", "asset_tag", "VPW-CONV-BELT-01", "work_order", "WO-3 closed", "2026-08-01", "WO-3", "active"),
    ("plant", None, "episodic", "asset_tag", "VPW-CONV-BELT-01", "work_order", "WO-2 closed", "2026-06-14", "WO-2", "active"),
    ("plant", None, "semantic", "asset_tag", "VPW-CONV-BELT-01", "criticality", "criticality C", None, None, "active"),
    ("plant", None, "episodic", "asset_tag", "VPW-CONV-BELT-01", "work_order", "old version", "2026-09-01", "WO-9", "superseded"),
    ("plant", None, "episodic", "asset_tag", "VPW-CONV-BELT-02", "work_order", "other machine", "2026-09-02", "WO-8", "active"),
    ("plant", None, "semantic", "asset_class", "CONV-BELT", "note", "class note", "2026-01-01", None, "active"),
    ("user", "user-a", "semantic", "asset_tag", "VPW-CONV-BELT-01", "note", "PRIVATE user note", "2026-10-01", None, "active"),
]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "memory.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    conn.executemany("INSERT INTO memory_records (namespace, owner_user_id, kind, subject_kind, subject_id, attribute, "
                     "content, occurred_at, source_ref, status) VALUES (?,?,?,?,?,?,?,?,?,?)", ROWS)
    conn.commit()
    conn.close()
    return path


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def memory_dir_state(folder):
    """The memory folder without SQLite's empty WAL side files. A mode=ro reader of a WAL database creates an empty
    -wal and a -shm (the WAL index) on its first open and cannot remove them; only a read-write close does. They hold
    no data. A -wal with frames would hold a write, so it stays in the comparison."""
    return sorted(p.name for p in Path(folder).iterdir()
                  if not (p.name.endswith("-shm") or (p.name.endswith("-wal") and p.stat().st_size == 0)))


def test_reads_active_plant_records_for_the_asset_newest_first(db):
    items = PlantHistoryReader(db).read("VPW-CONV-BELT-01", limit=10)
    assert [i["content"] for i in items] == ["WO-3 closed", "WO-2 closed", "WO-1 closed", "criticality C"]
    assert set(items[0]) == {"kind", "subject_kind", "subject_id", "attribute", "content", "occurred_at", "source_ref"}


def test_includes_class_records_when_the_class_is_given_and_respects_the_limit(db):
    items = PlantHistoryReader(db).read("VPW-CONV-BELT-01", "CONV-BELT", limit=50)
    assert "class note" in [i["content"] for i in items] and len(items) == 5
    assert len(PlantHistoryReader(db).read("VPW-CONV-BELT-01", "CONV-BELT", limit=2)) == 2


def test_never_returns_user_memory_superseded_records_or_other_machines(db):
    contents = [i["content"] for i in PlantHistoryReader(db).read("VPW-CONV-BELT-01", "CONV-BELT", limit=50)]
    assert "PRIVATE user note" not in contents and "old version" not in contents and "other machine" not in contents
    assert PlantHistoryReader(db).read("VPW-PUMP-CENT-01", limit=5) == ()


def test_reading_leaves_the_database_byte_identical_and_creates_no_side_files(db):
    before, files = sha(db), sorted(p.name for p in db.parent.iterdir())
    for _ in range(5):
        PlantHistoryReader(db).read("VPW-CONV-BELT-01", "CONV-BELT", limit=10)
    assert sha(db) == before and sorted(p.name for p in db.parent.iterdir()) == files


def test_the_connection_cannot_write(db):
    conn = PlantHistoryReader(db)._connect()
    try:
        for statement in ("INSERT INTO memory_records (namespace) VALUES ('plant')", "DELETE FROM memory_records",
                          "UPDATE memory_records SET content = 'x'", "CREATE TABLE t (x)"):
            with pytest.raises(sqlite3.OperationalError):
                conn.execute(statement)
    finally:
        conn.close()
    assert len(PlantHistoryReader(db).read("VPW-CONV-BELT-01", limit=50)) == 4


def test_a_missing_database_is_an_error_and_is_never_created(tmp_path):
    path = tmp_path / "absent.sqlite3"
    with pytest.raises(HistoryUnavailable, match="does not exist"):
        PlantHistoryReader(path).read("VPW-CONV-BELT-01")
    assert not path.exists() and list(tmp_path.iterdir()) == []


def test_an_unreadable_database_and_bad_arguments_are_reported(tmp_path, db):
    broken = tmp_path / "broken.sqlite3"
    broken.write_bytes(b"this is not a database")
    with pytest.raises(HistoryUnavailable):
        PlantHistoryReader(broken).read("VPW-CONV-BELT-01")
    empty = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty).close()
    with pytest.raises(HistoryUnavailable, match="cannot read plant history"):
        PlantHistoryReader(empty).read("VPW-CONV-BELT-01")
    for bad in (0, 51, True, "5"):
        with pytest.raises(HistoryUnavailable, match="limit"):
            PlantHistoryReader(db).read("VPW-CONV-BELT-01", limit=bad)
    with pytest.raises(HistoryUnavailable, match="asset tag"):
        PlantHistoryReader(db).read("")


@pytest.mark.skipif(not REAL_DB.is_file(), reason="runtime memory database not present")
def test_real_memory_database_is_read_without_any_change():
    before = sha(REAL_DB)
    side_files = memory_dir_state(REAL_DB.parent)
    reader = PlantHistoryReader.from_config()
    assert reader.database_path.resolve() == REAL_DB.resolve()
    items = reader.read("VPW-CONV-BELT-01", "CONV-BELT", limit=10)
    assert items and all(i["subject_id"] in ("VPW-CONV-BELT-01", "CONV-BELT") for i in items)
    dates = [i["occurred_at"] for i in items if i["occurred_at"]]
    assert dates == sorted(dates, reverse=True)
    conn = sqlite3.connect(f"file:{REAL_DB.as_posix()}?mode=ro", uri=True)
    try:
        assert conn.execute("SELECT COUNT(*) FROM memory_records WHERE namespace = 'plant'").fetchone()[0] == 429
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0  # no session was created
    finally:
        conn.close()
    assert sha(REAL_DB) == before and memory_dir_state(REAL_DB.parent) == side_files
