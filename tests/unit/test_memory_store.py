"""M3 Phase 4a: the SQLite memory store (schema, PRAGMAs, migrations, integrity triggers, FTS sync, config)."""

import dataclasses
import sqlite3
from pathlib import Path

import pytest

from capstone.memory.long_term import insert_record, log_change
from capstone.memory.store import SCHEMA_VERSION, MemoryConfig, MemoryStore, MemoryStoreError, load_memory_config
from capstone.schemas.memory import MemoryKind, Namespace, Provenance, SubjectKind, Verification
from memory_helpers import ROOT

NOW = "2026-11-17T09:00:00+00:00"


@pytest.fixture
def store(tmp_path):
    with MemoryStore(tmp_path / "m.sqlite3") as s:
        with s.transaction() as conn:
            conn.execute("INSERT INTO users(user_id, created_at) VALUES ('user-a', ?)", (NOW,))
        yield s


def plant(conn, **kw):
    fields = dict(namespace=Namespace.PLANT, owner=None, kind=MemoryKind.SEMANTIC, subject_kind=SubjectKind.ASSET_TAG,
                  subject_id="VPW-PUMP-CENT-02", attribute="criticality", content="VPW-PUMP-CENT-02 criticality B",
                  now=NOW, provenance=Provenance.SYSTEM_SEED, source_ref="asset_criticality:VPW-PUMP-CENT-02",
                  verification=Verification.NOT_APPLICABLE)
    return insert_record(conn, **(fields | kw))


def user_fact(conn, **kw):
    fields = dict(namespace=Namespace.USER, owner="user-a", kind=MemoryKind.SEMANTIC, subject_kind=SubjectKind.USER_NAMED,
                  subject_id="P-101", attribute="criticality", content="P-101 criticality: critical asset", now=NOW,
                  provenance=Provenance.USER_STATED, user_quote="Pump P-101 is a critical asset.",
                  verification=Verification.VERIFIED)
    return insert_record(conn, **(fields | kw))


def test_schema_created_with_version_and_pragmas(store):
    assert store.schema_version() == SCHEMA_VERSION == 1
    tables = {r[0] for r in store.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"schema_meta", "users", "sessions", "session_messages", "memory_records", "procedure_steps",
            "procedure_triggers", "memory_changes", "memory_fts"} <= tables
    assert store.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert store.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert store.conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_reopening_does_not_migrate_again_and_keeps_data(tmp_path):
    path = tmp_path / "m.sqlite3"
    with MemoryStore(path) as s:
        s.set_meta("marker", "kept")
    with MemoryStore(path) as s:
        assert s.schema_version() == 1 and s.get_meta("marker") == "kept"


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / "m.sqlite3"
    with MemoryStore(path) as s:
        s.set_meta("schema_version", str(SCHEMA_VERSION + 1))
    with pytest.raises(MemoryStoreError, match="newer"):
        MemoryStore(path)


def test_plant_rows_cannot_be_deleted(store):
    with store.transaction() as conn:
        memory_id = plant(conn)
    with pytest.raises(sqlite3.IntegrityError, match="plant memory records cannot be deleted"):
        with store.transaction() as conn:
            conn.execute("DELETE FROM memory_records WHERE memory_id = ?", (memory_id,))
    assert store.conn.execute("SELECT count(*) FROM memory_records").fetchone()[0] == 1


def test_namespace_and_owner_rules_are_enforced_by_the_database(store):
    with pytest.raises(sqlite3.IntegrityError):  # a plant row with an owner
        with store.transaction() as conn:
            plant(conn, owner="user-a")
    with pytest.raises(sqlite3.IntegrityError):  # a user row without an owner
        with store.transaction() as conn:
            user_fact(conn, owner=None)
    with pytest.raises(sqlite3.IntegrityError):  # a plant row may not be user-stated
        with store.transaction() as conn:
            plant(conn, provenance=Provenance.USER_STATED, user_quote="x", verification=Verification.VERIFIED)
    with pytest.raises(sqlite3.IntegrityError):  # an active user_stated row needs its quote
        with store.transaction() as conn:
            user_fact(conn, user_quote=None)


def test_owner_and_namespace_can_never_change(store):
    with store.transaction() as conn:
        memory_id = user_fact(conn)
        conn.execute("INSERT INTO users(user_id, created_at) VALUES ('user-b', ?)", (NOW,))
    with pytest.raises(sqlite3.IntegrityError, match="cannot change"):
        with store.transaction() as conn:
            conn.execute("UPDATE memory_records SET owner_user_id = 'user-b' WHERE memory_id = ?", (memory_id,))


def test_one_active_fact_per_key(store):
    with store.transaction() as conn:
        user_fact(conn)
    with pytest.raises(sqlite3.IntegrityError):
        with store.transaction() as conn:
            user_fact(conn, content="P-101 criticality: low")


def test_procedure_steps_are_immutable_and_change_log_append_only(store):
    with store.transaction() as conn:
        memory_id = user_fact(conn, kind=MemoryKind.PROCEDURAL, attribute="pump_check")
        conn.execute("INSERT INTO procedure_steps VALUES (?, 1, 'Step 1', 'Apply lockout')", (memory_id,))
        log_change(conn, memory_id=memory_id, namespace="user", owner="user-a", action="create", now=NOW)
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        with store.transaction() as conn:
            conn.execute("UPDATE procedure_steps SET text = 'Skip it'")
    for statement in ("UPDATE memory_changes SET action = 'seed'", "DELETE FROM memory_changes"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            with store.transaction() as conn:
                conn.execute(statement)


def test_fts_follows_inserts_updates_and_deletes(store):
    def hits(word):
        return store.conn.execute("SELECT count(*) FROM memory_fts WHERE memory_fts MATCH ?", (word,)).fetchone()[0]

    with store.transaction() as conn:
        memory_id = user_fact(conn)
    assert hits("critical") == 1
    with store.transaction() as conn:
        conn.execute("UPDATE memory_records SET content = 'P-101 condition: vibrating' WHERE memory_id = ?", (memory_id,))
    assert hits("critical") == 0 and hits("vibrating") == 1
    with store.transaction() as conn:
        conn.execute("DELETE FROM memory_records WHERE memory_id = ?", (memory_id,))
    assert hits("vibrating") == 0


def test_transaction_rolls_back_on_error(store):
    with pytest.raises(RuntimeError):
        with store.transaction() as conn:
            user_fact(conn)
            raise RuntimeError("boom")
    assert store.conn.execute("SELECT count(*) FROM memory_records").fetchone()[0] == 0


def test_counts_hold_no_memory_text(store):
    with store.transaction() as conn:
        user_fact(conn)
    text = str(store.counts())
    assert "critical asset" not in text and "P-101" not in text
    assert store.counts()["records"] == [{"namespace": "user", "kind": "semantic", "status": "active", "n": 1}]


def test_config_file_values():
    config = load_memory_config(ROOT / "configs" / "memory.yaml", root=ROOT)
    assert config.recall_budget_tokens == 800 and config.max_writes_per_turn == 3
    assert (config.session_messages_days, config.superseded_days, config.active_user_memory_days) == (30, 90, 365)
    assert config.digest_max_tokens == 300
    assert config.database_path == ROOT / "runtime" / "memory" / "plantguard_memory.sqlite3"
    assert config.audit_log_path == ROOT / "runtime" / "logs" / "memory_audit.jsonl"


def test_config_rejects_unknown_keys_and_bad_values(tmp_path):
    bad = tmp_path / "memory.yaml"
    bad.write_text("recall:\n  budget_tokens: 800\n  surprise: 1\n", encoding="utf-8")
    with pytest.raises(MemoryStoreError, match="unknown keys"):
        load_memory_config(bad, root=tmp_path)
    bad.write_text("writes:\n  max_writes_per_turn: 0\n", encoding="utf-8")
    with pytest.raises(MemoryStoreError, match="max_writes_per_turn"):
        load_memory_config(bad, root=tmp_path)
    with pytest.raises(ValueError):
        dataclasses.replace(MemoryConfig(), recall_budget_tokens=True)


def test_store_never_touches_the_configured_runtime_database(tmp_path):
    with MemoryStore(tmp_path / "x.sqlite3"):
        pass
    assert not Path(ROOT / "runtime" / "memory" / "x.sqlite3").exists()
