"""M5 / M6 process-level kill-and-resume demonstration (evaluator feedback M5.C4/C5, M6.C4/C5). Offline; no model call.

    python scripts/demo_kill_resume.py [--out evaluation/reports/kill_resume_demo] [--only m5|m6]

Every step is a separate operating-system process running the UNMODIFIED command line (``scripts/workflow.py`` for
the M5 workflow, ``scripts/team_workflow.py --lookups mcp`` for the M6 team, whose lookups and supplier register go
through the local MCP server process):

1. ``start`` a run that needs a human decision (process A, exits normally, run waiting at the approval interrupt);
2. ``approve`` / ``reject`` in process B. Process B is the same command line with ONE addition: when execution reaches
   a named point (for example just after the approved action was committed, or just before the mock purchase record
   is written), it writes a marker file and stops there. This demo then KILLS process B from outside
   (``Popen.kill``: TerminateProcess on Windows, SIGKILL on Linux) — no exception, no ``finally``, no clean-up;
3. ``status`` in process C shows the interrupted run;
4. ``resume`` in process D (unmodified command line) finishes the run from its last checkpoint;
5. the action database is counted: exactly one approved action / one mock purchase record for an approval, none for
   a rejection; a repeated decision is refused or answered with the existing record, never a second one.

Writes ``transcript.json`` and ``transcript.md``. Run IDs, process IDs, temporary paths and timestamps are replaced
by placeholders so the same code gives the same transcript.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
M5_CLI = PROJECT_ROOT / "scripts" / "workflow.py"
TEAM_CLI = PROJECT_ROOT / "scripts" / "team_workflow.py"
M5_FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "workflow"
TEAM_FIXTURES = PROJECT_ROOT / "tests" / "fixtures" / "team"
DEFAULT_OUT = PROJECT_ROOT / "evaluation" / "reports" / "kill_resume_demo"
APPROVER = "Asha Demo"
BLOCK_TIMEOUT_S = 600.0
STEP_TIMEOUT_S = 900.0

# Block points: (module, attribute path, when). "before": block on entry; "after": run the real call, then block.
BLOCK_POINTS = {
    "m5_after_approved_action": ("capstone.tools.workflow_actions", "ActionStore.record_approved_recommendation", "after"),
    "m5_before_record_rejection": ("capstone.workflows.approvals", "record_rejection_node", "before"),
    "team_before_purchase_record": ("capstone.tools.procurement_actions", "ProcurementStore.ensure_purchase_record",
                                    "before"),
    "team_after_purchase_record": ("capstone.tools.procurement_actions", "ProcurementStore.ensure_purchase_record",
                                   "after"),
}


# ====================================================================== worker (process B)


def worker(point: str, marker: Path, cli: Path, argv: list[str]) -> int:
    """Install the block point, then run the unmodified command line's ``main(argv)`` in this process."""
    import importlib
    import importlib.util

    module_name, path, when = BLOCK_POINTS[point]
    module = importlib.import_module(module_name)
    owner_name, _, attribute = path.rpartition(".")
    owner = getattr(module, owner_name) if owner_name else module
    real = getattr(owner, attribute)

    def block() -> None:
        marker.write_text(f"{os.getpid()} {point}\n", encoding="utf-8")
        while True:  # wait here until this process is killed from outside
            time.sleep(1.0)

    def blocking(*args: Any, **kwargs: Any) -> Any:
        if when == "before":
            block()
        result = real(*args, **kwargs)
        block()
        return result

    setattr(owner, attribute, blocking)
    sys.path.insert(0, str(cli.parent))
    spec = importlib.util.spec_from_file_location("cli_under_test", cli)
    assert spec is not None and spec.loader is not None
    cli_module = importlib.util.module_from_spec(spec)
    sys.argv = [str(cli), *argv]
    spec.loader.exec_module(cli_module)
    return int(cli_module.main(argv) or 0)


# ====================================================================== orchestrator


class Placeholders:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def add(self, value: str | None, label: str) -> None:
        if value:
            self.values[value] = label

    def apply(self, value: Any) -> Any:
        if isinstance(value, str):
            for raw, label in sorted(self.values.items(), key=lambda item: -len(item[0])):
                value = value.replace(raw, label)
            value = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?", "<timestamp>", value)
            return value
        if isinstance(value, list):
            return [self.apply(v) for v in value]
        if isinstance(value, dict):
            return {self.apply(k): self.apply(v) for k, v in value.items()}
        return value


def _environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
    env["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    env["PYTHONPATH"] = os.pathsep.join([str(PROJECT_ROOT / "src"), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    return env


def _cli_prefix(kind: str, state: Path) -> tuple[Path, list[str]]:
    if kind == "m5":
        return M5_CLI, ["--state-dir", str(state), "--json"]
    return TEAM_CLI, ["--state-dir", str(state), "--json", "--lookups", "mcp"]


def run_cli(kind: str, state: Path, *arguments: str) -> tuple[int, dict[str, Any] | None, str]:
    cli, prefix = _cli_prefix(kind, state)
    done = subprocess.run([sys.executable, str(cli), *prefix, *arguments], capture_output=True, text=True,
                          timeout=STEP_TIMEOUT_S, cwd=PROJECT_ROOT, env=_environment())
    try:
        parsed = json.loads(done.stdout)
    except ValueError:
        parsed = None
    return done.returncode, parsed, done.stderr


def kill_during(kind: str, state: Path, point: str, arguments: list[str]) -> dict[str, Any]:
    """Process B: the decision command with a block point; killed from outside once it is blocked there."""
    cli, prefix = _cli_prefix(kind, state)
    marker = state / f"blocked_{point}.marker"
    command = [sys.executable, str(Path(__file__).resolve()), "--worker", point, str(marker), str(cli), "--",
               *prefix, *arguments]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=PROJECT_ROOT,
                               env=_environment())
    deadline = time.monotonic() + BLOCK_TIMEOUT_S
    while not marker.exists():
        if process.poll() is not None:
            out, err = process.communicate()
            raise RuntimeError(f"worker exited ({process.returncode}) before reaching {point}: {err[-2000:]}")
        if time.monotonic() > deadline:
            process.kill()
            raise RuntimeError(f"worker did not reach {point} in time")
        time.sleep(0.2)
    blocked_pid = int(marker.read_text(encoding="utf-8").split()[0])
    process.kill()  # TerminateProcess / SIGKILL: the process gets no chance to clean up
    process.communicate(timeout=60)
    # On Windows a virtual-environment python.exe is a launcher that runs the interpreter as a child process (in a
    # job object that ends with it). The blocked interpreter is that child: confirm it is gone, kill it if not.
    killed_directly = False
    if blocked_pid != process.pid and not _gone(blocked_pid, 10.0):
        _kill(blocked_pid)
        killed_directly = True
    return {"block_point": point, "blocked_interpreter_terminated": _gone(blocked_pid, 30.0),
            "blocked_interpreter_killed_directly": killed_directly, "killed_from_outside": True,
            "worker_exit_was_normal": process.returncode == 0}


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True)
        return f'"{pid}"' in out.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    else:
        import signal
        os.kill(pid, signal.SIGKILL)


def _gone(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _alive(pid):
            return True
        time.sleep(0.2)
    return not _alive(pid)


def _count(state: Path, sql: str, *params: Any) -> int:
    conn = sqlite3.connect(f"file:{state / 'outputs' / 'workflow_actions.sqlite3'}?mode=ro", uri=True)
    try:
        return int(conn.execute(sql, params).fetchone()[0])
    finally:
        conn.close()


def counts(state: Path, run_id: str, record_id: str, team: bool) -> dict[str, int]:
    found = {
        "decisions": _count(state, "SELECT COUNT(*) FROM decisions WHERE run_id = ?", run_id),
        "approved_actions": _count(state, "SELECT COUNT(*) FROM actions WHERE action_type = 'approved' AND record_id = ?",
                                   record_id),
        "review_requests": _count(state, "SELECT COUNT(*) FROM actions WHERE action_type = 'request_human_review' "
                                         "AND run_id = ?", run_id),
    }
    if team:
        found["mock_purchase_records"] = _count(state, "SELECT COUNT(*) FROM m6_purchase_records WHERE run_id = ?", run_id)
    return found


def _run_summary(view: dict[str, Any] | None) -> dict[str, Any]:
    run = (view or {}).get("run") or {}
    summary = {"status": run.get("status", run.get("team_status")),
               **{k: run.get(k) for k in ("outcome", "approval_status")}}
    if "purchase_record" in run:
        summary["purchase_record_in_state"] = run.get("purchase_record") is not None
    return summary


def scenario(kind: str, name: str, fixture: Path, decision: str, point: str, placeholders: Placeholders,
             root: Path) -> dict[str, Any]:
    state = root / name
    state.mkdir(parents=True)
    placeholders.add(str(state), f"<state:{name}>")
    team = kind == "team"
    steps: list[dict[str, Any]] = []

    code, started, err = run_cli(kind, state, "start", "--offline-scenario", str(fixture))
    if started is None or not started.get("waiting"):
        raise RuntimeError(f"{name}: start did not stop at the approval interrupt (exit {code}): {err[-2000:]}")
    run_id, request = started["run"]["run_id"], started["request"]
    placeholders.add(run_id, f"<run:{name}>")
    steps.append({"process": "A", "command": "start", "exit_code": code, "waiting_for_decision": True,
                  **_run_summary(started)})

    binding = ["--record-id", request["record_id"], "--hash", request["recommendation_hash"], "--approver", APPROVER]
    if decision == "approve":
        if team and (request.get("procurement") or {}).get("draft_hash"):
            binding += ["--draft-hash", request["procurement"]["draft_hash"]]
        arguments = ["approve", run_id, *binding]
    else:
        arguments = ["reject", run_id, *binding, "--reason", "Demo rejection"]
    killed = kill_during(kind, state, point, arguments)
    steps.append({"process": "B", "command": decision, **killed,
                  "after_kill": counts(state, run_id, request["record_id"], team)})

    code, shown, _ = run_cli(kind, state, "status", run_id)
    steps.append({"process": "C", "command": "status", "exit_code": code, **_run_summary(shown)})

    code, resumed, err = run_cli(kind, state, "resume", run_id)
    steps.append({"process": "D", "command": "resume", "exit_code": code, **_run_summary(resumed),
                  "after_resume": counts(state, run_id, request["record_id"], team)})

    code, again, _ = run_cli(kind, state, *arguments)
    steps.append({"process": "E", "command": f"{decision} again (same decision)", "exit_code": code,
                  **_run_summary(again), "after_repeat": counts(state, run_id, request["record_id"], team)})

    final = counts(state, run_id, request["record_id"], team)
    expected_records = 1 if decision == "approve" else 0
    checks = {
        "worker_was_killed_at_the_block_point": killed["blocked_interpreter_terminated"] and not killed["worker_exit_was_normal"],
        "run_was_left_unfinished_by_the_kill": steps[2]["status"] != "completed",
        "resume_completed_the_run": steps[3]["status"] == "completed",
        "exactly_one_decision": final["decisions"] == 1,
        f"approved_actions_equal_{expected_records}": final["approved_actions"] == expected_records,
        "one_review_request": final["review_requests"] == 1,
    }
    procurement = request.get("procurement") or {}
    escalated_draft = bool(procurement.get("line_count")) and procurement.get("can_confirm") is False
    if team and escalated_draft:
        # a draft the Safety Reviewer escalated can never become a purchase record, approved, killed or resumed
        checks["escalated_draft_never_became_a_purchase_record"] = final["mock_purchase_records"] == 0
    elif team:
        checks[f"mock_purchase_records_equal_{expected_records}_or_0_if_draft_had_no_lines"] = (
            final["mock_purchase_records"] == (expected_records if procurement.get("draft_hash") else 0))
    extra: dict[str, Any] = {}
    if request.get("criticality") == "A" and team:
        draft = (started.get("run") or {}).get("draft") or {}
        lines = draft.get("lines") or []
        extra = {"asset_tag": request.get("asset_tag"), "criticality": "A",
                 "purchase_lines": [{k: line.get(k) for k in ("part_number", "quantity", "line_total_inr")}
                                    for line in lines],
                 "draft_notes": [{k: note.get(k) for k in ("kind", "code", "part_number")}
                                 for note in draft.get("notes") or []],
                 "draft_verdict": procurement.get("verdict"), "draft_can_be_confirmed": procurement.get("can_confirm"),
                 "purchase_errors_after_resume": [{k: e.get(k) for k in ("step", "kind", "detail")}
                                                  for e in ((resumed or {}).get("run") or {}).get("errors") or []]}
        checks["critical_asset_draft_has_purchase_lines"] = bool(lines)
    return {**extra, "name": name, "workflow": "M5 single-agent workflow" if kind == "m5" else "M6 five-role team over MCP",
            "fixture": fixture.relative_to(PROJECT_ROOT).as_posix(), "decision": decision, "steps": steps,
            "final_counts": final, "checks": checks, "passed": all(checks.values())}


SCENARIOS = [
    ("m5", "m5_approve_killed_after_action", M5_FIXTURES / "critical_compressor_approve.json", "approve",
     "m5_after_approved_action"),
    ("m5", "m5_reject_killed_before_close", M5_FIXTURES / "critical_compressor_reject.json", "reject",
     "m5_before_record_rejection"),
    ("team", "team_approve_killed_before_purchase", TEAM_FIXTURES / "minor_robot_parts_to_buy.json", "approve",
     "team_before_purchase_record"),
    ("team", "team_approve_killed_after_purchase", TEAM_FIXTURES / "minor_robot_parts_to_buy.json", "approve",
     "team_after_purchase_record"),
    ("team", "team_reject_killed_before_close", TEAM_FIXTURES / "minor_robot_rejected.json", "reject",
     "m5_before_record_rejection"),
    # criticality-A centrifugal pump (independent re-check of M6.C4/C5): procurement for a critical asset over MCP
    ("team", "team_critical_pump_approve_killed_before_purchase_step",
     TEAM_FIXTURES / "critical_pump_parts_to_buy.json", "approve", "team_before_purchase_record"),
    ("team", "team_critical_pump_approve_killed_after_purchase_step",
     TEAM_FIXTURES / "critical_pump_parts_to_buy.json", "approve", "team_after_purchase_record"),
]


def render(report: dict[str, Any]) -> str:
    lines = ["# Kill-and-resume demonstration (M5 workflow, M6 team over MCP)", "",
             "Generated by `python scripts/demo_kill_resume.py`. Offline; stand-in models; no model call. Each step is "
             "a separate process running the unmodified command line; process B is killed from outside "
             "(`Popen.kill`) while it is stopped at the named point. Placeholders replace run IDs, paths and times.", "",
             f"Result: **{'all scenarios passed' if report['passed'] else 'FAILED'}** "
             f"({sum(s['passed'] for s in report['scenarios'])}/{len(report['scenarios'])}).", ""]
    for item in report["scenarios"]:
        lines += [f"## {item['name']} — {item['workflow']}", "",
                  f"Fixture `{item['fixture']}`, decision **{item['decision']}**.", ""]
        if item.get("criticality"):
            bought = ", ".join(f"{p['part_number']} x {p['quantity']} = INR {p['line_total_inr']:,}"
                               for p in item["purchase_lines"]) or "none"
            notes = ", ".join(f"{n['kind']} / {n['code']} / {n['part_number']}" for n in item["draft_notes"]) or "none"
            errors = ", ".join(f"{e['step']}: {e['kind']} ({e['detail']})"
                               for e in item["purchase_errors_after_resume"]) or "none"
            lines += [f"Asset `{item['asset_tag']}`, criticality **{item['criticality']}**. Draft purchase lines: "
                      f"{bought}. Draft notes: {notes}. Safety Reviewer verdict on the draft: "
                      f"**{item['draft_verdict']}** (can be confirmed: {item['draft_can_be_confirmed']}). "
                      f"Purchase step after resume: {errors}.", ""]
        lines += ["| Process | Command | Exit | Status | Outcome | Approval | Counts |", "|---|---|---|---|---|---|---|"]
        for step in item["steps"]:
            numbers = step.get("after_kill") or step.get("after_resume") or step.get("after_repeat") or {}
            exit_text = "killed" if step["process"] == "B" else str(step.get("exit_code"))
            extra = f" (killed at `{step['block_point']}`)" if step["process"] == "B" else ""
            lines.append(f"| {step['process']} | {step['command']}{extra} | {exit_text} | {step.get('status', '-')} | "
                         f"{step.get('outcome') or '-'} | {step.get('approval_status') or '-'} | "
                         f"{', '.join(f'{k}={v}' for k, v in numbers.items()) or '-'} |")
        lines += ["", "Checks: " + "; ".join(f"{k}: {'PASS' if v else 'FAIL'}" for k, v in item["checks"].items()), ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--worker"]:
        separator = argv.index("--")
        point, marker, cli = argv[1], Path(argv[2]), Path(argv[3])
        return worker(point, marker, cli, argv[separator + 1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--only", choices=("m5", "m6"))
    args = parser.parse_args(argv)
    placeholders = Placeholders()
    results = []
    with tempfile.TemporaryDirectory(prefix="pg_kill_resume_") as temporary:
        root = Path(temporary)
        placeholders.add(str(root), "<tmp>")
        for kind, name, fixture, decision, point in SCENARIOS:
            if args.only and (kind == "m5") != (args.only == "m5"):
                continue
            print(f"scenario {name} ...", flush=True)
            results.append(scenario(kind, name, fixture, decision, point, placeholders, root))
            print(f"  passed={results[-1]['passed']} counts={results[-1]['final_counts']}", flush=True)
    report = placeholders.apply({"demo": "kill_and_resume", "platform_kill": "Popen.kill (TerminateProcess / SIGKILL)",
                                 "model_calls": 0, "scenarios": results,
                                 "passed": bool(results) and all(r["passed"] for r in results)})
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "transcript.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (args.out / "transcript.md").write_text(render(report), encoding="utf-8")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
