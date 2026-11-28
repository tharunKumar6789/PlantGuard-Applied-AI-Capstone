"""M6 P5: several real operating-system processes on one procurement store, and processes that die in the middle
(src/capstone/tools/procurement_actions.py).

Each worker is a separate Python process started with ``subprocess``; racers wait for a "go" file so that they hit
the store together. Everything lives under pytest's temporary directory. Offline; no model, no network.

What is proven: the database alone gives exactly one purchase record per run and one record per part number, whoever
arrives first; a loser is told so and writes nothing but its refusal event; a process killed before, inside or after
the purchase transaction leaves a state from which the next attempt ends with exactly one record."""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "unit"))
import procurement_helpers as ph  # noqa: E402
import team_helpers as th  # noqa: E402
from capstone.tools import procurement_actions as pa  # noqa: E402

WORKERS = 8
PATHS = json.dumps([str(ROOT / "src"), str(ROOT), str(ROOT / "tests" / "unit")])

WORKER = textwrap.dedent("""
    import json, os, sys, time
    sys.path[:0] = json.loads(sys.argv[1])
    from pathlib import Path
    import procurement_helpers as ph
    from capstone.tools import procurement_actions as pa
    from capstone.tools import workflow_actions as wa

    folder, mode, number, arg = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5]
    env = ph.Env(folder)
    env.clock.advance(60)  # later than everything the parent process recorded
    run = env.run(number)
    if mode == "crash_before":  # dies after the re-check is recorded, before the purchase transaction starts
        pa.ProcurementStore._create = lambda *a, **k: os._exit(7)
    elif mode == "crash_during":  # dies inside the transaction: record and lines inserted, nothing committed
        original = pa.ProcurementStore._event
        def event(conn, run_id, kind, at, **more):
            if kind == "purchase_created":
                os._exit(7)
            return original(conn, run_id, kind, at, **more)
        pa.ProcurementStore._event = staticmethod(event)
    elif mode == "crash_after":  # dies after the commit, before any answer or mirror
        pa.ProcurementStore.refresh_mirror = lambda self: os._exit(7)
    while mode in ("create", "confirm", "decide") and not (folder / "go").exists():
        time.sleep(0.005)
    out = {"number": number, "arg": arg}
    try:
        if mode == "confirm":
            out.update(outcome="created" if run.confirm(arg).created else "existing")
        elif mode == "decide":
            out.update(outcome="created" if run.decide(arg, note="" if arg == "approve" else "no").created else "existing")
        else:
            result = run.create()
            out.update(outcome=result.outcome.value, reason=result.reason,
                       key=result.record.purchase_key if result.record else None)
    except pa.DraftConflict as error:
        out.update(outcome="conflict", reason=error.code)
    except wa.DecisionConflict as error:
        out.update(outcome="conflict", reason=error.existing.decision.value)
    print(json.dumps(out), flush=True)
""")


def start(folder: Path, mode: str, number: int = 0, arg: str = "-") -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", WORKER, PATHS, str(folder), mode, str(number), arg],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def race(folder: Path, jobs) -> list[dict]:
    workers = [start(folder, *job) for job in jobs]
    (folder / "go").write_text("go", encoding="utf-8")
    results = []
    for worker in workers:
        out, err = worker.communicate(timeout=240)
        assert worker.returncode == 0, err[-3000:]
        results.append(json.loads(out.strip().splitlines()[-1]))
    return results


def crash(folder: Path, mode: str) -> None:
    out, err = start(folder, mode).communicate(timeout=240)
    assert "Traceback" not in err, err[-3000:]


def killed(folder: Path, mode: str) -> None:
    worker = start(folder, mode)
    worker.communicate(timeout=240)
    assert worker.returncode == 7, f"the worker was expected to die with exit code 7, not {worker.returncode}"


# ---------------------------------------------------------------- one record per run


def test_concurrent_processes_creating_the_same_runs_record_create_exactly_one(tmp_path):
    env = ph.Env(tmp_path)
    run = env.approved()
    results = race(tmp_path, [("create", 0)] * WORKERS)
    outcomes = [r["outcome"] for r in results]
    assert outcomes.count("created") == 1 and outcomes.count("existing") == WORKERS - 1
    assert {r["key"] for r in results} == {env.store.purchase_record(run.run_id).purchase_key}
    assert env.count("m6_purchase_records") == 1 == env.count("m6_purchase_lines")
    assert [e["kind"] for e in env.store.events()].count("purchase_created") == 1
    # every process that found no record made its own re-check; exactly one of them was used
    assert 1 <= env.count("m6_rechecks") <= WORKERS
    assert env.rows("m6_purchase_records")[0][9] in [r[0] for r in env.rows("m6_rechecks")]
    assert env.store.integrity_violations() == () and env.store.reconcile().clean and env.m5.reconcile().clean
    assert len((tmp_path / pa.PURCHASE_MIRROR).read_text(encoding="utf-8").splitlines()) == 1
    assert not list(tmp_path.glob("*.tmp"))


def test_repeated_races_on_the_same_store_stay_at_one_record(tmp_path):
    env = ph.Env(tmp_path)
    env.approved()
    for _ in range(3):
        (tmp_path / "go").unlink(missing_ok=True)
        race(tmp_path, [("create", 0)] * 4)
    assert env.count("m6_purchase_records") == 1 == env.count("m6_purchase_lines")
    assert [e["kind"] for e in env.store.events()].count("purchase_created") == 1


# ---------------------------------------------------------------- one record per part


def test_two_approved_runs_racing_for_the_same_part_create_one_record_and_nothing_half_written(tmp_path):
    env = ph.Env(tmp_path)
    runs = [env.approved(0), env.approved(1)]
    assert {run.draft.lines[0].part_number for run in runs} == {th.P1}
    results = race(tmp_path, [("create", 0), ("create", 1)] * (WORKERS // 2))
    winners = {r["number"] for r in results if r["outcome"] in ("created", "existing")}
    assert len(winners) == 1
    (winner,) = winners
    for r in results:
        if r["number"] == winner:
            assert r["outcome"] in ("created", "existing")
        else:
            assert (r["outcome"], r["reason"], r["key"]) == ("approved_but_not_created", "duplicate_part", None)
    assert [r["outcome"] for r in results].count("created") == 1
    assert env.count("m6_purchase_records") == 1 == env.count("m6_purchase_lines")
    assert env.store.purchase_record(runs[1 - winner].run_id) is None
    assert env.store.purchased_part_numbers() == (th.P1,)
    refusals = [e for e in env.store.events(runs[1 - winner].run_id) if e["kind"] == "purchase_refused"]
    assert len(refusals) == WORKERS // 2 and {e["reason"] for e in refusals} == {"duplicate_part"}
    assert len(env.rows("decisions")) == 2 and env.m5.integrity_violations() == ()  # both approvals stand, untouched
    assert env.store.integrity_violations() == ()
    assert env.store.reconcile().approved_but_not_created == (runs[1 - winner].run_id,)


# ---------------------------------------------------------------- confirmations and decisions


def test_two_approvers_confirming_at_once_leave_one_confirmation(tmp_path):
    env = ph.Env(tmp_path)
    run = env.run()
    run.store_draft()
    run.request_review()
    results = race(tmp_path, [("confirm", 0, ph.ASHA), ("confirm", 0, ph.VIKRAM)] * (WORKERS // 2))
    ((*_, approver, _at),) = env.rows("m6_confirmations")
    for r in results:
        assert r["outcome"] in ("created", "existing") if r["arg"] == approver else (
            r["outcome"], r["reason"]) == ("conflict", "confirmation_conflict")
    assert [r["outcome"] for r in results].count("created") == 1
    assert [e["kind"] for e in env.store.events()].count("draft_confirmed") == 1


def test_approve_racing_reject_gives_one_decision_and_a_record_only_for_an_approval(tmp_path):
    env = ph.Env(tmp_path)
    run = env.run()
    run.store_draft()
    run.request_review()
    run.confirm()
    results = race(tmp_path, [("decide", 0, "approve"), ("decide", 0, "reject")] * (WORKERS // 2))
    ((_, _, _, _, decision, *_),) = env.rows("decisions")
    assert [r["outcome"] for r in results].count("created") == 1
    assert all(r["outcome"] == "conflict" and r["reason"] == decision for r in results if r["arg"] != decision)
    env.clock.advance(120)
    result = run.create()
    if decision == "approve":
        assert result.created and env.count("m6_purchase_records") == 1
    else:
        assert (result.outcome.value, result.reason) == ("not_approved", "run_rejected")
        assert env.count("m6_purchase_records") == 0


# ---------------------------------------------------------------- a process that dies


@pytest.mark.parametrize("mode, left_behind, then", [("crash_before", 0, "created"), ("crash_during", 0, "created"),
                                                     ("crash_after", 1, "existing")])
def test_a_process_killed_before_inside_or_after_the_purchase_transaction_ends_with_exactly_one_record(
        tmp_path, mode, left_behind, then):
    env = ph.Env(tmp_path)
    run = env.approved()
    m5_before = env.m5_rows()
    killed(tmp_path, mode)
    assert env.count("m6_purchase_records") == left_behind == env.count("m6_purchase_lines")
    assert [e["kind"] for e in env.store.events()].count("purchase_created") == left_behind  # all or nothing
    assert env.count("m6_rechecks") == 1 and env.m5_rows() == m5_before
    env.clock.advance(120)
    restarted = env.reopened()
    assert restarted.stored_draft(run.run_id).draft_hash == run.draft_hash  # recomputed after the restart
    result = run.create(restarted)
    assert result.outcome.value == then and result.record.lines == ((th.P1, 4),)
    for _ in range(3):
        assert run.create(env.reopened()).outcome.value == "existing"
    assert env.count("m6_purchase_records") == 1 == env.count("m6_purchase_lines")
    assert [e["kind"] for e in env.store.events()].count("purchase_created") == 1
    assert env.count("m6_rechecks") == (1 if then == "existing" else 2)  # a new attempt made a new re-check
    assert env.store.integrity_violations() == () and env.store.reconcile().clean and env.m5_rows() == m5_before
    assert len((tmp_path / pa.PURCHASE_MIRROR).read_text(encoding="utf-8").splitlines()) == 1  # repaired by the re-run


def test_a_process_killed_inside_the_transaction_while_another_run_wants_the_same_part(tmp_path):
    env = ph.Env(tmp_path)
    first, second = env.approved(0), env.approved(1)
    killed(tmp_path, "crash_during")  # run 0 dies with its record and line uncommitted
    assert env.count("m6_purchase_lines") == 0
    env.clock.advance(120)
    assert second.create().created  # the part is free: nothing of run 0 was left behind
    result = first.create()
    assert (result.outcome.value, result.reason) == ("approved_but_not_created", "duplicate_part")
    assert [r.run_id for r in env.store.purchase_records()] == [second.run_id]
