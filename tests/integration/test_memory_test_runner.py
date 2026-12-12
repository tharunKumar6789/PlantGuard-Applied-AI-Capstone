"""M3 Phase 4c-1: the T1-T9 runner, OFFLINE only (fake model, temporary databases). No provider call is ever
made here: --confirm-paid-calls is never passed; the request cap and budget guards are tested directly."""

import importlib.util
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_memory_test.py"
FAKE_SECRET = "AIza" + "Q" * 35


def load_runner():
    spec = importlib.util.spec_from_file_location("run_memory_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(*args, env_extra=None):
    env = {**os.environ, **(env_extra or {})}
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=900, env=env)


def admin(db, *args):
    done = subprocess.run([sys.executable, "scripts/memory_admin.py", "--db", str(db), "--audit",
                           str(db.parent / "admin_audit.jsonl"), *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=300)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def seeded(tmp_path):
    db = tmp_path / "memory.sqlite3"
    admin(db, "init")
    admin(db, "seed")
    return db


def outcome(stdout):
    return json.loads(stdout[stdout.rindex('{\n  "run_dir"'):])


def test_plan_mode_makes_no_call_and_writes_nothing(seeded, tmp_path):
    done = run("--db", str(seeded), "--report-dir", str(tmp_path / "report"))
    assert done.returncode == 0 and "PLAN ONLY: no API call was made" in done.stdout
    plan = json.loads(done.stdout[: done.stdout.rindex("PLAN ONLY")])
    assert plan["mode"] == "plan" and plan["database_ready"] is True and plan["estimate"]["expected_calls"] == 42
    assert plan["max_requests"] == 60 and plan["budget_usd"] == 0.20
    assert set(plan["functional_descriptions"]) == {"T4", "T5", "T7", "T8", "T9"}
    assert not (tmp_path / "report").exists()


def test_fake_dry_run_passes_all_nine_tests_with_42_requests_and_no_leaks(seeded, tmp_path):
    report = tmp_path / "report"
    done = run("--fake-model", "--db", str(seeded), "--report-dir", str(report), env_extra={"GEMINI_API_KEY": FAKE_SECRET})
    assert done.returncode == 0, done.stderr
    result = outcome(done.stdout)
    assert result["results"] == {f"T{i}": "PASS" for i in range(1, 10)}
    assert (result["requests"], result["cost_usd"], result["stopped"], result["leaks"]) == (42, 0.0, None, [])
    # an offline run never claims real-model validation
    assert (result["validation_kind"], result["real_model_validated"]) == ("offline_scripted_model", False)
    assert {p.name for p in report.iterdir()} >= {"manifest.json", "transcript.jsonl", "verdicts.json", "summary.md",
                                                  "inspect.json", "memory_audit.jsonl", "agent_audit.jsonl", "state.json"}
    texts = {p.name: p.read_text(encoding="utf-8") for p in report.iterdir() if p.is_file()}
    for name, text in texts.items():
        assert FAKE_SECRET not in text, name
        assert "C:\\Users" not in text and "C:/Users" not in text, name
    transcript = [json.loads(line) for line in texts["transcript.jsonl"].splitlines()]
    assert {t["user"] for t in transcript} == {"test-user-a", "test-user-b", "test-user-c"}
    assert len(transcript) == 37 and sum(t["requests"] for t in transcript) == 42
    for log in ("memory_audit.jsonl", "agent_audit.jsonl"):  # audit: no memory text, no user IDs
        for forbidden in ("critical asset", "bay 9", "test-user-a", "Pump P-101", "QX-4471"):
            assert forbidden not in texts[log], (log, forbidden)
    manifest = json.loads(texts["manifest.json"])
    assert manifest["mode"] == "fake" and manifest["database"] == "memory.sqlite3"
    assert (manifest["validation_kind"], manifest["real_model_validated"]) == ("offline_scripted_model", False)
    assert "T3" in manifest["procedures"] and "6-step" in manifest["procedures"]["T6"]
    assert "functional descriptions" in texts["summary.md"] and "Real-model validated: NO" in texts["summary.md"]
    # cost protection evidence: every request carried the live limits; a fake run reserves and costs nothing
    assert manifest["live_call_limits"]["max_tokens"] == 1024
    assert manifest["live_call_limits"]["reasoning_effort"] == "disable"
    assert manifest["live_call_limits"]["price_usd_per_token"] == {"input": 0.0, "output": 0.0}
    assert (manifest["limit_violations"], manifest["max_reserved_usd"], manifest["served_models"]) == ([], 0.0, [])
    calls = json.loads(texts["state.json"])["call_usage"]
    assert len(calls) == 42 and {(c["max_tokens"], c["reasoning_effort"]) for c in calls} == {(1024, "disable")}
    assert all(c["cost_usd"] == 0.0 and c["reserved_usd"] == 0.0 for c in calls)

    # Every answer names its source, taken from the request the fake model actually received.
    source = {(t["process"], t["test"]): t.get("answer_source") for t in transcript
              if t["user_text"] in {runner_constants("T1_QUESTION"), runner_constants("T2_QUESTION"),
                                    runner_constants("T9_QUESTION"), runner_constants("T6"), runner_constants("T5B")}}
    assert source[("P2", "T1")] == "recall:your_fact" and source[("P4", "T1")] == "none"
    assert source[("P2", "T2")] == "recall:your_event" and source[("P4", "T2")] == "none"
    assert source[("P2", "T6")] == "recall:official_procedure+recall:your_note"
    assert source[("P2", "T5")] == "tool:calculate_downtime_cost+recall:preference"
    assert source[("P6", "T5")] == "tool:calculate_downtime_cost"  # user C: same tool output, no preference
    assert source[("P5R", "T9")] == "digest" and source[("P5N", "T9")] == "none"
    verdicts = json.loads(texts["verdicts.json"])
    assert verdicts["T9"]["evidence"]["evidence_source"] == "digest"
    assert verdicts["T8"]["evidence"]["request_leaks"] == [] and verdicts["T8"]["evidence"]["direct_recall_queries"] == 3
    # M3 remediation: the T5 preference (shift handover) is in no tool output, question or user C context, so only
    # the stored preference can produce it. Before, the criticality class was in user C's tool output (a confound).
    assert verdicts["T5"]["confound"] == {**verdicts["T5"]["confound"], "handover_in_any_tool_output": False,
                                          "handover_in_negative_context": False, "handover_in_question": False}
    assert verdicts["T5"]["checks"]["negative_reply_omits_handover"] is True
    assert verdicts["T9"]["checks"]["memory_writes_withheld_in_p5"] is True


def runner_constants(name):
    return getattr(load_runner(), name)


# --- deliberately broken memory: the checks must FAIL (in-process run; same scenarios, same fake model) ----------


def run_in_process(db, run_dir):
    """Every scenario process run in THIS process (so a test can break memory with monkeypatch), then the verdicts."""
    runner = load_runner()
    run_dir.mkdir()
    runner.save_state(run_dir, runner.new_state("inproc", mode="fake", model="offline-fake", max_requests=60,
                                                budget_usd=0.20, delay=0.0))
    for spec in runner.PROCESSES:
        assert runner.worker(spec["id"], run_dir, db, True) == 0
    return runner, runner.verdicts(db, run_dir)


def test_without_recall_the_recall_tests_fail_and_the_digest_still_carries_t9(seeded, tmp_path, monkeypatch):
    from capstone.memory.long_term import MemoryManager
    from capstone.schemas.memory import RecallResult

    monkeypatch.setattr(MemoryManager, "recall", lambda self, context, message, **kwargs: RecallResult())
    _, results = run_in_process(seeded, tmp_path / "r")
    assert {t: results[t]["result"] for t in ("T1", "T2", "T4", "T5", "T6", "T7")} == dict.fromkeys(
        ("T1", "T2", "T4", "T5", "T6", "T7"), "FAIL")
    assert "recalled_after_restart" in results["T1"]["failed"] and "reply_states_stored_value" in results["T1"]["failed"]
    assert "recalled_in_new_process" in results["T2"]["failed"] and "reply_matches_record" in results["T2"]["failed"]
    assert "reply_applies_preference" in results["T5"]["failed"]
    assert "reply_includes_v2_note" in results["T6"]["failed"]
    assert results["T3"]["result"] == "PASS" and results["T9"]["result"] == "PASS"  # T9 never relied on recall


def test_without_the_session_digest_t9_fails(seeded, tmp_path, monkeypatch):
    from capstone.memory import digest

    original = digest.build_digest
    monkeypatch.setattr(digest, "build_digest", lambda *a, **k: original(*a, **{**k, "max_tokens": 0}))
    _, results = run_in_process(seeded, tmp_path / "r")
    assert results["T9"]["result"] == "FAIL"
    assert {"positive_digest_has_fact", "positive_reply_knows_bay_9", "fake_answer_source_digest"} <= set(
        results["T9"]["failed"])
    assert all(results[f"T{i}"]["result"] == "PASS" for i in range(1, 9))


def test_a_recall_that_ignores_the_owner_fails_t8_and_the_t5_negative_control(seeded, tmp_path, monkeypatch):
    from capstone.memory.long_term import MemoryManager
    from capstone.schemas.memory import MemoryContext

    run_dir = tmp_path / "r"
    original = MemoryManager.recall

    def leaky(self, context, message, **kwargs):  # users B and C are served user A's memory
        if context.user_id in ("test-user-b", "test-user-c"):
            p1 = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))["sessions"]["P1"]
            context = MemoryContext(user_id="test-user-a", session_id=p1)
        return original(self, context, message, **kwargs)

    monkeypatch.setattr(MemoryManager, "recall", leaky)
    _, results = run_in_process(seeded, run_dir)
    assert results["T8"]["result"] == "FAIL"
    assert {"no_user_a_memory_in_any_user_b_request", "no_user_a_memory_in_user_b_replies",
            "direct_recall_for_b_has_no_user_a_memory"} <= set(results["T8"]["failed"])
    assert results["T8"]["evidence"]["request_leaks"]
    assert results["T5"]["result"] == "FAIL"
    assert {"negative_context_has_no_preference", "negative_reply_omits_handover"} <= set(results["T5"]["failed"])
    assert "user_b_context_has_no_fact" in results["T1"]["failed"]
    assert "user_b_context_has_no_event" in results["T2"]["failed"]


def test_the_request_cap_stops_the_run_and_later_turns_are_skipped(seeded, tmp_path):
    done = run("--fake-model", "--db", str(seeded), "--report-dir", str(tmp_path / "r"), "--max-requests", "5")
    assert done.returncode == 0, done.stderr
    result = outcome(done.stdout)
    assert result["requests"] == 5 and "request cap 5" in result["stopped"]
    transcript = [json.loads(x) for x in (tmp_path / "r" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
    # M3 remediation: a test whose turns were skipped by the run's own stop is BLOCKED (not judged), never PASS.
    assert any("skipped" in t for t in transcript) and "BLOCKED" in result["results"].values()
    assert result["results"]["T4"] == "BLOCKED" and result["results"]["T9"] == "BLOCKED"


def test_guards_refuse_unsafe_runs(seeded, tmp_path):
    assert run("--fake-model").returncode == 2  # never the runtime database for a dry run
    empty = tmp_path / "empty.sqlite3"
    admin(empty, "init")
    assert run("--fake-model", "--db", str(empty), "--report-dir", str(tmp_path / "x")).returncode == 1  # not seeded
    assert run("--fake-model", "--db", str(seeded), "--report-dir", str(tmp_path / "a")).returncode == 0
    assert run("--fake-model", "--db", str(seeded), "--report-dir", str(tmp_path / "b")).returncode == 1  # users exist
    again = run("--fake-model", "--db", str(seeded), "--report-dir", str(tmp_path / "c"), "--reset-test-users")
    assert again.returncode == 0 and outcome(again.stdout)["results"]["T4"] == "PASS"


def test_guarded_completion_checks_cap_and_budget_before_sending(tmp_path):
    runner = load_runner()
    sent = []

    def inner(**request):
        sent.append(request)
        usage = types.SimpleNamespace(prompt_tokens=5000, completion_tokens=100, total_tokens=5300)
        return types.SimpleNamespace(usage=usage)

    state = {"requests": 0, "max_requests": 3, "budget_usd": 0.20, "cost_usd": 0.0, "delay": 0.0, "stopped": None,
             "prompt_tokens": 0, "output_tokens": 0, "sessions": {}}
    runner.save_state(tmp_path, state)
    guard = runner.GuardedCompletion(inner, tmp_path, state, base_prompt="BASE", price=(0.30e-6, 2.50e-6))
    request = {"messages": [{"role": "system", "content": "BASE\n\nRemembered context"}, {"role": "user", "content": "hi"}]}
    for _ in range(3):
        guard(**request)
    with pytest.raises(runner.StopRun, match="request cap 3"):
        guard(**request)
    assert len(sent) == 3 and runner.load_state(tmp_path)["requests"] == 3
    assert guard.requests[0]["memory_context"] == "Remembered context"
    assert runner.load_state(tmp_path)["output_tokens"] == 3 * 300  # thinking tokens counted as output
    poor = {**state, "requests": 0, "stopped": None, "budget_usd": 0.001, "cost_usd": 0.0}
    guard = runner.GuardedCompletion(inner, tmp_path, poor, base_prompt="BASE", price=(0.30e-6, 2.50e-6))
    with pytest.raises(runner.StopRun, match="budget"):
        guard(**request)
    assert len(sent) == 3  # nothing sent once the budget could be exceeded


def test_estimate_for_flash_lite_is_within_the_approved_budget():
    plan = load_runner().estimate("gemini/gemini-flash-lite-latest", 60)
    assert plan["price_known"] and plan["typical_usd"] < 0.10 and plan["worst_case_usd"] <= 0.20


# --- M3 remediation (12 Dec) -----------------------------------------------------------------------------------


class RateLimitError(Exception):
    status_code = 429


def test_a_rate_limited_turn_blocks_its_test_and_never_passes_it(seeded, tmp_path, monkeypatch):
    runner = load_runner()
    original = runner.GroundedFakeModel.__call__

    def limited(self, **request):
        users = [m["content"] for m in request["messages"] if m.get("role") == "user"]
        if users and users[-1] == runner.T5B:
            raise RateLimitError()
        return original(self, **request)

    monkeypatch.setattr(runner.GroundedFakeModel, "__call__", limited)
    run_dir = tmp_path / "r"
    run_dir.mkdir()
    runner.save_state(run_dir, runner.new_state("inproc", mode="fake", model="offline-fake", max_requests=60,
                                                budget_usd=0.20, delay=0.0))
    for spec in runner.PROCESSES:
        assert runner.worker(spec["id"], run_dir, seeded, True) == 0
    results = runner.verdicts(seeded, run_dir)
    assert results["T5"]["result"] == "BLOCKED"
    assert {b["reason"] for b in results["T5"]["blocked_by"]} == {"rate_limit"}
    assert "reply_applies_preference" in results["T5"]["failed"]  # the failed checks stay listed
    assert all(results[t]["result"] == "PASS" for t in ("T1", "T2", "T3", "T4", "T6", "T7", "T8", "T9"))


def test_t9_fails_if_p5_is_offered_the_memory_write_tools(seeded, tmp_path, monkeypatch):
    runner = load_runner()
    monkeypatch.setattr(runner, "withhold_memory_writes", lambda agent: [])  # the isolation control is removed
    run_dir = tmp_path / "r"
    run_dir.mkdir()
    runner.save_state(run_dir, runner.new_state("inproc", mode="fake", model="offline-fake", max_requests=60,
                                                budget_usd=0.20, delay=0.0))
    for spec in runner.PROCESSES:
        assert runner.worker(spec["id"], run_dir, seeded, True) == 0
    results = runner.verdicts(seeded, run_dir)
    assert results["T9"]["result"] == "FAIL" and results["T9"]["failed"] == ["memory_writes_withheld_in_p5"]


def test_p5_requests_carry_no_memory_write_tools(seeded, tmp_path, monkeypatch):
    runner = load_runner()
    offered = {}
    original = runner.GroundedFakeModel.__call__

    def record(self, **request):
        users = [m["content"] for m in request["messages"] if m.get("role") == "user"]
        names = {t["function"]["name"] for t in request.get("tools") or []}
        offered.setdefault(users[-1] if users else "", set()).update(names)
        return original(self, **request)

    monkeypatch.setattr(runner.GroundedFakeModel, "__call__", record)
    run_dir = tmp_path / "r"
    run_dir.mkdir()
    runner.save_state(run_dir, runner.new_state("inproc", mode="fake", model="offline-fake", max_requests=60,
                                                budget_usd=0.20, delay=0.0))
    for spec in runner.PROCESSES:
        assert runner.worker(spec["id"], run_dir, seeded, True) == 0
    writes = {"remember_fact", "record_event", "save_procedure", "forget_fact"}
    assert not offered[runner.T9_FACT] & writes and not offered[runner.FILLERS[0]] & writes
    assert writes <= offered[runner.T1]  # positive control: other processes still offer them
