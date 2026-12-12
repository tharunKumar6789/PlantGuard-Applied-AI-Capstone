"""M3 evidence helpers in scripts/run_memory_test.py: the synthetic memory-store export and the Markdown rendering
of transcript.jsonl. Offline; temporary databases only; no model call."""

import hashlib
import importlib.util
import json
import re
import shutil
import sqlite3
import types

import pg_helpers as pg  # noqa: E402  (skip, not error, without the private data package)
from memory_helpers import ROOT, make_manager

pytestmark = pg.requires("runtime_seed")

SCRIPT = ROOT / "scripts" / "run_memory_test.py"
FAKE_KEY = "AIza" + "Q" * 35
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def load_runner():
    spec = importlib.util.spec_from_file_location("run_memory_test_export", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_store(tmp_path):
    """User A: a fact, then a changed value (supersession), a 3-step note and a digest; user B: a digest only;
    an unrelated user that must never be exported."""
    manager, store, clock, _ = make_manager(tmp_path)
    a1 = manager.sessions.create("test-user-a")
    manager.sessions.append(a1, {"role": "user", "content": "Pump P-101 is a critical asset. Please remember that."})
    manager.remember_fact(a1, "P-101", "criticality", "critical asset",
                          user_messages=manager.sessions.user_messages(a1), turn=manager.new_turn())
    manager.sessions.append(a1, {"role": "user", "content": "Before pump maintenance: first notify the supervisor, "
                                                            "then apply lockout/tagout, then verify zero energy."})
    manager.save_procedure(a1, "Before pump maintenance", "maintenance", "pump",
                           ["notify the supervisor", "apply lockout/tagout", "verify zero energy"],
                           user_messages=manager.sessions.user_messages(a1), turn=manager.new_turn(), confirmed=True)
    manager.update_session_digest(a1, subjects=["P-101"], tools=["remember_fact"],
                                  first_question="Pump P-101 is a critical asset.")
    clock.advance(days=1)
    a2 = manager.sessions.create("test-user-a")
    manager.sessions.append(a2, {"role": "user", "content": "Update: pump P-101 is now a standby asset."})
    manager.remember_fact(a2, "P-101", "criticality", "standby asset",
                          user_messages=manager.sessions.user_messages(a2), turn=manager.new_turn())
    b1 = manager.sessions.create("test-user-b")
    manager.update_session_digest(b1, subjects=["P-101"], tools=[], first_question="What do you know about P-101?")
    other = manager.sessions.create("someone-else")
    manager.sessions.append(other, {"role": "user", "content": "Chiller CH-9 is in bay 4. Please remember that."})
    manager.remember_fact(other, "CH-9", "location", "bay 4", user_messages=manager.sessions.user_messages(other),
                          turn=manager.new_turn())
    store.close()
    state = {"sessions": {"P1": a1.session_id, "P2": a2.session_id, "P4": b1.session_id},
             "isolation_probe": "not_owner"}
    return tmp_path / "memory.sqlite3", state


def test_export_labels_records_and_shows_supersession_and_isolation(tmp_path):
    runner = load_runner()
    db, state = build_store(tmp_path)
    export = runner.export_store(db, state)
    text = json.dumps(export)

    assert export["users"] == ["test-user-a", "test-user-b"]
    assert export["sessions"] == {"P1": "test-user-a", "P2": "test-user-a", "P4": "test-user-b"}
    assert "someone-else" not in text and "CH-9" not in text  # only the scripted test users are exported
    assert not UUID.search(text) and not TIMESTAMP.search(text)  # no memory/session IDs, no timestamps
    labels = [r["label"] for r in export["records"]]
    assert labels == [f"M{i:02d}" for i in range(1, len(labels) + 1)]

    facts = [r for r in export["records"] if r["attribute"] == "criticality"]
    assert [(r["content"], r["status"], r["version"], r["session"]) for r in facts] == [
        ("P-101 criticality: critical asset", "superseded", 1, "P1"),
        ("P-101 criticality: standby asset", "active", 2, "P2")]
    assert facts[1]["supersedes"] == facts[0]["label"]
    assert facts[0]["user_quote"] == "Pump P-101 is a critical asset."
    (pair,) = export["supersessions"]
    assert (pair["old"]["label"], pair["new"]["label"], pair["logged_reasons"]) == (
        facts[0]["label"], facts[1]["label"], ["changed_value"])
    assert any(c["action"] == "supersede" and c["memory"] == facts[0]["label"] and c["session"] == "P2"
               for c in export["change_log"])
    assert {c["owner"] for c in export["change_log"]} == {"test-user-a", "test-user-b"}

    (procedure,) = export["procedures"]
    assert [s["title"] for s in procedure["steps"]] == ["notify the supervisor", "apply lockout/tagout",
                                                       "verify zero energy"]
    assert procedure["owner"] == "test-user-a" and procedure["namespace"] == "user"

    digests = [r for r in export["records"] if r["attribute"] == "session_digest"]
    assert digests and all(r["occurred_at"] == "<session-date>" and "Session <session-date>:" in r["content"]
                           for r in digests)

    iso = export["isolation"]
    assert iso["records_by_owner"]["test-user-b"] == {"active": 1}
    assert iso["sessions_by_owner"] == {"test-user-a": ["P1", "P2"], "test-user-b": ["P4"]}
    assert iso["records_written_in_another_users_session"] == 0
    assert iso["user_b_resume_of_user_a_session"] == "not_owner"


def test_export_is_deterministic_across_separate_databases(tmp_path):
    runner = load_runner()
    first = runner.export_store(*build_store(tmp_path / "one"))
    second = runner.export_store(*build_store(tmp_path / "two"))
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def entry(process, turn, test, user_text, reply_text, **extra):
    return {"process": process, "user": "test-user-a", "turn": turn, "test": test, "user_text": user_text,
            "reply_kind": "answer", "reply_text": reply_text, "steps": [], "requests": 1, "answered_requests": 1,
            "provider_errors": [], "memory_context": None, "max_estimated_tokens": 10, "active_counts": {}, **extra}


def test_markdown_transcript_has_a_section_per_test_and_copies_the_jsonl_verbatim():
    runner = load_runner()
    entries = [entry("P1", 1, "T1", "Pump P-101 is a critical asset.", "I'll remember: P-101 is a critical asset.",
                     steps=[{"kind": "executed", "tool": "remember_fact", "ok": True, "detail": "memory stored",
                             "arguments": {"subject": "P-101"}}],
                     memory_context="Remembered context:\n- ```odd``` [your fact] P-101"),
               entry("P3", 1, "T7", "Is pump P-101 a critical asset?", "No. P-101 is now a standby asset."),
               {"process": "P5", "user": "test-user-a", "turn": 2, "test": "T9", "user_text": "filler",
                "skipped": "request cap 1 reached"}]
    results = {"T1": {"result": "PASS", "checks": {"fact_stored": True}, "model_dependent_checks": [],
                      "wording": "official"},
               "T7": {"result": "FAIL", "checks": {"reply_uses_latest": False},
                      "model_dependent_checks": ["reply_uses_latest"], "wording": "functional: x"}}
    manifest = {"run_id": "R", "mode": "fake", "model": "offline-fake", "requests": 2, "stopped": None}
    md = runner.render_transcript_markdown(entries, manifest, results)

    headings = re.findall(r"^## (T\d): ", md, flags=re.MULTILINE)
    assert headings == [f"T{i}" for i in range(1, 10)]
    assert "## T7: FAIL" in md and "| reply_uses_latest | FAIL | yes |" in md and "## T2: not run" in md
    for e in entries:
        assert e["user_text"] in md and e.get("reply_text", "") in md
    assert "### T1 - P1 turn 1 (test-user-a)" in md and "Skipped: request cap 1 reached" in md
    assert "````text\nRemembered context:\n- ```odd``` [your fact] P-101\n````" in md  # fence longer than content
    assert '`remember_fact` ok=True: memory stored; arguments `{"subject": "P-101"}`' in md


def test_export_redacts_records_procedures_and_supersessions(tmp_path):
    runner = load_runner()
    db, state = build_store(tmp_path)
    with sqlite3.connect(db) as conn:  # plant secret-like text in stored fields (temporary database only)
        conn.execute("UPDATE memory_records SET content = content || ' key ' || ?, user_quote = user_quote || ' ' || ? "
                     "WHERE attribute = 'criticality' AND version = 1", (FAKE_KEY, FAKE_KEY))
        conn.execute("UPDATE memory_records SET data_json = json_set(data_json, '$.name', "
                     "json_extract(data_json, '$.name') || ' see C:/Users/someone/notes.txt') WHERE kind = 'procedural'")
    export = runner.export_store(db, state)
    text = json.dumps(export)
    assert FAKE_KEY not in text and "C:/Users" not in text
    old = next(r for r in export["records"] if r["attribute"] == "criticality" and r["version"] == 1)
    assert "[REDACTED]" in old["content"] and "[REDACTED]" in old["user_quote"]
    assert "[REDACTED]" in export["supersessions"][0]["old"]["content"]
    assert export["procedures"][0]["name"] == "Before pump maintenance see [PATH]"
    assert next(r for r in export["records"] if r["kind"] == "procedural")["data"]["name"].endswith("see [PATH]")
    assert [s["title"] for s in export["procedures"][0]["steps"]] == [  # clean text is unchanged
        "notify the supervisor", "apply lockout/tagout", "verify zero energy"]


def test_change_log_lists_only_this_runs_sessions_after_a_reset(tmp_path):
    """A previous run's rows stay in the append-only change log after delete_user (--reset-test-users); the export
    must list only changes made in the sessions of the current run."""
    runner = load_runner()
    manager, store, *_ = make_manager(tmp_path)
    earlier = manager.sessions.create("test-user-a")
    manager.sessions.append(earlier, {"role": "user", "content": "Pump P-101 is a critical asset. Please remember that."})
    manager.remember_fact(earlier, "P-101", "criticality", "critical asset",
                          user_messages=manager.sessions.user_messages(earlier), turn=manager.new_turn())
    manager.delete_user("test-user-a")
    store.close()
    db, state = build_store(tmp_path)  # the "current run" on the same database
    with sqlite3.connect(db) as conn:
        history = conn.execute("SELECT count(*) FROM memory_changes WHERE action = 'delete'").fetchone()[0]
    assert history == 1  # the earlier run's rows are still in the log (append-only is preserved)

    export = runner.export_store(db, state)
    assert {c["session"] for c in export["change_log"]} <= {"P1", "P2", "P4"}
    assert all(c["action"] != "delete" and c["memory"] != "deleted-or-other" for c in export["change_log"])
    fresh = runner.export_store(*build_store(tmp_path / "fresh"))
    assert export["change_log"] == fresh["change_log"]


def seed_sources_copy(tmp_path):
    """A private copy of the configured seed sources (the files the workers read), to modify safely."""
    from capstone.memory.seed import SEED_TABLES
    from capstone.memory.store import load_memory_config

    config = load_memory_config()
    folder = tmp_path / "mock_api"
    folder.mkdir()
    for table in SEED_TABLES:
        shutil.copyfile(config.mock_api_dir / f"{table}.json", folder / f"{table}.json")
    loto = tmp_path / config.loto_markdown.name
    shutil.copyfile(config.loto_markdown, loto)
    return types.SimpleNamespace(mock_api_dir=folder, loto_markdown=loto), SEED_TABLES


def db_with_fingerprint(tmp_path, value):
    manager, store, *_ = make_manager(tmp_path)
    store.set_meta("plant_seed_sha256", value)
    store.close()
    return tmp_path / "memory.sqlite3"


def test_fingerprint_record_is_ok_when_the_stored_value_matches_the_sources(tmp_path):
    from capstone.memory.seed import sources_sha256

    runner = load_runner()
    config, _ = seed_sources_copy(tmp_path)
    stored = sources_sha256(config.mock_api_dir, config.loto_markdown)
    record = runner.seed_fingerprint_record(db_with_fingerprint(tmp_path, stored), config, stored)
    assert (record["ok"], record["problems"], record["matches_seed_sources"], record["unchanged_after_run"]) == (
        True, [], True, True)
    assert record["plant_seed_sha256"] == record["recomputed_from_seed_sources"] == stored


def test_fingerprint_mismatch_with_the_seed_sources_is_an_evidence_failure(tmp_path):
    from capstone.memory.seed import sources_sha256

    runner = load_runner()
    config, _ = seed_sources_copy(tmp_path)
    stored = sources_sha256(config.mock_api_dir, config.loto_markdown)
    db = db_with_fingerprint(tmp_path, stored)
    config.loto_markdown.write_bytes(config.loto_markdown.read_bytes() + b"\nedited after seeding\n")
    record = runner.seed_fingerprint_record(db, config, stored)
    assert record["ok"] is False and record["matches_seed_sources"] is False and record["sources_readable"] is True
    assert record["recomputed_from_seed_sources"] not in (None, stored)
    assert record["problems"] == ["stored fingerprint does not match the configured seed sources"]


def test_missing_seed_source_is_reported_explicitly_without_paths(tmp_path):
    runner = load_runner()
    config, tables = seed_sources_copy(tmp_path)
    stored = hashlib.sha256(b"value stored by an earlier seed").hexdigest()
    db = db_with_fingerprint(tmp_path, stored)
    (config.mock_api_dir / f"{tables[0]}.json").unlink()
    record = runner.seed_fingerprint_record(db, config, stored)
    assert record["ok"] is False and record["sources_readable"] is False
    assert record["recomputed_from_seed_sources"] is None and record["matches_seed_sources"] is False
    (problem,) = record["problems"]
    assert problem == f"seed sources missing or unreadable (FileNotFoundError: {tables[0]}.json)"
    assert "/" not in problem and "\\" not in problem


def test_fingerprint_changed_during_the_run_is_an_evidence_failure(tmp_path):
    from capstone.memory.seed import sources_sha256

    runner = load_runner()
    config, _ = seed_sources_copy(tmp_path)
    now = sources_sha256(config.mock_api_dir, config.loto_markdown)
    before = hashlib.sha256(b"value read before the run").hexdigest()
    record = runner.seed_fingerprint_record(db_with_fingerprint(tmp_path, now), config, before)
    assert record["ok"] is False and record["unchanged_after_run"] is False
    assert "stored fingerprint changed during the run" in record["problems"]


def test_summary_shows_the_fingerprint_and_flags_failures(tmp_path):
    from capstone.memory.seed import sources_sha256

    runner = load_runner()
    config, tables = seed_sources_copy(tmp_path)
    stored = sources_sha256(config.mock_api_dir, config.loto_markdown)
    db = db_with_fingerprint(tmp_path, stored)
    manifest = {"run_id": "R", "mode": "fake", "model": "offline-fake", "requests": 33, "max_requests": 60,
                "cost_usd": 0.0, "budget_usd": 0.2, "stopped": None}
    results = {"_all": {"context_budget_held": True, "provider_errors": []}}
    good = runner.summary({**manifest, "seed_fingerprint": runner.seed_fingerprint_record(db, config, stored)}, results)
    assert f"`{stored}`" in good and "Matches the configured seed sources: yes" in good
    assert "EVIDENCE FAILURE" not in good
    (config.mock_api_dir / f"{tables[0]}.json").unlink()
    bad = runner.summary({**manifest, "seed_fingerprint": runner.seed_fingerprint_record(db, config, stored)}, results)
    assert "Seed sources readable: NO" in bad and "Matches the configured seed sources: NO" in bad
    assert "EVIDENCE FAILURE: seed fingerprint check failed: seed sources missing or unreadable" in bad


def test_markdown_states_which_processes_ran_when_a_run_stops_early():
    runner = load_runner()
    entries = [entry("P1", 1, "T1", "Pump P-101 is a critical asset.", "Noted."),
               {"process": "P2", "user": "test-user-a", "turn": 1, "test": "T4", "user_text": "What did we do last time?",
                "skipped": "request cap 1 reached"}]
    manifest = {"run_id": "R", "mode": "fake", "model": "offline-fake", "requests": 1,
                "stopped": "request cap 1 reached"}
    md = runner.render_transcript_markdown(entries, manifest, {})
    assert "Processes with answered turns: P1; each was started as a separate Python process." in md
    assert ("The run stopped early (request cap 1 reached). Skipped turns: 1. "
            "Processes with no transcript entries: P3, P4, P5, P5N, P5R, P6.") in md
    complete = runner.render_transcript_markdown(entries[:1], {**manifest, "stopped": None}, {})
    assert "stopped early" not in complete


def test_markdown_names_exactly_the_jsonl_fields_it_does_not_show():
    runner = load_runner()
    shown = {"requests", "answered_requests", "provider_errors", "memory_context", "max_estimated_tokens"}
    assert set(runner.request_summary([])) - shown == set(runner.JSONL_ONLY_FIELDS)
    md = runner.render_transcript_markdown([], {"run_id": "R", "mode": "fake", "model": "m", "requests": 0,
                                                "stopped": None}, {})
    assert "Not shown here, only in the JSONL: " + ", ".join(f"`{f}`" for f in runner.JSONL_ONLY_FIELDS) + "." in md
    assert "nothing is" not in md.lower()
