"""Reproducible offline demonstration of M7: tracing, bounded retries, the circuit breaker and safe fallbacks.
No API call, no network, mock data only.

Usage (from the project root):
    python scripts/demo_reliability.py                    # temporary state folders; transcript in evaluation/reports/reliability_demo/
    python scripts/demo_reliability.py --report-dir DIR   # write the transcript somewhere else

Parts 1-4, 6 and 7 are real commands: each step is a SEPARATE process running
``python scripts/team_workflow.py --json --trace [--inject-failure FILE] ...`` against a temporary state folder, with
the scenario files of tests/fixtures/team/ and the failure files of tests/fixtures/reliability/. Lookups go through
the local MCP server. The trace each command writes (<state>/logs/traces.jsonl) is read back and checked.

Part 5 (the breaker recovering through one trial call) needs 30 seconds to pass inside one process, so it runs in
this process on the real seeded inventory table with a **simulated clock** and a simulated sleep: nothing waits.

Eight parts: (1) a normal traced run; (2) one transient sensor failure, recovered by a retry; (3) a sensor feed that
stays down: safe fallback, human approval; (4) ERP not available: the breaker opens, nothing is bought, not even
after approval; (5) the breaker recovers through one trial call; (6) a permanent error is not retried; (7) no
automatic action or purchase came out of any failure; (8) what a trace holds and what it does not.

Each step states what is expected; the demo stops with exit code 1 at the first step that behaves differently. The
transcript is the same on every run: times, durations, trace and span IDs are replaced by placeholders.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLI = PROJECT_ROOT / "scripts" / "team_workflow.py"
SCENARIOS = PROJECT_ROOT / "tests" / "fixtures" / "team"
FAILURES = PROJECT_ROOT / "tests" / "fixtures" / "reliability"
DEFAULT_REPORT_DIR = PROJECT_ROOT / "evaluation" / "reports" / "reliability_demo"
APPROVER = "Asha Rao"
ROLES = ["log_intake", "manual_rag", "maintenance_recommendation", "procurement", "safety_reviewer"]
PARTS = ("1. A normal run, traced end to end",
         "2. One transient sensor failure: recovered by a retry",
         "3. Sensor feed down: bounded retries, safe fallback, human approval",
         "4. ERP not available: the circuit breaker opens and nothing is bought",
         "5. The circuit breaker recovers through one trial call (simulated clock)",
         "6. A permanent error is not retried",
         "7. No automatic action or purchase after any failure",
         "8. What the trace holds, and what it does not")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
_HEX32 = re.compile(r"\b[0-9a-f]{32}\b")
_HEX16 = re.compile(r"\b[0-9a-f]{16}\b")


class DemoFailed(Exception):
    pass


class Demo:
    def __init__(self, root: Path) -> None:
        self.root, self.steps, self.part = root, [], ""

    def state(self, name: str) -> Path:
        return self.root / name

    def cli(self, state: str, *arguments: str, inject: str | None = None) -> dict[str, Any]:
        """One real CLI process with --trace (and optionally --inject-failure)."""
        flags = ["--trace"] + (["--inject-failure", str(FAILURES / f"{inject}.json")] if inject else [])
        command = [sys.executable, str(CLI), "--state-dir", str(self.state(state)), "--json", *flags, *arguments]
        done = subprocess.run(command, capture_output=True, text=True, timeout=600, cwd=PROJECT_ROOT)
        try:
            result = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise DemoFailed(f"no JSON from: {' '.join(arguments)} (exit {done.returncode})\n{done.stderr[-1500:]}") from None
        shown_flags = ["--trace"] + (["--inject-failure", f"tests/fixtures/reliability/{inject}.json"] if inject else [])
        shown = ["python", "scripts/team_workflow.py", "--state-dir", f"<state {state}>", "--json", *shown_flags,
                 *[Path(a).relative_to(PROJECT_ROOT).as_posix() if a.startswith(str(PROJECT_ROOT)) else a for a in arguments]]
        step = {"part": self.part, "command": shown, "exit_code": done.returncode, "result": result, "checks": [],
                "trace": self.trace_summary(state, (result.get("m7") or {}).get("trace_id"))}
        self.steps.append(step)
        return step

    def note(self, title: str, details: dict[str, Any]) -> dict[str, Any]:
        """A step that is not a command (part 5, part 7, part 8)."""
        step = {"part": self.part, "command": [title], "exit_code": 0, "result": details, "checks": [], "trace": None}
        self.steps.append(step)
        return step

    def check(self, step: dict[str, Any], condition: bool, text: str) -> None:
        if not condition:
            raise DemoFailed(f"{self.part}: expected: {text}\n  step: {' '.join(step['command'])}\n"
                             f"  result: {json.dumps(step['result'])[:1800]}\n  trace: {json.dumps(step['trace'])[:1200]}")
        step["checks"].append(text)

    # ---------------------------------------------------------------- reading traces and the database

    def spans(self, state: str, trace_id: str | None = None) -> list[dict[str, Any]]:
        path = self.state(state) / "logs" / "traces.jsonl"
        if not path.is_file():
            return []
        records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        return [r for r in records if r.get("type") == "span" and (trace_id is None or r["trace_id"] == trace_id)]

    def trace_summary(self, state: str, trace_id: str | None) -> dict[str, Any] | None:
        from capstone.observability import tracing as ot

        if not trace_id:
            return None
        spans = self.spans(state, trace_id)
        tree = ot.span_tree(spans)
        lines: list[str] = []

        def walk(node: dict[str, Any], depth: int) -> None:
            a = node["attributes"]
            extra = "".join(f" {key}={a[key]}" for key in ("attempts", "outcome", "fallback_reason", "fallback_action")
                            if a.get(key) is not None)
            failure = f" ({node['error_type']})" if node["error_type"] else ""
            lines.append(f"{'  ' * depth}{node['name']} [{node['kind']}] {node['status']}{failure}{extra}")
            for child in node["children"]:
                walk(child, depth + 1)

        for root in tree:
            walk(root, 0)
        return {"trace_id": trace_id, "run_ids": sorted({str(s["run_id"]) for s in spans}), "spans": len(spans),
                "complete": ot.is_complete(spans), "roots": [r["name"] for r in tree],
                "errors": sum(s["status"] == "error" for s in spans),
                "has_durations": all(isinstance(s["duration_ms"], (int, float)) and s["duration_ms"] >= 0 for s in spans),
                "tree": lines}

    def count(self, state: str, sql: str) -> int:
        path = self.state(state) / "outputs" / "workflow_actions.sqlite3"
        if not path.is_file():
            return 0
        conn = sqlite3.connect(path)
        try:
            return conn.execute(sql).fetchone()[0]
        except sqlite3.OperationalError:  # the table does not exist: nothing of that kind was ever written
            return 0
        finally:
            conn.close()


def scenario(name: str) -> str:
    return str(SCENARIOS / f"{name}.json")


def dependency(step: dict[str, Any], name: str) -> list[str]:
    return [line.strip() for line in step["trace"]["tree"] if line.strip().startswith(name)]


# ====================================================================== part 5: the breaker, in this process


def breaker_recovery() -> dict[str, Any]:
    """Three failed lookups open the breaker; while open nothing is called; after the cool-down one trial call goes
    to the real inventory table, succeeds, and closes the breaker. The clock and the sleep are simulated."""
    from capstone.observability.logging import NullWriter
    from capstone.observability.tracing import Tracer
    from capstone.reliability.retries import load_reliability_config
    from capstone.reliability.wiring import FailureInjector, ReliabilityContext, ResilientLookups
    from capstone.settings import load_settings
    from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry
    from capstone.tools.repository import MockApiRepository

    settings = load_settings(environ={}, use_env_file=False)  # never reads .env
    mock_dir = Path(MockApiRepository.from_settings(settings).runtime_dir)
    config = load_reliability_config(PROJECT_ROOT / "configs" / "reliability.yaml")
    clock = {"now": 0.0}
    waits: list[float] = []
    changes: list[str] = []
    calls = {"real": 0}

    class Counting:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def find_spare_parts(self, arguments: Any) -> Any:
            calls["real"] += 1
            return self._inner.find_spare_parts(arguments)

        def get_open_purchase_orders(self, arguments: Any) -> Any:
            calls["real"] += 1
            return self._inner.get_open_purchase_orders(arguments)

    failing_attempts = config.breaker_failure_threshold * config.retry.max_attempts
    context = ReliabilityContext(
        config=config, tracer=Tracer(NullWriter()), sleep=waits.append, clock=lambda: clock["now"],
        injector=FailureInjector([{"dependency": "erp", "mode": "unavailable", "times": failing_attempts}]))
    lookups = ResilientLookups(Counting(LocalErpLookups(erp_registry(erp_dependencies(
        mock_dir, settings.intake.reference_date)))), context)
    from capstone.reliability.fallbacks import Dependency

    breaker = context.breaker(Dependency.ERP)
    breaker._on_change = lambda name, old, new, reason: changes.append(f"{old.value} -> {new.value} ({reason})")
    part = {"part_number": "VPW-P-00017"}
    timeline: list[dict[str, Any]] = []

    def call(label: str) -> None:
        before = calls["real"]
        reply = lookups.find_spare_parts(part)
        ok = reply.get("ok") if isinstance(reply, dict) else getattr(reply, "ok", None)
        timeline.append({"step": label, "at_s": clock["now"], "reply_ok": bool(ok), "real_calls_made": calls["real"] - before,
                         "breaker_after": breaker.state.value})

    for number in range(1, config.breaker_failure_threshold + 1):
        call(f"failed call {number} (service unavailable, {config.retry.max_attempts} attempts)")
    call("call while the breaker is open")
    clock["now"] = config.breaker_open_seconds - 1
    call("call one second before the cool-down ends")
    clock["now"] = config.breaker_open_seconds
    call("the one trial call after the cool-down (the service is back)")
    call("the next call")
    return {"limits": {"attempts": config.retry.max_attempts, "waits_s": list(config.retry.waits_s),
                       "failure_threshold": config.breaker_failure_threshold, "open_seconds": config.breaker_open_seconds},
            "timeline": timeline, "state_changes": changes, "simulated_waits_s": waits,
            "fallbacks": [f"{r.reason.value}/{r.attempts}/{r.action}" for r in context.fallbacks],
            "injected_failed_attempts": context.injector.injected, "real_calls_total": calls["real"]}


# ====================================================================== the demonstration


def run_demo(demo: Demo) -> None:
    check = demo.check

    demo.part = PARTS[0]
    normal = demo.cli("A", "start", "--offline-scenario", scenario("minor_belt_nothing_to_buy"))
    run, trace = normal["result"]["run"], normal["trace"]
    check(normal, normal["exit_code"] == 0 and run["outcome"] == "logged", "the run completes and is auto-logged, as without tracing")
    check(normal, trace["complete"] and trace["roots"] == ["team.start"] and trace["run_ids"] == [run["run_id"]],
          "one complete trace: one root span, every span linked to it, the run ID on every span")
    check(normal, [line.strip().split(" ")[0] for line in trace["tree"] if line.startswith("  node.")][:5]
          == [f"node.{role}" for role in ROLES], "the five specialist roles appear in order as spans")
    check(normal, len(dependency(normal, "sensor_feed.")) == 1 and len(dependency(normal, "erp.")) >= 6,
          "the sensor-feed call and every ERP lookup are spans below the role that made them")
    check(normal, trace["errors"] == 0 and trace["has_durations"] and normal["result"]["m7"]["fallbacks"] == [],
          "every span has a status and a duration; nothing failed; no fallback")

    demo.part = PARTS[1]
    transient = demo.cli("A", "start", "--offline-scenario", scenario("minor_belt_existing_order"),
                         inject="sensor_transient_once")
    (sensor,) = dependency(transient, "sensor_feed.")
    check(transient, transient["result"]["m7"]["injected_failures"] == 1, "exactly one failure was injected (a timeout)")
    check(transient, "ok" in sensor and "attempts=2" in sensor, "the sensor call succeeded on its second attempt")
    check(transient, transient["result"]["m7"]["fallbacks"] == []
          and transient["result"]["run"]["errors"] == [], "no fallback was needed and the run has no error")

    demo.part = PARTS[2]
    down = demo.cli("B", "start", "--offline-scenario", scenario("minor_belt_nothing_to_buy"), inject="sensor_timeout")
    run, m7 = down["result"]["run"], down["result"]["m7"]
    (sensor,) = dependency(down, "sensor_feed.")
    check(down, "attempts=3" in sensor and "(timeout)" in sensor and m7["injected_failures"] == 3,
          "the sensor feed was tried three times and never a fourth")
    check(down, len(m7["fallbacks"]) == 1 and "action: human_review" in m7["fallbacks"][0]
          and "alarm limits of CONV-BELT for reference only" in m7["fallbacks"][0],
          "a safe fallback was recorded: human review, with the asset class's alarm limits for reference")
    check(down, down["result"]["waiting"] and run["route"] == "human_approval" and "default_safe" in run["risk_reasons"],
          "the same record that part 1 auto-logged now waits for a human")
    check(down, [a["action_type"] for a in run["actions"]] == ["request_human_review"], "nothing was logged automatically")

    demo.part = PARTS[3]
    erp = demo.cli("B", "start", "--offline-scenario", scenario("minor_robot_parts_to_buy"), inject="erp_unavailable")
    run, m7 = erp["result"]["run"], erp["result"]["m7"]
    lookups = dependency(erp, "erp.")
    check(erp, [("attempts=3" in line) for line in lookups[:3]] == [True] * 3, "three lookups failed after three attempts each")
    check(erp, m7["breakers"]["erp"] == "open" and any("circuit open, no call made" in f for f in m7["fallbacks"]),
          "the breaker opened and every further lookup was refused without a call")
    check(erp, run["draft"]["lines"] == [] and run["reviews"][-1]["verdict"] == "escalate" and erp["result"]["waiting"],
          "no purchase line was drafted; the Safety Reviewer escalated; the run waits for a human")
    request = erp["result"]["request"]
    approved = demo.cli("B", "approve", run["run_id"], "--record-id", request["record_id"], "--hash",
                        request["recommendation_hash"], "--approver", APPROVER)
    check(approved, approved["result"]["run"]["outcome"] == "approved_recorded"
          and approved["result"]["run"]["purchase_record"] is None, "the human approves the recommendation; nothing is bought")
    check(approved, approved["trace"]["complete"] and approved["trace"]["run_ids"] == [run["run_id"]]
          and approved["trace"]["trace_id"] != erp["trace"]["trace_id"],
          "the approval is a second trace with the same run ID: one run followed across two commands")

    demo.part = PARTS[4]
    recovery = demo.note("in-process: three failed ERP lookups, the cool-down, one trial call (simulated clock)", breaker_recovery())
    result = recovery["result"]
    timeline = result["timeline"]
    check(recovery, [t["breaker_after"] for t in timeline[:3]] == ["closed", "closed", "open"],
          "the breaker opens at the third failed call")
    check(recovery, [(t["reply_ok"], t["real_calls_made"]) for t in timeline[3:5]] == [(False, 0), (False, 0)],
          "while open, also one second before the cool-down ends, no call is made")
    check(recovery, (timeline[5]["reply_ok"], timeline[5]["real_calls_made"], timeline[5]["breaker_after"]) == (True, 1, "closed"),
          "after 30 seconds exactly one trial call goes to the real inventory table, succeeds, and closes the breaker")
    check(recovery, result["state_changes"] == ["closed -> open (failure_threshold_reached)",
                                                "open -> half_open (cool_down_elapsed)",
                                                "half_open -> closed (trial_succeeded)"],
          "the states were closed, open, half-open, closed")
    check(recovery, result["simulated_waits_s"] == [0.25, 0.5] * 3 and result["real_calls_total"] == 2,
          "retries waited 0.25 s and 0.5 s per failed call; only the trial and the call after it reached the table")

    demo.part = PARTS[5]
    permanent = demo.cli("B", "start", "--offline-scenario", scenario("minor_robot_rejected"), inject="sensor_permanent")
    (sensor,) = dependency(permanent, "sensor_feed.")
    check(permanent, "attempts=1" in sensor and permanent["result"]["m7"]["injected_failures"] == 1,
          "the failing call was made once and not retried")
    check(permanent, permanent["result"]["m7"]["breakers"]["sensor_feed"] == "closed"
          and not any(f.startswith("sensor_feed") for f in permanent["result"]["m7"]["fallbacks"]),
          "a permanent error does not count against the breaker and is not reported as an outage")
    check(permanent, permanent["result"]["waiting"] and permanent["result"]["run"]["route"] == "human_approval",
          "the run still ends at a human")

    demo.part = PARTS[6]
    counts = {
        "state A (normal run and recovered run)": {
            "log entries": demo.count("A", "SELECT COUNT(*) FROM actions WHERE action_type = 'log_minor_issue'"),
            "purchase records": demo.count("A", "SELECT COUNT(*) FROM m6_purchase_records")},
        "state B (every failure scenario)": {
            "log entries": demo.count("B", "SELECT COUNT(*) FROM actions WHERE action_type = 'log_minor_issue'"),
            "review requests": demo.count("B", "SELECT COUNT(*) FROM actions WHERE action_type = 'request_human_review'"),
            "decisions": demo.count("B", "SELECT COUNT(*) FROM decisions"),
            "stored drafts": demo.count("B", "SELECT COUNT(*) FROM m6_drafts"),
            "purchase records": demo.count("B", "SELECT COUNT(*) FROM m6_purchase_records")}}
    summary = demo.note("database counts after all commands", counts)
    failures = counts["state B (every failure scenario)"]
    check(summary, failures["log entries"] == 0 and failures["purchase records"] == 0,
          "in the failure scenarios nothing was logged automatically and nothing was bought")
    check(summary, failures["stored drafts"] == 1,
          "one draft is stored (part 6, where the ERP was healthy): it waits for a human and is not a purchase")
    check(summary, failures["review requests"] == 3 and failures["decisions"] == 1,
          "all three failed runs went to a human; the only decision is the human's approval in part 4")
    check(summary, counts["state A (normal run and recovered run)"]["log entries"] == 1,
          "the normal run of part 1 was auto-logged: the difference is the failure, not the tracing")

    demo.part = PARTS[7]
    texts = {name: (demo.state(name) / "logs" / "traces.jsonl").read_text(encoding="utf-8") for name in ("A", "B")}
    spans = demo.spans("A") + demo.spans("B")
    fields = {"span fields": sorted(spans[0]), "attribute keys used": sorted({key for s in spans for key in s["attributes"]}),
              "spans written": len(spans), "traces": len({s["trace_id"] for s in spans}),
              "example": down["trace"]["tree"][:8]}
    content = demo.note("the trace files of both state folders", fields)
    check(content, set(fields["span fields"]) == {"type", "trace_id", "run_id", "span_id", "parent_id", "name", "kind",
                                                  "start", "end", "duration_ms", "status", "error_type", "attributes",
                                                  "events"},
          "every span has the correlation IDs, a parent, start and end time, a duration, a status and the failure type")
    check(content, fields["traces"] == 6, "six commands were traced: six traces")
    forbidden = ["Belt tracking", "elastomeric", "Spatter", APPROVER, "Asha", "VPW-SUP", "API_KEY", "sk-", "Bearer "]
    check(content, not any(word in text for text in texts.values() for word in forbidden),
          "no record text, recommendation text, approver name, supplier or key appears in any trace file")
    check(content, all(key in fields["attribute keys used"] for key in ("fallback_action", "limit_vibration_trip_mm_s", "attempts")),
          "the fallback, the alarm limits and the attempt counts are in the trace")


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return _HEX16.sub("<span>", _HEX32.sub("<trace>", _TIME.sub("<time>", value)))
    if isinstance(value, list):
        return [_mask(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    return value


def write_transcript(demo: Demo, report_dir: Path, outcome: str) -> Path:
    report_dir.mkdir(parents=True, exist_ok=True)
    steps = _mask(demo.steps)
    commands = sum(step["command"][0] == "python" for step in steps)
    (report_dir / "transcript.json").write_text(
        json.dumps({"outcome": outcome, "steps": steps}, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8", newline="\n")
    lines = ["# PlantGuard M7 reliability and tracing — offline demonstration", "",
             f"Outcome: **{outcome}**. {commands} commands, each in its own process, and {len(steps) - commands} in-process "
             "steps. Stand-in models; no API call; injected failures only; mock purchase records only.", ""]
    part = None
    for step in steps:
        if step["part"] != part:
            part = step["part"]
            lines += [f"## {part}", ""]
        lines.append(f"`{' '.join(step['command'])}`" + (f" → exit code {step['exit_code']}" if step["command"][0] == "python" else ""))
        lines += [f"- checked: {text}" for text in step["checks"]]
        m7 = step["result"].get("m7") if isinstance(step["result"], dict) else None
        if m7:
            lines += [f"- SAFE FALLBACK: {text}" for text in m7["fallbacks"][:4]]
            if len(m7["fallbacks"]) > 4:
                lines.append(f"- ... and {len(m7['fallbacks']) - 4} more fallback(s)")
        if step["trace"]:
            lines += ["", f"  trace {step['trace']['trace_id']}: {step['trace']['spans']} spans, complete: "
                          f"{str(step['trace']['complete']).lower()}, failed spans: {step['trace']['errors']}", "", "```"]
            lines += step["trace"]["tree"][:14] + (["..."] if len(step["trace"]["tree"]) > 14 else []) + ["```"]
        if step["command"][0] != "python":
            lines += ["", "```json", json.dumps(step["result"], indent=1, sort_keys=True)[:2500], "```"]
        lines.append("")
    markdown = report_dir / "transcript.md"
    markdown.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return markdown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline demonstration of M7 tracing and reliability.")
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    args = parser.parse_args(argv)
    root = Path(tempfile.mkdtemp(prefix="plantguard_reliability_demo_"))
    demo = Demo(root)
    try:
        run_demo(demo)
        outcome, code = "PASSED", 0
    except DemoFailed as error:
        print(f"DEMO FAILED\n{error}", file=sys.stderr)
        outcome, code = "FAILED", 1
    markdown = write_transcript(demo, args.report_dir, outcome)
    shutil.rmtree(root, ignore_errors=True)
    print(f"Reliability demo {outcome}: {len(demo.steps)} steps. Transcript: {markdown}")
    return code


if __name__ == "__main__":
    sys.exit(main())
