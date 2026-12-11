"""M3 evidence (A2/T7, C5): P-101 criticality survives real process restarts and a change supersedes the old value.

Three SEPARATE Python processes on one temporary SQLite file (no in-process restart is simulated):
  1. store P-101 criticality "Critical", then the process ends;
  2. a new process recalls "Critical", then updates the fact to "Standby";
  3. another new process recalls "Standby" (not "Critical") and finds the "Critical" version superseded.
Offline; no model or provider is involved."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import pg_helpers as pg  # noqa: E402  (skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed")

ROOT = Path(__file__).resolve().parents[2]
USER = "test-user-a"
STORE_TEXT = "Pump P-101 criticality is Critical. Please remember that."
UPDATE_TEXT = "Update: pump P-101 criticality is now Standby, not Critical. Please remember the change."
QUESTION = "What is the criticality of pump P-101?"


def run_process(code: str, db: Path) -> dict:
    """Run `code` in a NEW Python process on `db`; it prints one JSON object (including its process id)."""
    prelude = textwrap.dedent(f"""
        import dataclasses, json, os
        from pathlib import Path
        from capstone.memory.long_term import MemoryManager
        from capstone.memory.seed import load_registry
        from capstone.memory.store import MemoryStore, load_memory_config
        config = dataclasses.replace(load_memory_config(), database_path=Path({str(db)!r}),
                                     audit_log_path=Path({str(db.parent / "memory_audit.jsonl")!r}))
        store = MemoryStore.from_config(config)
        manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir))
        def criticality_rows():
            return [dict(r) for r in store.conn.execute(
                "SELECT memory_id, content, status, version, supersedes_id, session_id FROM memory_records "
                "WHERE owner_user_id = ? AND attribute = 'criticality' AND subject_id = 'P-101' ORDER BY version",
                ({USER!r},))]
    """)
    done = subprocess.run([sys.executable, "-c", prelude + textwrap.dedent(code)], cwd=ROOT, capture_output=True,
                          text=True, timeout=180)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.fixture
def db(tmp_path):
    return tmp_path / "memory.sqlite3"


def test_p101_criticality_is_recalled_and_superseded_across_three_processes(db):
    first = run_process(f"""
        ctx = manager.sessions.create({USER!r})
        manager.sessions.append(ctx, {{"role": "user", "content": {STORE_TEXT!r}}})
        result = manager.remember_fact(ctx, "P-101", "criticality", "Critical",
                                       user_messages=manager.sessions.user_messages(ctx), turn=manager.new_turn())
        print(json.dumps({{"pid": os.getpid(), "session": ctx.session_id, "status": result.status,
                          "rows": criticality_rows()}}))
        store.close()
    """, db)
    assert first["status"] == "stored"
    assert [(r["content"], r["status"], r["version"]) for r in first["rows"]] == [("P-101 criticality: Critical", "active", 1)]

    second = run_process(f"""
        ctx = manager.sessions.create({USER!r})
        recalled = manager.recall(ctx, {QUESTION!r}).text
        manager.sessions.append(ctx, {{"role": "user", "content": {UPDATE_TEXT!r}}})
        result = manager.remember_fact(ctx, "P-101", "criticality", "Standby",
                                       user_messages=manager.sessions.user_messages(ctx), turn=manager.new_turn())
        print(json.dumps({{"pid": os.getpid(), "session": ctx.session_id, "recalled": recalled,
                          "status": result.status, "rows": criticality_rows()}}))
        store.close()
    """, db)
    assert "P-101 criticality: Critical" in second["recalled"]  # recalled from disk in a new process
    assert "Standby" not in second["recalled"]
    assert second["status"] == "superseded"  # the write replaced the active "Critical" version
    assert [(r["content"], r["status"], r["version"]) for r in second["rows"]] == [
        ("P-101 criticality: Critical", "superseded", 1), ("P-101 criticality: Standby", "active", 2)]

    third = run_process(f"""
        ctx = manager.sessions.create({USER!r})
        recalled = manager.recall(ctx, {QUESTION!r}).text
        changes = [dict(r) for r in store.conn.execute(
            "SELECT memory_id, action, reason, session_id FROM memory_changes WHERE namespace = 'user' "
            "AND action = 'supersede'")]
        print(json.dumps({{"pid": os.getpid(), "session": ctx.session_id, "recalled": recalled,
                          "rows": criticality_rows(), "changes": changes}}))
        store.close()
    """, db)
    assert "P-101 criticality: Standby" in third["recalled"]
    assert "Critical" not in third["recalled"]  # the superseded value is not recalled
    old, new = third["rows"]
    assert (old["status"], new["status"]) == ("superseded", "active")
    assert new["supersedes_id"] == old["memory_id"] and new["version"] == 2
    assert old["session_id"] == first["session"] and new["session_id"] == second["session"]
    assert third["changes"] == [{"memory_id": old["memory_id"], "action": "supersede", "reason": "changed_value",
                                 "session_id": second["session"]}]

    # Each step ran in its own child process (one subprocess.run per step, never this test process) with its own
    # session: real restarts, not a simulation. Child PIDs are not compared with each other: Windows may reuse the
    # PID of a process that has already exited, but never the PID of this still-running test process.
    assert all(step["pid"] != os.getpid() for step in (first, second, third))
    assert len({first["session"], second["session"], third["session"]}) == 3
