"""M5 P6 hardening: ``start_run(..., retry_failed=True)`` (src/capstone/workflows/checkpoints.py).

A retry is a new ATTEMPT of a run whose latest state is finished and failed and that has no decision and no approved
action anywhere. These tests prove when it is refused, that an accepted retry is recorded and readable
(``run_history``), that the failed attempt's checkpoints stay in the history, that nothing is duplicated, and that a
retry can never produce a decision or an approved action.

Offline; temporary folders; the first part runs in one process (fixtures of test_workflow_approval), the last part
uses real operating-system processes (tests/integration/workflow_process_driver.py) for the run lock, restart and
crash scenarios."""

import sqlite3
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import test_workflow_approval as tap  # noqa: E402
import test_workflow_graph as tg  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
import test_workflow_recovery as tr  # noqa: E402
from test_workflow_approval import trace  # noqa: E402,F401 (shared fixture)
from test_workflow_nodes import m2, nothing_is_written_and_no_network, pipeline  # noqa: E402,F401 (shared fixtures)

from capstone.schemas import state as st  # noqa: E402
from capstone.tools import actions as m2_actions  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.workflows import approvals as ap  # noqa: E402
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import graph as wg  # noqa: E402
from capstone.workflows import locks  # noqa: E402
from capstone.workflows import nodes as wn  # noqa: E402

pytestmark = tn.pytestmark
RECORD = lambda: tn.record(**tg.AIR_COMP)  # noqa: E731
RUN_ID = st.run_id_for("PLANTGUARD-00042")
T2 = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
OTHER_TEXT = "Replace the belt and realign both pulleys [manual-conv-belt#s4-01]."


class Failed:
    """A persisted run that failed because the review queue could not be written (the review request row exists)."""

    def __init__(self, tmp_path, pipeline, m2):
        self.out, self.folder = tmp_path / "out", tmp_path / "checkpoints"
        (self.out / "blocked" / m2_actions.HUMAN_REVIEW_FILE).mkdir(parents=True)
        broken = wa.ActionStore(self.out / wa.ACTIONS_DB_FILE, self.out, self.out / "blocked" / m2_actions.HUMAN_REVIEW_FILE,
                                m2[0], tn.CONFIG)
        healthy = wa.ActionStore(self.out / wa.ACTIONS_DB_FILE, self.out, self.out / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
        self.broken, _ = tg.make_graph_deps(tmp_path, pipeline, m2, store=broken)
        self.deps, self.fake = tg.make_graph_deps(tmp_path, pipeline, m2, store=healthy)
        self.result = cp.start_run(RECORD(), self.broken, self.folder)
        assert self.result.state["status"] == "failed" and self.result.state["errors"][-1]["kind"] == "review_queue_unavailable"
        self.env = (self.deps, self.folder, self.fake)

    def retry(self, deps=None, **kwargs):
        return cp.start_run(RECORD(), deps or self.deps, self.folder, retry_failed=True, clock=lambda: T2, **kwargs)

    def history(self):
        return cp.run_history(RUN_ID, self.deps, self.folder)

    def evidence(self):
        return (tg.db_rows(self.deps), tg.db_rows(self.deps, "decisions"), tg.queue(self.deps))


@pytest.fixture
def failed(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    return Failed(tmp_path, pipeline, m2)


@pytest.fixture
def env(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, fake = tg.make_graph_deps(tmp_path, pipeline, m2)
    return deps, tmp_path / "checkpoints", fake


def retry(env, **kwargs):
    return cp.start_run(RECORD(), env[0], env[1], retry_failed=True, **kwargs)


def retry_table_rows(folder):
    conn = sqlite3.connect(cp.checkpoint_path(folder))
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (cp.RETRY_TABLE,)).fetchone():
            return None  # the table does not exist: no retry was ever accepted
        return conn.execute(f"SELECT * FROM {cp.RETRY_TABLE} ORDER BY retry_id").fetchall()
    finally:
        conn.close()


def all_checkpoint_ids(env):
    return [c for a in cp.run_history(RUN_ID, env[0], env[1]) for c in a.checkpoint_ids]


def state_at(env, checkpoint_id):
    with cp.open_checkpointer(env[1], must_exist=True) as saver:
        config = {"configurable": {"thread_id": RUN_ID, "checkpoint_id": checkpoint_id}}
        return dict(wg.build_graph(env[0], saver).get_state(config).values)


def assert_refused_untouched(env, before_ids, before_evidence, trace_before, trace_now):
    assert all_checkpoint_ids(env) == before_ids and retry_table_rows(env[1]) is None
    assert tap.everything(env) == before_evidence and trace_now == trace_before
    with locks.run_lock(env[0].lock_dir, RUN_ID):  # the lock was released
        pass


# ---------------------------------------------------------------- refusals (required tests 1-8)


def test_retry_is_refused_while_the_run_is_awaiting_approval(env, trace):
    first = tap.start(env)
    ids, evidence, before = all_checkpoint_ids(env), tap.everything(env), list(trace)
    with pytest.raises(cp.RunAlreadyExists, match="cannot be retried: the run is not finished"):
        retry(env)
    assert_refused_untouched(env, ids, evidence, before, trace)
    assert cp.load_run(RUN_ID, env[0], env[1]).state == first.state
    assert tap.decide(env, first).state["outcome"] == "approved_recorded"  # still decidable afterwards


@pytest.mark.parametrize("choice, outcome", [("approve", "approved_recorded"), ("reject", "rejected")])
def test_retry_is_refused_after_an_approval_or_a_rejection(env, trace, choice, outcome):
    done = tap.decide(env, tap.start(env), choice)
    assert done.state["outcome"] == outcome
    ids, evidence, before = all_checkpoint_ids(env), tap.everything(env), list(trace)
    with pytest.raises(cp.RunAlreadyExists, match="cannot be retried: the run did not fail"):
        retry(env)
    assert_refused_untouched(env, ids, evidence, before, trace)
    assert cp.load_run(RUN_ID, env[0], env[1]).state == done.state


@pytest.mark.parametrize("choice, node", [("approve", "execute_approved_node"), ("reject", "record_rejection_node")])
def test_retry_is_refused_for_a_failed_run_that_already_has_a_decision(env, trace, monkeypatch, choice, node):
    first = tap.start(env)
    monkeypatch.setattr(ap, node, lambda state, store: ap._failed(state, "after_decision", "store_unavailable"))
    failed_run = tap.decide(env, first, choice)  # the decision is stored; the node after it fails
    assert failed_run.state["status"] == "failed" and len(tap.decisions(env[0])) == 1
    assert len(tap.approved(env[0])) == (1 if choice == "approve" else 0)
    monkeypatch.undo()
    tn.patch_answer(monkeypatch, tn.answered())
    ids, evidence = all_checkpoint_ids(env), tap.everything(env)
    with pytest.raises(cp.RunAlreadyExists, match="cannot be retried: the run carries a decision"):
        retry(env)
    assert all_checkpoint_ids(env) == ids and tap.everything(env) == evidence and retry_table_rows(env[1]) is None


def test_retry_is_refused_when_a_decision_exists_only_in_the_action_database(failed):
    """The failed checkpoint shows no decision, but SQLite has one: SQLite is authoritative."""
    state = {**failed.result.state, "status": "running", "errors": []}
    failed.deps.actions.record_decision(state, ap.make_decision(RUN_ID, state["record_id"], state["recommendation_hash"],
                                                                "reject", "Asha Rao", "No."))
    ids, evidence = all_checkpoint_ids(failed.env), failed.evidence()
    with pytest.raises(cp.RunAlreadyExists, match="cannot be retried: a decision is recorded for the run"):
        failed.retry()
    assert all_checkpoint_ids(failed.env) == ids and failed.evidence() == evidence and retry_table_rows(failed.folder) is None


def test_retry_is_refused_when_an_approved_action_exists_without_a_decision(failed):
    """Not inferred from the trigger: the approved action is looked up directly. Here the database was edited by
    hand (trigger removed, row inserted, trigger restored), so the schema check alone would not notice."""
    state = failed.result.state
    conn = sqlite3.connect(failed.deps.actions.database_path)
    trigger_sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'actions_approved_needs_decision'").fetchone()[0]
    conn.execute("DROP TRIGGER actions_approved_needs_decision")
    conn.execute("INSERT INTO actions VALUES (?,?,?,?,?,?,?,?,?)",
                 (wa.approved_action_key(state["record_id"]), "approved", RUN_ID, state["record_id"],
                  state["recommendation_hash"], wa.decision_key(RUN_ID, state["recommendation_hash"]), None, "{}",
                  "2026-11-22T10:00:00+00:00"))  # names a decision that does not exist (foreign keys off here)
    conn.execute(trigger_sql)
    conn.commit()
    conn.close()
    assert failed.deps.actions.decision_for_run(RUN_ID) is None and len(tap.approved(failed.deps)) == 1
    ids, evidence = all_checkpoint_ids(failed.env), failed.evidence()
    with pytest.raises(cp.CheckpointInconsistent, match="an approved action exists without a decision"):
        failed.retry()
    assert all_checkpoint_ids(failed.env) == ids and failed.evidence() == evidence and retry_table_rows(failed.folder) is None
    assert cp._approved_action_exists(cp.load_run(RUN_ID, failed.deps, failed.folder), failed.deps)


def test_retry_is_refused_for_a_corrupt_checkpoint_which_is_not_replaced(failed):
    path = cp.checkpoint_path(failed.folder)
    for extra in list(failed.folder.glob("*-wal")) + list(failed.folder.glob("*-shm")):
        extra.unlink()
    garbage = b"this is not a sqlite database" * 100
    path.write_bytes(garbage)
    evidence, calls = failed.evidence(), len(failed.fake.calls)
    with pytest.raises(cp.CheckpointUnavailable):
        failed.retry()
    assert path.read_bytes() == garbage and failed.evidence() == evidence and len(failed.fake.calls) == calls
    conn = sqlite3.connect(failed.folder / "foreign.tmp")
    conn.execute("CREATE TABLE something_else (x)")
    conn.commit()
    conn.close()
    path.write_bytes((failed.folder / "foreign.tmp").read_bytes())
    with pytest.raises(cp.CheckpointUnavailable, match="not a PlantGuard checkpoint database"):
        failed.retry()
    assert failed.evidence() == evidence


@pytest.mark.parametrize("claim", ["approved", "rejected"])
def test_retry_is_refused_for_inconsistent_checkpoint_evidence(failed, claim):
    """The failed checkpoint is edited to claim a decision that the action database does not hold."""
    state = failed.result.state
    approval = ap.make_decision(RUN_ID, state["record_id"], state["recommendation_hash"],
                                "approve" if claim == "approved" else "reject", "Mallory", "" if claim == "approved" else "x")
    tap.forge(failed.env, RUN_ID, {"approval_status": claim, "approval": approval}, "request_review")
    ids, evidence, calls = all_checkpoint_ids(failed.env), failed.evidence(), len(failed.fake.calls)
    with pytest.raises(cp.CheckpointInconsistent, match="not recorded in the action database"):
        failed.retry()
    with pytest.raises(cp.RunAlreadyExists):  # without the flag it is simply an existing run
        cp.start_run(RECORD(), failed.deps, failed.folder)
    assert all_checkpoint_ids(failed.env) == ids and failed.evidence() == evidence and len(failed.fake.calls) == calls
    assert retry_table_rows(failed.folder) is None


def test_retry_is_refused_for_an_invalid_or_foreign_stored_state(failed):
    tap.forge(failed.env, RUN_ID, {"schema_version": 2}, "request_review")
    with pytest.raises(cp.CheckpointIncompatible, match="schema_version 2"):
        failed.retry()
    assert retry_table_rows(failed.folder) is None
    snapshot = cp.RunSnapshot(RUN_ID, {**failed.result.state, "record_id": "PLANTGUARD-00077",
                                       "run_id": st.run_id_for("PLANTGUARD-00077")}, (), False, None, "x")
    assert cp._retry_refusal(snapshot, st.initial_state(RECORD()), failed.deps) == "the stored run does not belong to this record"


def test_retry_is_refused_while_the_run_lock_is_held(failed, trace):
    ids, evidence, before = all_checkpoint_ids(failed.env), failed.evidence(), list(trace)
    with locks.run_lock(failed.deps.lock_dir, RUN_ID):
        with pytest.raises(locks.RunBusy):
            failed.retry()
    assert all_checkpoint_ids(failed.env) == ids and failed.evidence() == evidence and trace == before
    assert retry_table_rows(failed.folder) is None
    assert failed.retry().waiting  # and it works once the lock is free


def test_retry_is_never_the_default_and_a_failed_run_is_not_restarted_by_start_or_resume(failed, trace):
    ids, evidence, before = all_checkpoint_ids(failed.env), failed.evidence(), list(trace)
    with pytest.raises(cp.RunAlreadyExists, match="was not overwritten"):
        cp.start_run(RECORD(), failed.deps, failed.folder)
    resumed = cp.resume_run(RUN_ID, failed.deps, failed.folder)
    assert resumed.state == failed.result.state and resumed.invocations == 0
    assert all_checkpoint_ids(failed.env) == ids and failed.evidence() == evidence and trace == before
    assert retry_table_rows(failed.folder) is None


# ---------------------------------------------------------------- accepted retries (required tests 9, 10, 13, 14)


def test_retry_is_accepted_after_a_failure_before_any_decision(env, trace, monkeypatch):
    real = wn.context_node
    monkeypatch.setattr(wn, "context_node", lambda state, deps: (_ for _ in ()).throw(RuntimeError("register offline")))
    first = tap.start(env)
    assert first.state["status"] == "failed" and first.state["errors"][-1]["kind"] == "node_exception"
    assert tg.db_rows(env[0]) == [] and not first.waiting
    monkeypatch.setattr(wn, "context_node", real)
    again = retry(env, clock=lambda: T2)
    assert again.waiting and (again.state["status"], again.state["run_id"]) == ("awaiting_approval", RUN_ID)  # same run ID
    assert again.state["errors"] == [] and again.state["actions"][0]["status"] == "created"
    assert len(tg.db_rows(env[0])) == 1 and len(tg.queue(env[0])) == 1 and tap.decisions(env[0]) == []
    one, two = cp.run_history(RUN_ID, env[0], env[1])
    assert (one.status, one.errors, two.status) == ("failed", (("context", "node_exception"),), "awaiting_approval")
    assert tap.decide(env, again).state["outcome"] == "approved_recorded"


def test_retry_after_a_review_queue_failure_succeeds_once_the_queue_is_writable_without_duplicates(failed, trace):
    assert len(tg.db_rows(failed.deps)) == 1 and tg.queue(failed.deps) == []  # the row exists, the queue line does not
    still = failed.retry(deps=failed.broken)  # the queue is STILL unwritable: the retry fails the same way
    assert still.state["status"] == "failed" and still.state["errors"][-1]["kind"] == "review_queue_unavailable"
    assert still.state["actions"][0]["status"] == "existing" and len(tg.db_rows(failed.deps)) == 1
    ok = failed.retry()
    state = ok.state
    assert ok.waiting and (state["status"], state["approval_status"], state["errors"]) == ("awaiting_approval", "pending", [])
    assert state["run_id"] == failed.result.state["run_id"] == RUN_ID and state["record_id"] == "PLANTGUARD-00042"
    assert state["actions"] == [{**failed.result.state["actions"][0], "status": "existing"}]  # the SAME review request
    (row,), (line,) = tg.db_rows(failed.deps), tg.queue(failed.deps)
    assert row[1] == "request_human_review" and row[6] == line["review_id"] == state["actions"][0]["review_id"]
    assert tap.decisions(failed.deps) == [] and tap.approved(failed.deps) == []
    assert [a.status for a in failed.history()] == ["failed", "failed", "awaiting_approval"]
    with pytest.raises(cp.RunAlreadyExists, match="not finished"):
        failed.retry()  # it is waiting now: no further retry
    done = tap.decide(failed.env, ok)
    assert done.state["outcome"] == "approved_recorded" and len(tg.queue(failed.deps)) == 1
    assert len([r for r in tg.db_rows(failed.deps) if r[1] == "request_human_review"]) == 1 and len(tap.approved(failed.deps)) == 1


# ---------------------------------------------------------------- history and the audit record (required tests 11, 12)


def test_repeated_retries_preserve_every_earlier_checkpoint(failed):
    original_ids = all_checkpoint_ids(failed.env)
    original_final = failed.history()[0].final_checkpoint_id
    failed.retry(deps=failed.broken)
    after_one = all_checkpoint_ids(failed.env)
    failed.retry(deps=failed.broken)
    after_two = all_checkpoint_ids(failed.env)
    failed.retry()
    after_three = all_checkpoint_ids(failed.env)
    assert after_one[:len(original_ids)] == original_ids and after_two[:len(after_one)] == after_one
    assert after_three[:len(after_two)] == after_two and len(after_three) > len(after_two) > len(after_one) > len(original_ids)
    assert len(set(after_three)) == len(after_three)  # appended only: no ID reused, none removed
    history = failed.history()
    assert [a.number for a in history] == [1, 2, 3, 4] and [a.is_latest for a in history] == [False, False, False, True]
    assert [a.status for a in history] == ["failed", "failed", "failed", "awaiting_approval"]
    # the original failed state can still be loaded, exactly as it was when it failed
    assert history[0].final_checkpoint_id == original_final
    assert st.to_graph_state(st.validate_state(state_at(failed.env, original_final))) == failed.result.state
    for attempt in history[:3]:
        old = state_at(failed.env, attempt.final_checkpoint_id)
        assert old["status"] == "failed" and old["errors"][-1]["kind"] == "review_queue_unavailable"
    # the latest state is the retried run; the history is where the failures are
    latest = cp.load_run(RUN_ID, failed.deps, failed.folder)
    assert latest.state["status"] == "awaiting_approval" and latest.state["errors"] == []
    assert latest.checkpoint_id == history[-1].final_checkpoint_id


def test_the_retry_audit_record_is_persisted_and_readable(failed):
    assert retry_table_rows(failed.folder) is None  # nothing is recorded until a retry is accepted
    (only,) = failed.history()
    assert (only.number, only.started, only.status, only.finished, only.is_latest, only.retries) == (1, True, "failed", True, True, ())
    assert only.errors == (("request_review", "review_queue_unavailable"),) and only.started_at
    failed.retry(deps=failed.broken)
    failed.retry()
    one, two, three = failed.history()
    assert one.retries == () and len(two.retries) == 1 and len(three.retries) == 1
    r2, r3 = two.retries[0], three.retries[0]
    assert (r2.run_id, r2.record_id, r2.attempt, r2.failed_attempt) == (RUN_ID, "PLANTGUARD-00042", 2, 1)
    assert (r3.run_id, r3.record_id, r3.attempt, r3.failed_attempt) == (RUN_ID, "PLANTGUARD-00042", 3, 2)
    assert r2.failed_checkpoint_id == one.final_checkpoint_id and r3.failed_checkpoint_id == two.final_checkpoint_id
    assert r2.failed_errors == r3.failed_errors == (("request_review", "review_queue_unavailable"),)
    assert r2.accepted_at == r3.accepted_at == "2026-11-22T12:00:00+00:00" and r3.retry_id > r2.retry_id
    assert state_at(failed.env, r2.failed_checkpoint_id)["status"] == "failed"  # the record points at a real checkpoint
    rows = retry_table_rows(failed.folder)
    assert [(r[1], r[3], r[4]) for r in rows] == [(RUN_ID, 2, 1), (RUN_ID, 3, 2)]
    conn = sqlite3.connect(cp.checkpoint_path(failed.folder))  # append-only
    for statement in (f"UPDATE {cp.RETRY_TABLE} SET attempt = 9", f"DELETE FROM {cp.RETRY_TABLE}"):
        with pytest.raises(sqlite3.IntegrityError, match="append_only"):
            conn.execute(statement)
    conn.close()
    assert failed.history() == (one, two, three)  # reading changes nothing
    # the retry is not written into the workflow state: its error list keeps its documented meaning (node errors)
    assert three.is_latest and cp.load_run(RUN_ID, failed.deps, failed.folder).state["errors"] == []
    assert set(cp.load_run(RUN_ID, failed.deps, failed.folder).state) == set(st.WorkflowState.model_fields)


def test_run_history_is_read_only_and_refuses_an_unknown_run(env, trace):
    with pytest.raises(cp.RunNotFound):
        cp.run_history(RUN_ID, env[0], env[1])
    assert not env[1].exists()
    first = tap.start(env)
    before, evidence = list(trace), tap.everything(env)
    (only,) = cp.run_history(RUN_ID, env[0], env[1])
    assert (only.number, only.status, only.finished, only.retries) == (1, "awaiting_approval", False, ())
    with pytest.raises(cp.RunNotFound):
        cp.run_history(st.run_id_for("PLANTGUARD-00077"), env[0], env[1])
    assert trace == before and tap.everything(env) == evidence and retry_table_rows(env[1]) is None
    assert cp.load_run(RUN_ID, env[0], env[1]).state == first.state


def test_retry_true_on_a_run_that_does_not_exist_is_an_ordinary_first_start(env):
    first = retry(env)
    assert first.waiting and retry_table_rows(env[1]) is None
    (only,) = cp.run_history(RUN_ID, env[0], env[1])
    assert only.number == 1 and only.retries == ()


# ---------------------------------------------------------------- required test 15 and integrity


def test_a_retry_with_a_different_recommendation_cannot_overwrite_the_original_action(failed, monkeypatch):
    original_rows = tg.db_rows(failed.deps)
    original_hash = failed.result.state["recommendation_hash"]
    tn.patch_answer(monkeypatch, tn.answered(text=OTHER_TEXT))
    changed = failed.retry()
    assert changed.state["status"] == "failed" and not changed.waiting
    assert changed.state["recommendation_hash"] != original_hash
    assert [(e["node"], e["kind"]) for e in changed.state["errors"]] == [("request_review", "action_conflict")]
    assert changed.state["actions"] == []  # the conflicting attempt did not adopt the stored request
    assert tg.db_rows(failed.deps) == original_rows and original_rows[0][4] == original_hash  # the row is untouched
    assert tg.queue(failed.deps) == [] and tap.decisions(failed.deps) == [] and tap.approved(failed.deps) == []
    tn.patch_answer(monkeypatch, tn.answered())
    again = failed.retry()  # the original recommendation again: the original request is adopted
    assert again.waiting and again.state["recommendation_hash"] == original_hash
    assert tg.db_rows(failed.deps) == original_rows and len(tg.queue(failed.deps)) == 1
    assert [(a.number, a.status) for a in failed.history()] == [(1, "failed"), (2, "failed"), (3, "awaiting_approval")]
    assert failed.history()[2].retries[0].failed_errors == (("request_review", "action_conflict"),)


def test_a_retry_never_creates_a_decision_or_an_approved_action_and_first_decision_still_wins(failed):
    failed.retry(deps=failed.broken)
    ok = failed.retry()
    assert tap.decisions(failed.deps) == [] and tap.approved(failed.deps) == []
    assert not (failed.out / wa.APPROVED_MIRROR).exists() and not (failed.out / wa.DECISIONS_MIRROR).exists()
    for _ in range(2):  # reconciliation still creates no evidence
        assert failed.deps.actions.reconcile().clean
    assert tap.decisions(failed.deps) == [] and tap.approved(failed.deps) == []
    assert failed.deps.actions.decision_for_run(RUN_ID) is None and failed.deps.actions.integrity_violations() == ()
    resumed = cp.resume_run(RUN_ID, failed.deps, failed.folder)
    assert resumed.waiting and resumed.invocations == 0  # a retry does not make the run resumable without a decision
    with pytest.raises(wa.DecisionRejected):
        tap.decide(failed.env, ok, recommendation_hash="9" * 64)
    done = tap.decide(failed.env, ok, "reject")
    assert done.state["outcome"] == "rejected" and len(tap.decisions(failed.deps)) == 1 and tap.approved(failed.deps) == []
    with pytest.raises(wa.DecisionConflict, match="first valid decision stands"):
        tap.decide(failed.env, ok, "approve")
    with pytest.raises(cp.RunAlreadyExists):
        failed.retry()
    assert len(failed.history()) == 3 and tap.approved(failed.deps) == []


# ---------------------------------------------------------------- a retry that is interrupted


def test_a_retry_stopped_after_it_was_recorded_but_before_its_first_checkpoint_is_unambiguous(failed, monkeypatch):
    real = cp._invoke
    monkeypatch.setattr(cp, "_invoke", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))  # the process "dies"
    with pytest.raises(KeyboardInterrupt):
        failed.retry()
    monkeypatch.setattr(cp, "_invoke", real)
    one, two = failed.history()
    assert (one.status, one.is_latest) == ("failed", True) and (two.number, two.started, two.checkpoint_ids) == (2, False, ())
    assert len(two.retries) == 1 and two.retries[0].failed_checkpoint_id == one.final_checkpoint_id
    assert cp.load_run(RUN_ID, failed.deps, failed.folder).state == failed.result.state  # the run is still the failed run
    assert tap.decisions(failed.deps) == [] and len(tg.db_rows(failed.deps)) == 1
    ok = failed.retry()  # still eligible; the second request is for the same attempt number and is recorded too
    assert ok.waiting
    one, two = failed.history()
    assert (two.number, two.started, two.status, two.is_latest) == (2, True, "awaiting_approval", True)
    assert [r.attempt for r in two.retries] == [2, 2] and len(tg.db_rows(failed.deps)) == 1 and len(tg.queue(failed.deps)) == 1


def test_a_retry_stopped_between_two_nodes_is_continued_by_resume_not_by_another_retry(failed, monkeypatch, trace):
    real = wg.request_review_node
    monkeypatch.setattr(wg, "request_review_node", lambda state, store: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        failed.retry()
    monkeypatch.setattr(wg, "request_review_node", real)
    one, two = failed.history()
    assert (two.status, two.finished, two.is_latest, len(two.retries)) == ("running", False, True, 1)
    with pytest.raises(cp.RunAlreadyExists, match="not finished"):
        failed.retry()  # half-done is not failed: it must be resumed, not started a third time
    assert len(failed.history()) == 2 and len(retry_table_rows(failed.folder)) == 1
    resumed = cp.resume_run(RUN_ID, failed.deps, failed.folder)
    assert resumed.waiting and resumed.state["actions"][0]["status"] == "existing"
    assert len(tg.db_rows(failed.deps)) == 1 and len(tg.queue(failed.deps)) == 1 and tap.decisions(failed.deps) == []


# ---------------------------------------------------------------- real processes: lock, restart, crash


def wait_for(path: Path, seconds: float = 60) -> None:
    deadline = time.monotonic() + seconds
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} never appeared"
        time.sleep(0.05)


def test_retry_across_processes_lock_restart_and_audit_record(tmp_path):
    a = tr.step(tmp_path, "start", queue_blocked=True)
    assert a["ok"] and a["status"] == "failed" and a["errors"] == [["request_review", "review_queue_unavailable"]]
    assert len(tr.reviews(tmp_path)) == 1 and tr.queue(tmp_path) == []

    holder = tr.spawn(tmp_path, "hold_lock", run_id=tr.RUN_ID)  # ANOTHER process holds the run lock
    wait_for(tmp_path / "held")
    busy = tr.finish(tr.spawn(tmp_path, "start", retry_failed=True))
    assert not busy["ok"] and busy["error"] == "RunBusy" and tr.nodes(tmp_path, busy["pid"]) == []
    plain = tr.finish(tr.spawn(tmp_path, "start"))
    assert not plain["ok"] and plain["error"] == "RunBusy"
    (tmp_path / "release").write_text("go", encoding="utf-8")
    assert tr.finish(holder)["ok"]
    history = tr.step(tmp_path, "history", run_id=tr.RUN_ID)
    assert [(x["number"], x["status"], x["retries"]) for x in history["attempts"]] == [(1, "failed", [])]  # nothing changed

    refused = tr.step(tmp_path, "start")  # a new process without the flag
    assert not refused["ok"] and refused["error"] == "RunAlreadyExists"
    b = tr.step(tmp_path, "start", retry_failed=True)  # a new process retries with a writable queue
    assert b["ok"] and b["waiting"] and (b["run_id"], b["status"]) == (a["run_id"], "awaiting_approval")
    assert b["actions"] == [["request_human_review", "existing"]] and b["hash"] == a["hash"] and b["pid"] != a["pid"]
    assert len(tr.reviews(tmp_path)) == 1 and len(tr.queue(tmp_path)) == 1 and tr.decisions(tmp_path) == []

    seen = tr.step(tmp_path, "history", run_id=tr.RUN_ID)  # read by yet another process
    one, two = seen["attempts"]
    assert (one["status"], one["is_latest"], two["status"], two["is_latest"]) == ("failed", False, "awaiting_approval", True)
    (record,) = two["retries"]
    assert (record["run_id"], record["record_id"], record["attempt"], record["failed_attempt"]) == (a["run_id"], "PLANTGUARD-00042", 2, 1)
    assert record["failed_checkpoint_id"] == one["checkpoints"][-1] and record["failed_errors"] == a["errors"]
    assert history["attempts"][0]["checkpoints"] == one["checkpoints"]  # the failed attempt's checkpoints are intact

    again = tr.step(tmp_path, "start", retry_failed=True)
    assert not again["ok"] and again["error"] == "RunAlreadyExists"  # waiting: not retryable
    c = tr.step(tmp_path, "approve", **tr.binding(b))
    assert c["ok"] and c["outcome"] == "approved_recorded"
    tr.assert_exactly_one_approval(tmp_path, b)
    final = tr.step(tmp_path, "start", retry_failed=True)
    assert not final["ok"] and final["error"] == "RunAlreadyExists"
    assert len(tr.step(tmp_path, "history", run_id=tr.RUN_ID)["attempts"]) == 2
    tr.assert_exactly_one_approval(tmp_path, b)


@pytest.mark.parametrize("point", ["before_review", "after_review_action"])
def test_a_process_killed_during_a_retry_leaves_a_safe_resumable_run(tmp_path, point):
    a = tr.step(tmp_path, "start", queue_blocked=True)
    assert a["status"] == "failed"
    dead = tr.crash(tmp_path, "start", point, retry_failed=True)
    seen = tr.step(tmp_path, "history", run_id=tr.RUN_ID)
    one, two = seen["attempts"]
    assert (one["status"], two["status"], two["finished"], two["is_latest"], len(two["retries"])) == ("failed", "running", False, True, 1)
    assert tr.decisions(tmp_path) == [] and tr.approved(tmp_path) == [] and len(tr.reviews(tmp_path)) == 1
    retry_again = tr.step(tmp_path, "start", retry_failed=True)
    assert not retry_again["ok"] and retry_again["error"] == "RunAlreadyExists"  # half-done is not failed
    undecidable = tr.step(tmp_path, "approve", **tr.binding(a))
    assert not undecidable["ok"] and undecidable["error"] == "DecisionRejected" and tr.decisions(tmp_path) == []
    b = tr.step(tmp_path, "resume", run_id=tr.RUN_ID)
    assert b["ok"] and b["waiting"] and b["actions"] == [["request_human_review", "existing"]]
    assert tr.nodes(tmp_path, b["pid"]) == ["request_review", "await_approval"] and b["intake_model_calls"] == 0
    assert len(tr.reviews(tmp_path)) == 1 and len(tr.queue(tmp_path)) == 1
    assert len(tr.step(tmp_path, "history", run_id=tr.RUN_ID)["attempts"]) == 2
    assert [n for p, n in tr.trace(tmp_path) if p == dead["pid"]][:4] == tr.P3_NODES
    c = tr.step(tmp_path, "reject", **tr.binding(b), note="Closed after the interrupted retry.")
    assert c["outcome"] == "rejected" and len(tr.decisions(tmp_path)) == 1 and tr.approved(tmp_path) == []
