"""Reproducible offline demonstration of the M5 workflow through its command line. No API call, no network.

Usage (from the project root):
    python scripts/demo_workflow.py                    # temporary state folder, transcript in evaluation/reports/workflow_demo/
    python scripts/demo_workflow.py --report-dir DIR   # write the transcript somewhere else
    python scripts/demo_workflow.py --state-dir DIR    # use (and keep) this EMPTY folder instead of a temporary one

Every step is a SEPARATE process running ``python scripts/workflow.py --json ...``; nothing is shared between steps
except the files in the state folder, so each step is also a restart. The demo uses the scenario files in
tests/fixtures/workflow/ (deterministic stand-in models, the real M4 answer pipeline on a temporary index) and writes
only to the state folder and the report folder. The production runtime folders are not written.

Seven parts: (1) a minor criticality-C event is auto-logged; (2) a critical event waits for a human;
(3) approval and resume; (4) rejection; (5) an abstained recommendation can only be rejected;
(6) review-queue failure and explicit retry; (7) wrong hash and unknown run are refused.

Each step states what is expected; the demo stops with exit code 1 at the first step that behaves differently.
The transcript (transcript.md and transcript.json) is the same on every run: timestamps, checkpoint IDs and the
state folder path are replaced by placeholders.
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
CLI = PROJECT_ROOT / "scripts" / "workflow.py"
SCENARIOS = PROJECT_ROOT / "tests" / "fixtures" / "workflow"
DEFAULT_REPORT_DIR = PROJECT_ROOT / "evaluation" / "reports" / "workflow_demo"
UNKNOWN_RUN = "RUN-000000000000"
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
_CHECKPOINT = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")


class DemoFailed(Exception):
    pass


class Demo:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.steps: list[dict[str, Any]] = []
        self.part = ""

    # ---------------------------------------------------------------- running and recording

    def cli(self, expect: str, *arguments: str, exit_code: int = 0) -> dict[str, Any]:
        """Run one CLI command in a new process, record it, and check its exit code."""
        command = [sys.executable, str(CLI), "--state-dir", str(self.state_dir), "--json", *arguments]
        done = subprocess.run(command, capture_output=True, text=True, timeout=300, cwd=PROJECT_ROOT)
        try:
            result = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {}
        except ValueError:
            result = {}
        shown = ["python", "scripts/workflow.py", "--state-dir", "<state>", "--json", *arguments]
        step = {"part": self.part, "number": len(self.steps) + 1, "expect": expect, "command": " ".join(shown),
                "exit_code": done.returncode, "result": result,
                "stderr": [line for line in done.stderr.splitlines() if line.strip()][-3:]}
        self.steps.append(step)
        if done.returncode != exit_code:
            raise DemoFailed(f"step {step['number']} ({expect}): exit code {done.returncode}, expected {exit_code}\n"
                             f"{done.stdout[-600:]}\n{done.stderr[-600:]}")
        return result

    def check(self, condition: bool, what: str) -> None:
        self.steps[-1].setdefault("checks", []).append(what)
        if not condition:
            raise DemoFailed(f"step {self.steps[-1]['number']}: NOT as expected: {what}\n"
                             f"{json.dumps(self.steps[-1]['result'], indent=1)[:1500]}")

    def note(self, text: str) -> None:
        self.steps.append({"part": self.part, "number": len(self.steps) + 1, "note": text})

    # ---------------------------------------------------------------- evidence read straight from the files

    def rows(self, table: str) -> list[tuple]:
        path = self.state_dir / "outputs" / "workflow_actions.sqlite3"
        if not path.is_file():
            return []
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            return conn.execute(f"SELECT * FROM {table}").fetchall()
        finally:
            conn.close()

    def count(self, action_type: str) -> int:
        return sum(1 for row in self.rows("actions") if row[1] == action_type)

    def queue_lines(self) -> int:
        path = self.state_dir / "outputs" / "human_review_requests.jsonl"
        return len([x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]) if path.is_file() else 0


def scenario(name: str) -> str:
    return str((SCENARIOS / f"{name}.json").relative_to(PROJECT_ROOT).as_posix())


def binding(result: dict[str, Any]) -> list[str]:
    """What an approver types, copied from what 'start' or 'status' showed."""
    request = result["request"]
    return [result["run"]["run_id"], "--record-id", request["record_id"], "--hash", request["recommendation_hash"]]


def run_demo(demo: Demo) -> None:
    d = demo

    d.part = "1. A minor criticality-C event is auto-logged"
    logged = d.cli("completed and logged, no human needed", "start", "--offline-scenario", scenario("minor_belt_auto_log"))
    run = logged["run"]
    d.check((run["status"], run["outcome"], run["route"]) == ("completed", "logged", "auto_log"), "route auto_log, outcome logged")
    d.check(run["asset"]["criticality"] == "C" and run["approval_status"] == "not_required", "criticality C, no approval required")
    d.check(run["recommendation"]["status"] == "answered" and run["recommendation"]["citations"], "answered with a citation")
    d.check(d.count("log_minor_issue") == 1 and d.rows("decisions") == [], "one log entry in the database, no decision")
    again = d.cli("the same event again is refused; nothing is duplicated", "start", "--offline-scenario",
                  scenario("minor_belt_auto_log"), exit_code=3)
    d.check(again["error"] == "RunAlreadyExists" and d.count("log_minor_issue") == 1, "RunAlreadyExists; still one log entry")
    resumed = d.cli("resume of the finished run runs nothing", "resume", run["run_id"])
    d.check(resumed["invocations"] == 0 and resumed["run"]["outcome"] == "logged", "0 graph invocations; outcome unchanged")

    d.part = "2. A critical event reaches human approval"
    waiting = d.cli("stops and waits for a human", "start", "--offline-scenario", scenario("critical_compressor_approve"))
    run_a = waiting["run"]
    d.check(waiting["waiting"] and (run_a["status"], run_a["approval_status"]) == ("awaiting_approval", "pending"),
            "status awaiting_approval, approval pending")
    d.check(run_a["asset"]["criticality"] == "A" and "criticality_a" in run_a["risk_reasons"], "criticality A is the reason")
    d.check(waiting["request"]["can_approve"] and waiting["request"]["allowed_decisions"] == ["approve", "reject"],
            "an answered recommendation: approve or reject")
    d.check(d.count("request_human_review") == 1 and d.queue_lines() == 1 and d.count("approved") == 0,
            "one review request, one queue line, nothing approved")
    pending = d.cli("another process lists the waiting run", "pending")
    d.check([p["run_id"] for p in pending["pending"]] == [run_a["run_id"]], "exactly this run is pending")
    shown = d.cli("another process shows the same recommendation", "status", run_a["run_id"])
    d.check(shown["waiting"] and shown["request"] == waiting["request"], "same request, same hash, after a restart")
    idle = d.cli("resume without a decision keeps waiting", "resume", run_a["run_id"])
    d.check(idle["waiting"] and idle["invocations"] == 0 and d.rows("decisions") == [], "still waiting; 0 invocations; no decision")

    d.part = "7. Wrong hash and unknown run ID are refused"
    wrong = d.cli("approval with a wrong hash is refused", "approve", run_a["run_id"], "--record-id",
                  run_a["record_id"], "--hash", "9" * 64, "--approver", "Asha Rao", exit_code=3)
    d.check(wrong["error"] == "DecisionRejected" and d.rows("decisions") == [], "DecisionRejected; no decision written")
    other = d.cli("approval naming another record is refused", "approve", run_a["run_id"], "--record-id",
                  "PLANTGUARD-99999", "--hash", waiting["request"]["recommendation_hash"], "--approver", "Asha Rao", exit_code=3)
    d.check(other["error"] == "DecisionRejected" and d.rows("decisions") == [], "DecisionRejected; no decision written")
    unknown = d.cli("a decision for an unknown run is refused", "approve", UNKNOWN_RUN, "--record-id", "PLANTGUARD-99999",
                    "--hash", "9" * 64, "--approver", "Asha Rao", exit_code=3)
    d.check(unknown["error"] == "RunNotFound", "RunNotFound")
    missing = d.cli("resume of an unknown run is refused and starts nothing", "resume", UNKNOWN_RUN, exit_code=3)
    d.check(missing["error"] == "RunNotFound", "RunNotFound")
    total = d.cli("the list of runs is unchanged", "pending")
    d.check(total["total_runs"] == 2 and len(total["pending"]) == 1, "still two runs, one pending: nothing was started")

    d.part = "3. Approval and successful resume"
    approved = d.cli("approved: the recommendation is recorded once", "approve", *binding(waiting), "--approver", "Asha Rao",
                     "--note", "Proceed at the next stop.")
    run_done = approved["run"]
    d.check((run_done["status"], run_done["outcome"], run_done["approval_status"]) == ("completed", "approved_recorded", "approved"),
            "completed, approved_recorded")
    d.check(run_done["approval"]["approver"] == "Asha Rao" and run_done["recommendation_hash"] == run_a["recommendation_hash"],
            "approver recorded; the approved recommendation is the one shown")
    d.check(len(d.rows("decisions")) == 1 and d.count("approved") == 1 and d.count("request_human_review") == 1,
            "one decision, one approved record, one review request")
    repeat = d.cli("the same approval again changes nothing", "approve", *binding(waiting), "--approver", "Someone Else")
    d.check(repeat["invocations"] == 0 and repeat["run"]["approval"]["approver"] == "Asha Rao",
            "0 invocations; the first approver stands")
    resumed = d.cli("resume after completion runs nothing", "resume", run_a["run_id"])
    d.check(resumed["invocations"] == 0 and len(d.rows("decisions")) == 1 and d.count("approved") == 1,
            "0 invocations; still one decision and one approved record")
    conflict = d.cli("a later rejection is refused: the first decision stands", "reject", *binding(waiting), "--approver",
                     "Asha Rao", "--reason", "Changed my mind.", exit_code=3)
    d.check(conflict["error"] == "DecisionConflict" and d.count("approved") == 1, "DecisionConflict; nothing changed")

    d.part = "4. A rejected recommendation"
    second = d.cli("a second critical event waits for a human", "start", "--offline-scenario", scenario("critical_compressor_reject"))
    d.check(second["waiting"], "waiting")
    blank = d.cli("a rejection with a blank reason is refused", "reject", *binding(second), "--approver", "Asha Rao",
                  "--reason", "   ", exit_code=3)
    d.check(blank["error"] == "DecisionRejected" and len(d.rows("decisions")) == 1, "DecisionRejected; no new decision")
    rejected = d.cli("rejected: the reason is recorded, nothing is released", "reject", *binding(second), "--approver",
                     "Asha Rao", "--reason", "Vibration is within limits; monitor for one more shift.")
    run_r = rejected["run"]
    d.check((run_r["status"], run_r["outcome"]) == ("completed", "rejected") and run_r["approval"]["note"], "completed, rejected, reason kept")
    d.check(d.count("approved") == 1 and not any(a["action_type"] == "approved" for a in run_r["actions"]),
            "no approved record for the rejected run")
    late = d.cli("an approval after the rejection is refused", "approve", *binding(second), "--approver", "Asha Rao", exit_code=3)
    d.check(late["error"] == "DecisionConflict" and d.count("approved") == 1, "DecisionConflict; still one approved record")

    d.part = "5. An abstained recommendation can only be rejected"
    abstained = d.cli("the answer model finds no sufficient evidence: waits for a human", "start", "--offline-scenario",
                      scenario("abstained_reject_only"))
    d.check(abstained["waiting"] and abstained["run"]["recommendation"]["status"] == "abstained", "waiting, recommendation abstained")
    d.check(abstained["request"]["can_approve"] is False and abstained["request"]["allowed_decisions"] == ["reject"],
            "reject is the only allowed decision")
    refused = d.cli("approval of a non-actionable recommendation is refused", "approve", *binding(abstained), "--approver",
                    "Asha Rao", exit_code=3)
    d.check(refused["error"] == "DecisionRejected" and len(d.rows("decisions")) == 2 and d.count("approved") == 1,
            "DecisionRejected; nothing written")
    closed = d.cli("rejected with a reason and closed", "reject", *binding(abstained), "--approver", "Asha Rao",
                   "--reason", "No usable recommendation; inspect on site.")
    d.check(closed["run"]["outcome"] == "rejected" and d.count("approved") == 1, "rejected; still one approved record")

    d.part = "6. Review-queue failure and explicit retry"
    queue = d.state_dir / "outputs" / "human_review_requests.jsonl"
    saved = queue.read_bytes()
    queue.unlink()
    queue.mkdir()  # a folder where the queue file should be: the queue line cannot be written
    d.note("The review queue file is replaced by a folder of the same name: the queue cannot be written.")
    failed = d.cli("the review request is stored but its queue line is not: the run FAILS and is not shown as waiting",
                   "start", "--offline-scenario", scenario("queue_failure_retry"), exit_code=1)
    run_q = failed["run"]
    d.check(run_q["status"] == "failed" and not failed["waiting"], "status failed, not waiting")
    d.check([(e["node"], e["kind"]) for e in run_q["errors"]] == [("request_review", "review_queue_unavailable")],
            "error request_review / review_queue_unavailable")
    d.check(d.count("request_human_review") == 4 and len(d.rows("decisions")) == 3, "the request is in the database; no decision")
    undecidable = d.cli("a failed run cannot be approved", "approve", run_q["run_id"], "--record-id", run_q["record_id"],
                        "--hash", run_q["recommendation_hash"], "--approver", "Asha Rao", exit_code=3)
    d.check(undecidable["error"] == "DecisionRejected" and d.count("approved") == 1, "DecisionRejected; nothing approved")
    queue.rmdir()
    queue.write_bytes(saved)
    d.note("The queue file is restored: the queue is writable again.")
    plain = d.cli("a plain start does not restart the failed run", "start", "--offline-scenario",
                  scenario("queue_failure_retry"), exit_code=3)
    d.check(plain["error"] == "RunAlreadyExists", "RunAlreadyExists: retry is opt-in")
    retried = d.cli("explicit retry: same run, now waiting for a human", "start", "--offline-scenario",
                    scenario("queue_failure_retry"), "--retry-failed")
    d.check(retried["waiting"] and retried["run"]["run_id"] == run_q["run_id"], "same run ID, waiting")
    d.check(retried["run"]["actions"][0]["status"] == "existing" and d.count("request_human_review") == 4 and d.queue_lines() == 4,
            "the stored request was adopted: no duplicate request, one queue line for it")
    history = d.cli("the history shows both attempts and the retry record", "history", run_q["run_id"])
    attempts = history["attempts"]
    d.check([(a["number"], a["status"], a["is_latest"]) for a in attempts] == [(1, "failed", False), (2, "awaiting_approval", True)],
            "attempt 1 failed (kept), attempt 2 is the latest state")
    d.check(len(attempts[1]["retries"]) == 1 and attempts[1]["retries"][0]["failed_checkpoint_id"] == attempts[0]["checkpoint_ids"][-1],
            "the retry record points at the failed attempt's final checkpoint")
    no_more = d.cli("a waiting run cannot be retried again", "start", "--offline-scenario", scenario("queue_failure_retry"),
                    "--retry-failed", exit_code=3)
    d.check(no_more["error"] == "RunAlreadyExists", "RunAlreadyExists")
    final = d.cli("the retried run is approved once", "approve", *binding(retried), "--approver", "Ravi Kumar")
    d.check(final["run"]["outcome"] == "approved_recorded" and d.count("approved") == 2 and len(d.rows("decisions")) == 4,
            "approved_recorded; two approved records and four decisions in total")

    d.part = "Summary"
    end = d.cli("nothing is left pending", "pending")
    d.check(end["pending"] == [] and end["unreadable"] == [] and end["total_runs"] == 5, "five runs, none pending, none unreadable")
    d.check((d.count("log_minor_issue"), d.count("request_human_review"), d.count("approved"), len(d.rows("decisions")), d.queue_lines())
            == (1, 4, 2, 4, 4), "1 log entry, 4 review requests, 2 approved records, 4 decisions, 4 queue lines")


# ====================================================================== transcript


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return _CHECKPOINT.sub("<checkpoint>", _TIME.sub("<time>", value))
    if isinstance(value, list):
        return [_mask(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    return value


def write_transcript(demo: Demo, report_dir: Path, outcome: str) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    steps = _mask(demo.steps)
    commands = [s for s in steps if "command" in s]
    data = {"demo": "PlantGuard M5 workflow, offline", "outcome": outcome, "cli_processes": len(commands), "steps": steps}
    json_path, md_path = report_dir / "transcript.json", report_dir / "transcript.md"
    json_path.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    lines = ["# PlantGuard M5 workflow demonstration (offline)", "",
             f"Outcome: **{outcome}**. {len(commands)} commands, each in its own process. Stand-in models only; no API "
             "call, no network. Timestamps, checkpoint IDs and the state folder are shown as placeholders.", ""]
    part = None
    for step in steps:
        if step["part"] != part:
            part = step["part"]
            lines += [f"## {part}", ""]
        if "note" in step:
            lines += [f"*{step['note']}*", ""]
            continue
        result = step["result"]
        lines += [f"**Step {step['number']} - {step['expect']}**", "", "```", f"$ {step['command']}", f"exit code {step['exit_code']}"]
        if result.get("ok") is False:
            lines.append(f"refused: {result.get('error')}: {result.get('message')}")
        elif "run" in result:
            run = result["run"]
            lines.append(f"run {run['run_id']}  record {run['record_id']}  status {run['status']}  outcome {run['outcome']}  "
                         f"route {run['route']}  reasons {run['risk_reasons']}")
            lines.append(f"approval {run['approval_status']}  actions {[(a['action_type'], a['status']) for a in run['actions']]}  "
                         f"graph invocations {result.get('invocations')}")
            if run["recommendation"]["status"]:
                lines.append(f"recommendation ({run['recommendation']['status']}): {run['recommendation']['text']}")
            if result.get("waiting"):
                lines.append(f"WAITING: allowed {result['request']['allowed_decisions']}  hash {result['request']['recommendation_hash']}")
            if run["approval"]:
                lines.append(f"decision: {run['approval']['decision']} by {run['approval']['approver']}  note: {run['approval']['note']!r}")
            for error in run["errors"]:
                lines.append(f"error: {error['node']} / {error['kind']}")
        elif "pending" in result:
            lines.append(f"pending {[p['run_id'] for p in result['pending']]}  total runs {result['total_runs']}")
        elif "attempts" in result:
            for attempt in result["attempts"]:
                lines.append(f"attempt {attempt['number']}: status {attempt['status']}  errors {attempt['errors']}  "
                             f"latest {attempt['is_latest']}  retry records {len(attempt['retries'])}")
        lines.append("```")
        lines += [f"- checked: {text}" for text in step.get("checks", [])] + [""]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return md_path, json_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR, help="where the transcript is written")
    parser.add_argument("--state-dir", type=Path, help="an EMPTY folder to use and keep (default: a temporary folder)")
    args = parser.parse_args(argv)

    temporary = args.state_dir is None
    state_dir = Path(tempfile.mkdtemp(prefix="plantguard_demo_")) if temporary else args.state_dir.resolve()
    if not temporary:
        if state_dir == (PROJECT_ROOT / "runtime").resolve() or PROJECT_ROOT / "runtime" in state_dir.parents:
            print("refused: the demonstration never uses the project's runtime folder", file=sys.stderr)
            return 2
        state_dir.mkdir(parents=True, exist_ok=True)
        if any(state_dir.iterdir()):
            print("refused: --state-dir must be an empty folder", file=sys.stderr)
            return 2
    demo = Demo(state_dir)
    outcome, code = "PASSED", 0
    try:
        run_demo(demo)
    except DemoFailed as failure:
        outcome, code = "FAILED", 1
        print(f"DEMO FAILED\n{failure}", file=sys.stderr)
    finally:
        md_path, json_path = write_transcript(demo, args.report_dir, outcome)
        if temporary:
            shutil.rmtree(state_dir, ignore_errors=True)
    commands = sum(1 for s in demo.steps if "command" in s)
    print(f"demo {outcome}: {commands} commands in separate processes; transcript: {md_path}")
    return code


if __name__ == "__main__":
    sys.exit(main())
