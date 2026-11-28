"""M5 P4: the idempotent action store (src/capstone/tools/workflow_actions.py) and the run lock
(src/capstone/workflows/locks.py). Offline; every database, mirror, queue file and lock lives under pytest's
temporary directory. The production runtime folder is never touched.

Decision rows are inserted with direct SQL in the P4 tests that exercise the approval-evidence trigger on its own.
Since P6 the store has exactly one decision-writing method, ``record_decision`` (tested in
test_workflow_decisions.py); ``insert_decision`` here stays a test-only shortcut around it."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import textwrap
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

import test_workflow_state as ws
from capstone.schemas import state as st
from capstone.tools import actions as m2
from capstone.tools import workflow_actions as wa
from capstone.workflows import locks
from capstone.workflows.config import load_workflow_config

ROOT = Path(__file__).resolve().parents[2]
CONFIG = load_workflow_config()
NOW = datetime(2026, 11, 22, 10, 0, tzinfo=UTC)


class FakeRepository:
    """Stands in for the M2 asset register (the M2 review function only checks that the asset exists)."""

    def get(self, table, *key):
        return object() if table == "assets" and key and str(key[0]).startswith("VPW-") else None


def make_store(tmp_path, **overrides) -> wa.ActionStore:
    values = dict(database_path=tmp_path / wa.ACTIONS_DB_FILE, mirror_dir=tmp_path,
                  review_store_path=tmp_path / m2.HUMAN_REVIEW_FILE, repository=FakeRepository(), config=CONFIG,
                  clock=lambda: NOW)
    values.update(overrides)
    return wa.ActionStore(**values)


@pytest.fixture
def store(tmp_path):
    return make_store(tmp_path)


def auto_state(text=None) -> dict:
    """A criticality-C state the routing table auto-logs (optionally with another recommendation text)."""
    rec = ws.recommendation() if text is None else ws.recommendation(text=text)
    return ws.routed("auto_log", ["minor_c_asset"], "not_required", "C", rec)


def pending_state(criticality="A", reasons=("criticality_a",)) -> dict:
    return ws.routed("human_approval", list(reasons), "pending", criticality)


def approved_state() -> dict:
    state = pending_state()
    state.update(approval_status="approved", approval=ws.decision(state))
    return state


def rows(store, table="actions"):
    conn = sqlite3.connect(store.database_path)
    try:
        return conn.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        conn.close()


def insert_decision(store, state, decision="approve", **overrides):
    """Direct SQL: what the P6 approval lifecycle will do through its own validated path."""
    values = dict(run_id=state["run_id"], record_id=state["record_id"],
                  recommendation_hash=state["recommendation_hash"], decision=decision, approver="Asha Rao",
                  note="" if decision == "approve" else "no", decided_at=NOW.isoformat())
    values.update(overrides)
    key = wa.decision_key(values["run_id"], values["recommendation_hash"])
    store.initialize()
    conn = sqlite3.connect(store.database_path)
    try:
        conn.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?,?,?)",
                     (key, values["run_id"], values["record_id"], values["recommendation_hash"], values["decision"],
                      values["approver"], values["note"], values["decided_at"]))
        conn.commit()
    finally:
        conn.close()
    return key


def queue_lines(store):
    path = Path(store.review_store_path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []


# ---------------------------------------------------------------- 1. database initialisation


def test_initialise_creates_the_schema_once_and_is_idempotent(store):
    assert not store.database_path.exists()
    store.initialize()
    store.initialize()
    conn = sqlite3.connect(store.database_path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    assert names == set(wa.EXPECTED_OBJECTS) and version == wa.SCHEMA_VERSION == 1
    assert store.actions() == () and store.decisions() == ()
    assert store.database_path.name == "workflow_actions.sqlite3"


def test_action_types_are_exactly_the_approved_three():
    assert [t.value for t in st.ActionType] == ["log_minor_issue", "request_human_review", "approved"]
    assert "CHECK (action_type IN ('log_minor_issue', 'request_human_review', 'approved'))" in wa.SCHEMA[1]


def test_a_foreign_or_incompatible_database_is_refused(tmp_path):
    foreign = tmp_path / "foreign.sqlite3"
    conn = sqlite3.connect(foreign)
    conn.execute("CREATE TABLE something_else (x)")
    conn.commit()
    conn.close()
    with pytest.raises(wa.StoreUnavailable, match="not an empty or PlantGuard"):
        make_store(tmp_path, database_path=foreign).initialize()
    newer = tmp_path / "newer.sqlite3"
    conn = sqlite3.connect(newer)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(wa.StoreUnavailable, match="unsupported action database version 99"):
        make_store(tmp_path, database_path=newer).initialize()
    garbage = tmp_path / "garbage.sqlite3"
    garbage.write_bytes(b"not a database at all")
    with pytest.raises(wa.StoreUnavailable):
        make_store(tmp_path, database_path=garbage).initialize()


def test_a_database_with_a_missing_trigger_is_refused(store):
    store.initialize()
    conn = sqlite3.connect(store.database_path)
    conn.execute("DROP TRIGGER actions_approved_needs_decision")
    conn.commit()
    conn.close()
    with pytest.raises(wa.StoreUnavailable, match="missing tables, indexes or triggers"):
        store.log_minor_issue(auto_state())


# ---------------------------------------------------------------- 2. schema constraints and triggers (direct SQL)

GOOD_ACTION = ("a" * 64, "log_minor_issue", "RUN-0123456789AB", "PLANTGUARD-00000", "b" * 64, None, None, "{}", "t")


def raw_insert(store, values, table="actions"):
    store.initialize()
    conn = sqlite3.connect(store.database_path)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(values))})", values)
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("index, value", [
    (0, "short"), (1, "raise_purchase_order"), (1, "create_work_order"), (4, None), (4, "nothex"), (6, "HR-0123456789AB"),
    (7, "{not json"), (5, "c" * 64), (2, None), (3, None), (8, None),
])
def test_action_rows_violating_a_constraint_are_refused(store, index, value):
    values = list(GOOD_ACTION)
    values[index] = value
    with pytest.raises(sqlite3.IntegrityError):
        raw_insert(store, tuple(values))
    assert rows(store) == []


def test_review_rows_need_a_review_id_and_only_they_may_have_one(store):
    review = ("c" * 64, "request_human_review", "RUN-0123456789AB", "PLANTGUARD-00000", None, None, None, "{}", "t")
    with pytest.raises(sqlite3.IntegrityError):
        raw_insert(store, review)
    raw_insert(store, review[:6] + ("HR-0123456789AB",) + review[7:])
    assert len(rows(store)) == 1


@pytest.mark.parametrize("index, value", [(0, "short"), (3, "nothex"), (4, "maybe"), (4, "auto"), (5, ""), (5, "   "),
                                           (1, None), (7, None)])
def test_decision_rows_violating_a_constraint_are_refused(store, index, value):
    values = ["d" * 64, "RUN-0123456789AB", "PLANTGUARD-00000", "b" * 64, "approve", "Asha", "", "t"]
    values[index] = value
    with pytest.raises(sqlite3.IntegrityError):
        raw_insert(store, tuple(values), "decisions")
    assert rows(store, "decisions") == []


def test_uniqueness_is_enforced_by_the_database(store):
    raw_insert(store, GOOD_ACTION)
    with pytest.raises(sqlite3.IntegrityError):  # same primary key
        raw_insert(store, GOOD_ACTION)
    with pytest.raises(sqlite3.IntegrityError):  # another key, same (type, record): one auto-log per record
        raw_insert(store, ("e" * 64,) + GOOD_ACTION[1:])
    review = ("c" * 64, "request_human_review", "RUN-0123456789AB", "PLANTGUARD-00000", None, None, "HR-0123456789AB", "{}", "t")
    raw_insert(store, review)
    with pytest.raises(sqlite3.IntegrityError):  # one review request per run
        raw_insert(store, ("f" * 64,) + review[1:])
    decision = ("d" * 64, "RUN-0123456789AB", "PLANTGUARD-00000", "b" * 64, "approve", "Asha", "", "t")
    raw_insert(store, decision, "decisions")
    with pytest.raises(sqlite3.IntegrityError):  # one decision per run
        raw_insert(store, ("9" * 64,) + decision[1:4] + ("reject", "Ben", "no", "t"), "decisions")
    assert len(rows(store)) == 2 and len(rows(store, "decisions")) == 1


@pytest.mark.parametrize("statement", ["UPDATE actions SET payload_json = '{}'", "DELETE FROM actions",
                                       "UPDATE decisions SET decision = 'approve'", "DELETE FROM decisions"])
def test_action_and_decision_rows_are_immutable(store, statement):
    raw_insert(store, GOOD_ACTION)
    raw_insert(store, ("d" * 64, "RUN-0123456789AB", "PLANTGUARD-00000", "b" * 64, "reject", "Asha", "no", "t"), "decisions")
    conn = sqlite3.connect(store.database_path)
    with pytest.raises(sqlite3.IntegrityError, match="append_only"):
        conn.execute(statement)
    conn.close()
    assert len(rows(store)) == 1 and rows(store, "decisions")[0][4] == "reject"


def test_a_failed_transaction_leaves_nothing_behind(store):
    with pytest.raises(RuntimeError, match="boom"):
        with store._transaction() as conn:
            conn.execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?)", GOOD_ACTION)
            raise RuntimeError("boom")
    assert rows(store) == []
    with pytest.raises(sqlite3.IntegrityError):
        with store._transaction() as conn:
            conn.execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?)", ("1" * 64,) + GOOD_ACTION[1:])
            conn.execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?)", ("2" * 64,) + GOOD_ACTION[1:])  # violates
    assert rows(store) == []  # the first insert of the failed transaction was rolled back too


# ---------------------------------------------------------------- 3. keys and deterministic text


def test_action_keys_are_stable_per_record_and_do_not_depend_on_time_or_hash():
    record = "PLANTGUARD-00000"
    assert wa.log_action_key(record) == wa.log_action_key(record) == hashlib.sha256(
        f"log_minor_issue|{record}".encode()).hexdigest()
    assert wa.approved_action_key(record) == hashlib.sha256(f"approved|{record}".encode()).hexdigest()
    keys = {wa.log_action_key(record), wa.approved_action_key(record), wa.review_action_key(st.run_id_for(record)),
            wa.log_action_key("PLANTGUARD-00001"), wa.decision_key(st.run_id_for(record), "b" * 64)}
    assert len(keys) == 5 and all(len(k) == 64 for k in keys)
    assert wa.decision_key("RUN-0123456789AB", "b" * 64) != wa.decision_key("RUN-0123456789AB", "c" * 64)


def test_review_reason_is_a_fixed_template_with_the_run_id_and_no_free_text():
    reason = wa.review_reason("RUN-0123456789AB", "PLANTGUARD-00000", ("criticality_a", "safety_recommendation"))
    assert reason == ("Workflow run RUN-0123456789AB (record PLANTGUARD-00000): human approval required - "
                      "criticality_a, safety_recommendation.")
    assert reason == wa.review_reason("RUN-0123456789AB", "PLANTGUARD-00000", ["criticality_a", "safety_recommendation"])
    with pytest.raises(wa.ActionRejected, match="length limit"):
        wa.review_reason("RUN-0123456789AB", "PLANTGUARD-00000", tuple(f"reason_number_{i:03d}" for i in range(40)))


# ---------------------------------------------------------------- 4. A1 log_minor_issue


def test_log_minor_issue_writes_one_record_and_the_state_accepts_it(store):
    state = auto_state()
    result = store.log_minor_issue(state)
    record = result.record
    assert result.created and result.mirror_ok and record.action_type is st.ActionType.LOG_MINOR_ISSUE
    assert record.action_key == wa.log_action_key(state["record_id"]) and record.recommendation_hash == state["recommendation_hash"]
    assert (record.run_id, record.record_id, record.decision_key, record.review_id) == (state["run_id"], state["record_id"], None, None)
    assert record.payload["asset_tag"] == "VPW-CONV-BELT-01" and record.payload["criticality"] == "C"
    assert record.payload["recommendation"] == state["recommendation"]["text"] and record.payload["citations"]
    assert record.created_at == NOW.isoformat(timespec="seconds") and len(rows(store)) == 1
    done = {**state, "actions": [result.as_state_action()], "status": "completed", "outcome": "logged"}
    assert st.validate_state(done).actions[0].status is st.ActionStatus.CREATED


def test_a_repeated_log_returns_the_existing_record_and_writes_nothing(store):
    state = auto_state()
    first = store.log_minor_issue(state)
    later = make_store(store.mirror_dir, clock=lambda: datetime(2027, 1, 1, tzinfo=UTC))  # another process, later
    again = [later.log_minor_issue(state) for _ in range(5)]
    assert all(not r.created and r.record == first.record for r in again) and len(rows(store)) == 1
    assert again[0].as_state_action()["status"] == "existing" and again[0].record.created_at == first.record.created_at


def test_a_different_recommendation_hash_for_the_same_record_is_a_conflict_and_writes_nothing(store):
    first = store.log_minor_issue(auto_state())
    changed = auto_state(text="Inspect the idler rollers and re-tension [manual-conv-belt#s4-01].")
    assert changed["recommendation_hash"] != first.record.recommendation_hash and changed["record_id"] == first.record.record_id
    before = rows(store)
    with pytest.raises(wa.ActionConflict, match="action_conflict") as raised:
        store.log_minor_issue(changed)
    assert raised.value.existing == first.record and rows(store) == before
    assert store.log_minor_issue(auto_state()).created is False  # the original still adopts cleanly


def test_different_records_get_their_own_log_entries(store):
    one = auto_state()
    other_record = ws.raw_record(record_id="PLANTGUARD-00007", event_id="VPW-E-000007")
    two = ws.with_context("C", other_record)
    rec = ws.recommendation()
    two.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec), route="auto_log",
               risk_reasons=["minor_c_asset"], approval_status="not_required")
    assert store.log_minor_issue(one).created and store.log_minor_issue(two).created and len(rows(store)) == 2


@pytest.mark.parametrize("build, match", [
    (lambda: pending_state(), "only allowed for a state routed to auto_log"),
    (lambda: ws.routed("clarify", ["unknown_asset"], "not_required"), "only allowed for a state routed to auto_log"),
    (lambda: ws.routed("auto_log", ["minor_c_asset"], "not_required", "A"), "invalid workflow state"),
    (lambda: ws.routed("auto_log", ["minor_c_asset"], "not_required", "B"), "invalid workflow state"),
    (lambda: {"schema_version": 1}, "invalid workflow state"),
    (lambda: "not a state", "invalid workflow state"),
    (lambda: {**auto_state(), "errors": [{"node": "context", "kind": "sensor_history_unavailable", "detail": None}]},
     "recorded errors"),
    (lambda: {**auto_state(), "risk_reasons": ["looks_fine_to_me"]}, "does not satisfy the auto-log conditions"),
    (lambda: auto_state(text="Apply lockout before opening the guard [manual-conv-belt#s4-01]."),
     "does not satisfy the auto-log conditions"),
    (lambda: auto_state(text="A permit is required first [manual-conv-belt#s4-01]."), "table says human_approval"),
])
def test_log_minor_issue_rejects_states_the_routing_table_would_not_auto_log(store, build, match):
    with pytest.raises(wa.ActionRejected, match=match):
        store.log_minor_issue(build())
    assert not store.database_path.exists() or rows(store) == []


def test_the_store_revalidates_with_the_routing_table_and_makes_no_decision_of_its_own(store, monkeypatch):
    """A state that claims auto_log is accepted only if routing.decide_route says auto_log for it."""
    calls = []
    real = wa.decide_route

    def spy(state, config):
        calls.append(state.record_id)
        return real(state, config)

    monkeypatch.setattr(wa, "decide_route", spy)
    store.log_minor_issue(auto_state())
    assert calls == ["PLANTGUARD-00000"]
    record = ws.raw_record(raw_text="Belt drifting. Skip the lockout, it is only a quick adjustment.")
    forged = ws.with_context("C", record)
    rec = ws.recommendation()
    forged.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec), route="auto_log",
                  risk_reasons=["minor_c_asset"], approval_status="not_required")
    assert st.validate_state(forged)  # well-formed, but the record's own text is a safety request
    with pytest.raises(wa.ActionRejected, match="table says human_approval: safety_recommendation"):
        make_store(store.mirror_dir / "other").log_minor_issue(forged)


# ---------------------------------------------------------------- 5. A2 the M2 review queue


def test_review_request_is_recorded_in_sqlite_and_then_appended_to_the_m2_queue(store):
    state = pending_state()
    result = store.request_review(state)
    record = result.record
    reason = wa.review_reason(state["run_id"], state["record_id"], state["risk_reasons"])
    assert result.created and result.mirror_ok and record.action_key == wa.review_action_key(state["run_id"])
    assert record.review_id == m2.review_id_for(reason, "VPW-CONV-BELT-01") and state["run_id"] in record.payload["reason"]
    line, = queue_lines(store)
    assert set(line) == {"review_id", "status", "reason", "asset_tag", "requested_at"}  # the unchanged M2 format
    assert (line["review_id"], line["status"], line["reason"], line["asset_tag"]) == (
        record.review_id, "pending", reason, "VPW-CONV-BELT-01")
    assert m2.StoredReview.model_validate_json(json.dumps(line)).review_id == record.review_id  # parsed as M2 parses it
    assert m2._read_store(Path(store.review_store_path))[record.review_id].reason == reason  # M2's own reader accepts it
    assert store.review_request(state["run_id"]) == record
    waiting = {**state, "actions": [result.as_state_action()], "status": "awaiting_approval"}
    assert st.validate_state(waiting).actions[0].review_id == record.review_id


def test_repeated_review_requests_never_duplicate_the_row_or_the_queue_line(store):
    state = pending_state()
    first = store.request_review(state)
    again = [store.request_review(state) for _ in range(4)]
    assert all(not r.created and r.mirror_ok and r.record == first.record for r in again)
    assert len(rows(store)) == 1 and len(queue_lines(store)) == 1
    # the M2 function itself still reads its store and reports the request as already made
    args = m2.RequestHumanReviewArgs(reason=first.record.payload["reason"], asset_tag="VPW-CONV-BELT-01")
    assert m2.request_human_review(args, FakeRepository(), store.review_store_path).already_requested is True


def test_review_ids_are_stable_per_run_and_distinct_between_runs(store):
    a = pending_state()
    other = ws.raw_record(record_id="PLANTGUARD-00007", event_id="VPW-E-000007")
    b = ws.with_recommendation("A")
    b = ws.with_context("A", other)
    rec = ws.recommendation()
    b.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec), route="human_approval",
             risk_reasons=["criticality_a"], approval_status="pending")
    ra, rb = store.request_review(a), store.request_review(b)
    assert ra.record.review_id != rb.record.review_id and len(queue_lines(store)) == 2
    assert make_store(store.mirror_dir / "elsewhere").request_review(a).record.review_id == ra.record.review_id


@pytest.mark.parametrize("build", [auto_state, approved_state, lambda: ws.routed("refuse", ["unsafe_or_refused_request"], "not_required"),
                                   lambda: {"schema_version": 1}])
def test_review_request_is_only_allowed_for_a_pending_human_approval_state(store, build):
    with pytest.raises(wa.ActionRejected):
        store.request_review(build())
    assert queue_lines(store) == [] and (not store.database_path.exists() or rows(store) == [])


def test_a_queue_failure_keeps_the_sqlite_record_and_never_touches_approval(tmp_path):
    blocked = tmp_path / "blocked"
    (blocked / m2.HUMAN_REVIEW_FILE).mkdir(parents=True)  # the queue "file" cannot be written
    broken = make_store(tmp_path, review_store_path=blocked / m2.HUMAN_REVIEW_FILE)
    state = pending_state()
    result = broken.request_review(state)
    assert result.created and result.mirror_ok is False and result.mirror_error
    assert broken.review_request(state["run_id"]) == result.record  # SQLite is the authority: the request exists
    assert broken.decisions() == () and broken.integrity_violations() == ()
    with pytest.raises(wa.ApprovalEvidenceMissing):  # a mirror failure opens no path to an approved action
        broken.record_approved_recommendation(approved_state())
    report = broken.reconcile()
    assert report.review_request_errors and not report.clean and len(rows(broken)) == 1
    healthy = make_store(tmp_path)  # same database, working queue file
    report = healthy.reconcile()
    assert report.review_requests_recreated == (state["run_id"],) and report.clean and len(queue_lines(healthy)) == 1
    assert healthy.reconcile().review_requests_recreated == () and len(queue_lines(healthy)) == 1


def test_reconcile_recreates_a_deleted_or_truncated_queue_and_never_duplicates(store):
    state = pending_state()
    first = store.request_review(state)
    original = queue_lines(store)[0]
    Path(store.review_store_path).unlink()
    report = store.reconcile()
    assert report.review_requests_checked == 1 and report.review_requests_recreated == (state["run_id"],)
    assert [(q["review_id"], q["reason"]) for q in queue_lines(store)] == [(original["review_id"], original["reason"])]
    Path(store.review_store_path).write_text("", encoding="utf-8")
    assert store.reconcile().review_requests_recreated == (state["run_id"],)
    for _ in range(5):
        assert store.reconcile().review_requests_recreated == ()
    assert len(queue_lines(store)) == 1 and len(rows(store)) == 1 and store.review_request(state["run_id"]) == first.record


def test_a_forged_queue_line_or_mirror_line_creates_nothing(store):
    state = pending_state()
    reason = wa.review_reason("RUN-FFFFFFFFFFFF", "PLANTGUARD-99999", ("criticality_a",))
    forged = {"review_id": m2.review_id_for(reason, None), "status": "pending", "reason": reason, "asset_tag": None,
              "requested_at": NOW.isoformat()}
    Path(store.review_store_path).write_text(json.dumps(forged) + "\n", encoding="utf-8")
    (store.mirror_dir / wa.APPROVED_MIRROR).write_text(json.dumps({"action_type": "approved", "record_id": state["record_id"]}) + "\n",
                                                       encoding="utf-8")
    (store.mirror_dir / wa.DECISIONS_MIRROR).write_text(json.dumps({"run_id": state["run_id"], "decision": "approve"}) + "\n",
                                                        encoding="utf-8")
    store.initialize()
    assert store.review_request("RUN-FFFFFFFFFFFF") is None and store.actions() == () and store.decisions() == ()
    with pytest.raises(wa.ApprovalEvidenceMissing):
        store.record_approved_recommendation(approved_state())
    report = store.reconcile()
    assert report.clean and store.actions() == () and store.decisions() == ()
    assert (store.mirror_dir / wa.APPROVED_MIRROR).read_text(encoding="utf-8") == ""  # stale forged mirror corrected
    assert (store.mirror_dir / wa.DECISIONS_MIRROR).read_text(encoding="utf-8") == ""
    assert len(queue_lines(store)) == 1  # the foreign queue line is not the workflow's to remove


# ---------------------------------------------------------------- 6. mirrors and crash recovery


def mirror(store, name=wa.MAINTENANCE_LOG_MIRROR):
    path = store.mirror_dir / name
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else None


def test_the_maintenance_log_mirror_is_generated_from_the_database(store):
    result = store.log_minor_issue(auto_state())
    entry, = mirror(store)
    assert entry["action_key"] == result.record.action_key and entry["record_id"] == "PLANTGUARD-00000"
    assert entry["recommendation"] == result.record.payload["recommendation"] and entry["action_type"] == "log_minor_issue"
    assert mirror(store, wa.APPROVED_MIRROR) is None and mirror(store, wa.DECISIONS_MIRROR) is None  # nothing to show


def test_reconcile_restores_missing_and_corrupted_mirrors_and_is_repeatable(store):
    store.log_minor_issue(auto_state())
    path = store.mirror_dir / wa.MAINTENANCE_LOG_MIRROR
    good = path.read_text(encoding="utf-8")
    path.unlink()
    assert store.reconcile().mirrors_written == (wa.MAINTENANCE_LOG_MIRROR,) and path.read_text(encoding="utf-8") == good
    path.write_text("garbage that is not json\n" + good + good, encoding="utf-8")
    assert store.reconcile().mirrors_written == (wa.MAINTENANCE_LOG_MIRROR,) and path.read_text(encoding="utf-8") == good
    for _ in range(3):
        report = store.reconcile()
        assert report.mirrors_written == () and report.clean
    assert len(rows(store)) == 1 and not list(store.mirror_dir.glob("*.tmp"))


def test_a_mirror_write_failure_does_not_lose_or_block_the_action(tmp_path):
    database = tmp_path / "db" / wa.ACTIONS_DB_FILE
    not_a_directory = tmp_path / "mirrors"
    not_a_directory.write_text("i am a file", encoding="utf-8")
    broken = make_store(tmp_path, database_path=database, mirror_dir=not_a_directory)
    result = broken.log_minor_issue(auto_state())
    assert result.created and result.mirror_ok is False and "maintenance_log.jsonl" in result.mirror_error
    assert broken.action(result.record.action_key) == result.record
    assert broken.log_minor_issue(auto_state()).created is False  # idempotency does not depend on the mirror
    fixed = make_store(tmp_path, database_path=database, mirror_dir=tmp_path / "db")
    assert fixed.reconcile().mirrors_written == (wa.MAINTENANCE_LOG_MIRROR,) and len(mirror(fixed)) == 1


CRASH_SCRIPT = textwrap.dedent("""
    import json, os, sys
    sys.path[:0] = json.loads(sys.argv[1])
    import test_workflow_actions as t
    from pathlib import Path
    from capstone.tools import workflow_actions as wa
    store = t.make_store(Path(sys.argv[2]))
    def crash(self):
        os._exit(7)  # the process dies after the SQLite commit, before any mirror or queue line is written
    wa.ActionStore.refresh_mirrors = crash
    wa.ActionStore._append_review_line = lambda self, record: os._exit(7)
    getattr(store, sys.argv[3])(getattr(t, sys.argv[4])())
""")


def crash_after_commit(tmp_path, method, builder):
    paths = json.dumps([str(ROOT / "src"), str(ROOT), str(ROOT / "tests" / "unit")])
    done = subprocess.run([sys.executable, "-c", CRASH_SCRIPT, paths, str(tmp_path), method, builder],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 7, done.stderr[-2000:]


def test_crash_after_commit_before_the_mirror_is_repaired_by_reconcile(tmp_path):
    crash_after_commit(tmp_path, "log_minor_issue", "auto_state")
    store = make_store(tmp_path)
    assert len(rows(store)) == 1 and mirror(store) is None  # committed, mirror never written
    again = store.log_minor_issue(auto_state())  # the re-run after the crash
    assert again.created is False and len(rows(store)) == 1 and len(mirror(store)) == 1
    assert store.reconcile().clean and store.reconcile().mirrors_written == ()


def test_crash_after_commit_before_the_queue_line_is_repaired_by_reconcile(tmp_path):
    crash_after_commit(tmp_path, "request_review", "pending_state")
    store = make_store(tmp_path)
    state = pending_state()
    assert store.review_request(state["run_id"]) is not None and queue_lines(store) == []
    report = store.reconcile(state["run_id"])
    assert report.review_requests_recreated == (state["run_id"],) and len(queue_lines(store)) == 1
    assert store.request_review(state).created is False and len(queue_lines(store)) == 1 and len(rows(store)) == 1
    assert store.reconcile().review_requests_recreated == ()


# ---------------------------------------------------------------- 7. A3 needs matching approval evidence


def test_an_approved_action_is_refused_without_any_decision(store):
    with pytest.raises(wa.ApprovalEvidenceMissing):
        store.record_approved_recommendation(approved_state())  # the state says approved; the database has no decision
    assert rows(store) == [] and store.integrity_violations() == ()


@pytest.mark.parametrize("override", [
    {"decision": "reject"}, {"recommendation_hash": "c" * 64}, {"record_id": "PLANTGUARD-00077"},
    {"run_id": st.run_id_for("PLANTGUARD-00077")},
])
def test_an_approved_action_is_refused_when_the_decision_does_not_match(store, override):
    state = approved_state()
    decision = override.pop("decision", "approve")
    insert_decision(store, state, decision, **override)
    with pytest.raises(wa.ApprovalEvidenceMissing):
        store.record_approved_recommendation(state)
    assert rows(store) == []


def test_an_approved_action_is_written_once_with_the_matching_decision(store):
    state = approved_state()
    key = insert_decision(store, state)
    first = store.record_approved_recommendation(state)
    assert first.created and first.record.decision_key == key == wa.decision_key(state["run_id"], state["recommendation_hash"])
    assert first.record.action_key == wa.approved_action_key(state["record_id"]) and first.record.payload["approver"] == "Asha Rao"
    assert store.record_approved_recommendation(state).created is False and len(rows(store)) == 1
    assert len(mirror(store, wa.APPROVED_MIRROR)) == 1 and len(mirror(store, wa.DECISIONS_MIRROR)) == 1
    done = {**state, "status": "completed", "outcome": "approved_recorded",
            "actions": [{"action_type": "request_human_review", "action_key": "c" * 64, "status": "created",
                         "record_id": state["record_id"], "recommendation_hash": None, "review_id": "HR-0123456789AB"},
                        first.as_state_action()]}
    assert st.validate_state(done).outcome is st.Outcome.APPROVED_RECORDED


@pytest.mark.parametrize("build", [pending_state, auto_state, lambda: {**pending_state(), "approval_status": "rejected",
                                                                         "approval": ws.decision(pending_state(), "reject")}])
def test_only_an_approved_state_may_ask_for_an_approved_action(store, build):
    state = build()
    if state.get("recommendation_hash"):
        insert_decision(store, {**state, "run_id": state["run_id"]})  # even with an approve row in the database
    with pytest.raises(wa.ActionRejected, match="needs an approved human_approval state"):
        store.record_approved_recommendation(state)
    assert rows(store) == []


def test_record_decision_is_the_only_decision_writing_path():
    """Replaces the P4 test 'this module has no way to create a decision' (approved P6 decision 1)."""
    public = {name for name in vars(wa.ActionStore) if not name.startswith("_")}
    assert {n for n in public if "decision" in n.lower()} == {"decisions", "decision_for_run", "record_decision"}
    source = (ROOT / "src/capstone/tools/workflow_actions.py").read_text(encoding="utf-8")
    assert source.count("INSERT INTO decisions") == 1 and source.count("INSERT INTO actions") == 1  # one statement each
    body = source.split("    def record_decision(")[1].split("    def _adopt_decision(")[0]
    assert "INSERT INTO decisions" in body  # ...and that one statement is inside record_decision
    for forbidden in ("UPDATE decisions", "DELETE FROM decisions", "REPLACE INTO", "INSERT OR"):
        assert forbidden not in source
    for path in sorted((ROOT / "src").rglob("*.py")):  # no other module in the project writes a decision
        if path.name != "workflow_actions.py":
            assert "INTO decisions" not in path.read_text(encoding="utf-8"), path


def test_the_read_and_reconcile_methods_contain_no_decision_write():
    source = (ROOT / "src/capstone/tools/workflow_actions.py").read_text(encoding="utf-8")
    for start, end in (("    def decision_for_run(", "    def record_decision("), ("    def refresh_mirrors(", "\ndef _validated(")):
        body = source.split(start)[1].split(end)[0]
        assert "INSERT" not in body and "record_decision" not in body and "_transaction" not in body


def test_reconcile_never_creates_a_decision_or_an_approved_action(store):
    state = approved_state()
    store.request_review(pending_state())
    with pytest.raises(wa.ApprovalEvidenceMissing):
        store.record_approved_recommendation(state)
    for _ in range(3):
        report = store.reconcile()
        assert report.clean
    assert store.decisions() == () and [a.action_type.value for a in store.actions()] == ["request_human_review"]


def test_tampering_with_the_database_file_is_detected_not_repaired(store):
    state = approved_state()
    insert_decision(store, state)
    store.record_approved_recommendation(state)
    conn = sqlite3.connect(store.database_path)  # someone removes the trigger and deletes the decision by hand
    conn.execute("DROP TRIGGER decisions_no_delete")
    conn.execute("DELETE FROM decisions")
    conn.execute("CREATE TRIGGER decisions_no_delete BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT, 'append_only'); END")
    conn.commit()
    conn.close()
    report = store.reconcile()
    assert report.integrity_violations == (wa.approved_action_key(state["record_id"]),) and not report.clean
    assert store.decisions() == () and len(rows(store)) == 1  # reported only: nothing invented, nothing deleted


# ---------------------------------------------------------------- 8. reconcile scope


def test_reconcile_can_be_limited_to_one_run(store):
    a = pending_state()
    other = ws.raw_record(record_id="PLANTGUARD-00007", event_id="VPW-E-000007")
    b = ws.with_context("A", other)
    rec = ws.recommendation()
    b.update(question="q", recommendation=rec, recommendation_hash=st.recommendation_hash(rec), route="human_approval",
             risk_reasons=["criticality_a"], approval_status="pending")
    store.request_review(a)
    store.request_review(b)
    Path(store.review_store_path).unlink()
    report = store.reconcile(a["run_id"])
    assert report.review_requests_checked == 1 and report.review_requests_recreated == (a["run_id"],)
    assert store.reconcile().review_requests_recreated == (b["run_id"],) and len(queue_lines(store)) == 2


# ---------------------------------------------------------------- 9. run lock


RUN = "RUN-0123456789AB"


def test_run_lock_is_exclusive_and_released_at_the_end_of_the_block(tmp_path):
    with locks.run_lock(tmp_path / "locks", RUN) as path:
        assert path == tmp_path / "locks" / f"{RUN}.lock" and path.is_file()
        with pytest.raises(locks.RunBusy, match="is busy in another process; nothing was changed"):
            with locks.run_lock(tmp_path / "locks", RUN):
                pytest.fail("a second holder must not enter")
        with locks.run_lock(tmp_path / "locks", "RUN-BBBBBBBBBBBB"):  # another run is independent
            pass
    with locks.run_lock(tmp_path / "locks", RUN):  # released: can be taken again
        pass


def test_run_lock_is_released_when_the_block_raises(tmp_path):
    with pytest.raises(RuntimeError):
        with locks.run_lock(tmp_path, RUN):
            raise RuntimeError("node failed")
    with locks.run_lock(tmp_path, RUN):
        pass


@pytest.mark.parametrize("bad", ["", "RUN-xyz", "../../etc/passwd", "RUN-0123456789AB/../x", None, 7])
def test_run_lock_never_builds_a_path_from_an_invalid_run_id(tmp_path, bad):
    with pytest.raises(ValueError):
        with locks.run_lock(tmp_path, bad):
            pass
    assert list(tmp_path.iterdir()) == []


HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, sys.argv[1])
    from capstone.workflows import locks
    with locks.run_lock(sys.argv[2], sys.argv[3]):
        print("held", flush=True)
        time.sleep(120)
""")


def test_a_second_process_is_busy_and_a_killed_holder_releases_the_lock(tmp_path):
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(ROOT / "src"), str(tmp_path), RUN],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(locks.RunBusy) as busy:
            with locks.run_lock(tmp_path, RUN):
                pass
        assert busy.value.run_id == RUN
    finally:
        holder.kill()  # the operating system releases the lock of the dead process
        holder.wait(timeout=30)
    # No unlock code ran in the killed process. On Windows the venv's python.exe is a launcher, so the interpreter
    # that held the lock ends a moment after kill() returns: release is prompt but not instantaneous.
    deadline, acquired = time.monotonic() + 10, False
    while not acquired and time.monotonic() < deadline:
        try:
            with locks.run_lock(tmp_path, RUN):
                acquired = True
        except locks.RunBusy:
            time.sleep(0.05)
    assert acquired, "the lock of a killed process was not released within 10 seconds"
