"""Reproducible offline demonstration of the M6 team workflow through its command line. No API call, no network.

Usage (from the project root):
    python scripts/demo_team_workflow.py                    # temporary state folder; transcript in evaluation/reports/team_workflow_demo/
    python scripts/demo_team_workflow.py --report-dir DIR   # write the transcript somewhere else
    python scripts/demo_team_workflow.py --state-dir DIR    # use (and keep) this EMPTY folder instead of a temporary one
    python scripts/demo_team_workflow.py --lookups local    # lookups in process instead of through the MCP server

Every step is a SEPARATE process running ``python scripts/team_workflow.py --json ...``; nothing is shared between
steps except the files in the state folder, so each step is also a restart. Scenario files: tests/fixtures/team/
(deterministic stand-in models, the real M4 answer pipeline on a temporary index, the real seeded inventory and
purchase-order tables read through the local MCP server). Only the state folder and the report folder are written.

MOCK ONLY: the "requisition" created in part 3 is a row in the demonstration's own database. Nothing is ordered.

Six parts: (1) a minor event with nothing to buy is reviewed and auto-logged; (2) a minor event with parts to buy is
never auto-logged, an approval without the exact draft hash is refused, and a rejection buys nothing; (3) the same
kind of event approved with the draft hash gives exactly one mock requisition, also after repeated approval and
resume; (4) a part that already has an open order is escalated and nothing is bought; (5) a part bought in part 3 is
not drafted again; (6) what is waiting, and refusals for an unknown run.

Each step states what is expected; the demo stops with exit code 1 at the first step that behaves differently. The
transcript (transcript.md and transcript.json) is the same on every run: timestamps and the state folder path are
replaced by placeholders.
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
DEFAULT_REPORT_DIR = PROJECT_ROOT / "evaluation" / "reports" / "team_workflow_demo"
UNKNOWN_RUN = "RUN-000000000000"
APPROVER = "Asha Rao"
PARTS = ("1. Nothing to buy: reviewed, then auto-logged",
         "2. Parts to buy: never auto-logged; approval is bound to the exact draft; rejection buys nothing",
         "3. Approved with the draft hash: exactly one mock requisition",
         "4. Existing open order: escalated, nothing bought",
         "5. A part already bought through M6 is not drafted again",
         "6. Pending runs and refusals")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")


class DemoFailed(Exception):
    pass


class Demo:
    def __init__(self, state_dir: Path, lookups: str) -> None:
        self.state_dir, self.lookups, self.steps, self.part = state_dir, lookups, [], ""

    def cli(self, *arguments: str) -> dict[str, Any]:
        """One real CLI process. Returns the step record (command, exit code, parsed result, checks)."""
        command = [sys.executable, str(CLI), "--state-dir", str(self.state_dir), "--json", "--lookups", self.lookups,
                   *arguments]
        done = subprocess.run(command, capture_output=True, text=True, timeout=600, cwd=PROJECT_ROOT)
        try:
            result = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise DemoFailed(f"no JSON from: {' '.join(arguments)}\n{done.stderr[-1500:]}") from None
        shown = ["python", "scripts/team_workflow.py", "--state-dir", "<state>", "--json", "--lookups", self.lookups,
                 *[str(Path(a).relative_to(PROJECT_ROOT).as_posix()) if a.startswith(str(PROJECT_ROOT)) else a
                   for a in arguments]]
        step = {"part": self.part, "command": shown, "exit_code": done.returncode, "result": result, "checks": []}
        self.steps.append(step)
        return step

    def check(self, step: dict[str, Any], condition: bool, text: str) -> None:
        if not condition:
            raise DemoFailed(f"{self.part}: expected: {text}\n  command: {' '.join(step['command'])}\n"
                             f"  result: {json.dumps(step['result'])[:1500]}")
        step["checks"].append(text)

    def count(self, table: str) -> int:
        path = self.state_dir / "outputs" / "workflow_actions.sqlite3"
        conn = sqlite3.connect(path)
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def rows(self, sql: str) -> list[tuple]:
        conn = sqlite3.connect(self.state_dir / "outputs" / "workflow_actions.sqlite3")
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()


def scenario(name: str) -> str:
    return str(SCENARIOS / f"{name}.json")


def binding(step: dict[str, Any]) -> list[str]:
    request = step["result"]["request"]
    return ["--record-id", request["record_id"], "--hash", request["recommendation_hash"]]


def run_demo(demo: Demo) -> None:
    check = demo.check

    demo.part = PARTS[0]
    logged = demo.cli("start", "--offline-scenario", scenario("minor_belt_nothing_to_buy"))
    run = logged["result"]["run"]
    check(logged, logged["exit_code"] == 0 and run["team_status"] == "completed" and run["outcome"] == "logged",
          "the run completes with outcome 'logged'")
    check(logged, [h["to"] for h in run["handoffs"]] == ["manual_rag", "maintenance_recommendation", "procurement",
                                                        "safety_reviewer"], "four handoffs, in the designed order")
    check(logged, run["reviews"][-1]["verdict"] == "pass" and run["draft"]["lines"] == [] and len(run["draft"]["in_stock"]) == 3,
          "the Safety Reviewer passed; every cited part is in stock; nothing to buy")
    check(logged, [a["action_type"] for a in run["actions"]] == ["log_minor_issue"] and run["purchase_record"] is None,
          "one M5 log entry, no purchase record")

    demo.part = PARTS[1]
    waiting = demo.cli("start", "--offline-scenario", scenario("minor_robot_rejected"))
    run, request = waiting["result"]["run"], waiting["result"]["request"]
    check(waiting, waiting["result"]["waiting"] and run["route"] == "human_approval"
          and run["overlay"]["rules"] == ["m6_procurement_requires_approval"],
          "a criticality-C event with parts to buy is turned from auto_log into human_approval and waits")
    check(waiting, "log_minor_issue" not in [a["action_type"] for a in run["actions"]], "it was not auto-logged")
    check(waiting, len(run["draft"]["lines"]) == 2 and run["draft"]["record_kind"] == "purchase_requisition"
          and run["draft"]["total_inr"] > 200000, "the draft has two lines; above INR 200,000 it is a requisition")
    check(waiting, request["draft_hash_required"] and request["procurement"]["draft_hash"] == run["draft"]["draft_hash"]
          and "Human approval: REQUIRED" in request["procurement"]["text"],
          "the approver is shown the complete draft and its hash")
    no_hash = demo.cli("approve", run["run_id"], *binding(waiting), "--approver", APPROVER)
    check(no_hash, no_hash["exit_code"] == 3 and no_hash["result"]["error"] == "DecisionRejected",
          "an approval without the draft hash is refused")
    wrong = demo.cli("approve", run["run_id"], *binding(waiting), "--approver", APPROVER, "--draft-hash", "d" * 64)
    check(wrong, wrong["exit_code"] == 3 and wrong["result"]["error"] == "DecisionRejected",
          "an approval with another draft hash is refused")
    check(wrong, demo.count("decisions") == 0 and demo.count("m6_confirmations") == 0, "nothing was written by either")
    rejected = demo.cli("reject", run["run_id"], *binding(waiting), "--approver", APPROVER, "--reason", "Not this week.")
    check(rejected, rejected["result"]["run"]["outcome"] == "rejected" and rejected["result"]["run"]["purchase_record"] is None,
          "the rejection closes the run; nothing is bought")
    check(rejected, demo.count("m6_purchase_records") == 0, "no purchase record exists")

    demo.part = PARTS[2]
    waiting = demo.cli("start", "--offline-scenario", scenario("minor_robot_parts_to_buy"))
    run, request = waiting["result"]["run"], waiting["result"]["request"]
    check(waiting, waiting["result"]["waiting"] and len(run["draft"]["lines"]) == 2,
          "the rejected run bought nothing, so the same parts are drafted for this run")
    approve = ["approve", run["run_id"], *binding(waiting), "--approver", APPROVER, "--draft-hash",
               request["procurement"]["draft_hash"]]
    approved = demo.cli(*approve)
    done = approved["result"]["run"]
    record = done["purchase_record"]
    check(approved, approved["exit_code"] == 0 and done["team_status"] == "completed" and done["outcome"] == "approved_recorded",
          "the approval with the exact draft hash completes the run")
    check(approved, record is not None and record["kind"] == "purchase_requisition" and record["status"] == "created"
          and record["total_inr"] == run["draft"]["total_inr"] and record["required_authorisation"] == "maintenance_manager",
          "one mock requisition for the draft total; policy level maintenance_manager")
    check(approved, done["errors"] == [], "no error")
    again = demo.cli(*approve)
    check(again, again["result"]["invocations"] == 0 and again["result"]["run"]["purchase_record"] == record,
          "the same approval again changes nothing")
    resumed = demo.cli("resume", run["run_id"])
    check(resumed, resumed["result"]["invocations"] == 0 and resumed["result"]["run"]["purchase_record"] == record,
          "resume changes nothing")
    other = demo.cli("reject", run["run_id"], *binding(waiting), "--approver", APPROVER, "--reason", "Changed my mind.")
    check(other, other["exit_code"] == 3 and other["result"]["error"] == "DecisionConflict", "the first decision stands")
    check(other, demo.count("m6_purchase_records") == 1 and demo.count("m6_purchase_lines") == 2,
          "exactly one purchase record with two lines exists")
    check(other, demo.rows("SELECT outcome FROM m6_rechecks") == [("verified",)],
          "stock and orders were re-checked once, after the approval, and agreed with the draft")

    demo.part = PARTS[3]
    escalated = demo.cli("start", "--offline-scenario", scenario("minor_belt_existing_order"))
    run, request = escalated["result"]["run"], escalated["result"]["request"]
    check(escalated, run["reviews"][-1]["verdict"] == "escalate"
          and "possible_duplicate_procurement" in run["reviews"][-1]["reason_codes"],
          "the Safety Reviewer escalates: a cited part already has an open order")
    check(escalated, run["handoffs"][-1]["to"] == "human" and run["overlay"]["rules"] == ["m6_reviewer_escalation"]
          and run["draft"]["lines"] == [], "handed to a human; no purchase line was drafted")
    check(escalated, not request["draft_hash_required"] and request["procurement"] is None, "there is no draft to confirm")
    closed = demo.cli("approve", run["run_id"], *binding(escalated), "--approver", APPROVER)
    check(closed, closed["result"]["run"]["outcome"] == "approved_recorded" and closed["result"]["run"]["purchase_record"] is None,
          "the human approves the recommendation; nothing is bought")

    demo.part = PARTS[4]
    duplicate = demo.cli("start", "--offline-scenario", scenario("minor_robot_duplicate"))
    run = duplicate["result"]["run"]
    check(duplicate, run["draft"]["lines"] == [] and {n["kind"] for n in run["draft"]["notes"]} == {"possible_duplicate"},
          "the parts bought in part 3 get no purchase line in a later run")
    check(duplicate, run["reviews"][-1]["verdict"] == "escalate" and duplicate["result"]["waiting"],
          "the run is escalated to a human")
    check(duplicate, demo.count("m6_purchase_records") == 1, "still exactly one purchase record")

    demo.part = PARTS[5]
    pending = demo.cli("pending")
    check(pending, [r["run_id"] for r in pending["result"]["pending"]] == [run["run_id"]] and pending["result"]["total_runs"] == 5,
          "five team runs are stored; one is waiting")
    unknown = demo.cli("status", UNKNOWN_RUN)
    check(unknown, unknown["exit_code"] == 3 and unknown["result"]["error"] == "RunNotFound", "an unknown run is refused")
    twice = demo.cli("start", "--offline-scenario", scenario("minor_belt_nothing_to_buy"))
    check(twice, twice["exit_code"] == 3 and twice["result"]["error"] == "RunAlreadyExists", "an existing run is never restarted")
    actions = dict(demo.rows("SELECT action_type, COUNT(*) FROM actions GROUP BY action_type"))
    summary = (f"{actions.get('log_minor_issue', 0)} log entry, {actions.get('request_human_review', 0)} review requests, "
               f"{demo.count('decisions')} decisions, {demo.count('m6_drafts')} stored drafts, "
               f"{demo.count('m6_confirmations')} confirmation, {demo.count('m6_purchase_records')} purchase record")
    check(twice, summary == "1 log entry, 4 review requests, 3 decisions, 2 stored drafts, 1 confirmation, 1 purchase record",
          summary)


def _mask(value: Any) -> Any:
    if isinstance(value, str):
        return _TIME.sub("<time>", value)
    if isinstance(value, list):
        return [_mask(v) for v in value]
    if isinstance(value, dict):
        return {k: _mask(v) for k, v in value.items()}
    return value


def write_transcript(demo: Demo, report_dir: Path, outcome: str) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    steps = _mask(demo.steps)
    raw = report_dir / "transcript.json"
    raw.write_text(json.dumps({"outcome": outcome, "lookups": demo.lookups, "steps": steps}, indent=1, sort_keys=True,
                              ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    lines = ["# PlantGuard M6 team workflow — offline demonstration", "",
             f"Outcome: **{outcome}**. {len(steps)} commands, each in its own process. Lookups: {demo.lookups}. "
             "Stand-in models; no API call; mock purchase records only.", ""]
    part = None
    for step in steps:
        if step["part"] != part:
            part = step["part"]
            lines += [f"## {part}", ""]
        lines.append(f"`{' '.join(step['command'])}` → exit code {step['exit_code']}")
        lines += [f"- checked: {text}" for text in step["checks"]]
        run = step["result"].get("run")
        if run:
            lines.append(f"- run {run['run_id']}: status {run['team_status']}, route {run['route']}, outcome {run['outcome']}")
        elif step["result"].get("error"):
            lines.append(f"- refused: {step['result']['error']}: {step['result']['message']}")
        lines.append("")
    markdown = report_dir / "transcript.md"
    markdown.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return markdown, raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline demonstration of the M6 team workflow.")
    parser.add_argument("--state-dir", type=Path, help="an EMPTY folder to use and keep (default: a temporary folder)")
    parser.add_argument("--report-dir", type=Path, default=DEFAULT_REPORT_DIR)
    parser.add_argument("--lookups", choices=("mcp", "local"), default="mcp")
    args = parser.parse_args(argv)
    temporary = None
    if args.state_dir is not None:
        state = args.state_dir.resolve()
        if state == (PROJECT_ROOT / "runtime").resolve() or (PROJECT_ROOT / "runtime").resolve() in state.parents:
            print("refused: the demo never uses the project's runtime folder", file=sys.stderr)
            return 2
        if state.exists() and any(state.iterdir()):
            print("refused: --state-dir must be an empty folder", file=sys.stderr)
            return 2
        state.mkdir(parents=True, exist_ok=True)
    else:
        temporary = Path(tempfile.mkdtemp(prefix="plantguard_team_demo_"))
        state = temporary
    demo = Demo(state, args.lookups)
    try:
        run_demo(demo)
        outcome, code = "PASSED", 0
    except DemoFailed as error:
        print(f"DEMO FAILED\n{error}", file=sys.stderr)
        outcome, code = "FAILED", 1
    finally:
        pass
    markdown, _ = write_transcript(demo, args.report_dir, outcome)
    if temporary is not None:
        shutil.rmtree(temporary, ignore_errors=True)
    print(f"Demo {outcome}: {len(demo.steps)} commands. Transcript: {markdown}")
    return code


if __name__ == "__main__":
    sys.exit(main())
