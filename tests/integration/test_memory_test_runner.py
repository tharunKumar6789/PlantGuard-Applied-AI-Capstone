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
    assert plan["mode"] == "plan" and plan["database_ready"] is True and plan["estimate"]["expected_calls"] == 33
    assert plan["max_requests"] == 60 and plan["budget_usd"] == 0.20
    assert set(plan["functional_descriptions"]) == {"T4", "T5", "T7", "T8", "T9"}
    assert not (tmp_path / "report").exists()


def test_fake_dry_run_passes_all_nine_tests_with_33_requests_and_no_leaks(seeded, tmp_path):
    report = tmp_path / "report"
    done = run("--fake-model", "--db", str(seeded), "--report-dir", str(report), env_extra={"GEMINI_API_KEY": FAKE_SECRET})
    assert done.returncode == 0, done.stderr
    result = outcome(done.stdout)
    assert result["results"] == {f"T{i}": "PASS" for i in range(1, 10)}
    assert (result["requests"], result["cost_usd"], result["stopped"], result["leaks"]) == (33, 0.0, None, [])
    assert {p.name for p in report.iterdir()} >= {"manifest.json", "transcript.jsonl", "verdicts.json", "summary.md",
                                                  "inspect.json", "memory_audit.jsonl", "agent_audit.jsonl", "state.json"}
    texts = {p.name: p.read_text(encoding="utf-8") for p in report.iterdir() if p.is_file()}
    for name, text in texts.items():
        assert FAKE_SECRET not in text, name
        assert "C:\\Users" not in text and "C:/Users" not in text, name
    transcript = [json.loads(line) for line in texts["transcript.jsonl"].splitlines()]
    assert {t["user"] for t in transcript} == {"test-user-a", "test-user-b"}
    assert len(transcript) == 28 and sum(t["requests"] for t in transcript) == 33
    for log in ("memory_audit.jsonl", "agent_audit.jsonl"):  # audit: no memory text, no user IDs
        for forbidden in ("critical asset", "bay 9", "test-user-a", "Pump P-101"):
            assert forbidden not in texts[log], (log, forbidden)
    manifest = json.loads(texts["manifest.json"])
    assert manifest["mode"] == "fake" and manifest["database"] == "memory.sqlite3"
    assert "T3" in manifest["procedures"] and "6-step" in manifest["procedures"]["T6"]
    assert "functional descriptions" in texts["summary.md"]


def test_the_request_cap_stops_the_run_and_later_turns_are_skipped(seeded, tmp_path):
    done = run("--fake-model", "--db", str(seeded), "--report-dir", str(tmp_path / "r"), "--max-requests", "5")
    assert done.returncode == 0, done.stderr
    result = outcome(done.stdout)
    assert result["requests"] == 5 and "request cap 5" in result["stopped"]
    transcript = [json.loads(x) for x in (tmp_path / "r" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any("skipped" in t for t in transcript) and "FAIL" in result["results"].values()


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
