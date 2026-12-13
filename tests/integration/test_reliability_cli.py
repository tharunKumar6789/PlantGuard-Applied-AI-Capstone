"""M7 phase B: the two optional flags of the team command line, ``--trace`` and ``--inject-failure``, as real
processes (scripts/team_workflow.py).

Every ``cli(...)`` call is a separate operating-system process against a temporary state folder. Stand-in models
only; the real M4 pipeline on a temporary index; the real seeded tables, read through the MCP server unless stated.

What is proven: without the flags the command's result has no M7 part and no trace file is written; with them one
command gives one complete local trace, an injected sensor or ERP failure ends at a human with nothing logged or
bought, and an unusable injection file is refused before anything runs."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "team_workflow.py"
SCENARIOS = ROOT / "tests" / "fixtures" / "team"
INJECT = ROOT / "tests" / "fixtures" / "reliability"
pytestmark = pytest.mark.skipif(
    not ((ROOT / "runtime/memory/plantguard_memory.sqlite3").is_file() and (ROOT / "runtime/mock_api/assets.json").is_file()
         and (ROOT / "runtime/qdrant").is_dir()), reason="runtime data not present")

from capstone.observability import tracing as ot  # noqa: E402


def cli(state: Path, *arguments: str, flags: tuple[str, ...] = (), lookups: str = "mcp"):
    command = [sys.executable, str(CLI), "--state-dir", str(state), "--json", "--lookups", lookups, *flags, *arguments]
    done = subprocess.run(command, capture_output=True, text=True, timeout=600, cwd=ROOT)
    lines = done.stdout.strip().splitlines()
    return done.returncode, (json.loads(lines[-1]) if lines else None), done.stderr


def trace(state: Path) -> list[dict]:
    path = state / "logs" / "traces.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def count(state: Path, table: str) -> int:
    conn = sqlite3.connect(state / "outputs" / "workflow_actions.sqlite3")
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone():
            return 0
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def start(state, scenario, *flags, lookups="mcp"):
    return cli(state, "start", "--offline-scenario", str(SCENARIOS / f"{scenario}.json"), flags=flags, lookups=lookups)


def test_without_the_flags_there_is_no_m7_part_and_no_trace_file(tmp_path):
    code, plain, _ = start(tmp_path / "plain", "minor_belt_nothing_to_buy")
    assert code == 0 and "m7" not in plain and plain["run"]["outcome"] == "logged"
    assert not (tmp_path / "plain" / "logs").exists()
    code, traced, _ = start(tmp_path / "traced", "minor_belt_nothing_to_buy", "--trace")
    assert code == 0 and traced["m7"]["fallbacks"] == [] and traced["m7"]["injected_failures"] == 0
    m7 = traced.pop("m7")
    assert traced == plain  # tracing changed nothing about the run or its report
    spans = ot.spans(trace(tmp_path / "traced"), trace_id=m7["trace_id"])
    assert ot.is_complete(spans) and m7["trace_file"] == "logs/traces.jsonl"
    (root,) = ot.span_tree(spans)
    assert root["name"] == "team.start" and {s["run_id"] for s in spans} == {plain["run"]["run_id"]}
    assert [c["name"] for c in root["children"]][:5] == ["node.log_intake", "node.manual_rag",
                                                         "node.maintenance_recommendation", "node.procurement",
                                                         "node.safety_reviewer"]
    assert root["children"][-1]["name"] == "node.auto_log" and all(s["status"] == "ok" for s in spans)


@pytest.mark.parametrize("injection, reason", [("sensor_timeout", "timeout"), ("sensor_unavailable", "unavailable")])
def test_an_injected_sensor_failure_ends_at_a_human_with_the_alarm_limits_recorded(tmp_path, injection, reason):
    code, result, _ = start(tmp_path, "minor_belt_nothing_to_buy", "--trace", "--inject-failure",
                            str(INJECT / f"{injection}.json"))
    run, m7 = result["run"], result["m7"]
    assert code == 0 and result["waiting"] and run["route"] == "human_approval" and "default_safe" in run["risk_reasons"]
    assert [a["action_type"] for a in run["actions"]] == ["request_human_review"]  # not auto-logged
    assert m7["injected_failures"] == 3 and m7["breakers"] == {"sensor_feed": "closed", "erp": "closed"}
    (line,) = m7["fallbacks"]
    assert line.startswith(f"sensor_feed {reason} after 3 attempt(s); action: human_review")
    assert "alarm limits of CONV-BELT for reference only" in line and "vibration_trip_mm_s=" in line
    spans = ot.spans(trace(tmp_path), trace_id=m7["trace_id"])
    (sensor,) = [s for s in spans if s["name"] == "sensor_feed.get_sensor_history"]
    assert ot.is_complete(spans) and sensor["attributes"]["attempts"] == 3 and sensor["error_type"] == reason
    assert sensor["attributes"]["fallback_action"] == "human_review" and sensor["attributes"]["asset_code"] == "CONV-BELT"
    assert count(tmp_path, "m6_purchase_records") == 0


def test_an_injected_erp_outage_opens_the_breaker_and_nothing_is_bought_even_after_approval(tmp_path):
    code, result, _ = start(tmp_path, "minor_robot_parts_to_buy", "--trace", "--inject-failure",
                            str(INJECT / "erp_unavailable.json"))
    run, m7 = result["run"], result["m7"]
    assert code == 0 and result["waiting"] and run["draft"]["lines"] == []  # normally two purchase lines
    assert run["reviews"][-1]["verdict"] == "escalate" and "procurement_data_unusable" in run["reviews"][-1]["reason_codes"]
    assert m7["breakers"]["erp"] == "open" and any("circuit open, no call made" in line for line in m7["fallbacks"])
    assert all("action: human_review" in line for line in m7["fallbacks"]) and result["request"]["procurement"] is None
    request = result["request"]
    code, done, _ = cli(tmp_path, "approve", run["run_id"], "--record-id", request["record_id"], "--hash",
                        request["recommendation_hash"], "--approver", "Asha Rao", flags=("--trace",))
    assert code == 0 and done["run"]["outcome"] == "approved_recorded" and done["run"]["purchase_record"] is None
    assert count(tmp_path, "m6_purchase_records") == 0 and count(tmp_path, "m6_drafts") == 0
    by_trace = {m7["trace_id"], done["m7"]["trace_id"]}
    spans = ot.spans(trace(tmp_path), run_id=run["run_id"])
    assert {s["trace_id"] for s in spans} == by_trace and len(by_trace) == 2  # two commands, one run, two traces
    assert all(ot.is_complete(ot.spans(spans, trace_id=t)) for t in by_trace)


def test_a_normal_traced_run_through_mcp_and_in_process_is_the_same_run(tmp_path):
    _, through_mcp, _ = start(tmp_path / "mcp", "minor_robot_parts_to_buy", "--trace")
    _, local, _ = start(tmp_path / "local", "minor_robot_parts_to_buy", "--trace", lookups="local")
    assert through_mcp["run"] == local["run"] and len(through_mcp["run"]["draft"]["lines"]) == 2
    names = lambda state: sorted(s["name"] for s in ot.spans(trace(state)))  # noqa: E731
    assert names(tmp_path / "mcp") == names(tmp_path / "local")  # the same steps and lookups either way


@pytest.mark.parametrize("content", ["not json", "[]", '{"inject": [{"dependency": "database", "mode": "timeout"}]}',
                                     '{"inject": [{"dependency": "erp", "mode": "explode"}]}'])
def test_an_unusable_injection_file_is_refused_before_anything_runs(tmp_path, content):
    bad = tmp_path / "bad.json"
    bad.write_text(content, encoding="utf-8")
    code, result, _ = start(tmp_path / "state", "minor_belt_nothing_to_buy", "--inject-failure", str(bad))
    assert code == 3 and result["ok"] is False and result["error"] == "InjectionError"
    assert not (tmp_path / "state" / "outputs").exists() and not (tmp_path / "state" / "checkpoints").exists()


def test_the_trace_file_holds_no_record_text_recommendation_or_approver_name(tmp_path):
    _, result, _ = start(tmp_path, "minor_robot_parts_to_buy", "--trace")
    request, run = result["request"], result["run"]
    cli(tmp_path, "approve", run["run_id"], "--record-id", request["record_id"], "--hash",
        request["recommendation_hash"], "--approver", "Asha Rao", "--draft-hash", request["procurement"]["draft_hash"],
        flags=("--trace",))
    text = (tmp_path / "logs" / "traces.jsonl").read_text(encoding="utf-8")
    for forbidden in ("Spatter", "weld torch", run["recommendation"]["text"], "Asha", request["procurement"]["draft_hash"],
                      "VPW-SUP", "24000"):
        assert forbidden not in text, forbidden
    assert run["run_id"] in text and "VPW-P-00017" in text and count(tmp_path, "m6_purchase_records") == 1


def test_the_request_span_carries_a_pseudonymous_user_and_the_given_session(tmp_path):
    # M7.C3 from the command line: --user and --session-id reach the trace only as a pseudonym and a session ID
    from capstone.observability.model_calls import pseudonymous_user_id

    code, _, _ = start(tmp_path, "minor_belt_nothing_to_buy", "--trace", "--user", "Asha Rao",
                       "--session-id", "shift-a")
    assert code == 0
    roots = [s for s in trace(tmp_path) if s.get("type") == "span" and s["parent_id"] is None]
    assert len(roots) == 1
    attributes = roots[0]["attributes"]
    assert (attributes["user_id"], attributes["session_id"]) == (pseudonymous_user_id("Asha Rao"), "shift-a")
    assert "Asha" not in (tmp_path / "logs" / "traces.jsonl").read_text(encoding="utf-8")
