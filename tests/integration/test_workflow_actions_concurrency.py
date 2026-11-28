"""M5 P4: several real operating-system processes attempting the same action at the same time (design §9.1).

Each worker is a separate Python process started with ``subprocess``; all wait for a "go" file so that they hit the
store together. Everything lives under pytest's temporary directory. Offline; no model, no network.

What is proven: the database alone gives exactly one record per action key (the run lock is NOT used in the first
tests), the M2 queue file gets exactly one line and stays readable by M2, a hash race yields one winner and conflicts
for the others, and with the run lock at most one process works on a run at a time."""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "unit"))
import test_workflow_actions as ta  # noqa: E402
from capstone.tools import actions as m2  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402

WORKERS = 8

WORKER = textwrap.dedent("""
    import json, sys, time
    sys.path[:0] = json.loads(sys.argv[1])
    from pathlib import Path
    import test_workflow_actions as t
    from capstone.tools import workflow_actions as wa
    from capstone.workflows import locks

    folder, mode, variant, use_lock = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), sys.argv[5] == "lock"
    store = t.make_store(folder)
    if mode == "log":
        state = t.auto_state(None if variant == 0 else f"Variant {variant}: re-tension the belt [manual-conv-belt#s4-01].")
        action = store.log_minor_issue
    else:
        state = t.pending_state()
        action = store.request_review
    while not (folder / "go").exists():
        time.sleep(0.005)
    out = {"variant": variant}
    try:
        if use_lock:
            with locks.run_lock(folder / "locks", state["run_id"]):
                result = action(state)
                time.sleep(0.3)  # hold the run long enough for the others to arrive
        else:
            result = action(state)
        out.update(outcome="created" if result.created else "existing", key=result.record.action_key,
                   hash=result.record.recommendation_hash, mirror_ok=result.mirror_ok)
    except locks.RunBusy:
        out.update(outcome="busy")
    except wa.ActionConflict as error:
        out.update(outcome="conflict", hash=error.existing.recommendation_hash)
    print(json.dumps(out), flush=True)
""")


def race(folder: Path, mode: str, variants, lock: bool = False) -> list[dict]:
    paths = json.dumps([str(ROOT / "src"), str(ROOT), str(ROOT / "tests" / "unit")])
    ta.make_store(folder).initialize()
    workers = [subprocess.Popen([sys.executable, "-c", WORKER, paths, str(folder), mode, str(v), "lock" if lock else "nolock"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for v in variants]
    (folder / "go").write_text("go", encoding="utf-8")
    results = []
    for worker in workers:
        out, err = worker.communicate(timeout=180)
        assert worker.returncode == 0, err[-3000:]
        results.append(json.loads(out.strip().splitlines()[-1]))
    return results


def test_concurrent_processes_logging_the_same_minor_issue_create_exactly_one_record(tmp_path):
    results = race(tmp_path, "log", [0] * WORKERS)
    outcomes = [r["outcome"] for r in results]
    assert outcomes.count("created") == 1 and outcomes.count("existing") == WORKERS - 1
    assert len({r["key"] for r in results}) == 1 and len({r["hash"] for r in results}) == 1
    store = ta.make_store(tmp_path)
    assert len(ta.rows(store)) == 1
    assert store.reconcile().clean and len(ta.mirror(store)) == 1
    assert not list(tmp_path.glob("*.tmp"))  # no temporary mirror file left behind


def test_concurrent_processes_with_different_recommendations_yield_one_winner_and_conflicts(tmp_path):
    variants = [1, 2, 3, 4, 1, 2, 3, 4]
    results = race(tmp_path, "log", variants)
    outcomes = [r["outcome"] for r in results]
    assert outcomes.count("created") == 1 and "busy" not in outcomes
    winner = next(r for r in results if r["outcome"] == "created")
    row, = ta.rows(ta.make_store(tmp_path))
    assert row[4] == winner["hash"]  # the stored recommendation hash is the winner's
    for r in results:
        if r is winner:
            continue
        if r["variant"] == winner["variant"]:
            assert r["outcome"] == "existing" and r["hash"] == winner["hash"]
        else:
            assert r["outcome"] == "conflict" and r["hash"] == winner["hash"]  # told what already exists; nothing written


def test_concurrent_review_requests_create_one_row_and_one_readable_queue_line(tmp_path):
    results = race(tmp_path, "review", [0] * WORKERS)
    outcomes = [r["outcome"] for r in results]
    assert outcomes.count("created") == 1 and outcomes.count("existing") == WORKERS - 1
    assert all(r["mirror_ok"] for r in results)
    store = ta.make_store(tmp_path)
    assert len(ta.rows(store)) == 1 and len(ta.queue_lines(store)) == 1
    stored = m2._read_store(Path(store.review_store_path))  # the unchanged M2 reader still accepts its own file
    assert list(stored) == [ta.rows(store)[0][6]]
    report = store.reconcile()
    assert report.clean and report.review_requests_recreated == () and len(ta.queue_lines(store)) == 1


@pytest.mark.parametrize("mode", ["log", "review"])
def test_with_the_run_lock_other_processes_are_busy_and_exactly_one_record_exists(tmp_path, mode):
    results = race(tmp_path, mode, [0] * WORKERS, lock=True)
    outcomes = [r["outcome"] for r in results]
    assert outcomes.count("created") == 1 and outcomes.count("busy") >= 1  # the lock turned racers away at once
    assert set(outcomes) <= {"created", "existing", "busy"}
    store = ta.make_store(tmp_path)
    assert len(ta.rows(store)) == 1
    assert (tmp_path / "locks").is_dir() and len(list((tmp_path / "locks").glob("*.lock"))) == 1
    if mode == "review":
        assert len(ta.queue_lines(store)) == 1


def test_repeated_races_on_the_same_store_stay_at_one_record(tmp_path):
    for _ in range(3):
        (tmp_path / "go").unlink(missing_ok=True)
        race(tmp_path, "log", [0] * 4)
    store = ta.make_store(tmp_path)
    assert len(ta.rows(store)) == 1 and len(ta.mirror(store)) == 1
    assert wa.ActionStore.reconcile(store).clean
