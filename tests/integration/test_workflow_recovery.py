"""M5 P6: restart, crash recovery and races with REAL operating-system processes (design §8.1, §8.2, §25).

Every step of every test is a separate Python process (tests/integration/workflow_process_driver.py) that performs one
workflow command and exits - or is terminated abruptly with ``os._exit`` at a named point, which skips all cleanup
exactly as a kill or a power cut would. The next step is a NEW process that sees only what is on disk: the SQLite
checkpoint file, the action database, the review queue and the lock files, all under pytest's temporary directory.

Offline; no model, no network. The production runtime folders are not written (checked at the end of the module).

What is proven: checkpoints survive the process; completed nodes never run again in a later process; a decision is
applied exactly once whatever the crash point; an uncommitted decision leaves no trace; concurrent and conflicting
decisions produce exactly one decision and at most one approved action; reconciliation creates no approval evidence."""

import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "unit"))
import test_workflow_actions as ta  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402

DRIVER = ROOT / "tests" / "integration" / "workflow_process_driver.py"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
OUTPUTS, CHECKPOINTS = ROOT / "runtime/outputs", ROOT / "runtime/checkpoints"
pytestmark = pytest.mark.skipif(not (MEMORY_DB.is_file() and (ROOT / "runtime/mock_api/assets.json").is_file()),
                                reason="runtime data not present (seed_runtime, memory seed)")
CRASH = {"before_decision": 41, "mid_transaction": 42, "after_decision_commit": 43, "in_execute_approved": 44,
         "after_checkpoint": 45, "after_review_action": 46, "before_review": 47, "in_record_rejection": 48}
P3_NODES = ["intake", "context", "recommend", "risk_route"]
RUN_ID = st.run_id_for("PLANTGUARD-00042")


def tree(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size) for p in Path(path).rglob("*") if p.is_file())


def memory_dir_state(folder):
    """The memory folder without SQLite's empty WAL side files. A mode=ro reader of a WAL database creates an empty
    -wal and a -shm (the WAL index) on its first open and cannot remove them; only a read-write close does. They hold
    no data. A -wal with frames would hold a write, so it stays in the comparison."""
    return [(name, size) for name, size in tree(folder)
            if not (name.endswith("-shm") or (name.endswith("-wal") and size == 0))]


@pytest.fixture(scope="module", autouse=True)
def production_folders_are_untouched():
    before = (hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest(), tree(OUTPUTS), tree(CHECKPOINTS), memory_dir_state(MEMORY_DB.parent))
    yield
    assert (hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest(), tree(OUTPUTS), tree(CHECKPOINTS), memory_dir_state(MEMORY_DB.parent)) == before


# ---------------------------------------------------------------- process helpers


def spawn(folder: Path, command: str, **options) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, str(DRIVER), str(folder), command, json.dumps(options)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def finish(process: subprocess.Popen, expect_exit: int = 0) -> dict:
    out, err = process.communicate(timeout=240)
    assert process.returncode == expect_exit, f"exit {process.returncode}\n{err[-3000:]}"
    # PIDs are the ones the workers report themselves (pids.log): on Windows the venv python.exe is a launcher that
    # starts the interpreter as a child process, so ``process.pid`` is not the worker's PID.
    if expect_exit != 0:  # crashes are never run concurrently: the last PID logged is the dead worker's
        folder = Path(process.args[2])
        return {"pid": int((folder / "pids.log").read_text(encoding="utf-8").split()[-1]), "crashed": True}
    return json.loads(out.strip().splitlines()[-1])


def step(folder: Path, command: str, **options) -> dict:
    """One command in one new process. A run lock still held by a process that was just killed is released by the
    operating system after a short delay (see the P4 lock test), so a 'busy' answer right after a crash is retried."""
    deadline = time.monotonic() + 20
    while True:
        result = finish(spawn(folder, command, **options))
        if result.get("error") != "RunBusy" or time.monotonic() > deadline:
            return result
        time.sleep(0.2)


def crash(folder: Path, command: str, point: str, **options) -> dict:
    return finish(spawn(folder, command, crash=point, **options), expect_exit=CRASH[point])


def binding(started: dict, **overrides) -> dict:
    values = {"run_id": started["run_id"], "record_id": started["record_id"], "hash": started["hash"]}
    values.update(overrides)
    return values


def table(folder: Path, name: str) -> list:
    path = folder / "out" / wa.ACTIONS_DB_FILE
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT * FROM {name}").fetchall()
    finally:
        conn.close()


def decisions(folder):
    return table(folder, "decisions")


def approved(folder):
    return [r for r in table(folder, "actions") if r[1] == "approved"]


def reviews(folder):
    return [r for r in table(folder, "actions") if r[1] == "request_human_review"]


def queue(folder):
    path = folder / "out" / "human_review_requests.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.is_file() else []


def trace(folder: Path) -> list[tuple[int, str]]:
    path = folder / "trace.log"
    if not path.is_file():
        return []
    return [(int(pid), node) for pid, node in (line.split() for line in path.read_text(encoding="utf-8").splitlines())]


def nodes(folder, pid=None):
    return [node for p, node in trace(folder) if pid is None or p == pid]


def assert_exactly_one_approval(folder, started, approver="Asha Rao"):
    (d,), (a,) = decisions(folder), approved(folder)
    assert (d[1], d[2], d[3], d[4], d[5]) == (started["run_id"], started["record_id"], started["hash"], "approve", approver)
    assert a[5] == d[0] and (a[2], a[3], a[4]) == (started["run_id"], started["record_id"], started["hash"])
    assert len(reviews(folder)) == 1 and len(queue(folder)) == 1
    mirror = (folder / "out" / wa.APPROVED_MIRROR).read_text(encoding="utf-8").splitlines()
    assert len(mirror) == 1


def assert_p3_nodes_ran_once_in(folder, pid):
    """The model-backed nodes ran exactly once, in the starting process, and never again in any later process."""
    assert [(p, n) for p, n in trace(folder) if n in P3_NODES] == [(pid, n) for n in P3_NODES]
    assert nodes(folder).count("request_review") == 1


# ---------------------------------------------------------------- restart from another process (required test 4, 5)


def test_start_approve_and_resume_in_three_separate_processes(tmp_path):
    a = step(tmp_path, "start")
    assert a["ok"] and a["waiting"] and (a["status"], a["approval_status"]) == ("awaiting_approval", "pending")
    assert a["run_id"] == RUN_ID and a["request"]["can_approve"] and a["intake_model_calls"] == 1
    assert nodes(tmp_path, a["pid"]) == [*P3_NODES, "request_review", "await_approval"]
    assert decisions(tmp_path) == [] and approved(tmp_path) == []

    shown = step(tmp_path, "show", run_id=RUN_ID)  # another process reads the stored run
    assert shown["ok"] and shown["waiting"] and shown["hash"] == a["hash"] and nodes(tmp_path, shown["pid"]) == []

    b = step(tmp_path, "approve", **binding(a))
    assert b["ok"] and (b["status"], b["outcome"], b["approval_status"]) == ("completed", "approved_recorded", "approved")
    assert b["pid"] != a["pid"] and b["intake_model_calls"] == 0
    assert nodes(tmp_path, b["pid"]) == ["await_approval", "execute_approved"]  # nothing before the interrupt ran again
    assert b["actions"] == [["request_human_review", "created"], ["approved", "existing"]]
    assert_exactly_one_approval(tmp_path, a)

    before = (trace(tmp_path), decisions(tmp_path), table(tmp_path, "actions"), queue(tmp_path))
    for _ in range(2):  # required test 5: repeated resume after completion, each in yet another process
        c = step(tmp_path, "resume", run_id=RUN_ID)
        assert c["ok"] and c["invocations"] == 0 and c["outcome"] == "approved_recorded" and c["approval"] == b["approval"]
        assert c["pid"] not in (a["pid"], b["pid"]) and nodes(tmp_path, c["pid"]) == [] and c["intake_model_calls"] == 0
    again = step(tmp_path, "approve", **binding(a), approver="Someone Else")  # a replayed approval command
    assert again["ok"] and again["invocations"] == 0 and again["approval"]["approver"] == "Asha Rao"
    assert (trace(tmp_path), decisions(tmp_path), table(tmp_path, "actions"), queue(tmp_path)) == before
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


def test_start_and_reject_in_separate_processes(tmp_path):
    a = step(tmp_path, "start")
    b = step(tmp_path, "reject", **binding(a), note="Wait for the planned stop.")
    assert b["ok"] and (b["status"], b["outcome"], b["approval_status"]) == ("completed", "rejected", "rejected")
    assert nodes(tmp_path, b["pid"]) == ["await_approval", "record_rejection"]
    assert b["approval"]["note"] == "Wait for the planned stop." and b["actions"] == [["request_human_review", "created"]]
    assert len(decisions(tmp_path)) == 1 and decisions(tmp_path)[0][4] == "reject" and approved(tmp_path) == []
    assert not (tmp_path / "out" / wa.APPROVED_MIRROR).exists()
    c = step(tmp_path, "resume", run_id=RUN_ID)
    assert c["invocations"] == 0 and c["outcome"] == "rejected" and nodes(tmp_path, c["pid"]) == []
    late = step(tmp_path, "approve", **binding(a))  # required test 7, sequential form: approval after rejection
    assert not late["ok"] and late["error"] == "DecisionConflict" and approved(tmp_path) == []
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


def test_another_process_can_neither_restart_a_pending_run_nor_resume_a_missing_one(tmp_path):
    missing = step(tmp_path, "resume", run_id=RUN_ID)
    assert not missing["ok"] and missing["error"] == "RunNotFound"
    assert not (tmp_path / "checkpoints").exists() and trace(tmp_path) == [] and missing["intake_model_calls"] == 0
    a = step(tmp_path, "start")
    again = step(tmp_path, "start", record={"raw_text": "A different report for the same record."})
    assert not again["ok"] and again["error"] == "RunAlreadyExists" and again["intake_model_calls"] == 0
    assert nodes(tmp_path, again["pid"]) == []
    unknown = step(tmp_path, "resume", run_id=st.run_id_for("PLANTGUARD-00077"))
    assert not unknown["ok"] and unknown["error"] == "RunNotFound" and nodes(tmp_path, unknown["pid"]) == []
    shown = step(tmp_path, "show", run_id=RUN_ID)
    assert shown["waiting"] and shown["hash"] == a["hash"]  # the pending run is exactly as it was
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


# ---------------------------------------------------------------- required test 1: crash before decision persistence


def test_crash_before_the_decision_is_stored_leaves_the_run_pending_and_decidable(tmp_path):
    a = step(tmp_path, "start")
    crash(tmp_path, "approve", "before_decision", **binding(a))
    assert decisions(tmp_path) == [] and approved(tmp_path) == []
    shown = step(tmp_path, "show", run_id=RUN_ID)
    assert shown["waiting"] and (shown["status"], shown["approval_status"], shown["approval"]) == ("awaiting_approval", "pending", None)
    resumed = step(tmp_path, "resume", run_id=RUN_ID)  # no decision on file: resume keeps waiting and runs nothing
    assert resumed["waiting"] and resumed["invocations"] == 0 and nodes(tmp_path, resumed["pid"]) == []
    b = step(tmp_path, "reject", **binding(a), note="Changed my mind after the interruption.")  # free to decide either way
    assert b["outcome"] == "rejected" and len(decisions(tmp_path)) == 1 and approved(tmp_path) == []
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


def test_a_process_killed_inside_the_decision_transaction_leaves_no_decision(tmp_path):
    """The decision row was inserted but not committed when the process died: SQLite rolls it back."""
    a = step(tmp_path, "start")
    crash(tmp_path, "approve", "mid_transaction", **binding(a))
    assert decisions(tmp_path) == [] and approved(tmp_path) == [] and len(reviews(tmp_path)) == 1
    assert not (tmp_path / "out" / wa.DECISIONS_MIRROR).exists()
    assert step(tmp_path, "show", run_id=RUN_ID)["waiting"]
    b = step(tmp_path, "approve", **binding(a))
    assert b["ok"] and b["outcome"] == "approved_recorded"
    assert_exactly_one_approval(tmp_path, a)
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


# ---------------------------------------------------------------- required test 2: crash after commit, before checkpoint


def test_crash_after_the_decision_commit_but_before_the_checkpoint_update(tmp_path):
    a = step(tmp_path, "start")
    crash(tmp_path, "approve", "after_decision_commit", **binding(a))
    assert_exactly_one_approval(tmp_path, a)  # decision and action are both on disk ...
    shown = step(tmp_path, "show", run_id=RUN_ID)
    assert (shown["status"], shown["approval_status"], shown["approval"]) == ("awaiting_approval", "pending", None)  # ... the checkpoint is not

    conflict = step(tmp_path, "reject", **binding(a), note="Too late.")  # the stored decision cannot be replaced
    assert not conflict["ok"] and conflict["error"] == "DecisionConflict" and nodes(tmp_path, conflict["pid"]) == []

    b = step(tmp_path, "resume", run_id=RUN_ID)  # exactly the stored decision is applied, without asking again
    assert b["ok"] and (b["status"], b["outcome"]) == ("completed", "approved_recorded")
    assert b["approval"]["approver"] == "Asha Rao" and b["actions"][1] == ["approved", "existing"]
    assert nodes(tmp_path, b["pid"]) == ["await_approval", "execute_approved"] and b["invocations"] == 1
    c = step(tmp_path, "resume", run_id=RUN_ID)
    assert c["invocations"] == 0 and nodes(tmp_path, c["pid"]) == []
    assert_exactly_one_approval(tmp_path, a)
    assert nodes(tmp_path).count("execute_approved") == 1
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


def test_the_same_decision_command_after_that_crash_completes_the_run_without_a_second_record(tmp_path):
    a = step(tmp_path, "start")
    crash(tmp_path, "reject", "after_decision_commit", **binding(a), note="Not during this shift.")
    assert len(decisions(tmp_path)) == 1 and approved(tmp_path) == []
    b = step(tmp_path, "reject", **binding(a), note="Typed again after the crash.", approver="Someone Else")
    assert b["ok"] and b["outcome"] == "rejected"
    assert (b["approval"]["approver"], b["approval"]["note"]) == ("Asha Rao", "Not during this shift.")  # the first record
    assert nodes(tmp_path, b["pid"]) == ["await_approval", "record_rejection"]
    assert len(decisions(tmp_path)) == 1 and approved(tmp_path) == []


# ---------------------------------------------------------------- required test 3: crash after the checkpoint update


def test_crash_after_the_decision_checkpoint_before_the_action_is_reported(tmp_path):
    """The checkpoint already says 'approved' (await_approval finished); the process dies entering execute_approved."""
    a = step(tmp_path, "start")
    dead = crash(tmp_path, "approve", "in_execute_approved", **binding(a))
    assert_exactly_one_approval(tmp_path, a)
    assert nodes(tmp_path, dead["pid"]) == ["await_approval"]
    shown = step(tmp_path, "show", run_id=RUN_ID)
    assert (shown["status"], shown["approval_status"], shown["outcome"]) == ("running", "approved", None)
    assert shown["actions"] == [["request_human_review", "created"]]
    b = step(tmp_path, "resume", run_id=RUN_ID)
    assert b["ok"] and b["outcome"] == "approved_recorded" and b["actions"][1] == ["approved", "existing"]
    assert nodes(tmp_path, b["pid"]) == ["execute_approved"]  # only the unfinished node; await_approval did not run again
    assert_exactly_one_approval(tmp_path, a)
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])


def test_crash_after_the_final_checkpoint_before_the_result_is_reported(tmp_path):
    a = step(tmp_path, "start")
    dead = crash(tmp_path, "approve", "after_checkpoint", **binding(a))
    assert nodes(tmp_path, dead["pid"]) == ["await_approval", "execute_approved"]
    before = (trace(tmp_path), decisions(tmp_path), table(tmp_path, "actions"), queue(tmp_path))
    for command, options in (("resume", {"run_id": RUN_ID}), ("approve", binding(a)), ("show", {"run_id": RUN_ID})):
        b = step(tmp_path, command, **options)
        assert b["ok"] and (b["status"], b["outcome"]) == ("completed", "approved_recorded") and b["invocations"] == 0
        assert nodes(tmp_path, b["pid"]) == []
    assert (trace(tmp_path), decisions(tmp_path), table(tmp_path, "actions"), queue(tmp_path)) == before
    assert_exactly_one_approval(tmp_path, a)


def test_crash_during_the_rejection_node_is_finished_by_resume(tmp_path):
    a = step(tmp_path, "start")
    crash(tmp_path, "reject", "in_record_rejection", **binding(a), note="No.")
    b = step(tmp_path, "resume", run_id=RUN_ID)
    assert b["outcome"] == "rejected" and nodes(tmp_path, b["pid"]) == ["record_rejection"]
    assert len(decisions(tmp_path)) == 1 and approved(tmp_path) == []


# ---------------------------------------------------------------- crashes before the approval stage (design T-R4)


def test_crash_after_the_review_request_is_written_but_before_its_checkpoint(tmp_path):
    dead = crash(tmp_path, "start", "after_review_action")
    assert len(reviews(tmp_path)) == 1 and len(queue(tmp_path)) == 1 and decisions(tmp_path) == []
    assert nodes(tmp_path, dead["pid"]) == [*P3_NODES, "request_review"]  # it ran, wrote, and was never checkpointed
    restart = step(tmp_path, "start")  # a new start must not overwrite the half-done run
    assert not restart["ok"] and restart["error"] == "RunAlreadyExists"
    b = step(tmp_path, "resume", run_id=RUN_ID)
    assert b["ok"] and b["waiting"] and b["actions"] == [["request_human_review", "existing"]]  # adopted, not duplicated
    assert nodes(tmp_path, b["pid"]) == ["request_review", "await_approval"] and b["intake_model_calls"] == 0
    assert len(reviews(tmp_path)) == 1 and len(queue(tmp_path)) == 1
    c = step(tmp_path, "approve", **binding(b))
    assert c["outcome"] == "approved_recorded"
    assert_exactly_one_approval(tmp_path, b)
    assert [(p, n) for p, n in trace(tmp_path) if n in P3_NODES] == [(dead["pid"], n) for n in P3_NODES]


def test_crash_before_the_review_request_then_resume_writes_it_once(tmp_path):
    dead = crash(tmp_path, "start", "before_review")
    assert table(tmp_path, "actions") == [] and queue(tmp_path) == []
    undecidable = step(tmp_path, "approve", run_id=RUN_ID, record_id="PLANTGUARD-00042",
                       hash=step(tmp_path, "show", run_id=RUN_ID)["hash"])
    assert not undecidable["ok"] and undecidable["error"] == "DecisionRejected" and decisions(tmp_path) == []  # not waiting yet
    b = step(tmp_path, "resume", run_id=RUN_ID)
    assert b["waiting"] and b["actions"] == [["request_human_review", "created"]]
    assert nodes(tmp_path, b["pid"]) == ["request_review", "await_approval"]
    assert len(reviews(tmp_path)) == 1 and len(queue(tmp_path)) == 1 and nodes(tmp_path, dead["pid"]) == P3_NODES


# ---------------------------------------------------------------- required test 8: binding, from another process


def test_invalid_run_record_or_recommendation_binding_is_refused_across_processes(tmp_path):
    a = step(tmp_path, "start")
    other = step(tmp_path, "start", record={"record_id": "PLANTGUARD-00077", "event_id": "VPW-E-000077"})
    wrong = [
        (binding(a, run_id=st.run_id_for("PLANTGUARD-09999")), "RunNotFound"),
        (binding(a, run_id="RUN-nonsense"), "RunNotFound"),
        (binding(a, run_id=other["run_id"]), "DecisionRejected"),  # another run's ID with this run's record and hash
        (binding(a, record_id=other["record_id"]), "DecisionRejected"),
        (binding(a, hash="9" * 64), "DecisionRejected"),
        (binding(a, hash=st.recommendation_hash({"status": "answered", "text": "Other text.", "citations": [
            {"chunk_id": "manual-conv-belt#s4-01", "doc_slug": "manual-conv-belt"}]})), "DecisionRejected"),
    ]
    for command in ("approve", "reject"):
        for options, error in wrong:
            result = step(tmp_path, command, **options, note="x")
            assert not result["ok"] and result["error"] == error, (command, options, result)
            assert nodes(tmp_path, result["pid"]) == []
    for extra in ({"approver": ""}, {"approver": "   "}):
        assert step(tmp_path, "approve", **binding(a), **extra)["error"] == "DecisionRejected"
    for note in ("", "   "):
        assert step(tmp_path, "reject", **binding(a), note=note)["error"] == "DecisionRejected"
    assert decisions(tmp_path) == [] and approved(tmp_path) == []
    for run in (a, other):
        assert step(tmp_path, "show", run_id=run["run_id"])["waiting"]
    assert step(tmp_path, "approve", **binding(a))["outcome"] == "approved_recorded"
    assert [d[1] for d in decisions(tmp_path)] == [a["run_id"]] and [r[2] for r in approved(tmp_path)] == [a["run_id"]]
    assert step(tmp_path, "show", run_id=other["run_id"])["waiting"]


# ---------------------------------------------------------------- required test 9: missing recommendation, abstention


@pytest.mark.parametrize("answer, generated", [("error", False), ("abstained", True)])
def test_a_run_without_an_approvable_recommendation_can_only_be_rejected_across_processes(tmp_path, answer, generated):
    a = step(tmp_path, "start", answer=answer)
    assert a["ok"] and a["waiting"] and a["hash"]
    assert a["request"]["can_approve"] is False and a["request"]["allowed_decisions"] == ["reject"]
    assert a["request"]["recommendation_generated"] is generated and a["request"]["recommendation_status"] == "abstained"
    if not generated:
        assert a["request"]["recommendation"] == "" and ["recommend", "recommendation_failed"] in a["errors"]
    refused = step(tmp_path, "approve", **binding(a))
    assert not refused["ok"] and refused["error"] == "DecisionRejected" and "only an answered" in refused["message"]
    blank = step(tmp_path, "reject", **binding(a), note=" ")
    assert not blank["ok"] and blank["error"] == "DecisionRejected"
    assert decisions(tmp_path) == [] and approved(tmp_path) == [] and step(tmp_path, "show", run_id=RUN_ID)["waiting"]
    b = step(tmp_path, "reject", **binding(a), note="No usable recommendation; closed for manual follow-up.")
    assert b["ok"] and (b["status"], b["outcome"]) == ("completed", "rejected")
    assert nodes(tmp_path, b["pid"]) == ["await_approval", "record_rejection"]
    assert len(decisions(tmp_path)) == 1 and approved(tmp_path) == []
    assert not (tmp_path / "out" / wa.APPROVED_MIRROR).exists()
    late = step(tmp_path, "approve", **binding(a))
    assert not late["ok"] and approved(tmp_path) == []


# ---------------------------------------------------------------- required test 10: reconciliation


def test_reconciliation_never_creates_approval_evidence(tmp_path):
    a = step(tmp_path, "start")
    for options in ({}, {"run_id": RUN_ID}):  # a pending run: nothing to adopt, nothing invented
        report = step(tmp_path, "reconcile", **options)
        assert report["ok"] and report["clean"] and report["violations"] == []
    assert decisions(tmp_path) == [] and approved(tmp_path) == []
    assert step(tmp_path, "show", run_id=RUN_ID)["waiting"]
    resumed = step(tmp_path, "resume", run_id=RUN_ID)
    assert resumed["waiting"] and resumed["invocations"] == 0  # reconciling did not make the run resumable

    crash(tmp_path, "approve", "after_decision_commit", **binding(a))  # a real decision, checkpoint still pending
    before = (decisions(tmp_path), table(tmp_path, "actions"))
    (tmp_path / "out" / wa.APPROVED_MIRROR).unlink()  # and a lost mirror
    report = step(tmp_path, "reconcile")
    assert report["clean"] and (decisions(tmp_path), table(tmp_path, "actions")) == before  # rows unchanged
    assert len((tmp_path / "out" / wa.APPROVED_MIRROR).read_text(encoding="utf-8").splitlines()) == 1  # mirror regenerated
    assert step(tmp_path, "show", run_id=RUN_ID)["status"] == "awaiting_approval"  # reconcile does not move the run
    assert step(tmp_path, "resume", run_id=RUN_ID)["outcome"] == "approved_recorded"
    assert_exactly_one_approval(tmp_path, a)


def test_reconciliation_recreates_a_lost_queue_line_but_no_decision(tmp_path):
    a = step(tmp_path, "start")
    (tmp_path / "out" / "human_review_requests.jsonl").unlink()
    report = step(tmp_path, "reconcile")
    assert report["ok"] and report["recreated"] == [RUN_ID] and len(queue(tmp_path)) == 1
    assert decisions(tmp_path) == [] and approved(tmp_path) == [] and len(reviews(tmp_path)) == 1
    assert step(tmp_path, "resume", run_id=a["run_id"])["waiting"]


# ---------------------------------------------------------------- required test 6: concurrent approval attempts

WORKERS = 6


def gather(processes) -> list[dict]:
    return [finish(p) for p in processes]


def test_concurrent_approvals_of_the_same_run_produce_one_decision_and_one_action(tmp_path):
    a = step(tmp_path, "start")
    go = tmp_path / "go"
    workers = [spawn(tmp_path, "approve", **binding(a), approver=f"Approver {i}", wait_for=str(go)) for i in range(WORKERS)]
    time.sleep(6)  # let every process finish importing and reach the gate
    go.write_text("go", encoding="utf-8")
    results = gather(workers)
    succeeded = [r for r in results if r["ok"]]
    assert succeeded and all(r["error"] == "RunBusy" for r in results if not r["ok"])  # busy processes changed nothing
    assert all((r["status"], r["outcome"]) == ("completed", "approved_recorded") for r in succeeded)
    assert len({json.dumps(r["approval"], sort_keys=True) for r in succeeded}) == 1  # everyone reports the same decision
    (d,) = decisions(tmp_path)
    assert d[5] == succeeded[0]["approval"]["approver"] and d[5].startswith("Approver ")
    assert_exactly_one_approval(tmp_path, a, approver=d[5])
    assert nodes(tmp_path).count("execute_approved") == 1 and sum(r["invocations"] for r in succeeded) == 1
    assert_p3_nodes_ran_once_in(tmp_path, a["pid"])
    final = step(tmp_path, "resume", run_id=RUN_ID)
    assert final["invocations"] == 0 and final["outcome"] == "approved_recorded"


# ---------------------------------------------------------------- required test 7: conflicting approval and rejection


def test_concurrent_approval_and_rejection_of_the_same_run_produce_exactly_one_decision(tmp_path):
    a = step(tmp_path, "start")
    go = tmp_path / "go"
    workers = [spawn(tmp_path, "approve" if i % 2 == 0 else "reject", **binding(a), note="Rejected in the race.",
                     wait_for=str(go)) for i in range(WORKERS)]
    time.sleep(6)
    go.write_text("go", encoding="utf-8")
    results = gather(workers)
    (d,) = decisions(tmp_path)
    winner = d[4]
    expected_outcome = "approved_recorded" if winner == "approve" else "rejected"
    for r in results:
        if r["ok"]:
            assert r["command"] == winner and r["outcome"] == expected_outcome  # only the winning kind ever succeeds
        else:
            assert r["error"] in ("RunBusy", "DecisionConflict")
            assert r["error"] != "DecisionConflict" or r["command"] != winner
    assert any(r["ok"] for r in results)
    assert len(approved(tmp_path)) == (1 if winner == "approve" else 0)
    assert nodes(tmp_path).count("execute_approved") + nodes(tmp_path).count("record_rejection") == 1
    final = step(tmp_path, "resume", run_id=RUN_ID)
    assert final["outcome"] == expected_outcome and final["invocations"] == 0
    loser = step(tmp_path, "reject" if winner == "approve" else "approve", **binding(a), note="Afterwards.")
    assert not loser["ok"] and loser["error"] == "DecisionConflict" and len(decisions(tmp_path)) == 1


def store_race(folder: Path, kinds: list[str]) -> list[dict]:
    """The store method alone in several processes at once: NO run lock, no graph. The database must decide."""
    store = ta.make_store(folder)
    store.request_review(ta.pending_state())
    go = folder / "go"
    workers = [spawn(folder, "store_decision", decision=kind, approver=f"Approver {i}", wait_for=str(go))
               for i, kind in enumerate(kinds)]
    time.sleep(5)
    go.write_text("go", encoding="utf-8")
    return gather(workers)


def test_without_the_run_lock_the_database_alone_admits_one_approval(tmp_path):
    results = store_race(tmp_path, ["approve"] * 8)
    assert all(r["ok"] for r in results)
    assert [r["created"] for r in results].count(True) == 1  # one process wrote; the others got the existing records
    assert len({r["approver"] for r in results}) == 1 and all(r["has_action"] for r in results)
    store = ta.make_store(tmp_path)
    assert len(ta.rows(store, "decisions")) == 1 and len([r for r in ta.rows(store) if r[1] == "approved"]) == 1
    assert store.integrity_violations() == ()


def test_without_the_run_lock_the_database_alone_admits_one_of_two_conflicting_decisions(tmp_path):
    results = store_race(tmp_path, ["approve", "reject"] * 4)
    store = ta.make_store(tmp_path)
    (d,) = ta.rows(store, "decisions")
    winner = d[4]
    created = [r for r in results if r.get("created")]
    assert len(created) == 1 and created[0]["decision"] == winner
    for r in results:
        if r["ok"]:
            assert r["decision"] == winner and r["approver"] == d[5]  # same kind: the existing record
        else:
            assert r["error"] == "DecisionConflict" and r["existing"] == winner  # the other kind: refused
    assert sum(1 for r in results if not r["ok"]) == 4
    assert len([r for r in ta.rows(store) if r[1] == "approved"]) == (1 if winner == "approve" else 0)
    assert store.integrity_violations() == ()


# ---------------------------------------------------------------- damaged checkpoint, seen by a new process


def test_a_new_process_fails_safely_on_a_corrupt_checkpoint_file(tmp_path):
    a = step(tmp_path, "start")
    folder = tmp_path / "checkpoints"
    for extra in list(folder.glob("*-wal")) + list(folder.glob("*-shm")):
        extra.unlink()
    garbage = b"not a database" * 400
    (folder / "plantguard_workflow.sqlite3").write_bytes(garbage)
    for command, options in (("resume", {"run_id": RUN_ID}), ("approve", binding(a)), ("show", {"run_id": RUN_ID}), ("start", {})):
        result = step(tmp_path, command, **options)
        assert not result["ok"] and result["error"] == "CheckpointUnavailable" and nodes(tmp_path, result["pid"]) == []
    assert (folder / "plantguard_workflow.sqlite3").read_bytes() == garbage  # not repaired, not replaced
    assert decisions(tmp_path) == [] and approved(tmp_path) == [] and len(reviews(tmp_path)) == 1
