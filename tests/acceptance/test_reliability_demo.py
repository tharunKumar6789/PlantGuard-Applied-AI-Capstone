"""M7 phase C acceptance: the reliability demonstration (scripts/demo_reliability.py), run once as a real process,
checked against the official M7 requirements R1-R8 (docs/m6_m8_completion_plan.md §2.1).

The demonstration starts every command as its own process against temporary state folders, with stand-in models,
the real seeded tables through the local MCP server and injected failures only. This module reads its transcript.
It adds no second copy of what other tests already prove; where a requirement is covered in more depth elsewhere,
the test names the file (unit: test_observability.py, test_reliability_core.py; integration:
test_reliability_wiring.py, test_reliability_cli.py). The production runtime folders are checked for being untouched.

    R1  files in observability/, reliability/, integration tests ........ test_r1_...
    R2  trace an entire request ......................................... test_r2_...
    R3  simulate timeout / unavailable service .......................... test_r3_...
    R4  bounded retries, circuit breaker, safe fallback ................. test_r4_... (three tests)
    R5  PlantGuard: sensor-feed and ERP failures, fallback thresholds ... test_r5_...
    R6  redacted structured logs, correlation IDs, instrumentation ...... test_r6_...
    R7  traces and injected-failure handling demonstrated ............... test_r7_...
    R8  acceptance tests include API failures ........................... test_r8_...
"""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "scripts" / "demo_reliability.py"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
MOCK = ROOT / "runtime" / "mock_api"
PRODUCTION = [ROOT / "runtime/outputs", ROOT / "runtime/checkpoints", ROOT / "runtime/qdrant", ROOT / "runtime/memory",
              ROOT / "runtime/logs", MOCK]
pytestmark = pytest.mark.skipif(
    not (MEMORY_DB.is_file() and (MOCK / "assets.json").is_file() and (ROOT / "runtime/qdrant").is_dir()),
    reason="runtime data not present (seed_runtime, ingest_corpus, memory seed)")
ROLES = ["log_intake", "manual_rag", "maintenance_recommendation", "procurement", "safety_reviewer"]

sys.path.insert(0, str(ROOT / "scripts"))
import demo_reliability as demo_script  # noqa: E402
from pg_helpers import tree  # noqa: E402  (Phase 2 fix F-08: one shared copy of the snapshot helper)

P = demo_script.PARTS


@pytest.fixture(scope="module", autouse=True)
def production_runtime_is_untouched():
    before = ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest())
    yield
    assert ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest()) == before
    assert not (ROOT / "runtime" / "logs" / "traces.jsonl").exists() and not (ROOT / "runtime" / "offline").exists()


@pytest.fixture(scope="module")
def transcript(tmp_path_factory):
    report = tmp_path_factory.mktemp("reliability_demo_report")
    done = subprocess.run([sys.executable, str(DEMO), "--report-dir", str(report)], capture_output=True, text=True,
                          timeout=1500, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-3000:] + done.stdout[-1000:]
    data = json.loads((report / "transcript.json").read_text(encoding="utf-8"))
    by_part: dict[str, list[dict]] = {}
    for step in data["steps"]:
        by_part.setdefault(step["part"], []).append(step)
    return data, report, by_part


def lines(step, prefix):
    return [line.strip() for line in step["trace"]["tree"] if line.strip().startswith(prefix)]


def test_r7_the_demonstration_passes_with_every_command_in_its_own_process(transcript):
    data, report, by_part = transcript
    assert data["outcome"] == "PASSED" and list(by_part) == list(P) and len(data["steps"]) == 9
    commands = [step for step in data["steps"] if step["command"][0] == "python"]
    assert len(commands) == 6 and all("--trace" in step["command"] for step in commands)
    assert sum("--inject-failure" in step["command"] for step in commands) == 4
    assert all(step["checks"] for step in data["steps"])  # every step has at least one verified expectation
    assert sum(len(step["checks"]) for step in data["steps"]) >= 30
    markdown = (report / "transcript.md").read_text(encoding="utf-8")
    assert "Outcome: **PASSED**. 6 commands, each in its own process, and 3 in-process steps." in markdown
    assert all(f"## {part}" in markdown for part in P) and "SAFE FALLBACK: sensor_feed timeout after 3 attempt(s)" in markdown


def test_r1_the_m7_modules_configuration_and_integration_tests_exist():
    for path in ("src/capstone/observability/logging.py", "src/capstone/observability/tracing.py",
                 "src/capstone/reliability/retries.py", "src/capstone/reliability/circuit_breaker.py",
                 "src/capstone/reliability/fallbacks.py", "src/capstone/reliability/wiring.py",
                 "configs/observability.yaml", "configs/reliability.yaml", "tests/unit/test_observability.py",
                 "tests/unit/test_reliability_core.py", "tests/integration/test_reliability_wiring.py",
                 "tests/integration/test_reliability_cli.py", "scripts/demo_reliability.py"):
        file = ROOT / path
        assert file.is_file() and file.stat().st_size > 400, path
        assert "Scaffold only: no implementation is provided" not in file.read_text(encoding="utf-8"), path


def test_r2_an_entire_request_is_one_complete_trace_covering_every_role_and_lookup(transcript):
    _, _, by_part = transcript
    (normal,) = by_part[P[0]]
    trace = normal["trace"]
    assert trace["complete"] and trace["roots"] == ["team.start"] and trace["errors"] == 0 and trace["has_durations"]
    assert trace["run_ids"] == [normal["result"]["run"]["run_id"]]
    nodes = [line.split(" ")[0] for line in lines(normal, "node.")]
    assert nodes[:5] == [f"node.{role}" for role in ROLES] and nodes[-1] == "node.auto_log"
    assert len(lines(normal, "sensor_feed.get_sensor_history")) == 1 and len(lines(normal, "erp.")) == 6
    # M7.C2 (2026-12-12): each model call is a span too; here the two offline stand-ins (intake and answer)
    models = sorted(line.split(" ")[0] for line in lines(normal, "model."))
    assert models == ["model.answer", "model.structured_output"], models
    # root, nodes, one attempt span under each dependency call, and the model calls
    assert trace["spans"] == 1 + len(nodes) + 2 * (1 + 6) + len(models)
    assert normal["result"]["run"]["outcome"] == "logged"  # tracing changed nothing about the run
    approve = by_part[P[3]][1]  # a second command for one run: a second trace with the same run ID
    assert approve["trace"]["complete"] and approve["trace"]["roots"] == ["team.approve"]
    assert approve["trace"]["run_ids"] == by_part[P[3]][0]["trace"]["run_ids"]


def test_r3_timeout_and_unavailable_service_are_simulated_at_the_dependency_boundary(transcript):
    _, _, by_part = transcript
    (timeout,) = by_part[P[2]]
    assert "--inject-failure" in timeout["command"] and timeout["result"]["m7"]["injected_failures"] == 3
    assert lines(timeout, "get_sensor_history.attempt") == ["get_sensor_history.attempt [attempt] error (injected_timeout)"] * 3
    unavailable = by_part[P[3]][0]
    attempts = lines(unavailable, "find_spare_parts.attempt")
    assert attempts and set(attempts) == {"find_spare_parts.attempt [attempt] error (injected_unavailable)"}
    for name in ("sensor_timeout", "sensor_unavailable", "sensor_transient_once", "sensor_permanent", "erp_unavailable"):
        rules = json.loads((ROOT / "tests" / "fixtures" / "reliability" / f"{name}.json").read_text(encoding="utf-8"))
        assert rules["inject"] and rules["description"], name


def test_r4_retries_are_bounded_and_only_for_transient_failures(transcript):
    _, _, by_part = transcript
    (recovered,) = by_part[P[1]]
    (sensor,) = lines(recovered, "sensor_feed.")
    assert sensor == "sensor_feed.get_sensor_history [dependency] ok attempts=2"  # one retry, then success
    assert recovered["result"]["m7"]["fallbacks"] == [] and recovered["result"]["m7"]["injected_failures"] == 1
    (down,) = by_part[P[2]]
    assert lines(down, "sensor_feed.")[0].startswith("sensor_feed.get_sensor_history [dependency] error (timeout) attempts=3")
    assert len(lines(down, "get_sensor_history.attempt")) == 3  # never a fourth
    (permanent,) = by_part[P[5]]
    assert "attempts=1" in lines(permanent, "sensor_feed.")[0] and len(lines(permanent, "get_sensor_history.attempt")) == 1
    assert permanent["result"]["m7"]["breakers"]["sensor_feed"] == "closed"
    assert not any(text.startswith("sensor_feed") for text in permanent["result"]["m7"]["fallbacks"])


def test_r4_the_circuit_breaker_opens_refuses_and_recovers_through_one_trial(transcript):
    _, _, by_part = transcript
    outage = by_part[P[3]][0]
    assert outage["result"]["m7"]["breakers"]["erp"] == "open"
    assert [text.split(";")[0] for text in outage["result"]["m7"]["fallbacks"][:3]] == ["erp unavailable after 3 attempt(s)"] * 3
    assert any(text.startswith("erp: circuit open, no call made") for text in outage["result"]["m7"]["fallbacks"])
    (recovery,) = by_part[P[4]]
    result = recovery["result"]
    assert result["limits"] == {"attempts": 3, "waits_s": [0.25, 0.5], "failure_threshold": 3, "open_seconds": 30.0}
    assert [t["breaker_after"] for t in result["timeline"]] == ["closed", "closed", "open", "open", "open", "closed", "closed"]
    assert [t["real_calls_made"] for t in result["timeline"]] == [0, 0, 0, 0, 0, 1, 1]  # injected, refused, refused, trial, normal
    assert [t["at_s"] for t in result["timeline"]][3:6] == [0.0, 29.0, 30.0]
    assert result["state_changes"] == ["closed -> open (failure_threshold_reached)", "open -> half_open (cool_down_elapsed)",
                                       "half_open -> closed (trial_succeeded)"]
    assert result["fallbacks"] == ["unavailable/3/human_review"] * 3 + ["circuit_open/0/human_review"] * 2
    assert result["injected_failed_attempts"] == 9 and result["simulated_waits_s"] == [0.25, 0.5] * 3


def test_r4_r5_the_safe_fallback_is_human_review_with_the_asset_class_alarm_limits(transcript):
    _, _, by_part = transcript
    (down,) = by_part[P[2]]
    (text,) = down["result"]["m7"]["fallbacks"]
    limits = {row["asset_code"]: row for row in json.loads((MOCK / "asset_classes.json").read_text(encoding="utf-8"))}["CONV-BELT"]
    assert text.startswith("sensor_feed timeout after 3 attempt(s); action: human_review; alarm limits of CONV-BELT for reference only")
    for name in ("vibration_warning_mm_s", "vibration_trip_mm_s", "temp_warning_c", "temp_trip_c"):
        assert f"{name}={limits[name]}" in text, name  # the configured limits, not invented values
    run = down["result"]["run"]
    assert down["result"]["waiting"] and run["route"] == "human_approval" and "default_safe" in run["risk_reasons"]
    assert run["team_status"] == "awaiting_approval" and run["approval"] is None
    normal = by_part[P[0]][0]["result"]["run"]
    assert normal["record_id"] == run["record_id"] and normal["outcome"] == "logged"  # the same record without the failure


def test_r5_r8_after_a_sensor_or_erp_failure_nothing_is_logged_or_bought_and_a_human_decides(transcript):
    _, _, by_part = transcript
    failed = [by_part[P[2]][0], by_part[P[3]][0], by_part[P[5]][0]]
    for step in failed:
        run = step["result"]["run"]
        assert step["exit_code"] == 0 and step["result"]["waiting"] and run["route"] == "human_approval"
        assert [a["action_type"] for a in run["actions"]] == ["request_human_review"] and run["purchase_record"] is None
        assert step["result"]["request"]["allowed_decisions"] == ["approve", "reject"]
    outage, approved = by_part[P[3]]
    assert outage["result"]["run"]["draft"]["lines"] == [] and outage["result"]["request"]["procurement"] is None
    assert outage["result"]["run"]["reviews"][-1]["verdict"] == "escalate"
    assert approved["result"]["run"]["purchase_record"] is None and approved["result"]["run"]["approval"]["decision"] == "approve"
    (summary,) = by_part[P[6]]
    counts = summary["result"]["state B (every failure scenario)"]
    assert counts == {"log entries": 0, "review requests": 3, "decisions": 1, "stored drafts": 1, "purchase records": 0}
    assert summary["result"]["state A (normal run and recovered run)"]["purchase records"] == 0
    waiting = by_part[P[5]][0]["result"]  # the one stored draft: it waits for a human and still needs the exact hash
    assert waiting["request"]["draft_hash_required"] is True and waiting["run"]["draft_stored"]["verdict"] == "pass"


def test_r6_logs_are_structured_correlated_and_free_of_sensitive_content(transcript):
    _, report, by_part = transcript
    (content,) = by_part[P[7]]
    fields = content["result"]
    assert set(fields["span fields"]) == {"type", "trace_id", "run_id", "span_id", "parent_id", "name", "kind", "start",
                                          "end", "duration_ms", "status", "error_type", "attributes", "events"}
    assert fields["traces"] == 6 and fields["spans written"] > 80
    assert set(fields["attribute keys used"]) <= {
        "asset_code", "asset_tag", "attempt", "attempts", "breaker_state", "breakers_open", "command", "dependency",
        "fallback_action", "fallback_attempts", "fallback_dependency", "fallback_reason", "fallback_subject",
        "fallbacks", "handoffs", "injected", "limit_pressure_low_alarm_bar", "limit_pressure_nominal_bar",
        "limit_temp_trip_c", "limit_temp_warning_c", "limit_vibration_trip_mm_s", "limit_vibration_warning_mm_s",
        "lookups", "node", "outcome", "part_number", "reference_available", "route", "team_status", "tool", "updated",
        "verdict",
        # M7.C2 model spans and M7.C3 request identity (2026-12-12): model IDs, schema names, counts, pseudonyms
        "completion_tokens", "cost_usd", "injected_completion", "model", "operation", "prompt_tokens", "schema",
        "served_model", "session_id", "stand_in", "total_tokens", "user_id"}  # identifiers, codes, counts and limits: no free text
    traced = [step for steps in by_part.values() for step in steps if step["trace"]]
    assert len(traced) == 6 and all(step["trace"]["complete"] and len(step["trace"]["run_ids"]) == 1 for step in traced)
    # six traces over four run IDs: one record is run in both state folders, and one run is traced by two commands
    assert len({step["trace"]["run_ids"][0] for step in traced}) == 4
    for text in ((report / "transcript.md").read_text(encoding="utf-8"), (report / "transcript.json").read_text(encoding="utf-8")):
        assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", text) and "<trace>" in text  # reproducible: no time, no raw ID
        assert "plantguard_reliability_demo_" not in text and "AppData" not in text and str(ROOT) not in text
        assert "API_KEY" not in text.upper() and "sk-" not in text


def test_the_m6_command_line_is_unchanged_when_the_new_flags_are_absent():
    """Covered in depth by tests/integration/test_reliability_cli.py (a plain run has no M7 part and writes no trace;
    a traced run reports the same run) and by the M6 acceptance tests, which run the M6 demonstration through the
    same command line. Here: the flags are optional, default off, and the M6 demonstration does not use them."""
    cli = (ROOT / "scripts" / "team_workflow.py").read_text(encoding="utf-8")
    assert 'parser.add_argument("--trace", action="store_true"' in cli
    assert 'parser.add_argument("--inject-failure", type=Path, metavar="FILE", default=None' in cli
    assert "if not args.trace and args.inject_failure is None:\n        return None" in cli
    m6_demo = (ROOT / "scripts" / "demo_team_workflow.py").read_text(encoding="utf-8")
    assert "--trace" not in m6_demo and "--inject-failure" not in m6_demo
    stored = (ROOT / "evaluation" / "reports" / "team_workflow_demo" / "transcript.json").read_text(encoding="utf-8")
    assert '"m7"' not in stored and "--trace" not in stored
    graph = (ROOT / "src" / "capstone" / "workflows" / "team_graph.py").read_text(encoding="utf-8")
    assert "observer: Any = None" in graph and "node if watcher is None else _observed(name, node, watcher)" in graph
