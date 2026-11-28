"""PlantGuard M5 workflow command line: start, inspect, approve, reject, resume. Offline only; no API call.

Usage (run from the project root; every command accepts --state-dir DIR and --json before the command name):
    python scripts/workflow.py start --offline-scenario tests/fixtures/workflow/minor_belt_auto_log.json
    python scripts/workflow.py start --offline-scenario FILE --retry-failed      # new attempt of a FAILED run only
    python scripts/workflow.py pending                                            # runs waiting for a decision
    python scripts/workflow.py status RUN_ID                                      # state, and what is to be decided
    python scripts/workflow.py approve RUN_ID --record-id ID --hash HASH --approver NAME [--note TEXT]
    python scripts/workflow.py reject  RUN_ID --record-id ID --hash HASH --approver NAME --reason TEXT
    python scripts/workflow.py resume RUN_ID                                      # continue an interrupted run
    python scripts/workflow.py history RUN_ID                                     # attempts and retry records

This program only parses arguments, calls the workflow library (capstone.workflows.checkpoints) and prints. Every
rule - routing, what may be approved, the binding of a decision to run, record and recommendation hash, first
decision wins, exactly-once actions, start versus resume, retry eligibility - is enforced by the library, not here.
The record ID and the hash are never filled in for the approver: they must be typed as shown by ``status``.

Providers: live models are NOT enabled in M5. ``start`` needs --offline-scenario (a JSON file naming the intake
record and the replies of the deterministic stand-in models); the real M4 answer pipeline runs on a temporary index.
The process refuses all network connections.

State: everything is written under --state-dir (default: runtime/): outputs/ (action database, mirrors, review
queue), checkpoints/ (checkpoint database, locks), offline/ (temporary index, the scenario of each run).

The approver name is recorded for audit. It is NOT authentication: anyone who can run this command can type any name.

Exit codes: 0 done; 1 done, but the run is in status "failed"; 2 invalid command line; 3 refused (unknown or
existing run, invalid or conflicting decision, unusable scenario); 4 the run is busy in another process;
5 checkpoint or action storage problem. Refusals change nothing.
"""

from __future__ import annotations

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never fetch a price list from the network

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import socket  # noqa: E402
import sys  # noqa: E402
from collections.abc import Mapping  # noqa: E402
from dataclasses import asdict  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

from capstone.schemas.state import StateError  # noqa: E402
from capstone.tools.workflow_actions import (  # noqa: E402
    ActionStoreError,
    DecisionConflict,
    DecisionRejected,
)
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import offline  # noqa: E402
from capstone.workflows.locks import RunBusy  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_DIR = PROJECT_ROOT / "runtime"
EXIT_OK, EXIT_RUN_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_BUSY, EXIT_STORAGE = 0, 1, 2, 3, 4, 5
APPROVER_NOTICE = "The approver name is recorded for audit; it is not authentication."
LIVE_DISABLED = ("live providers are not enabled in M5: start needs --offline-scenario FILE "
                 "(see tests/fixtures/workflow/ for examples)")


_VALIDATION_DETAIL = re.compile(r"\s*\[type=.*?input_type=\w+\]|\s*For further information visit \S+")


def concise(error: Exception) -> str:
    """One line for the operator: the library's message without the validator's input dump and help link."""
    return " ".join(_VALIDATION_DETAIL.sub("", str(error)).split())[:400]


class Refused(Exception):
    """A refusal decided by this program (missing scenario): nothing was done."""


# ====================================================================== arguments


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="workflow.py", description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR,
                        help="folder for checkpoints, the action database and the review queue (default: runtime/)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    start = commands.add_parser("start", help="start a NEW workflow run for one maintenance event")
    start.add_argument("--offline-scenario", type=Path, metavar="FILE",
                       help="scenario file: the intake record and the stand-in model replies (required: live "
                            "providers are not enabled)")
    start.add_argument("--retry-failed", action="store_true",
                       help="allow a new attempt of an existing run that ended 'failed' and has no decision")

    for name, text in (("status", "show a run; if it waits for a decision, show what is to be decided"),
                       ("resume", "continue an EXISTING interrupted run (never starts a new one)"),
                       ("history", "show every attempt of a run and its retry records")):
        commands.add_parser(name, help=text).add_argument("run_id", metavar="RUN_ID")
    commands.add_parser("pending", help="list the runs waiting for a human decision")

    for name, text in (("approve", "approve the recommendation of a waiting run"),
                       ("reject", "reject the recommendation of a waiting run (a reason is required)")):
        decide = commands.add_parser(name, help=text, epilog=APPROVER_NOTICE)
        decide.add_argument("run_id", metavar="RUN_ID")
        decide.add_argument("--record-id", required=True, help="the record ID shown by 'status'")
        decide.add_argument("--hash", required=True, dest="recommendation_hash",
                            help="the full recommendation hash shown by 'status'")
        decide.add_argument("--approver", required=True, help="your name (audit record, not authentication)")
        if name == "approve":
            decide.add_argument("--note", default="", help="optional note")
        else:
            decide.add_argument("--reason", required=True, help="why the recommendation is rejected")
    return parser


# ====================================================================== views


def run_view(state: Mapping[str, Any]) -> dict[str, Any]:
    """What is reported about a run (the stored state, without the raw record and the lookup details)."""
    recommendation = state.get("recommendation") or {}
    return {"run_id": state["run_id"], "record_id": state["record_id"], "event_id": state.get("event_id"),
            "status": state["status"], "outcome": state.get("outcome"), "route": state.get("route"),
            "risk_reasons": list(state.get("risk_reasons", [])), "approval_status": state.get("approval_status"),
            "approval": state.get("approval"),
            "asset": {k: (state.get("asset") or {}).get(k) for k in ("asset_tag", "criticality", "known")},
            "recommendation": {"status": recommendation.get("status"), "reason": recommendation.get("reason"),
                               "text": recommendation.get("text", ""),
                               "citations": [c.get("chunk_id") for c in recommendation.get("citations", [])]},
            "recommendation_hash": state.get("recommendation_hash"),
            "actions": [{k: a.get(k) for k in ("action_type", "status", "review_id")} for a in state.get("actions", [])],
            "errors": [{k: e.get(k) for k in ("node", "kind", "detail")} for e in state.get("errors", [])]}


def result_view(command: str, result: Any) -> dict[str, Any]:
    return {"ok": True, "command": command, "run": run_view(result.state), "waiting": result.waiting,
            "request": result.request, "invocations": getattr(result, "invocations", 0)}


def attempt_view(attempt: cp.RunAttempt) -> dict[str, Any]:
    data = asdict(attempt)
    data["errors"] = [list(e) for e in attempt.errors]
    data["checkpoint_ids"] = list(attempt.checkpoint_ids)
    data["retries"] = [{**asdict(r), "failed_errors": [list(e) for e in r.failed_errors]} for r in attempt.retries]
    return data


def print_run(view: Mapping[str, Any], out: Any) -> None:
    run = view["run"]
    reasons = ", ".join(run["risk_reasons"]) or "-"
    print(f"run {run['run_id']}   record {run['record_id']}", file=out)
    print(f"  status: {run['status']}   outcome: {run['outcome'] or '-'}", file=out)
    print(f"  route: {run['route'] or '-'}   reasons: {reasons}", file=out)
    print(f"  asset: {run['asset']['asset_tag'] or '-'}   criticality: {run['asset']['criticality'] or '-'}", file=out)
    print(f"  approval: {run['approval_status'] or '-'}", file=out)
    if run["approval"]:
        approval = run["approval"]
        note = f"   note: {approval['note']}" if approval.get("note") else ""
        print(f"  decision: {approval['decision']} by {approval['approver']} at {approval['decided_at']}{note}", file=out)
    for action in run["actions"]:
        review = f"   {action['review_id']}" if action.get("review_id") else ""
        print(f"  action: {action['action_type']} ({action['status']}){review}", file=out)
    for error in run["errors"]:
        print(f"  error: {error['node']} / {error['kind']}", file=out)
    if view.get("invocations") is not None and view["command"] not in ("status",):
        print(f"  graph invocations by this command: {view['invocations']}", file=out)
    request = view.get("request")
    if view.get("waiting") and request:
        print("", file=out)
        print("WAITING FOR A HUMAN DECISION", file=out)
        print(f"  record ID: {request['record_id']}", file=out)
        print(f"  recommendation hash: {request['recommendation_hash']}", file=out)
        if request["recommendation_generated"]:
            print(f"  recommendation ({request['recommendation_status']}): {request['recommendation'] or '(no text)'}", file=out)
            if request["citations"]:
                print(f"  cited: {', '.join(c['chunk_id'] for c in request['citations'])}", file=out)
        else:
            print("  recommendation: NONE was generated for this record", file=out)
        print(f"  allowed decisions: {', '.join(request['allowed_decisions'])}", file=out)
        if not request["can_approve"]:
            print("  This run cannot be approved (no answered recommendation); it can only be rejected.", file=out)
        binding = f"{run['run_id']} --record-id {request['record_id']} --hash {request['recommendation_hash']} --approver NAME"
        if request["can_approve"]:
            print(f"  approve: python scripts/workflow.py approve {binding}", file=out)
        print(f"  reject:  python scripts/workflow.py reject {binding} --reason TEXT", file=out)
        print(f"  {APPROVER_NOTICE}", file=out)
    elif view["command"] != "status" and run["status"] == "failed":
        print("  The run FAILED. Nothing was approved. See 'history'; a new attempt needs 'start --retry-failed'.", file=out)


def print_pending(view: Mapping[str, Any], out: Any) -> None:
    waiting = view["pending"]
    print(f"{len(waiting)} run(s) waiting for a decision", file=out)
    for run in waiting:
        request = run["request"] or {}
        allowed = ", ".join(request.get("allowed_decisions", []))
        print(f"  {run['run_id']}   record {run['record_id']}   asset {request.get('asset_tag') or '-'}"
              f"   allowed: {allowed}", file=out)
    for run in view["unreadable"]:
        print(f"  UNREADABLE {run['run_id']}: {run['error']}", file=out)
    print(f"{view['total_runs']} run(s) in total", file=out)


def print_history(view: Mapping[str, Any], out: Any) -> None:
    print(f"run {view['run_id']}: {len(view['attempts'])} attempt(s)", file=out)
    for attempt in view["attempts"]:
        errors = ", ".join(f"{node}/{kind}" for node, kind in attempt["errors"]) or "-"
        latest = "   <- latest state" if attempt["is_latest"] else ""
        if not attempt["started"]:
            print(f"  attempt {attempt['number']}: retry accepted but not started", file=out)
        else:
            print(f"  attempt {attempt['number']}: status {attempt['status']}   errors: {errors}   "
                  f"checkpoints: {len(attempt['checkpoint_ids'])}{latest}", file=out)
        for retry in attempt["retries"]:
            print(f"    retry accepted at {retry['accepted_at']}: attempt {retry['failed_attempt']} had failed "
                  f"(checkpoint {retry['failed_checkpoint_id']})", file=out)


# ====================================================================== commands


def _run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    state_dir = Path(args.state_dir)
    paths = offline.StatePaths(state_dir)
    command = args.command

    if command == "start":
        if args.offline_scenario is None:
            raise Refused(LIVE_DISABLED)
        scenario = offline.load_scenario(args.offline_scenario)
        known = offline.saved_scenario(paths, scenario.run_id) is not None
        if not known:  # remembered before the run starts, so that an interrupted start can be resumed
            offline.save_scenario(paths, scenario)
        with offline.offline_deps(state_dir, scenario, with_pipeline=True) as deps:
            result = cp.start_run(scenario.record, deps, paths.checkpoints, retry_failed=args.retry_failed)
        if known:  # an accepted retry: remember the scenario this attempt used
            offline.save_scenario(paths, scenario)
        view = {**result_view(command, result), "scenario": scenario.name}
        return view, EXIT_RUN_FAILED if result.state["status"] == "failed" else EXIT_OK

    if command == "pending":
        with offline.offline_deps(state_dir, None, with_pipeline=False) as deps:
            runs = [asdict(r) for r in cp.list_runs(deps, paths.checkpoints)]
        return {"ok": True, "command": command, "pending": [r for r in runs if r["waiting"] and not r["error"]],
                "unreadable": [r for r in runs if r["error"]], "total_runs": len(runs)}, EXIT_OK

    run_id = args.run_id
    if command == "status":
        with offline.offline_deps(state_dir, None, with_pipeline=False) as deps:
            snapshot = cp.load_run(run_id, deps, paths.checkpoints)
        waiting = snapshot.waiting and snapshot.state["status"] == "awaiting_approval"
        return {"ok": True, "command": command, "run": run_view(snapshot.state), "waiting": waiting,
                "request": snapshot.request if waiting else None, "finished": snapshot.finished,
                "invocations": 0}, EXIT_OK

    if command == "history":
        with offline.offline_deps(state_dir, None, with_pipeline=False) as deps:
            attempts = cp.run_history(run_id, deps, paths.checkpoints)
        return {"ok": True, "command": command, "run_id": run_id, "attempts": [attempt_view(a) for a in attempts]}, EXIT_OK

    cp.thread_config(run_id)  # a malformed run ID is refused before any path is built from it
    scenario = offline.saved_scenario(paths, run_id)
    if command == "resume":
        with offline.offline_deps(state_dir, scenario, with_pipeline=scenario is not None) as deps:
            snapshot = cp.load_run(run_id, deps, paths.checkpoints)  # RunNotFound: nothing is started
            if scenario is None and not snapshot.finished and not snapshot.waiting:
                raise Refused("this run stopped before its model-backed steps finished and no offline scenario is "
                              "stored for it; live providers are not enabled, so it cannot be continued here")
            result = cp.resume_run(run_id, deps, paths.checkpoints)
    else:  # approve / reject: only the approval nodes can run, which use no model
        note = args.note if command == "approve" else args.reason
        with offline.offline_deps(state_dir, scenario, with_pipeline=False) as deps:
            result = cp.decide_run(run_id, deps, paths.checkpoints, decision=command, record_id=args.record_id,
                                   recommendation_hash=args.recommendation_hash, approver=args.approver, note=note)
    return result_view(command, result), EXIT_RUN_FAILED if result.state["status"] == "failed" else EXIT_OK


_ERRORS: tuple[tuple[type[Exception], int], ...] = (
    (RunBusy, EXIT_BUSY),
    (cp.RunNotFound, EXIT_REFUSED), (cp.RunAlreadyExists, EXIT_REFUSED),
    (DecisionRejected, EXIT_REFUSED), (DecisionConflict, EXIT_REFUSED),
    (StateError, EXIT_REFUSED), (Refused, EXIT_REFUSED), (offline.OfflineError, EXIT_REFUSED),
    (cp.CheckpointError, EXIT_STORAGE), (ActionStoreError, EXIT_STORAGE),
)


def main(argv: list[str] | None = None, *, out: Any = None, err: Any = None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exit_request:  # argparse: 0 for --help, 2 for an invalid command line
        return int(exit_request.code or 0)
    try:
        view, code = _run(args)
    except Exception as error:
        code = next((c for cls, c in _ERRORS if isinstance(error, cls)), None)
        if code is None:
            raise
        message = concise(error)
        if args.json:
            print(json.dumps({"ok": False, "command": args.command, "error": type(error).__name__, "message": message,
                              "exit_code": code}, sort_keys=True), file=out)
        else:
            print(f"refused ({type(error).__name__}): {message}" if code in (EXIT_REFUSED, EXIT_BUSY)
                  else f"error ({type(error).__name__}): {message}", file=err)
            print("Nothing was changed.", file=err)
        return code
    if args.json:
        print(json.dumps({**view, "exit_code": code}, sort_keys=True, ensure_ascii=False), file=out)
    elif args.command == "pending":
        print_pending(view, out)
    elif args.command == "history":
        print_history(view, out)
    else:
        print_run(view, out)
    return code


def _refuse_network(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("network access is disabled: the M5 workflow command line is offline only")


if __name__ == "__main__":
    socket.socket.connect = _refuse_network  # type: ignore[method-assign]
    socket.create_connection = _refuse_network  # type: ignore[assignment]
    sys.exit(main())
