"""TEST-ONLY driver for test_workflow_recovery.py (M5 P6). Not a CLI and not part of the application.

One invocation = one operating-system process performing ONE workflow command against the folders it is given:

    python workflow_process_driver.py <folder> <command> <json options>

Commands: start, resume, approve, reject, show, history (every attempt and retry record of a run), reconcile,
hold_lock (take the run lock, create <folder>/held, keep it until <folder>/release exists), store_decision (the store
method alone, without the run lock and without the graph, for database-level races).

Offline: network sockets are blocked; M1 intake uses the fake completion of the M1 tests, the M4 answer function is
replaced by a canned result, the M2 tables and the M3 memory database are opened read-only as in every other
workflow test. Everything written goes under <folder>.

Options: ``record`` (overrides for the intake record), ``answer`` (answered | other | abstained | error),
``record_id``, ``hash``, ``approver``, ``note``, ``retry_failed``, ``queue_blocked`` (the review queue file cannot be
written), ``wait_for`` (start only when this file exists: used to line processes up), and ``crash`` (terminate the
process abruptly with ``os._exit`` at a named point, as a power cut or a kill would).

Every node that executes appends ``<pid> <node>`` to <folder>/trace.log. The last line printed is a JSON result."""

import json
import os
import socket
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT), str(ROOT / "tests" / "unit")]


def _refuse(*args, **kwargs):
    raise RuntimeError("network access attempted during an offline workflow test")


socket.socket.connect = _refuse
socket.create_connection = _refuse

import test_intake_agent as ia  # noqa: E402
import test_workflow_actions as ta  # noqa: E402
import test_workflow_state as ws  # noqa: E402

from capstone.rag import answer as an  # noqa: E402
from capstone.tools import actions as m2_actions  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.tools.registry import ToolDependencies, ToolRegistry  # noqa: E402
from capstone.tools.repository import MockApiRepository  # noqa: E402
from capstone.workflows import approvals as ap  # noqa: E402
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import graph as wg  # noqa: E402
from capstone.workflows import locks  # noqa: E402
from capstone.workflows import nodes as wn  # noqa: E402
from capstone.workflows.config import load_workflow_config  # noqa: E402
from capstone.workflows.history import PlantHistoryReader  # noqa: E402

CRASH_CODES = {"before_decision": 41, "mid_transaction": 42, "after_decision_commit": 43, "in_execute_approved": 44,
               "after_checkpoint": 45, "after_review_action": 46, "before_review": 47, "in_record_rejection": 48}
WHEN = datetime(2026, 11, 22, 11, 0, tzinfo=UTC)

RECORD = {"record_id": "PLANTGUARD-00042", "event_id": "VPW-E-000042", "source": "operator_report",
          "received_at": "2026-07-02T04:12:33Z", "raw_text": "Belt tracking slightly off to the left, running normally.",
          "asset_code": "AIR-COMP", "asset_tag": "VPW-AIR-COMP-01",
          "readings": {"vibration_mm_s": 2.0, "temp_c": 40.0, "pressure_bar": 7.0, "current_a": 9.0}}


def die(point: str) -> None:
    sys.stdout.flush()
    os._exit(CRASH_CODES[point])  # no cleanup, no finally blocks, no atexit: the process is simply gone


def install_trace(folder: Path) -> None:
    log = folder / "trace.log"

    def wrap(module, attribute, name):
        real = getattr(module, attribute)

        def traced(*args, **kwargs):
            with log.open("a", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()} {name}\n")
                handle.flush()
                os.fsync(handle.fileno())
            return real(*args, **kwargs)

        setattr(module, attribute, traced)

    for name in ("intake", "context", "recommend", "risk_route"):
        wrap(wn, f"{name}_node", name)
    for name in ("auto_log", "request_review", "clarify", "refuse"):
        wrap(wg, f"{name}_node", name)
    for name in ("await_approval", "execute_approved", "record_rejection"):
        wrap(ap, f"{name}_node", name)


def install_crash(point: str | None) -> None:
    if point is None:
        return
    assert point in CRASH_CODES, point
    if point == "before_decision":
        wa.ActionStore.record_decision = lambda self, state, decision: die(point)
    elif point == "after_decision_commit":
        real_record = wa.ActionStore.record_decision

        def record_then_die(self, state, decision):
            real_record(self, state, decision)  # decision (+ approved action) committed ...
            die(point)  # ... and the process is gone before the graph is resumed

        wa.ActionStore.record_decision = record_then_die
    elif point == "mid_transaction":
        real_insert = wa.ActionStore._insert_action_row

        def insert_or_die(conn, action):
            if action.action_type.value == "approved":
                die(point)  # the decision row is in the open, uncommitted transaction
            real_insert(conn, action)

        wa.ActionStore._insert_action_row = staticmethod(insert_or_die)
    elif point in ("in_execute_approved", "in_record_rejection"):
        setattr(ap, f"{point[3:]}_node", lambda state, store: die(point))
    elif point == "after_checkpoint":
        real_advance = cp._advance

        def advance_then_die(graph, run_id, deps):
            real_advance(graph, run_id, deps)  # the run is complete in the checkpoint ...
            die(point)  # ... and the process is gone before it could report anything

        cp._advance = advance_then_die
    elif point == "after_review_action":
        real_review = wg.request_review_node

        def review_then_die(state, store):
            real_review(state, store)  # review request committed and queued; this node's checkpoint is never saved
            die(point)

        wg.request_review_node = review_then_die
    elif point == "before_review":
        wg.request_review_node = lambda state, store: die(point)


def install_answer(kind: str) -> None:
    def fake_answer(question, **kwargs):
        if kind == "error":
            raise RuntimeError("the answer pipeline is down")
        if kind == "abstained":
            return an.AnswerResult(question=question, status="abstained", text="The documents do not contain the answer.",
                                   reason="model_insufficient_evidence", model_called=True)
        text = ("Replace the belt and realign both pulleys [manual-conv-belt#s4-01]." if kind == "other"
                else "Check belt tracking and re-tension the belt [manual-conv-belt#s4-01].")
        return an.AnswerResult(
            question=question, status="answered", reason=None, text=text,
            citations=(an.SourceRef("manual-conv-belt#s4-01", "manual-conv-belt", "Main Line Belt Conveyor manual, section 4"),),
            model_called=True, input_tokens=900, output_tokens=40)

    an.answer_question = fake_answer


def build_deps(folder: Path, queue_blocked: bool = False):
    agent, fake = ia.make_agent(ia.EMPTY_EXTRACTION)
    repository = MockApiRepository.from_settings(ia.SETTINGS)
    config = load_workflow_config()
    nodes = wn.WorkflowDeps(config=config, intake_agent=agent, repository=repository,
                            tools=ToolRegistry(ToolDependencies.from_settings(ia.SETTINGS)),
                            history=PlantHistoryReader(ROOT / "runtime/memory/plantguard_memory.sqlite3"),
                            retriever=None, reranker=None, answer_model=None)  # unused: the answer function is canned
    out = folder / "out"
    queue = out / m2_actions.HUMAN_REVIEW_FILE
    if queue_blocked:  # a directory where the queue file should be: the queue line cannot be written
        queue = out / "blocked" / m2_actions.HUMAN_REVIEW_FILE
        queue.mkdir(parents=True, exist_ok=True)
    store = wa.ActionStore(out / wa.ACTIONS_DB_FILE, out, queue, repository, config)
    return wg.GraphDeps(nodes=nodes, actions=store, lock_dir=folder / "locks"), fake


def describe(result) -> dict:
    state = result.state
    return {"run_id": state["run_id"], "record_id": state["record_id"], "hash": state["recommendation_hash"],
            "status": state["status"], "outcome": state["outcome"], "approval_status": state["approval_status"],
            "approval": state["approval"], "actions": [[a["action_type"], a["status"]] for a in state["actions"]],
            "errors": [[e["node"], e["kind"]] for e in state["errors"]], "waiting": result.waiting,
            "request": result.request, "invocations": getattr(result, "invocations", 0)}


def main() -> None:
    folder, command, options = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
    out: dict = {"pid": os.getpid(), "command": command}
    # the worker's own PID: on Windows the venv python.exe is a launcher, so the parent process sees a different one
    with (folder / "pids.log").open("a", encoding="utf-8") as handle:
        handle.write(str(os.getpid()) + "\n")
    if command == "store_decision":  # the store method alone: no run lock, no graph, no checkpoint
        store = ta.make_store(folder)
        state = ta.pending_state()
        decision = ws.decision(state, options["decision"], approver=options.get("approver", "Asha Rao"))
        while not Path(options["wait_for"]).exists():
            time.sleep(0.002)
        try:
            result = store.record_decision(state, decision)
            out.update(ok=True, created=result.created, decision=result.decision.decision.value,
                       approver=result.decision.approver, has_action=result.approved_action is not None)
        except wa.DecisionConflict as error:
            out.update(ok=False, error="DecisionConflict", existing=error.existing.decision.value)
        print(json.dumps(out), flush=True)
        return

    install_trace(folder)
    install_answer(options.get("answer", "answered"))
    install_crash(options.get("crash"))
    deps, fake = build_deps(folder, options.get("queue_blocked", False))
    checkpoints = folder / "checkpoints"
    if command == "hold_lock":
        with locks.run_lock(deps.lock_dir, options["run_id"]):
            (folder / "held").write_text("held", encoding="utf-8")
            deadline = time.monotonic() + 180
            while not (folder / "release").exists() and time.monotonic() < deadline:
                time.sleep(0.01)
        out.update(ok=True)
        print(json.dumps(out), flush=True)
        return
    if options.get("wait_for"):
        while not Path(options["wait_for"]).exists():
            time.sleep(0.002)
    try:
        if command == "start":
            result = cp.start_run({**RECORD, **options.get("record", {})}, deps, checkpoints,
                                  retry_failed=options.get("retry_failed", False), clock=lambda: WHEN)
        elif command == "resume":
            result = cp.resume_run(options["run_id"], deps, checkpoints)
        elif command in ("approve", "reject"):
            result = cp.decide_run(options["run_id"], deps, checkpoints, decision=command,
                                   record_id=options["record_id"], recommendation_hash=options["hash"],
                                   approver=options.get("approver", "Asha Rao"), note=options.get("note", ""),
                                   clock=lambda: WHEN)
        elif command == "show":
            result = cp.load_run(options["run_id"], deps, checkpoints)
        elif command == "history":
            attempts = cp.run_history(options["run_id"], deps, checkpoints)
            out.update(ok=True, attempts=[
                {"number": a.number, "started": a.started, "checkpoints": list(a.checkpoint_ids), "status": a.status,
                 "errors": [list(e) for e in a.errors], "finished": a.finished, "is_latest": a.is_latest,
                 "retries": [{"attempt": r.attempt, "failed_attempt": r.failed_attempt, "run_id": r.run_id,
                              "record_id": r.record_id, "failed_checkpoint_id": r.failed_checkpoint_id,
                              "failed_errors": [list(e) for e in r.failed_errors], "accepted_at": r.accepted_at}
                             for r in a.retries]} for a in attempts])
            print(json.dumps(out), flush=True)
            return
        elif command == "reconcile":
            report = deps.actions.reconcile(options.get("run_id"))
            out.update(ok=True, clean=report.clean, recreated=list(report.review_requests_recreated),
                       violations=list(report.integrity_violations))
            print(json.dumps(out), flush=True)
            return
        else:
            raise SystemExit(f"unknown command {command}")
        out.update(ok=True, intake_model_calls=len(fake.calls), **describe(result))
    except (cp.CheckpointError, wa.ActionStoreError, locks.RunBusy) as error:
        out.update(ok=False, error=type(error).__name__, message=str(error)[:300], intake_model_calls=len(fake.calls))
    print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
