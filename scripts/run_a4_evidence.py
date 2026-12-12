"""M3 A4: offline evidence for user deletion, retention purge, compaction and privacy (no API calls).

Usage:
    python scripts/run_a4_evidence.py --out <empty or new folder>

Every scenario runs on a NEW temporary SQLite database (deleted afterwards) with synthetic users, synthetic marker
words and a fixed clock (2026-11-17T09:00:00Z plus fixed offsets); the configured runtime memory database is never
opened. The plant namespace is seeded from the configured read-only seed sources (memory config ``seed``). The script
writes, to ``--out``:

    manifest.json     validation kind, commit, code hashes, fixed clock, retention settings, per-scenario results
    delete_user.json  D1: before/after counts and content hashes per table and owner, raw-file marker checks, recall,
                      resume, change-log retention
    purge.json        P1: dry runs and purges at each retention boundary (exact second and one second later)
    compaction.json   C1: counts, content hashes, recall hashes, free pages and integrity, before and after two runs
    privacy.json      I1: PII rejection per write path, session-summary minimisation, raw IDs in logs, admin CLI
    SHA256SUMS.txt    checksums of the five JSON files

Evidence holds counts, booleans, SHA-256 hashes and labels ("user_a"), never memory text, user IDs, memory or session
IDs, emails or local paths; the written files are scanned for those before the checksums are written. Every check is
an assertion: the exit code is 0 only when every check passed and the scan is clean (1 otherwise; 2 on an error, with
no successful summary).

What this does NOT show (recorded in delete_user.json): the append-only change log keeps, for deleted records, the
memory ID, the session ID and a pseudonymous owner hash (``owner_ref``, an unsalted truncated SHA-256 of the user ID);
files outside the database (audit logs, test reports and transcripts, backups, copies) are not touched by deletion;
compaction removes deleted bytes from the database, WAL and SHM files only and is not device-level or forensic
erasure. ``scripts/memory_admin.py`` has no authentication or role check.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

ROOT = Path(__file__).resolve().parents[1]
VALIDATION_KIND = "offline_lifecycle_test"
START = datetime(2026, 11, 17, 9, 0, 0, tzinfo=UTC)
GAP = timedelta(hours=1)  # second write group of a user (supersessions, version 2, event, summaries)
SECOND = timedelta(seconds=1)
EVIDENCE_FILES = ("manifest.json", "delete_user.json", "purge.json", "compaction.json", "privacy.json")

# Synthetic users and marker words (never written to the evidence; the scan enforces it).
USERS = {"user_a": "a4-user-a", "user_b": "a4-user-b"}
MARKERS = {"user_a": "QUOKKAMARK", "user_b": "WOMBATMARK"}
LOCATION_BAY = {"user_a": "9", "user_b": "4"}
PII_EMAIL = "ravi.k@example.invalid"
PII_PHONE = "+91 98765 43210"
FORBIDDEN_IN_EVIDENCE = (*USERS.values(), *MARKERS.values(), "SYNTHMARK", "c1-user-", "i1-user", "cli-user", "ravi.k",
                         "98765", "seal noise", "critical asset")
RECALL_QUESTIONS = ("Tell me about P-101.", "Where is chiller CH-7?", "What did we do last time?",
                    "I am about to do maintenance on pump P-101.", "What is the condition of compressor K-55?")
CODE_FILES = ("src/capstone/memory/long_term.py", "src/capstone/memory/store.py", "src/capstone/memory/session.py",
              "src/capstone/memory/policy.py", "src/capstone/memory/digest.py", "scripts/memory_admin.py",
              "scripts/run_a4_evidence.py")


class FixedClock:
    """A clock that only moves when told to (no dependence on the system date)."""

    def __init__(self, start: datetime = START) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def set(self, moment: datetime) -> None:
        if moment < self.now:
            raise ValueError("the fixed clock never moves backwards")
        self.now = moment


class CheckFailed(AssertionError):
    pass


# --- helpers ------------------------------------------------------------------------------------------------------


def sha(value: Any) -> str:
    data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def result_of(checks: dict[str, bool]) -> dict[str, Any]:
    failed = [name for name, ok in checks.items() if ok is not True]
    return {"result": "PASS" if not failed else "FAIL", "checks": checks, "failed": failed}


@dataclasses.dataclass
class Env:
    manager: Any
    store: Any
    clock: FixedClock
    config: Any
    db: Path
    audit: Path

    def close(self) -> None:
        self.store.close()


def make_env(folder: Path, clock: FixedClock | None = None) -> Env:
    """A fresh temporary database with the plant namespace seeded from the read-only seed sources."""
    from capstone.guardrails.audit import JsonlAuditLog
    from capstone.memory.long_term import MemoryManager
    from capstone.memory.seed import load_registry, seed_plant
    from capstone.memory.store import MemoryStore, load_memory_config

    folder.mkdir(parents=True, exist_ok=True)
    clock = clock or FixedClock()
    base = load_memory_config(ROOT / "configs" / "memory.yaml", root=ROOT)
    db, audit = folder / "memory.sqlite3", folder / "memory_audit.jsonl"
    if db.resolve() == Path(base.database_path).resolve():
        raise RuntimeError("refusing to use the configured runtime memory database")
    config = dataclasses.replace(base, database_path=db, audit_log_path=audit)
    store = MemoryStore.from_config(config)
    seed_plant(store, config.mock_api_dir, config.loto_markdown, clock=clock)
    manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir), audit=JsonlAuditLog(audit),
                            clock=clock)
    return Env(manager, store, clock, config, db, audit)


def say(env: Env, ctx: Any, *texts: str) -> list[str]:
    for text in texts:
        env.manager.sessions.append(ctx, {"role": "user", "content": text})
    return env.manager.sessions.user_messages(ctx)


def expect(result: Any, status: str, what: str) -> Any:
    if result.status != status:
        raise CheckFailed(f"setup write '{what}' returned {result.status}/{result.reason}, expected {status}")
    return result


def populate(env: Env, label: str, user_id: str) -> dict[str, Any]:
    """Facts, an event, a procedure with a superseded version, a forgotten fact, two sessions and session summaries
    for one synthetic user. Group 1 is written at the current clock time, group 2 one hour later. Returns the memory
    and session IDs by role (kept in memory only, never written to evidence)."""
    m, clock = env.manager, env.clock
    marker, bay = MARKERS.get(label, "SYNTHMARK"), LOCATION_BAY.get(label, "7")
    t0 = clock.now
    ids: dict[str, Any] = {"t0": t0, "t1": t0 + GAP}
    s1 = m.sessions.create(user_id)
    proc_steps = ["notify the supervisor", "apply lockout/tagout", "verify zero energy"]
    msgs = say(env, s1, "Pump P-101 is a critical asset.", f"Pump P-101 note: {marker} seal noise.",
               f"Pump P-101 condition: {marker} rattle.", f"Chiller CH-7 is in bay {bay} near the {marker} door.",
               "Lockout steps before any pump maintenance: first notify the supervisor, then apply lockout/tagout, "
               "then verify zero energy.")
    ids["criticality_v1"] = expect(m.remember_fact(s1, "P-101", "criticality", "critical asset", user_messages=msgs,
                                                   turn=m.new_turn()), "stored", "criticality v1").memory_id
    ids["note"] = expect(m.remember_fact(s1, "P-101", "note", f"{marker} seal noise", user_messages=msgs,
                                         turn=m.new_turn()), "stored", "note").memory_id
    ids["forgotten"] = expect(m.remember_fact(s1, "P-101", "condition", f"{marker} rattle", user_messages=msgs,
                                              turn=m.new_turn()), "stored", "condition").memory_id
    ids["location"] = expect(m.remember_fact(s1, "CH-7", "location", f"bay {bay} near the {marker} door",
                                             user_messages=msgs, turn=m.new_turn()), "stored", "location").memory_id
    ids["procedure_v1"] = expect(m.save_procedure(s1, "Lockout steps before any pump maintenance", "maintenance",
                                                  "pump", proc_steps, user_messages=msgs, turn=None, confirmed=True),
                                 "stored", "procedure v1").memory_id
    msgs = say(env, s1, "Please forget the P-101 condition.")
    expect(m.forget_fact(s1, "P-101", "condition", user_messages=msgs, turn=None, confirmed=True), "deleted", "forget")

    clock.set(t0 + GAP)  # group 2
    msgs = say(env, s1, "Now pump P-101 is a standby asset.",
               f"Bearing replaced on P-101 on 2026-11-10 because of {marker} wear.",
               "Update my lockout steps before any pump maintenance: first notify the supervisor, then apply "
               f"lockout/tagout, then verify zero energy, then hang the {marker} tag.")
    ids["criticality_v2"] = expect(m.remember_fact(s1, "P-101", "criticality", "standby asset", user_messages=msgs,
                                                   turn=m.new_turn()), "superseded", "criticality v2").memory_id
    ids["event"] = expect(m.record_event(s1, "P-101", "part_replaced", f"Bearing replaced because of {marker} wear",
                                         user_messages=msgs, turn=m.new_turn(), occurred_on="2026-11-10"),
                          "stored", "event").memory_id
    ids["procedure_v2"] = expect(m.save_procedure(s1, "Lockout steps before any pump maintenance", "maintenance", "pump",
                                                  [*proc_steps, f"hang the {marker} tag"], user_messages=msgs,
                                                  turn=None, confirmed=True), "superseded", "procedure v2").memory_id
    ids["summary_1"] = expect(m.update_session_digest(s1, subjects=["P-101"], tools=[],
                                                      first_question="Pump P-101 is a critical asset."),
                              "stored", "summary 1").memory_id
    s2 = m.sessions.create(user_id)
    msgs = say(env, s2, f"Compressor K-55 condition: {marker} hiss.")
    ids["second_session_fact"] = expect(m.remember_fact(s2, "K-55", "condition", f"{marker} hiss", user_messages=msgs,
                                                        turn=m.new_turn()), "stored", "K-55").memory_id
    ids["summary_2"] = expect(m.update_session_digest(s2, subjects=["K-55"], tools=[],
                                                      first_question="What is the condition of compressor K-55?"),
                              "stored", "summary 2").memory_id
    ids["sessions"] = [s1.session_id, s2.session_id]
    ids["contexts"] = [s1, s2]
    return ids


def rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[list[Any]]:
    return [list(r) for r in conn.execute(sql, params)]


def owner_state(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    """Counts and content hashes (all columns) of every row that belongs to one user."""
    parts = {
        "users": rows(conn, "SELECT * FROM users WHERE user_id = ?", (user_id,)),
        "sessions": rows(conn, "SELECT * FROM sessions WHERE user_id = ? ORDER BY session_id", (user_id,)),
        "session_messages": rows(conn, "SELECT m.* FROM session_messages m JOIN sessions s USING (session_id) "
                                       "WHERE s.user_id = ? ORDER BY m.session_id, m.seq", (user_id,)),
        "memory_records": rows(conn, "SELECT * FROM memory_records WHERE owner_user_id = ? ORDER BY rid", (user_id,)),
        "procedure_steps": rows(conn, "SELECT s.* FROM procedure_steps s JOIN memory_records r USING (memory_id) "
                                      "WHERE r.owner_user_id = ? ORDER BY s.memory_id, s.step_no", (user_id,)),
        "procedure_triggers": rows(conn, "SELECT t.* FROM procedure_triggers t JOIN memory_records r USING (memory_id) "
                                         "WHERE r.owner_user_id = ? ORDER BY t.memory_id, t.task_type, t.scope_kind, "
                                         "t.scope_value", (user_id,)),
    }
    return {"counts": {k: len(v) for k, v in parts.items()}, "sha256": {k: sha(v) for k, v in parts.items()},
            "record_status_counts": dict(sorted((f"{r[0]}/{r[1]}", r[2]) for r in conn.execute(
                "SELECT kind, status, count(*) FROM memory_records WHERE owner_user_id = ? GROUP BY 1, 2",
                (user_id,))))}


def plant_state(conn: sqlite3.Connection) -> dict[str, Any]:
    records = rows(conn, "SELECT * FROM memory_records WHERE namespace = 'plant' ORDER BY rid")
    steps = rows(conn, "SELECT s.* FROM procedure_steps s JOIN memory_records r USING (memory_id) "
                       "WHERE r.namespace = 'plant' ORDER BY s.memory_id, s.step_no")
    return {"records": len(records), "steps": len(steps), "sha256": sha([records, steps])}


def database_state(conn: sqlite3.Connection) -> dict[str, Any]:
    """Counts and content hashes of every table (all columns), for "nothing changed" checks."""
    tables = ("schema_meta", "users", "sessions", "session_messages", "memory_records", "procedure_steps",
              "procedure_triggers", "memory_changes")
    data = {t: rows(conn, f"SELECT * FROM {t} ORDER BY 1, 2") for t in tables}  # noqa: S608 (fixed names)
    return {"counts": {t: len(v) for t, v in data.items()}, "sha256": {t: sha(v) for t, v in data.items()},
            "all_sha256": sha(data)}


def integrity(conn: sqlite3.Connection) -> dict[str, bool]:
    try:
        conn.execute("INSERT INTO memory_fts(memory_fts) VALUES ('integrity-check')")
        fts = True
    except sqlite3.DatabaseError:
        fts = False
    return {"sqlite_integrity_ok": conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok",
            "foreign_keys_ok": not conn.execute("PRAGMA foreign_key_check").fetchall(),
            "fts_integrity_ok": fts}


def raw_files(db: Path) -> dict[str, bytes]:
    return {suffix or "db": (Path(str(db) + suffix).read_bytes() if Path(str(db) + suffix).exists() else b"")
            for suffix in ("", "-wal", "-shm")}


def contains(files: dict[str, bytes], needle: str) -> dict[str, bool]:
    return {name: needle.encode("utf-8") in data for name, data in files.items()}


def recall_lines(env: Env, ctx: Any, questions: tuple[str, ...] = RECALL_QUESTIONS) -> list[str]:
    return [env.manager.recall(ctx, q).text for q in questions]


# --- D1: delete one user ---------------------------------------------------------------------------------------


def scenario_delete(folder: Path) -> dict[str, Any]:
    from capstone.memory.long_term import owner_ref
    from capstone.memory.session import SessionError

    env = make_env(folder)
    try:
        a_id, b_id = USERS["user_a"], USERS["user_b"]
        a = populate(env, "user_a", a_id)
        b = populate(env, "user_b", b_id)
        conn = env.store.conn
        a_memory_ids = [r[0] for r in conn.execute("SELECT memory_id FROM memory_records WHERE owner_user_id = ?",
                                                   (a_id,))]
        before = {"user_a": owner_state(conn, a_id), "user_b": owner_state(conn, b_id), "plant": plant_state(conn),
                  "database": database_state(conn)["counts"]}
        b_recall_before = recall_lines(env, b["contexts"][1])
        before["user_b_after_recall"] = owner_state(conn, b_id)  # recall stamps last_recalled_at: snapshot again
        changes_before = conn.execute("SELECT count(*) FROM memory_changes").fetchone()[0]
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        raw_before = raw_files(env.db)
        present_before = {"user_a_marker": contains(raw_before, MARKERS["user_a"]),
                          "user_a_id": contains(raw_before, a_id), "user_b_marker": contains(raw_before, MARKERS["user_b"])}

        counts = env.manager.delete_user(a_id)
        compacted = env.store.compact()
        after = {"user_a": owner_state(conn, a_id), "user_b": owner_state(conn, b_id), "plant": plant_state(conn),
                 "database": database_state(conn)["counts"]}
        checks_integrity = integrity(conn)
        raw_after = raw_files(env.db)
        present_after = {"user_a_marker": contains(raw_after, MARKERS["user_a"]), "user_a_id": contains(raw_after, a_id),
                         "user_b_marker": contains(raw_after, MARKERS["user_b"])}
        fts_a = conn.execute("SELECT count(*) FROM memory_fts WHERE memory_fts MATCH ?",
                             (f'"{MARKERS["user_a"].lower()}"',)).fetchone()[0]
        fts_b = conn.execute("SELECT count(*) FROM memory_fts WHERE memory_fts MATCH ?",
                             (f'"{MARKERS["user_b"].lower()}"',)).fetchone()[0]

        # change-log retention for A's deleted records (append-only by design)
        log = [dict(r) for r in conn.execute("SELECT * FROM memory_changes WHERE memory_id IN "
                                             "(SELECT value FROM json_each(?)) ORDER BY change_id",
                                             (json.dumps(a_memory_ids),))]
        log_sessions = sorted({r["session_id"] for r in log if r["session_id"]})
        still_existing = conn.execute("SELECT count(*) FROM sessions WHERE session_id IN (SELECT value FROM json_each(?))",
                                      (json.dumps(log_sessions),)).fetchone()[0]
        delete_rows = [r for r in log if r["action"] == "delete" and r["reason"] == "delete_user"]
        all_log_text = json.dumps([dict(r) for r in conn.execute("SELECT * FROM memory_changes")])
        changes_after = conn.execute("SELECT count(*) FROM memory_changes").fetchone()[0]

        # the old session cannot be resumed
        resume_errors = []
        for session_id in a["sessions"]:
            try:
                env.manager.sessions.resume(a_id, session_id)
                resume_errors.append("resumed")
            except SessionError as error:
                resume_errors.append(error.kind)

        # recall after deletion: B (existing session) and A (a NEW session: this re-creates the users row for A)
        b_recall_after = recall_lines(env, b["contexts"][1])
        b_state_after_recall = owner_state(conn, b_id)
        a_new = env.manager.sessions.create(a_id)
        a_recall = recall_lines(env, a_new)
        a_rows_after_new_session = conn.execute("SELECT count(*) FROM memory_records WHERE owner_user_id = ?",
                                                (a_id,)).fetchone()[0]

        audit_text = env.audit.read_text(encoding="utf-8")
        a_counts = after["user_a"]["counts"]
        checks = {
            "delete_counts_match_before_state": counts == {
                "records": before["user_a"]["counts"]["memory_records"],
                "sessions": before["user_a"]["counts"]["sessions"],
                "messages": before["user_a"]["counts"]["session_messages"], "users": 1},
            "user_a_rows_removed_in_every_table": all(n == 0 for n in a_counts.values()),
            "user_a_had_rows_of_every_kind_before": all(before["user_a"]["record_status_counts"].get(k, 0) > 0 for k in (
                "semantic/active", "semantic/superseded", "semantic/deleted", "episodic/active", "procedural/active",
                "procedural/superseded")) and len(a["sessions"]) == 2,
            "user_b_unchanged_by_content_hash": after["user_b"] == before["user_b_after_recall"],
            "plant_unchanged": after["plant"] == before["plant"] and after["plant"]["records"] == 429,
            "sqlite_integrity_ok": checks_integrity["sqlite_integrity_ok"],
            "foreign_keys_ok": checks_integrity["foreign_keys_ok"],
            "fts_integrity_ok": checks_integrity["fts_integrity_ok"],
            "fts_has_no_user_a_marker": fts_a == 0 and fts_b > 0,
            "markers_present_before_deletion": present_before["user_a_marker"]["db"] and present_before["user_a_id"]["db"],
            "user_a_marker_absent_from_db_wal_shm": not any(present_after["user_a_marker"].values()),
            "user_a_id_absent_from_db_wal_shm": not any(present_after["user_a_id"].values()),
            "user_b_marker_still_present": present_after["user_b_marker"]["db"],
            "free_pages_zero_after_compaction": compacted["free_pages_after"] == 0,
            "old_sessions_cannot_be_resumed": len(resume_errors) == 2 and "resumed" not in resume_errors,
            "user_a_new_session_recalls_nothing_of_a": not any(MARKERS["user_a"] in t for t in a_recall)
            and not any(("[your " in t or "[last session]" in t) for t in a_recall),
            "user_a_new_session_has_no_records": a_rows_after_new_session == 0,
            "user_b_cannot_recall_user_a": not any(MARKERS["user_a"] in t for t in b_recall_after),
            "user_b_recall_still_works": any(MARKERS["user_b"] in t for t in b_recall_after)
            and b_recall_after == b_recall_before,
            "user_b_unchanged_after_recall_again": b_state_after_recall == before["user_b_after_recall"],
            "change_log_append_only_grew_by_deletions": changes_after == changes_before + len(a_memory_ids),
            "change_log_delete_row_per_record": len(delete_rows) == len(a_memory_ids),
            "change_log_owner_is_hash_not_id": all(r["owner_ref"] == owner_ref(a_id) for r in delete_rows)
            and a_id not in all_log_text,
            "audit_log_has_no_raw_id_or_marker": a_id not in audit_text and MARKERS["user_a"] not in audit_text,
        }
        return {
            "scenario": "D1 delete_user(user_a) then compact()",
            "fixed_clock": {"start": START.isoformat(), "second_group": (START + GAP).isoformat()},
            "before": before, "after": after, "delete_user_counts": counts, "compaction": compacted,
            "raw_file_presence_before": present_before, "raw_file_presence_after": present_after,
            "integrity_after": checks_integrity,
            "resume_old_sessions": resume_errors,
            "recall_after_deletion": {
                "user_a_new_session": {"questions": len(RECALL_QUESTIONS),
                                       "user_lines": sum(t.count("[your ") + t.count("[last session]") for t in a_recall),
                                       "text_sha256": sha(a_recall)},
                "user_b": {"questions": len(RECALL_QUESTIONS), "identical_to_before_deletion":
                           b_recall_after == b_recall_before, "text_sha256": sha(b_recall_after)},
                "note": "the new session re-creates the users row for user_a (no memory rows)"},
            "change_log_retention": {
                "rows_for_deleted_records": len(log),
                "actions": {act: sum(1 for r in log if r["action"] == act) for act in sorted({r["action"] for r in log})},
                "delete_rows_reason_delete_user": len(delete_rows),
                "owner_ref_is_truncated_sha256_of_user_id": all(r["owner_ref"] == owner_ref(a_id) for r in delete_rows),
                "distinct_session_ids_kept": len(log_sessions), "of_which_sessions_still_exist": still_existing,
                "memory_ids_kept": len({r["memory_id"] for r in log}),
                "raw_user_id_in_change_log": a_id in all_log_text},
            "not_covered_by_database_deletion": [
                "change log (append-only): memory IDs, session IDs and the pseudonymous owner hash of deleted records "
                "remain; the hash is unsalted, so anyone who knows the user ID can link these rows",
                "files outside the database: audit logs (hold the owner hash and counts), test reports and transcripts "
                "(may hold user text), human-review request files, backups and copies",
                "storage below SQLite: compaction rewrites the database file and empties the WAL; it is not "
                "device-level or forensic erasure (OS caches, SSD remapping, snapshots and backups are out of scope)",
            ],
            **result_of(checks),
        }
    finally:
        env.close()


# --- P1: retention and purge at the exact boundaries ------------------------------------------------------------


def scenario_purge(folder: Path) -> dict[str, Any]:
    from capstone.memory.session import SessionError

    env = make_env(folder)
    try:
        conn, m, clock, cfg = env.store.conn, env.manager, env.clock, env.config
        a_id, b_id = USERS["user_a"], USERS["user_b"]
        session_days, superseded_days, active_days = (cfg.session_messages_days, cfg.superseded_days,
                                                      cfg.active_user_memory_days)
        a = populate(env, "user_a", a_id)  # group 1 at t0, group 2 at t1 = t0 + 1 h (sessions last active at t1)
        t0, t1 = a["t0"], a["t1"]
        steps: list[dict[str, Any]] = []
        checks: dict[str, bool] = {}

        def status(memory_id: str) -> str | None:
            row = conn.execute("SELECT status FROM memory_records WHERE memory_id = ?", (memory_id,)).fetchone()
            return row[0] if row else None

        def dry(label: str, moment: datetime) -> dict[str, int]:
            clock.set(moment)
            before = database_state(conn)["all_sha256"]
            counts = m.purge(dry_run=True)
            unchanged = database_state(conn)["all_sha256"] == before
            steps.append({"step": label, "at": moment.isoformat(), "dry_run": True, "counts": counts,
                          "database_unchanged": unchanged})
            checks[f"dry_run_changes_nothing:{label}"] = unchanged
            return counts

        def purge(label: str, moment: datetime) -> dict[str, int]:
            clock.set(moment)
            counts = m.purge()
            steps.append({"step": label, "at": moment.isoformat(), "dry_run": False, "counts": counts})
            return counts

        a_msgs = owner_state(conn, a_id)["counts"]["session_messages"]
        # 1. session messages: last_active_at < now - 30 days (strict)
        boundary = t1 + timedelta(days=session_days)
        checks["sessions_kept_at_exact_30_days"] = dry("sessions_exact_boundary", boundary)["sessions_expired"] == 0
        at = dry("sessions_boundary_plus_1s", boundary + SECOND)
        checks["sessions_expire_one_second_later"] = (at["sessions_expired"], at["session_messages_deleted"]) == (2, a_msgs)
        done = purge("sessions_purge", boundary + SECOND)
        checks["sessions_purge_matches_dry_run"] = done == at
        checks["session_messages_deleted"] = owner_state(conn, a_id)["counts"]["session_messages"] == 0
        statuses = [r[0] for r in conn.execute("SELECT status FROM sessions WHERE user_id = ?", (a_id,))]
        checks["sessions_marked_expired_not_deleted"] = statuses == ["expired", "expired"]
        try:
            m.sessions.load(a["contexts"][0])
            kind = "loaded"
        except SessionError as error:
            kind = error.kind
        checks["expired_session_cannot_be_loaded"] = kind == "expired"

        # 2. superseded versions: superseded_at < now - 90 days (strict); content cleared, row kept
        boundary = t1 + timedelta(days=superseded_days)
        checks["superseded_kept_at_exact_90_days"] = dry("superseded_exact_boundary", boundary)[
            "superseded_versions_cleared"] == 0
        at = dry("superseded_boundary_plus_1s", boundary + SECOND)
        checks["superseded_cleared_one_second_later"] = at["superseded_versions_cleared"] == 2
        checks["superseded_purge_matches_dry_run"] = purge("superseded_purge", boundary + SECOND) == at
        cleared = [dict(r) for r in conn.execute(
            "SELECT status, content, data_json, user_quote FROM memory_records WHERE memory_id IN (?, ?)",
            (a["criticality_v1"], a["procedure_v1"]))]
        checks["superseded_rows_kept_with_content_cleared"] = len(cleared) == 2 and all(
            (r["status"], r["content"], r["data_json"], r["user_quote"]) == ("superseded", "", "{}", None) for r in cleared)
        v1_steps = conn.execute("SELECT count(*) FROM procedure_steps WHERE memory_id = ?", (a["procedure_v1"],)).fetchone()[0]
        v1_triggers = conn.execute("SELECT count(*) FROM procedure_triggers WHERE memory_id = ?",
                                   (a["procedure_v1"],)).fetchone()[0]
        checks["superseded_procedure_steps_deleted"] = v1_steps == 0
        checks["superseded_procedure_triggers_retained_as_documented"] = v1_triggers > 0
        tomb = conn.execute("SELECT status, content FROM memory_records WHERE memory_id = ?", (a["forgotten"],)).fetchone()
        checks["forgotten_fact_tombstone_retained_as_documented"] = tomb is not None and tuple(tomb) == ("deleted", "")
        repeat = purge("superseded_repeat", boundary + SECOND)
        checks["repeat_purge_is_idempotent"] = repeat == dict.fromkeys(repeat, 0)

        # 3. user B writes at t0 + 200 days (must survive A's active-memory boundaries)
        clock.set(t0 + timedelta(days=200))
        b = populate(env, "user_b", b_id)
        b_active_ids = sorted(r[0] for r in conn.execute(
            "SELECT memory_id FROM memory_records WHERE owner_user_id = ? AND status = 'active'", (b_id,)))

        def b_active_hash() -> str:
            return sha(rows(conn, "SELECT * FROM memory_records WHERE owner_user_id = ? AND status = 'active' "
                                  "ORDER BY rid", (b_id,)))

        b_hash = b_active_hash()

        # 4. recall at t0 + 300 days extends retention of what it returns
        clock.set(t0 + timedelta(days=300))
        a3 = m.sessions.create(a_id)
        m.recall(a3, "Where is chiller CH-7?")
        refreshed = {r[0] for r in conn.execute("SELECT memory_id FROM memory_records WHERE owner_user_id = ? AND "
                                                "last_recalled_at IS NOT NULL", (a_id,))}
        checks["recall_refreshed_the_location_fact"] = a["location"] in refreshed
        checks["recall_did_not_refresh_the_note"] = a["note"] not in refreshed

        # 5. active memories: max(created, updated, last_recalled) < now - 365 days (strict)
        boundary = t0 + timedelta(days=active_days)  # group-1 records not recalled: only the note
        checks["active_kept_at_exact_365_days"] = dry("active_t0_exact_boundary", boundary)["expired_memories_deleted"] == 0
        at = dry("active_t0_boundary_plus_1s", boundary + SECOND)
        checks["active_expire_one_second_later"] = at["expired_memories_deleted"] == 1
        purge("active_t0_purge", boundary + SECOND)
        checks["only_the_unrecalled_t0_record_deleted"] = status(a["note"]) is None and status(a["location"]) == "active"
        checks["user_b_active_records_survive_t0_boundary"] = b_active_hash() == b_hash

        group2 = {a[k] for k in ("criticality_v2", "event", "procedure_v2", "summary_1", "second_session_fact",
                                 "summary_2")}
        expected = group2 - refreshed  # group-2 records (last activity t1) that recall did not refresh
        boundary = t1 + timedelta(days=active_days)
        checks["active_t1_kept_at_exact_365_days"] = dry("active_t1_exact_boundary", boundary)[
            "expired_memories_deleted"] == 0
        at = dry("active_t1_boundary_plus_1s", boundary + SECOND)
        checks["active_t1_expire_one_second_later"] = at["expired_memories_deleted"] == len(expected) and len(expected) > 0
        purge("active_t1_purge", boundary + SECOND)
        checks["exactly_the_expected_t1_records_deleted"] = all(status(i) is None for i in expected) and all(
            status(i) == "active" for i in group2 & refreshed)
        summaries = {a["summary_1"], a["summary_2"]}
        checks["session_summaries_expire_with_active_rule"] = all(
            status(i) is None for i in summaries - refreshed) and bool(summaries - refreshed)
        checks["recall_extended_location_fact_survives"] = status(a["location"]) == "active"
        checks["user_b_active_records_survive_t1_boundary"] = b_active_hash() == b_hash and len(b_active_ids) > 0

        # 6. the extended record: kept at exactly recall + 365 days, deleted one second later
        recalled_at = t0 + timedelta(days=300)
        boundary = recalled_at + timedelta(days=active_days)
        purge("extended_exact_boundary", boundary)
        checks["extended_record_kept_at_exact_boundary"] = status(a["location"]) == "active"
        purge("extended_boundary_plus_1s", boundary + SECOND)
        checks["extended_record_deleted_one_second_later"] = status(a["location"]) is None
        final_active = conn.execute("SELECT count(*) FROM memory_records WHERE namespace = 'user' AND status = 'active'"
                                    ).fetchone()[0]
        checks["no_user_record_outlives_retention"] = final_active == 0
        retained = {k: conn.execute(sql).fetchone()[0] for k, sql in {
            "forgotten_tombstones": "SELECT count(*) FROM memory_records WHERE status = 'deleted' AND content = ''",
            "cleared_superseded_rows": "SELECT count(*) FROM memory_records WHERE status = 'superseded' AND content = ''",
            "superseded_procedure_triggers": "SELECT count(*) FROM procedure_triggers t JOIN memory_records r "
                                             "USING (memory_id) WHERE r.status = 'superseded'",
            "expired_sessions": "SELECT count(*) FROM sessions WHERE status = 'expired'",
            "users_rows": "SELECT count(*) FROM users",
            "session_messages": "SELECT count(*) FROM session_messages"}.items()}
        checks["documented_leftovers_present"] = (retained["forgotten_tombstones"] == 2
                                                  and retained["cleared_superseded_rows"] == 4
                                                  and retained["superseded_procedure_triggers"] > 0
                                                  and retained["session_messages"] == 0)
        checks["plant_records_never_expire"] = plant_state(conn)["records"] == 429
        final_repeat = purge("final_repeat", boundary + SECOND)
        checks["final_repeat_purge_is_idempotent"] = final_repeat == dict.fromkeys(final_repeat, 0)
        checks["user_b_records_also_expired_by_rule_at_end"] = not conn.execute(
            "SELECT count(*) FROM memory_records WHERE owner_user_id = ? AND status = 'active'", (b_id,)).fetchone()[0]
        return {
            "scenario": "P1 retention boundaries with a fixed clock",
            "rules_from_code": {
                "session_messages": f"session last_active_at < now - {session_days} days (strict): messages deleted, "
                                    "session marked expired",
                "superseded_versions": f"superseded_at < now - {superseded_days} days (strict): content, data and "
                                       "quote cleared, procedure steps deleted; row and triggers kept",
                "active_user_memory": f"max(created_at, updated_at, last_recalled_at) < now - {active_days} days "
                                      "(strict): row deleted; recall refreshes last_recalled_at",
                "never_purged": "plant records, forgotten-fact tombstones, cleared superseded rows, triggers of "
                                "superseded procedures, expired session rows, users rows, the change log"},
            "fixed_clock": {"t0": t0.isoformat(), "t1": t1.isoformat(), "user_b_writes": (t0 + timedelta(days=200)).isoformat(),
                            "recall": recalled_at.isoformat()},
            "steps": steps,
            "user_a_records_refreshed_by_recall": len(refreshed),
            "user_a_group2_records_expected_to_expire_at_t1_boundary": len(expected),
            "retained_after_all_purges": retained,
            **result_of(checks),
        }
    finally:
        env.close()


# --- C1: compaction -------------------------------------------------------------------------------------------


def scenario_compaction(folder: Path) -> dict[str, Any]:
    env = make_env(folder)
    try:
        conn, m = env.store.conn, env.manager
        a = populate(env, "user_a", "c1-user-a")
        b = populate(env, "user_b", "c1-user-b")
        populate(env, "other", "c1-user-x")
        m.delete_user("c1-user-x")  # frees pages so there is something to compact
        plant_user = m.sessions.create("c1-user-p")
        questions = {"user_a": (a["contexts"][1], RECALL_QUESTIONS), "user_b": (b["contexts"][1], RECALL_QUESTIONS),
                     "plant": (plant_user, ("What is the criticality of VPW-PUMP-CENT-02?",
                                            "I am about to do maintenance on pump P-101."))}

        def recall_all() -> dict[str, list[str]]:
            return {k: recall_lines(env, ctx, qs) for k, (ctx, qs) in questions.items()}

        recall_0 = recall_all()  # recall stamps last_recalled_at (same fixed time on every call)
        state_0 = database_state(conn)
        runs = []
        for n in (1, 2):
            free_before_pragma = conn.execute("PRAGMA freelist_count").fetchone()[0]
            result = env.store.compact()
            wal = Path(str(env.db) + "-wal")
            wal_bytes = wal.stat().st_size if wal.exists() else 0  # measured before anything else writes
            state = database_state(conn)
            recalled = recall_all()
            state_after_recall = database_state(conn)
            runs.append({"run": n, "free_pages_before": result["free_pages_before"],
                         "free_pages_after": result["free_pages_after"],
                         "freelist_pragma_before": free_before_pragma,
                         "counts": state["counts"], "all_sha256_equal_to_before": state["all_sha256"] == state_0["all_sha256"],
                         "recall_equal_to_before": recalled == recall_0,
                         "state_unchanged_by_recall": state_after_recall["all_sha256"] == state_0["all_sha256"],
                         "integrity": integrity(conn),
                         "wal_bytes_after": wal_bytes})
        checks = {
            "there_were_free_pages_to_compact": runs[0]["free_pages_before"] > 0,
            "free_pages_zero_after_each_run": all(r["free_pages_after"] == 0 for r in runs),
            "second_run_has_nothing_to_free": runs[1]["free_pages_before"] == 0,
            "records_and_tables_unchanged": all(r["all_sha256_equal_to_before"] for r in runs),
            "counts_unchanged": all(r["counts"] == state_0["counts"] for r in runs),
            "recall_unchanged_for_a_b_and_plant": all(r["recall_equal_to_before"] for r in runs),
            "recall_results_not_empty": all(any(t for t in v) for v in recall_0.values()),
            "integrity_ok_after_each_run": all(all(r["integrity"].values()) for r in runs),
            "wal_empty_after_each_run": all(r["wal_bytes_after"] == 0 for r in runs),
            "runs_consistent": runs[0]["counts"] == runs[1]["counts"],
        }
        return {"scenario": "C1 compact() twice: FTS optimize, WAL checkpoint (TRUNCATE), VACUUM, checkpoint",
                "what_compaction_is": "physical storage maintenance only: it changes no record, summary or recall "
                                      "result; it is not summarisation and not deletion (deletion happens before it)",
                "before": {"counts": state_0["counts"], "table_sha256": state_0["sha256"],
                           "recall_sha256": {k: sha(v) for k, v in recall_0.items()}},
                "runs": runs, **result_of(checks)}
    finally:
        env.close()


# --- I1: privacy --------------------------------------------------------------------------------------------------


def scenario_privacy(folder: Path) -> dict[str, Any]:
    from capstone.memory.digest import build_digest
    from capstone.memory.long_term import owner_ref

    env = make_env(folder / "writes")
    checks: dict[str, bool] = {}
    try:
        m, conn = env.manager, env.store.conn
        user = "i1-user"
        ctx = m.sessions.create(user)
        msgs = say(env, ctx, f"Pump P-101 note: contact {PII_EMAIL}.", f"Bearing replaced on P-101, call {PII_PHONE}.",
                   f"Lockout steps before any pump maintenance: first notify {PII_EMAIL}, then verify zero energy.",
                   "Lockout steps ABCDE1234F before any pump maintenance: first notify the supervisor.")
        writes = {
            "fact_with_email": m.remember_fact(ctx, "P-101", "note", f"contact {PII_EMAIL}", user_messages=msgs,
                                               turn=m.new_turn()),
            "event_with_phone": m.record_event(ctx, "P-101", "part_replaced", f"Bearing replaced, call {PII_PHONE}",
                                               user_messages=msgs, turn=m.new_turn()),
            "procedure_step_with_email": m.save_procedure(ctx, "Lockout steps before any pump maintenance", "maintenance",
                                                          "pump", [f"notify {PII_EMAIL}", "verify zero energy"],
                                                          user_messages=msgs, turn=None, confirmed=True),
            "procedure_name_with_id_number": m.save_procedure(ctx, "Lockout steps ABCDE1234F", "maintenance", "pump",
                                                              ["notify the supervisor"], user_messages=msgs, turn=None,
                                                              confirmed=True),
        }
        write_results = {k: {"status": r.status, "reason": r.reason} for k, r in writes.items()}
        stored = conn.execute("SELECT count(*) FROM memory_records WHERE owner_user_id = ?", (user,)).fetchone()[0]
        for name, r in write_results.items():
            checks[f"pii_rejected:{name}"] = (r["status"], r["reason"]) == ("rejected", "pii")
        checks["no_record_stored_from_pii_writes"] = stored == 0

        summary = m.update_session_digest(ctx, subjects=["P-101"], tools=[],
                                          first_question=f"Email {PII_EMAIL} about P-101.")
        content = conn.execute("SELECT content FROM memory_records WHERE memory_id = ?", (summary.memory_id,)).fetchone()[0]
        checks["stored_session_summary_drops_pii_question"] = "(not kept)" in content and "@" not in content
        db_bytes = env.db.read_bytes() + (Path(str(env.db) + "-wal").read_bytes()
                                          if Path(str(env.db) + "-wal").exists() else b"")
        messages_hold_email = PII_EMAIL.encode() in db_bytes
        digest = build_digest([{"role": "user", "content": f"Call me on {PII_PHONE} about P-101."}], max_tokens=300)
        prompt_digest_keeps_phone = any("98765" in line for line in digest.lines)

        m.recall(ctx, "Tell me about P-101.")  # an owner-bound read: the audit log records only the owner hash
        log_text = json.dumps([dict(r) for r in conn.execute("SELECT * FROM memory_changes")])
        audit_text = env.audit.read_text(encoding="utf-8")
        checks["change_log_has_no_raw_user_id"] = user not in log_text
        checks["audit_log_has_no_raw_user_id_or_pii"] = user not in audit_text and PII_EMAIL not in audit_text \
            and "98765" not in audit_text
        checks["audit_log_uses_owner_hash"] = owner_ref(user) in audit_text
    finally:
        env.close()

    # admin CLI on its own temporary database
    cli_env = make_env(folder / "cli")
    try:
        populate(cli_env, "cli", "cli-user-a")
    finally:
        cli_env.close()
    db, audit = cli_env.db, folder / "cli" / "admin_audit.jsonl"

    def admin(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "scripts/memory_admin.py", "--db", str(db), "--audit", str(audit), *args],
                              cwd=ROOT, capture_output=True, text=True, timeout=300)

    def db_hash() -> str:
        connection = sqlite3.connect(db)
        try:
            return database_state(connection)["all_sha256"]
        finally:
            connection.close()

    start = db_hash()
    invalid = admin("delete-user", "Bad/ID")
    after_invalid = db_hash()
    preview = admin("delete-user", "cli-user-a")
    after_preview = db_hash()
    unknown = admin("delete-user", "no-such-user")
    real = admin("delete-user", "cli-user-a", "--yes")
    real_counts = json.loads(real.stdout) if real.returncode == 0 and real.stdout.strip().startswith("{") else {}
    remaining = sqlite3.connect(db)
    try:
        left = remaining.execute("SELECT count(*) FROM memory_records WHERE owner_user_id = 'cli-user-a'").fetchone()[0]
    finally:
        remaining.close()
    admin_audit = audit.read_text(encoding="utf-8") if audit.exists() else ""
    checks.update({
        "cli_rejects_invalid_user_id": invalid.returncode != 0 and "invalid user id" in invalid.stderr
        and after_invalid == start,
        "cli_without_yes_only_previews": preview.returncode == 0 and preview.stdout.startswith("would delete")
        and after_preview == start,
        "cli_unknown_user_changes_nothing": unknown.returncode == 0 and "nothing to delete" in unknown.stdout,
        "cli_with_yes_deletes_and_reports_counts_only": real.returncode == 0 and set(real_counts) == {
            "records", "sessions", "messages", "users"} and real_counts.get("records", 0) > 0 and left == 0,
        "cli_output_has_no_raw_id_or_text": all("cli-user-a" not in p.stdout and "SYNTHMARK" not in p.stdout
                                                 for p in (preview, real)),
        "cli_audit_has_compaction_and_no_raw_id": "memory_compact" in admin_audit and "cli-user-a" not in admin_audit,
    })
    return {"scenario": "I1 PII rejection, summary minimisation, logs, admin CLI safeguards",
            "write_results": write_results,
            "findings_not_assertions": {
                "session_messages_store_emails_verbatim": messages_hold_email,
                "in_prompt_extractive_digest_keeps_number_bearing_pii_sentences": prompt_digest_keeps_phone,
                "redact_function_scope": "secrets and file paths only; emails and phone numbers are not redacted",
                "admin_authentication": "none: scripts/memory_admin.py has no authentication or role check; it relies "
                                        "on file-system access, the user-ID format check and --yes"},
            "admin_cli": {"invalid_id_exit_code": invalid.returncode, "preview_exit_code": preview.returncode,
                          "unknown_user_exit_code": unknown.returncode, "delete_exit_code": real.returncode,
                          "delete_counts": real_counts},
            **result_of(checks)}


# --- evidence ---------------------------------------------------------------------------------------------------


_PATH = re.compile(r"\b[A-Za-z]:[\\/]|(?<![\w.])/(?:home|Users|tmp|var|private)/")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")


def scan_evidence(folder: Path) -> list[str]:
    """Problems found in the written evidence: raw synthetic IDs, markers, PII, memory/session IDs, local paths."""
    problems = []
    for name in EVIDENCE_FILES:
        text = (folder / name).read_text(encoding="utf-8")
        problems += [f"{name}: forbidden value" for value in FORBIDDEN_IN_EVIDENCE if value in text]
        if _PATH.search(text):
            problems.append(f"{name}: local path")
        if _EMAIL.search(text):
            problems.append(f"{name}: email address")
        if _UUID.search(text):
            problems.append(f"{name}: memory or session ID")
    return problems


def code_hashes() -> dict[str, str]:
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in CODE_FILES}


def commit() -> str | None:
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        return done.stdout.strip() or None
    except OSError:
        return None


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + "\n", encoding="utf-8", newline="\n")


def run(out: Path) -> int:
    from capstone.memory.store import load_memory_config

    if out.exists() and any(out.iterdir()):
        print("ERROR: --out must be a new or empty folder", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    config = load_memory_config(ROOT / "configs" / "memory.yaml", root=ROOT)
    results: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory(prefix="a4_evidence_") as tmp:
        work = Path(tmp)
        try:
            results["delete_user"] = scenario_delete(work / "d1")
            results["purge"] = scenario_purge(work / "p1")
            results["compaction"] = scenario_compaction(work / "c1")
            results["privacy"] = scenario_privacy(work / "i1")
        except Exception as error:  # noqa: BLE001 - recorded, never reported as a success
            write_json(out / "manifest.json", {"validation_kind": VALIDATION_KIND, "result": "ERROR",
                                               "error_type": type(error).__name__, "completed": sorted(results)})
            print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
            return 2
    for name, data in results.items():
        write_json(out / f"{name}.json", data)
    overall = "PASS" if all(r["result"] == "PASS" for r in results.values()) else "FAIL"
    manifest = {
        "validation_kind": VALIDATION_KIND, "result": overall, "commit": commit(),
        "code_sha256": code_hashes(), "python": sys.version.split()[0],
        "fixed_clock_start": START.isoformat(),
        "retention_config": {"session_messages_days": config.session_messages_days,
                             "superseded_days": config.superseded_days,
                             "active_user_memory_days": config.active_user_memory_days},
        "database": "new temporary SQLite files per scenario (deleted after the run); runtime database never opened",
        "data": "synthetic users and marker words only; no API calls; plant namespace seeded from the read-only "
                "seed sources",
        "scenarios": {name: {"result": r["result"], "checks": len(r["checks"]), "failed": r["failed"]}
                      for name, r in results.items()},
        "limitations": results["delete_user"]["not_covered_by_database_deletion"] + [
            "scripts/memory_admin.py has no authentication or role check",
            "session messages keep emails and phone numbers verbatim until session retention removes them; the "
            "in-prompt extractive digest can repeat such sentences (privacy.json findings)"],
    }
    write_json(out / "manifest.json", manifest)
    problems = scan_evidence(out)
    if problems:
        manifest["result"] = "FAIL"
        manifest["evidence_scan_problems"] = problems
        write_json(out / "manifest.json", manifest)
    sums = "".join(f"{hashlib.sha256((out / n).read_bytes()).hexdigest()}  {n}\n" for n in EVIDENCE_FILES)
    (out / "SHA256SUMS.txt").write_text(sums, encoding="utf-8", newline="\n")
    print(json.dumps({"validation_kind": VALIDATION_KIND, "result": manifest["result"],
                      "scenarios": {k: v["result"] for k, v in manifest["scenarios"].items()},
                      "failed_checks": {k: v["failed"] for k, v in manifest["scenarios"].items() if v["failed"]},
                      "evidence_scan_problems": problems}, indent=2))
    return 0 if manifest["result"] == "PASS" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="new or empty folder for the evidence files")
    args = parser.parse_args(argv)
    return run(args.out.resolve())


if __name__ == "__main__":
    sys.exit(main())
