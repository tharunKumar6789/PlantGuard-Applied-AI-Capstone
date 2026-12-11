"""Regression tests for the Phase 4c fixes (offline; temporary databases only).

T5: memory-only word forms, named unsupported words, no misleading example in the tool description.
T5 evidence: proposed memory arguments recorded (redacted) in test transcripts.
T6: a user procedure saved for isolation is recalled for maintenance and repair requests; official LOTO first.
T7: a fact created or updated in a turn cannot be forgotten in the same turn.
A4: secure_delete on every connection; compaction removes deleted text from the database files; plant data intact."""

import importlib.util
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from test_maintenance_agent import ScriptedModel, reply_calls, reply_text

from capstone.agents.maintenance_agent import AgentStep
from capstone.llm.grounding import Evidence, check_free_text
from capstone.memory.long_term import TASK_IMPLIES, matching_tasks
from capstone.memory.policy import TurnWrites, WriteRejected, lemma, require_grounded, select_quote, unsupported_words
from capstone.memory.seed import seed_plant
from capstone.memory.store import MemoryStore
from capstone.memory.tools import MEMORY_TOOL_SCHEMAS, memory_observation
from capstone.schemas.memory import SubjectKind, TaskType, WriteResult
from memory_helpers import ROOT, make_manager
from test_memory_agent import memory_agent
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

TODAY = date(2026, 8, 1)
T5A = "Please always mention the machine's criticality class when you give a downtime cost. Remember that preference."
MARKER = "quokkamarker"  # a word that exists nowhere else, to look for in the raw database bytes


@pytest.fixture
def env(tmp_path):
    manager, store, clock, audit = make_manager(tmp_path)
    yield manager, store, clock, audit
    store.close()


def grounded(value, messages=(T5A,), subject=None, kind=None):
    try:
        require_grounded(list(messages), TODAY, subject=subject, kind=kind, texts=[value])
        select_quote(list(messages), TODAY, subject=subject, kind=kind, texts=[value])
        return None
    except WriteRejected as error:
        return error


# --- T5: word forms (memory only) and named unsupported words --------------------------------------


@pytest.mark.parametrize("value", [
    "always mention the machine's criticality class when you give a downtime cost",  # verbatim
    "always mention the machine's criticality class when giving a downtime cost",  # give -> giving (T5 cause 1)
    "mentioned the criticality class when the user gave a downtime cost",  # mention -> mentioned, give -> gave
    "mention criticality class for downtime costs",
])
def test_inflections_of_the_users_words_are_accepted(value):
    assert grounded(value) is None


@pytest.mark.parametrize("value, unsupported", [
    ("always include the criticality class with downtime costs", ["include"]),
    ("state the machine's criticality class with every downtime cost", ["state", "every"]),
    ("show criticality class when providing downtime cost", ["show", "providing"]),
    ("criticality class A for downtime cost", ["A"]),  # short codes stay strict
])
def test_unrelated_words_are_still_rejected_and_named(value, unsupported):
    error = grounded(value)
    assert error is not None and error.reason == "not_grounded"
    for word in unsupported:
        assert word in error.detail
    assert error.detail.startswith("words not stated by the user: ")


def test_provide_providing_and_m2_grounding_unchanged():
    messages = ["Please provide the downtime cost for P-101."]
    assert grounded("providing the downtime cost", messages) is None
    assert lemma("giving") == lemma("give") == lemma("gave") and lemma("providing") == lemma("provide")
    assert lemma("include") != lemma("give")
    # M2 free-text grounding (plant tools) is unchanged: it still rejects "giving" for "give"
    assert check_free_text("giving", Evidence("when you give a cost", TODAY)) is not None


def test_subjects_stay_exact():
    error = grounded("always mention the criticality class", subject="COSTS", kind=SubjectKind.USER_NAMED)
    assert error is not None and error.reason == "not_grounded" and "exact words" in error.detail
    assert grounded("always mention the criticality class", subject="DOWNTIME COST", kind=SubjectKind.USER_NAMED) is None
    assert unsupported_words("giving include", T5A) == ["include"]


def test_tool_descriptions_have_no_misleading_example_and_explain_updates_and_task_types():
    text = json.dumps([s.parameters_schema() for s in MEMORY_TOOL_SCHEMAS]) + " ".join(s.description for s in MEMORY_TOOL_SCHEMAS)
    assert "COSTS" not in text
    by_name = {s.name: s for s in MEMORY_TOOL_SCHEMAS}
    assert "replaces the old value automatically" in by_name["remember_fact"].description
    assert "Not for updates" in by_name["forget_fact"].description
    task = by_name["save_procedure"].arguments.model_fields["task_type"].description
    assert "before any pump maintenance' -> maintenance" in task
    subject = by_name["remember_fact"].arguments.model_fields["subject"].description
    assert "exactly as written" in subject and "same singular or plural" in subject


def test_observation_details_only_for_explained_reasons():
    explained = json.loads(memory_observation("remember_fact", WriteResult(
        status="rejected", reason="not_grounded", detail="words not stated by the user: giving")))
    assert explained["memory_tool_result"]["detail"] == "words not stated by the user: giving"
    hidden = json.loads(memory_observation("remember_fact", WriteResult(
        status="rejected", reason="pii", detail="value contains personal data (email)")))
    assert "detail" not in hidden["memory_tool_result"]


@pg.requires("runtime_seed")
def test_t5_preference_with_giving_is_stored_through_the_agent(env):
    manager, *_ = env
    call = {"subject": "downtime cost", "attribute": "preference",
            "value": "always mention the machine's criticality class when giving a downtime cost"}
    model = ScriptedModel(reply_calls(("remember_fact", call)), reply_text("Noted."))
    agent, _ = memory_agent(model, manager)
    agent.reply(T5A)
    result = json.loads(next(m for m in agent.messages if m.get("role") == "tool")["content"])["memory_tool_result"]
    assert result["status"] == "stored"
    preference = [r for r in manager.records(agent.memory.context) if r.attribute == "preference"]
    assert len(preference) == 1 and preference[0].user_quote.startswith("Please always mention")


# --- T6: isolation procedures before maintenance and repair -----------------------------------------


def test_task_implication_is_narrow():
    assert TASK_IMPLIES == {TaskType.MAINTENANCE: {TaskType.ISOLATION}, TaskType.REPAIR: {TaskType.ISOLATION}}
    assert matching_tasks({TaskType.MAINTENANCE}) == {"maintenance", "isolation"}
    assert matching_tasks({TaskType.INSPECTION}) == {"inspection"}


@pytest.mark.parametrize("question, recalled", [
    ("I'm about to start maintenance on pump P-101. What do I do first?", True),
    ("We need to repair the pump today.", True),
    ("I'm going to inspect the pump.", False),
])
@pg.requires("runtime_seed")
def test_isolation_note_recalled_for_maintenance_and_repair_after_the_official_procedure(env, question, recalled):
    manager, store, *_ = env
    seed_plant(store, ROOT / "runtime" / "mock_api", ROOT / "data/plantguard/corpus/markdown/lockout-tagout.md")
    ctx = manager.sessions.create("user-a")
    text = ("Lockout/tagout steps before any pump maintenance: first notify the supervisor, then apply lockout/tagout, "
            "then verify zero energy.")
    manager.sessions.append(ctx, {"role": "user", "content": text})
    saved = manager.save_procedure(ctx, "Lockout/tagout steps before any pump maintenance", "isolation", "pump",
                                   ["notify the supervisor", "apply lockout/tagout", "verify zero energy"],
                                   user_messages=manager.sessions.user_messages(ctx), turn=None, confirmed=True)
    assert saved.status == "stored"  # the procedure safety checks are unchanged (still grounded, confirmed)
    procedures = [i for i in manager.recall(ctx, question).items if i.group == "procedure"]
    user_notes = [i for i in procedures if i.namespace == "user"]
    assert bool(user_notes) is recalled
    if procedures:
        assert procedures[0].namespace == "plant"  # official LOTO always first


# --- T7: no forget of a fact written in the same turn -------------------------------------------------


@pg.requires("runtime_seed")
def test_forget_in_the_same_turn_as_an_update_is_refused(env):
    manager, *_ = env
    ctx = manager.sessions.create("user-a")
    msgs = ["Pump P-101 is a critical asset.", "Update: pump P-101 is now a standby asset, not a critical one."]
    manager.remember_fact(ctx, "P-101", "criticality", "critical asset", user_messages=msgs[:1], turn=manager.new_turn())
    turn = manager.new_turn()
    assert manager.remember_fact(ctx, "P-101", "criticality", "standby asset", user_messages=msgs,
                                 turn=turn).status == "superseded"
    assert turn.written == {("P-101", "criticality")}
    refused = manager.forget_fact(ctx, "P-101", "criticality", user_messages=msgs, turn=turn, confirmed=True)
    assert (refused.status, refused.reason) == ("rejected", "updated_this_turn")
    active = [r for r in manager.records(ctx) if r.attribute == "criticality"]
    assert len(active) == 1 and "standby" in active[0].content  # the new fact stays active
    later = manager.forget_fact(ctx, "P-101", "criticality", user_messages=msgs + ["Please forget P-101 criticality."],
                                turn=manager.new_turn(), confirmed=True)
    assert later.status == "deleted"  # an explicit forget in a later turn still works


@pg.requires("runtime_seed")
def test_agent_never_asks_to_forget_a_fact_it_just_updated(env):
    manager, *_ = env
    update = {"subject": "P-101", "attribute": "criticality", "value": "standby asset"}
    model = ScriptedModel(reply_calls(("remember_fact", {**update, "value": "critical asset"})), reply_text("Noted."),
                          reply_calls(("remember_fact", update)),
                          reply_calls(("forget_fact", {"subject": "P-101", "attribute": "criticality"})),
                          reply_text("Updated: P-101 is now a standby asset."))
    agent, _ = memory_agent(model, manager)
    agent.reply("Pump P-101 is a critical asset.")
    reply = agent.reply("Update: pump P-101 is now a standby asset, not a critical one.")
    assert reply.kind == "answer" and agent._pending_memory is None  # no "Shall I delete it?"
    forget = json.loads([m for m in agent.messages if m.get("role") == "tool"][-1]["content"])["memory_tool_result"]
    assert (forget["tool"], forget["reason"]) == ("forget_fact", "updated_this_turn")
    active = [r for r in manager.records(agent.memory.context) if r.attribute == "criticality"]
    assert len(active) == 1 and "standby" in active[0].content


def test_turn_writes_tracks_only_accepted_facts():
    turn = TurnWrites(3)
    assert turn.written == set()


# --- A4: physical deletion -----------------------------------------------------------------------------


def raw_bytes(db: Path) -> bytes:
    return b"".join(Path(str(db) + suffix).read_bytes() for suffix in ("", "-wal", "-shm")
                    if Path(str(db) + suffix).exists())


def test_secure_delete_is_on_for_every_store_connection(tmp_path):
    with MemoryStore(tmp_path / "m.sqlite3") as store:
        assert store.conn.execute("PRAGMA secure_delete").fetchone()[0] == 1


def write_marker_user(manager, user="user-a"):
    ctx = manager.sessions.create(user)
    text = f"Pump P-101 note: {MARKER} seal noise."
    manager.sessions.append(ctx, {"role": "user", "content": text})
    assert manager.remember_fact(ctx, "P-101", "note", f"{MARKER} seal noise",
                                 user_messages=[text], turn=None).status == "stored"
    return ctx


@pg.requires("runtime_seed")
def test_delete_user_and_compact_leave_no_deleted_text_in_the_files(tmp_path):
    manager, store, *_ = make_manager(tmp_path)
    seed_plant(store, ROOT / "runtime" / "mock_api", ROOT / "data/plantguard/corpus/markdown/lockout-tagout.md")
    write_marker_user(manager)
    db = store.path
    store.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert MARKER.encode() in raw_bytes(db) and b"user-a" in raw_bytes(db)  # present before deletion
    manager.delete_user("user-a")
    result = store.compact()
    assert result["free_pages_after"] == 0
    data = raw_bytes(db)
    assert MARKER.encode() not in data and b"user-a" not in data
    assert store.conn.execute("SELECT count(*) FROM memory_records WHERE namespace = 'plant' AND status = 'active'"
                              ).fetchone()[0] == 429
    store.conn.execute("INSERT INTO memory_fts(memory_fts) VALUES ('integrity-check')")
    store.close()


@pg.requires("runtime_seed")
def test_purge_then_compact_removes_superseded_text(tmp_path):
    manager, store, clock, _ = make_manager(tmp_path)
    ctx = manager.sessions.create("user-a")
    msgs = [f"Pump P-101 note: {MARKER} seal noise.", "Now pump P-101 note: bearing noise."]
    manager.remember_fact(ctx, "P-101", "note", f"{MARKER} seal noise", user_messages=msgs[:1], turn=None)
    manager.remember_fact(ctx, "P-101", "note", "bearing noise", user_messages=msgs, turn=None)
    clock.advance(days=91)
    manager.purge()
    store.compact()
    assert MARKER.encode() not in raw_bytes(store.path)
    store.close()


@pg.requires("runtime_seed")
def test_admin_delete_user_compacts_and_audits_without_text(tmp_path):
    manager, store, *_ = make_manager(tmp_path)
    write_marker_user(manager)
    db = store.path
    store.close()
    audit = tmp_path / "admin_audit.jsonl"
    done = subprocess.run([sys.executable, "scripts/memory_admin.py", "--db", str(db), "--audit", str(audit),
                           "delete-user", "user-a", "--yes"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"records": 1, "sessions": 1, "messages": 1, "users": 1}  # format unchanged
    assert MARKER.encode() not in raw_bytes(db) and b"user-a" not in raw_bytes(db)
    log = audit.read_text(encoding="utf-8")
    assert "memory_compact" in log and MARKER not in log and "user-a" not in log
    compact = subprocess.run([sys.executable, "scripts/memory_admin.py", "--db", str(db), "--audit", str(audit),
                              "compact"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert compact.returncode == 0 and json.loads(compact.stdout)["free_pages_after"] == 0


def test_compact_refuses_inside_a_transaction(tmp_path):
    with MemoryStore(tmp_path / "m.sqlite3") as store:
        with pytest.raises(Exception, match="inside a transaction"):
            with store.transaction():
                store.compact()


# --- T5 evidence: proposed memory arguments in test transcripts -------------------------------------


def load_runner():
    spec = importlib.util.spec_from_file_location("run_memory_test", ROOT / "scripts" / "run_memory_test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_transcript_records_redacted_memory_arguments_only():
    runner = load_runner()
    secret = "AIza" + "Z" * 35
    steps = [AgentStep("rejected", "remember_fact", {"subject": "P-101", "attribute": "note",
                                                     "value": f"key {secret} at C:\\Users\\ops\\x.txt"},
                       ok=False, detail="memory rejected: not_grounded"),
             AgentStep("executed", "get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-02"}, ok=True)]
    rows = runner.transcript_steps(steps)
    assert rows[0]["arguments"]["subject"] == "P-101" and rows[0]["arguments"]["attribute"] == "note"
    assert secret not in json.dumps(rows) and "Users" not in json.dumps(rows)
    assert "arguments" not in rows[1]  # plant-tool arguments are not recorded


def test_leak_check_flags_secrets_paths_and_emails(tmp_path, monkeypatch):
    runner = load_runner()
    monkeypatch.setenv("FAKE_SERVICE_KEY", "s3cr3t-value-123")
    (tmp_path / "clean.json").write_text('{"ok": true}', encoding="utf-8")
    (tmp_path / "secret.json").write_text('{"v": "s3cr3t-value-123"}', encoding="utf-8")
    (tmp_path / "path.md").write_text("see C:\\Users\\ops", encoding="utf-8")
    (tmp_path / "mail.jsonl").write_text('{"to": "ops.lead@example.com"}', encoding="utf-8")
    assert sorted(runner.leaks(tmp_path)) == ["mail.jsonl", "path.md", "secret.json"]
