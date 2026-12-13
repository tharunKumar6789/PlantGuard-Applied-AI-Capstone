"""M6 P6: team runs across real operating-system processes, including processes that die
(src/capstone/workflows/team_graph.py, team_runner.py; design docs/m6_phase0_design.md §13.2).

Every command (start, resume, approve, reject) is a separate Python process over one temporary state folder. A crash
is a real ``os._exit`` at a chosen point; the next process continues from what is on disk. Offline: the M4 answer and
the lookups are the stand-ins of team_run_helpers; no model, no network.

What is proven, row by row of the design's recovery table: whatever the crash point, resuming ends with the run where
the evidence in the database says it is, with at most one mock purchase record, never one without the approval, and
recovery never writes a decision or a confirmation of its own."""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import team_run_helpers as h  # noqa: E402
import pg_helpers as pg  # noqa: E402
from capstone.schemas import state as st  # noqa: E402

PATHS = json.dumps([str(ROOT / "src"), str(ROOT), str(ROOT / "tests"), str(ROOT / "tests" / "integration"), str(ROOT / "tests" / "unit")])
RUN_ID = st.run_id_for(h.record()["record_id"])
pytestmark = pg.requires("runtime_seed")  # team_run_helpers.team_deps reads the seeded runtime copy
TABLES = ("decisions", "actions", "m6_drafts", "m6_confirmations", "m6_purchase_records", "m6_purchase_lines")

WORKER = textwrap.dedent("""
    import json, os, sys, time
    sys.path[:0] = json.loads(sys.argv[1])
    from pathlib import Path
    import team_run_helpers as h
    from capstone.schemas import state as st
    from capstone.tools import procurement_actions as pa
    from capstone.tools import workflow_actions as wa
    from capstone.workflows import checkpoints as cp
    from capstone.workflows import locks
    from capstone.workflows import team_graph as tg
    from capstone.workflows import team_runner as trn

    folder, command, crash, approver = Path(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5]
    h.set_answer(h.cite())
    deps = h.team_deps(folder, h.erp())
    checkpoints = folder / "checkpoints"
    raw = h.record()
    run_id = st.run_id_for(raw["record_id"])

    def die(*args, **kwargs):
        os._exit(7)

    def then_die(method):
        def call(self, *args, **kwargs):
            method(self, *args, **kwargs)
            os._exit(7)
        return call

    if crash == "in_role":                      # row 1: during a role, before the draft is stored
        tg.ProcurementRole.run = die
    elif crash == "after_draft_row":            # row 2: the draft row is committed, its checkpoint is not
        pa.ProcurementStore.store_draft = then_die(pa.ProcurementStore.store_draft)
    elif crash == "after_confirmation":         # row 5: the confirmation is committed, the M5 decision is not
        wa.ActionStore.record_decision = die
    elif crash == "after_decision":             # row 6: approved, before the purchase record
        pa.ProcurementStore.ensure_purchase_record = die
    elif crash == "in_purchase_transaction":    # row 7: inside the purchase transaction
        original = pa.ProcurementStore._event
        def event(conn, run, kind, at, **more):
            if kind == "purchase_created":
                os._exit(7)
            return original(conn, run, kind, at, **more)
        pa.ProcurementStore._event = staticmethod(event)
    elif crash == "after_purchase_row":         # row 8: the purchase record is committed, its checkpoint is not
        pa.ProcurementStore.ensure_purchase_record = then_die(pa.ProcurementStore.ensure_purchase_record)

    while crash == "race" and not (folder / "go").exists():
        time.sleep(0.005)
    out = {"command": command, "approver": approver}
    try:
        if command == "start":
            result = trn.start_team_run(raw, deps, checkpoints)
        elif command == "resume":
            result = trn.resume_team_run(run_id, deps, checkpoints)
        else:
            state = trn.load_team_run(run_id, deps, checkpoints).state
            shown = trn.approval_request(state, deps)
            draft_hash = shown["procurement"]["draft_hash"] if command == "approve" else None
            result = trn.decide_team_run(run_id, deps, checkpoints, decision=command, record_id=state["record_id"],
                                         recommendation_hash_value=state["workflow"]["recommendation_hash"],
                                         approver=approver, note="" if command == "approve" else "Not now.",
                                         draft_hash=draft_hash)
        state, record = result.state, result.state["purchase_record"]
        out.update(outcome="ok", status=state["team_status"], waiting=result.waiting, invocations=result.invocations,
                   workflow_outcome=state["workflow"]["outcome"], purchase=record and record["status"],
                   draft_stored=state["draft_stored"] and state["draft_stored"]["status"],
                   errors=[[e["kind"], e["detail"]] for e in state["team_errors"]])
    except locks.RunBusy:
        out.update(outcome="busy")
    except (wa.DecisionConflict, pa.DraftConflict) as error:
        out.update(outcome="conflict", reason=getattr(error, "code", "decision_conflict"))
    except (wa.DecisionRejected, pa.ProcurementRejected, cp.CheckpointError) as error:
        out.update(outcome="refused", reason=type(error).__name__)
    print(json.dumps(out), flush=True)
""")


def spawn(folder: Path, command: str, crash: str = "-", approver: str = h.ASHA) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", WORKER, PATHS, str(folder), command, crash, approver],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def run(folder: Path, command: str, approver: str = h.ASHA) -> dict:
    out, err = spawn(folder, command, "-", approver).communicate(timeout=240)
    assert out.strip(), err[-3000:]
    return json.loads(out.strip().splitlines()[-1])


def killed(folder: Path, command: str, crash: str) -> None:
    worker = spawn(folder, command, crash)
    _, err = worker.communicate(timeout=240)
    assert worker.returncode == 7, f"expected the worker to die with exit code 7, got {worker.returncode}: {err[-2000:]}"


def counts(folder: Path) -> dict:
    return {table: len(h.rows(folder, table)) for table in TABLES}


def expect(folder: Path, **wanted) -> None:
    have = counts(folder)
    assert {key: have[key] for key in wanted} == wanted, have


# ---------------------------------------------------------------- the straight path, one process per command


def test_start_approve_and_resume_in_separate_processes_give_one_record(tmp_path):
    started = run(tmp_path, "start")
    assert (started["status"], started["waiting"], started["draft_stored"]) == ("awaiting_approval", True, "created")
    expect(tmp_path, decisions=0, actions=1, m6_drafts=1, m6_confirmations=0, m6_purchase_records=0)
    waiting = run(tmp_path, "resume")  # row 3: before the approval, resume keeps waiting and runs nothing
    assert (waiting["waiting"], waiting["invocations"]) == (True, 0)
    expect(tmp_path, decisions=0, actions=1, m6_confirmations=0, m6_purchase_records=0)
    approved = run(tmp_path, "approve")
    assert (approved["status"], approved["workflow_outcome"], approved["purchase"], approved["errors"]) == (
        "completed", "approved_recorded", "created", [])
    expect(tmp_path, decisions=1, actions=2, m6_drafts=1, m6_confirmations=1, m6_purchase_records=1, m6_purchase_lines=1)
    snapshot = {table: h.rows(tmp_path, table) for table in TABLES + ("m6_events", "m6_rechecks")}
    for command in ("resume", "approve", "resume"):  # rows 9 and 10: repeated approval and resume after completion
        again = run(tmp_path, command)
        assert (again["status"], again["invocations"], again["purchase"]) == ("completed", 0, "created")
    assert run(tmp_path, "reject")["outcome"] == "conflict"  # the first decision stands
    assert run(tmp_path, "start")["outcome"] == "refused"  # an existing run is never started again
    assert {table: h.rows(tmp_path, table) for table in TABLES + ("m6_events", "m6_rechecks")} == snapshot


def test_a_rejection_in_another_process_ends_the_run_with_nothing_bought(tmp_path):
    run(tmp_path, "start")
    rejected = run(tmp_path, "reject")
    assert (rejected["status"], rejected["workflow_outcome"], rejected["purchase"]) == ("completed", "rejected", None)
    expect(tmp_path, decisions=1, actions=1, m6_confirmations=0, m6_purchase_records=0)
    assert run(tmp_path, "approve")["outcome"] in ("conflict", "refused")
    expect(tmp_path, decisions=1, m6_confirmations=0, m6_purchase_records=0)


# ---------------------------------------------------------------- crashes before the approval


def test_a_crash_during_a_role_is_resumed_from_the_last_completed_step(tmp_path):
    killed(tmp_path, "start", "in_role")
    expect(tmp_path, decisions=0, actions=0, m6_drafts=0)
    resumed = run(tmp_path, "resume")
    assert (resumed["status"], resumed["waiting"], resumed["draft_stored"]) == ("awaiting_approval", True, "created")
    assert resumed["invocations"] >= 1 and run(tmp_path, "approve")["purchase"] == "created"
    expect(tmp_path, m6_drafts=1, m6_purchase_records=1)


def test_a_crash_after_the_draft_row_adopts_the_same_draft(tmp_path):
    killed(tmp_path, "start", "after_draft_row")
    expect(tmp_path, m6_drafts=1, actions=0, decisions=0)  # the draft is stored; no review request yet
    resumed = run(tmp_path, "resume")
    assert (resumed["waiting"], resumed["draft_stored"]) == (True, "existing")  # adopted, not stored twice
    expect(tmp_path, m6_drafts=1, actions=1)
    assert [e[2] for e in h.rows(tmp_path, "m6_events")] == ["draft_stored"]
    assert run(tmp_path, "approve")["purchase"] == "created"


# ---------------------------------------------------------------- crashes between confirmation, approval and purchase


def test_a_crash_after_the_confirmation_leaves_the_run_waiting_and_only_the_same_approver_can_finish(tmp_path):
    run(tmp_path, "start")
    killed(tmp_path, "approve", "after_confirmation")
    expect(tmp_path, m6_confirmations=1, decisions=0, m6_purchase_records=0)
    waiting = run(tmp_path, "resume")
    assert (waiting["waiting"], waiting["invocations"]) == (True, 0)  # a confirmation is not a decision
    other = run(tmp_path, "approve", h.VIKRAM)
    assert other["outcome"] == "conflict" and other["reason"] == "confirmation_conflict"
    expect(tmp_path, m6_confirmations=1, decisions=0, m6_purchase_records=0)
    finished = run(tmp_path, "approve", h.ASHA)
    assert (finished["status"], finished["purchase"]) == ("completed", "created")
    expect(tmp_path, m6_confirmations=1, decisions=1, m6_purchase_records=1)


def test_a_rejection_after_a_confirmation_makes_the_confirmation_inert(tmp_path):
    run(tmp_path, "start")
    killed(tmp_path, "approve", "after_confirmation")
    rejected = run(tmp_path, "reject")
    assert (rejected["status"], rejected["workflow_outcome"], rejected["purchase"]) == ("completed", "rejected", None)
    expect(tmp_path, m6_confirmations=1, decisions=1, m6_purchase_records=0)


@pytest.mark.parametrize("crash, records_after_crash, purchase_status", [
    ("after_decision", 0, "created"),            # row 6
    ("in_purchase_transaction", 0, "created"),   # row 7
    ("after_purchase_row", 1, "existing"),       # row 8
])
def test_a_crash_between_approval_and_the_final_checkpoint_ends_with_exactly_one_record(
        tmp_path, crash, records_after_crash, purchase_status):
    run(tmp_path, "start")
    killed(tmp_path, "approve", crash)
    expect(tmp_path, decisions=1, actions=2, m6_confirmations=1, m6_purchase_records=records_after_crash,
           m6_purchase_lines=records_after_crash)  # the approval is on disk; the record is all or nothing
    m5_rows = (h.rows(tmp_path, "decisions"), h.rows(tmp_path, "actions"))
    resumed = run(tmp_path, "resume")
    assert (resumed["status"], resumed["workflow_outcome"], resumed["purchase"], resumed["errors"]) == (
        "completed", "approved_recorded", purchase_status, [])
    expect(tmp_path, decisions=1, actions=2, m6_confirmations=1, m6_purchase_records=1, m6_purchase_lines=1)
    for command in ("resume", "approve"):
        again = run(tmp_path, command)
        assert (again["status"], again["invocations"]) == ("completed", 0)
    expect(tmp_path, decisions=1, actions=2, m6_confirmations=1, m6_purchase_records=1, m6_purchase_lines=1)
    assert (h.rows(tmp_path, "decisions"), h.rows(tmp_path, "actions")) == m5_rows  # recovery wrote no M5 row
    assert [e[2] for e in h.rows(tmp_path, "m6_events")].count("purchase_created") == 1


# ---------------------------------------------------------------- several processes at once


def test_concurrent_approvals_of_one_run_create_one_decision_and_one_record(tmp_path):
    run(tmp_path, "start")
    workers = [spawn(tmp_path, "approve", "race") for _ in range(6)]
    (tmp_path / "go").write_text("go", encoding="utf-8")
    results = []
    for worker in workers:
        out, err = worker.communicate(timeout=300)
        assert worker.returncode == 0, err[-3000:]
        results.append(json.loads(out.strip().splitlines()[-1]))
    assert {r["outcome"] for r in results} <= {"ok", "busy"} and any(r["outcome"] == "ok" for r in results)
    assert all(r["status"] == "completed" and r["purchase"] in ("created", "existing") for r in results if r["outcome"] == "ok")
    expect(tmp_path, decisions=1, actions=2, m6_confirmations=1, m6_purchase_records=1, m6_purchase_lines=1)
    final = run(tmp_path, "resume")
    assert (final["status"], final["invocations"], final["purchase"]) == ("completed", 0, "created")


def test_approve_racing_reject_ends_with_one_decision_and_a_record_only_for_the_approval(tmp_path):
    run(tmp_path, "start")
    workers = [spawn(tmp_path, command, "race") for command in ("approve", "reject") * 3]
    (tmp_path / "go").write_text("go", encoding="utf-8")
    for worker in workers:
        _, err = worker.communicate(timeout=300)
        assert worker.returncode == 0, err[-3000:]
    ((_, _, _, _, decision, *_),) = h.rows(tmp_path, "decisions")
    final = run(tmp_path, "resume")
    assert final["status"] == "completed"
    if decision == "approve":
        assert final["purchase"] in ("created", "existing"), final
        expect(tmp_path, decisions=1, m6_purchase_records=1, m6_purchase_lines=1)
    else:
        assert final["purchase"] is None and final["workflow_outcome"] == "rejected"
        expect(tmp_path, decisions=1, m6_purchase_records=0, m6_purchase_lines=0)
