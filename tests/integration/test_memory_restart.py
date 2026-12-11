"""M3 Phase 4a, rubric C5: memory survives a full process restart (separate Python processes on one SQLite
file), stays isolated per user, and the admin script works end to end. Offline; temporary files only."""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed")

ROOT = Path(__file__).resolve().parents[2]


def run_python(code: str, db: Path) -> dict:
    """Run `code` in a NEW Python process; it prints one JSON object."""
    prelude = textwrap.dedent(f"""
        import dataclasses, json
        from pathlib import Path
        from capstone.memory.long_term import MemoryManager
        from capstone.memory.seed import load_registry
        from capstone.memory.store import MemoryStore, load_memory_config
        config = dataclasses.replace(load_memory_config(), database_path=Path({str(db)!r}))
        store = MemoryStore.from_config(config)
        manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir))
    """)
    done = subprocess.run([sys.executable, "-c", prelude + textwrap.dedent(code)], cwd=ROOT, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def admin(*args: str, db: Path, audit: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "scripts/memory_admin.py", "--db", str(db), "--audit", str(audit), *args],
                          cwd=ROOT, capture_output=True, text=True, timeout=120)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "memory.sqlite3"


def test_memory_and_working_memory_survive_a_process_restart(db):
    first = run_python("""
        ctx = manager.sessions.create("user-a")
        for text in ["Pump P-101 is a critical asset.", "Bearing replaced on P-101 under a work order today."]:
            manager.sessions.append(ctx, {"role": "user", "content": text})
        manager.sessions.append(ctx, {"role": "assistant", "content": "Noted.", "provider_specific_fields": {"sig": "abc"}})
        msgs = manager.sessions.user_messages(ctx)
        turn = manager.new_turn()
        a = manager.remember_fact(ctx, "P-101", "criticality", "critical asset", user_messages=msgs, turn=turn)
        b = manager.record_event(ctx, "P-101", "part_replaced", "Bearing replaced under a work order",
                                 user_messages=msgs, turn=turn)
        manager.update_session_digest(ctx, subjects=["P-101"], tools=[], first_question=msgs[0])
        print(json.dumps({"session": ctx.session_id, "fact": a.status, "event": b.status}))
    """, db)
    assert (first["fact"], first["event"]) == ("stored", "stored")

    second = run_python(f"""
        resumed = manager.sessions.resume("user-a", {first['session']!r})
        history = manager.sessions.load(resumed)
        new = manager.sessions.create("user-a")
        recall = manager.recall(new, "What do you know about P-101? What did we do last time?")
        print(json.dumps({{"messages": len(history), "provider": history[-1].get("provider_specific_fields"),
                          "text": recall.text}}))
    """, db)
    assert second["messages"] == 3 and second["provider"] == {"sig": "abc"}
    assert "P-101 criticality: critical asset" in second["text"]
    assert "Bearing replaced under a work order" in second["text"]
    assert "[last session]" in second["text"]


def test_another_user_in_a_new_process_sees_nothing(db):
    first = run_python("""
        ctx = manager.sessions.create("user-a")
        manager.sessions.append(ctx, {"role": "user", "content": "Pump P-101 is a critical asset."})
        manager.remember_fact(ctx, "P-101", "criticality", "critical asset",
                              user_messages=manager.sessions.user_messages(ctx), turn=None)
        print(json.dumps({"session": ctx.session_id}))
    """, db)
    other = run_python(f"""
        from capstone.memory.session import SessionError
        ctx = manager.sessions.create("user-b")
        recall = manager.recall(ctx, "What do you know about P-101? What did I ask about last time?")
        try:
            manager.sessions.resume("user-b", {first['session']!r})
            refused = False
        except SessionError as error:
            refused = error.kind
        print(json.dumps({{"text": recall.text, "records": len(manager.records(ctx)), "refused": refused}}))
    """, db)
    assert other == {"text": "", "records": 0, "refused": "not_owner"}


def test_admin_script_end_to_end(tmp_path, db):
    audit = tmp_path / "memory_audit.jsonl"
    assert admin("init", db=db, audit=audit).returncode == 0
    seeded = admin("seed", db=db, audit=audit)
    assert seeded.returncode == 0 and json.loads(seeded.stdout)["created"] == 429
    again = json.loads(admin("seed", db=db, audit=audit).stdout)
    assert (again["created"], again["unchanged"]) == (0, 429)

    run_python("""
        ctx = manager.sessions.create("user-a")
        manager.sessions.append(ctx, {"role": "user", "content": "Pump P-101 is a critical asset."})
        manager.remember_fact(ctx, "P-101", "criticality", "critical asset",
                              user_messages=manager.sessions.user_messages(ctx), turn=None)
        print(json.dumps({}))
    """, db)
    inspect = json.loads(admin("inspect", db=db, audit=audit).stdout)
    assert inspect["users"] == 1 and "critical asset" not in json.dumps(inspect)

    preview = admin("delete-user", "user-a", db=db, audit=audit)
    assert "would delete 1 memory records" in preview.stdout
    deleted = json.loads(admin("delete-user", "user-a", "--yes", db=db, audit=audit).stdout)
    assert deleted == {"records": 1, "sessions": 1, "messages": 1, "users": 1}
    assert json.loads(admin("purge", "--dry-run", db=db, audit=audit).stdout)["expired_memories_deleted"] == 0
    assert admin("delete-user", "Bad User!", db=db, audit=audit).returncode == 2

    log = audit.read_text(encoding="utf-8")
    actions = [json.loads(line)["action"] for line in log.splitlines()]
    assert "memory_seed" in actions and "memory_delete_user" in actions and "memory_purge" in actions
    assert "critical asset" not in log and "user-a" not in log


def test_admin_script_never_creates_the_runtime_database_when_given_db(tmp_path, db):
    runtime_db = ROOT / "runtime" / "memory" / "plantguard_memory.sqlite3"
    existed = runtime_db.exists()
    admin("init", db=db, audit=tmp_path / "a.jsonl")
    assert runtime_db.exists() == existed
