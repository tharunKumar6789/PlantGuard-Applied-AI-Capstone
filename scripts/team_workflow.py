"""PlantGuard M6 team workflow command line: start, inspect, approve, reject, resume. Offline only; no API call.

Usage (run from the project root; --state-dir DIR, --json and --lookups come before the command name):
    python scripts/team_workflow.py start --offline-scenario tests/fixtures/team/minor_belt_nothing_to_buy.json
    python scripts/team_workflow.py pending                                   # team runs waiting for a decision
    python scripts/team_workflow.py status RUN_ID                             # state, and what is to be decided
    python scripts/team_workflow.py approve RUN_ID --record-id ID --hash HASH --approver NAME
                                                   [--draft-hash HASH] [--note TEXT]
    python scripts/team_workflow.py reject  RUN_ID --record-id ID --hash HASH --approver NAME --reason TEXT
    python scripts/team_workflow.py resume RUN_ID                             # continue an interrupted run
    python scripts/team_workflow.py --trace start --offline-scenario FILE     # M7: also write a local trace
    python scripts/team_workflow.py --trace --inject-failure FILE start ...   # M7: with controlled failures

Five specialist roles (Log Intake, Manual RAG, Maintenance Recommendation, Procurement, Safety Reviewer) work on one
maintenance event; the Safety Reviewer can pass, send work back once, or escalate to a human. Inventory and
purchase-order lookups go through the local read-only MCP server (--lookups mcp, the default) or run in this process
(--lookups local); both run the same business logic.

This program only parses arguments, calls the team library (capstone.workflows.team_runner) and prints. Every rule is
enforced by the library and the database, not here. Nothing is filled in for the approver: the record ID, the
recommendation hash and - when the run has a procurement draft - the draft hash must be typed as shown by ``status``.
Approving with the draft hash is what releases the one mock purchase record; the M5 command line cannot do that.

MOCK ONLY: a "purchase order" or "requisition" is a row in the local action database. Nothing is ordered, no supplier
is contacted, nothing is paid.

Providers: live models are NOT enabled. ``start`` needs --offline-scenario (a JSON file naming the intake record and
the replies of the deterministic stand-in models); the real M4 answer pipeline runs on a temporary index. The process
refuses every network connection except the loopback pair its own event loop needs to talk to the MCP child process.

State: everything is written under --state-dir (default: runtime/): outputs/ (action database, mirrors, review
queue), checkpoints/team/ (team checkpoint database), checkpoints/locks/, offline/ (temporary index, scenarios).

M7 (optional; without these flags nothing below applies and the output is unchanged): --trace writes every step of
the command as spans to <state-dir>/logs/traces.jsonl (local file, secrets redacted) and puts the sensor feed and
the lookups behind bounded retries and a circuit breaker; --inject-failure FILE adds controlled failures of the
sensor feed or the lookups (JSON: {"inject": [{"dependency": "sensor_feed"|"erp", "mode":
"timeout"|"unavailable"|"permanent", "times": N}]}). A failed dependency never leads to an automatic action:
the run goes to a human.

The approver name is recorded for audit. It is NOT authentication: anyone who can run this command can type any name.

Exit codes: 0 done; 1 done, but the run is in status "failed"; 2 invalid command line; 3 refused (unknown or
existing run, invalid or conflicting decision, wrong draft hash, unusable scenario); 4 the run is busy in another
process; 5 checkpoint or action storage problem. Refusals change nothing.
"""

from __future__ import annotations

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never fetch a price list from the network

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import socket  # noqa: E402
import sys  # noqa: E402
from collections.abc import Iterator, Mapping  # noqa: E402
import dataclasses  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

from capstone.guardrails.redaction import install_log_redaction  # noqa: E402
from capstone.observability.logging import (  # noqa: E402
    JsonLinesWriter,
    NullWriter,
    ObservabilityConfigError,
    load_observability_config,
)
from capstone.observability.model_calls import TracedAnswerModel, request_identity, use_tracer  # noqa: E402
from capstone.observability.tracing import Tracer  # noqa: E402
from capstone.reliability.retries import ReliabilityConfigError, load_reliability_config  # noqa: E402
from capstone.reliability.wiring import (  # noqa: E402
    FailureInjector,
    InjectionError,
    ReliabilityContext,
    resilient_team_deps,
    traced_request,
)
from capstone.schemas.state import StateError  # noqa: E402
from capstone.schemas.team import TeamStateError  # noqa: E402
from capstone.tools.procurement_actions import ProcurementStore, ProcurementStoreError  # noqa: E402
from capstone.tools.workflow_actions import ActionStoreError, DecisionConflict, DecisionRejected  # noqa: E402
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import offline  # noqa: E402
from capstone.workflows import team_runner as trn  # noqa: E402
from capstone.workflows.locks import RunBusy  # noqa: E402
from capstone.workflows.team_graph import TeamDeps  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_DIR = PROJECT_ROOT / "runtime"
EXIT_OK, EXIT_RUN_FAILED, EXIT_USAGE, EXIT_REFUSED, EXIT_BUSY, EXIT_STORAGE = 0, 1, 2, 3, 4, 5
APPROVER_NOTICE = "The approver name is recorded for audit; it is not authentication."
MOCK_NOTICE = "MOCK ONLY: nothing is ordered, no supplier is contacted, nothing is paid."
LIVE_DISABLED = ("live providers are not enabled: start needs --offline-scenario FILE "
                 "(for example tests/fixtures/team/minor_belt_nothing_to_buy.json)")
_VALIDATION_DETAIL = re.compile(r"\s*\[type=.*?input_type=\w+\]|\s*For further information visit \S+")
_LOOPBACK = ("127.0.0.1", "::1", "localhost")


def concise(error: Exception) -> str:
    return " ".join(_VALIDATION_DETAIL.sub("", str(error)).split())[:600]


class Refused(Exception):
    """The command cannot be carried out as given. Nothing was changed."""


# ====================================================================== arguments


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="team_workflow.py", description="PlantGuard M6 team workflow (offline).")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR,
                        help="folder for outputs/, checkpoints/ and offline/ (default: runtime/)")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of text")
    parser.add_argument("--lookups", choices=("mcp", "local"), default="mcp",
                        help="inventory and purchase-order lookups: through the local MCP server (default) or in process")
    parser.add_argument("--trace", action="store_true",
                        help="M7: write a local trace of this command and guard the sensor feed and the lookups")
    parser.add_argument("--inject-failure", type=Path, metavar="FILE", default=None,
                        help="M7: JSON file with controlled failures of the sensor feed or the lookups (tests, demo)")
    parser.add_argument("--user", default=None, metavar="NAME",
                        help="M7: who runs this command; only a pseudonymous user_id is written to the trace "
                             "(default: the --approver of approve/reject)")
    parser.add_argument("--session-id", default=None, metavar="ID",
                        help="M7: session ID for the trace (letters, digits, _ . -; default: a new one per command)")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    start = commands.add_parser("start", help="start a NEW team run for one maintenance event")
    start.add_argument("--offline-scenario", type=Path, metavar="FILE",
                       help="JSON file with the intake record and the stand-in model replies")
    for name, text in (("status", "show a stored team run and what is to be decided"),
                       ("resume", "continue an interrupted team run")):
        commands.add_parser(name, help=text).add_argument("run_id", metavar="RUN_ID")
    commands.add_parser("pending", help="list the team runs waiting for a human decision")
    for name, text in (("approve", "approve a waiting run (with --draft-hash: this exact procurement draft too)"),
                       ("reject", "reject a waiting run; nothing is released")):
        decide = commands.add_parser(name, help=text, epilog=f"{APPROVER_NOTICE} {MOCK_NOTICE}")
        decide.add_argument("run_id", metavar="RUN_ID")
        decide.add_argument("--record-id", required=True, help="the record ID shown by 'status'")
        decide.add_argument("--hash", required=True, dest="recommendation_hash",
                            help="the recommendation hash shown by 'status'")
        decide.add_argument("--approver", required=True, help="your name (audit record, not authentication)")
        if name == "approve":
            decide.add_argument("--draft-hash", default=None,
                                help="the procurement draft hash shown by 'status' (required when the run has a "
                                     "draft that can be confirmed)")
            decide.add_argument("--note", default="", help="optional note")
        else:
            decide.add_argument("--reason", required=True, help="why the recommendation is rejected")
    return parser


# ====================================================================== M7: optional tracing and failure injection

_RELIABILITY: ReliabilityContext | None = None  # set by main() only when --trace or --inject-failure is given


def reliability_context(args: argparse.Namespace) -> ReliabilityContext | None:
    """None unless an M7 flag was given: then the limits, the tracer (a real file only with --trace) and the
    optional failure injector for this one command."""
    if not args.trace and args.inject_failure is None:
        return None
    config = load_reliability_config(PROJECT_ROOT / "configs" / "reliability.yaml")
    writer: Any = NullWriter()
    if args.trace:
        writer = JsonLinesWriter.for_state_dir(args.state_dir, load_observability_config(
            PROJECT_ROOT / "configs" / "observability.yaml"))
    run_id = getattr(args, "run_id", None)
    if args.command == "start" and getattr(args, "offline_scenario", None) is not None:
        run_id = offline.load_scenario(args.offline_scenario).run_id
    injector = FailureInjector.from_file(args.inject_failure) if args.inject_failure is not None else None
    return ReliabilityContext(config=config, tracer=Tracer(writer, run_id=run_id if isinstance(run_id, str) else None),
                              injector=injector)


def reliability_view(context: ReliabilityContext, args: argparse.Namespace) -> dict[str, Any]:
    return {"trace_id": context.tracer.trace_id if args.trace else None,
            "trace_file": load_observability_config(PROJECT_ROOT / "configs" / "observability.yaml").trace_file
            if args.trace else None,
            "fallbacks": context.fallback_summaries(),
            "injected_failures": context.injector.injected if context.injector is not None else 0,
            "breakers": {dependency.value: breaker.state.value for dependency, breaker in context.breakers.items()}}


# ====================================================================== dependencies


@contextmanager
def team_deps(state_dir: Path, scenario: Any, *, with_pipeline: bool, lookups: str, run_id: str | None) -> Iterator[TeamDeps]:
    """The team dependencies for one command, on the M5 offline dependencies (same stores, same folders). The run ID
    is the correlation ID given to the MCP client before anything runs."""
    from capstone.agents.rag_agent import CorpusEvidence
    from capstone.mcp.client import McpErpClient
    from capstone.rag.index import load_corpus_chunks, load_index_config
    from capstone.settings import load_settings
    from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry
    from capstone.tools.repository import MockApiRepository
    from capstone.tools.supplier_register import LocalSupplierRegister

    settings = load_settings(environ={}, use_env_file=False)  # never reads .env
    mock_dir = Path(MockApiRepository.from_settings(settings).runtime_dir)
    reference_date = settings.intake.reference_date
    chunks, _ = load_corpus_chunks(load_index_config())
    with offline.offline_deps(state_dir, scenario, with_pipeline=with_pipeline) as m5:
        client = None
        if lookups == "mcp":
            client = McpErpClient(mock_dir, reference_date, run_id=run_id) if run_id else McpErpClient(mock_dir, reference_date)
            client.start()  # never raises for a server problem: every lookup is then a typed failure
            erp: Any = client
        else:
            erp = LocalErpLookups(erp_registry(erp_dependencies(mock_dir, reference_date)))
        # The supplier register (M6.C6) comes the same way as the lookups: the MCP resource erp://suppliers, or the
        # local table for --lookups local.
        suppliers: Any = client if client is not None else LocalSupplierRegister(mock_dir)
        # M7.C2: the answer model (an offline stand-in here) is wrapped so that each call is a model span.
        nodes = dataclasses.replace(m5.nodes, answer_model=TracedAnswerModel(m5.nodes.answer_model, stand_in=True))
        try:
            deps = TeamDeps(nodes=nodes, actions=m5.actions, procurement=ProcurementStore(m5.actions, erp),
                            corpus=CorpusEvidence(chunks), lookups=erp, lock_dir=m5.lock_dir, suppliers=suppliers)
            yield deps if _RELIABILITY is None else resilient_team_deps(deps, _RELIABILITY)
        finally:
            if client is not None:
                client.close()


# ====================================================================== views (what is printed)


def run_view(state: Mapping[str, Any]) -> dict[str, Any]:
    """What is reported about a team run (the stored state, without the raw record and the lookup details)."""
    workflow = state["workflow"]
    recommendation = workflow.get("recommendation") or {}
    draft = state.get("procurement_draft")
    return {
        "run_id": state["run_id"], "record_id": state["record_id"], "team_status": state["team_status"],
        "outcome": workflow.get("outcome"), "route": workflow.get("route"),
        "risk_reasons": list(workflow.get("risk_reasons", [])), "approval_status": workflow.get("approval_status"),
        "approval": workflow.get("approval"),
        "asset": {k: (workflow.get("asset") or {}).get(k) for k in ("asset_tag", "criticality", "known")},
        "recommendation": {"status": recommendation.get("status"), "reason": recommendation.get("reason"),
                           "text": recommendation.get("text", ""),
                           "citations": [c.get("chunk_id") for c in recommendation.get("citations", [])]},
        "recommendation_hash": workflow.get("recommendation_hash"),
        "handoffs": [{"seq": hand["seq"], "from": hand["from_role"], "to": hand["to_role"], "purpose": hand["purpose"],
                      "reason_codes": hand["reason_codes"]} for hand in state.get("handoffs", [])],
        "reviews": [{"attempt": r["attempt"], "verdict": r["verdict"], "reason_codes": r["reason_codes"],
                     "revise_role": r["revise_role"]} for r in state.get("reviews", [])],
        "revision_count": state.get("revision_count", 0),
        "overlay": state.get("overlay"),
        "draft": None if draft is None else {
            "draft_hash": state.get("draft_hash"), "attempt": draft["attempt"],
            "lines": [{k: line[k] for k in ("part_number", "quantity", "unit_cost_inr", "line_total_inr", "supplier_id")}
                      for line in draft["lines"]],
            "in_stock": [p["part_number"] for p in draft["in_stock"]],
            "notes": [{k: n[k] for k in ("kind", "code", "part_number")} for n in draft["notes"]],
            "total_inr": draft["total_inr"], "record_kind": draft["record_kind"],
            "policy_authorisation_level": draft["required_authorisation"]},
        "draft_stored": state.get("draft_stored"), "purchase_record": state.get("purchase_record"),
        "actions": [{k: a.get(k) for k in ("action_type", "status", "review_id")} for a in workflow.get("actions", [])],
        "errors": ([{"step": e.get("node"), "kind": e.get("kind"), "detail": e.get("detail")} for e in workflow.get("errors", [])]
                   + [dict(e) for e in state.get("team_errors", [])]),
    }


def result_view(command: str, result: trn.TeamRunResult) -> dict[str, Any]:
    return {"ok": True, "command": command, "run": run_view(result.state), "waiting": result.waiting,
            "request": result.request, "finished": not result.waiting, "invocations": result.invocations, "mock": True}


def _money(value: Any) -> str:
    return f"INR {value:,}" if isinstance(value, int) else "-"


def print_run(view: Mapping[str, Any], out: Any) -> None:
    run, request = view["run"], view.get("request")
    put = lambda text="": print(text, file=out)  # noqa: E731
    put(f"Run {run['run_id']}  (record {run['record_id']})")
    put(f"  status: {run['team_status']}   route: {run['route']}   outcome: {run['outcome'] or '-'}")
    put(f"  asset: {run['asset']['asset_tag']} (criticality {run['asset']['criticality']})")
    put(f"  reasons: {', '.join(run['risk_reasons']) or '-'}")
    put(f"  handoffs ({len(run['handoffs'])} of at most 8):")
    for hand in run["handoffs"]:
        codes = f"  [{', '.join(hand['reason_codes'])}]" if hand["reason_codes"] else ""
        put(f"    {hand['seq']}. {hand['from']} -> {hand['to']}  ({hand['purpose']}){codes}")
    for review in run["reviews"]:
        codes = f": {', '.join(review['reason_codes'])}" if review["reason_codes"] else ""
        back = f" -> {review['revise_role']}" if review["revise_role"] else ""
        put(f"  Safety Reviewer, attempt {review['attempt']}: {review['verdict']}{back}{codes}")
    if run["overlay"]:
        put(f"  M6 overlay: auto_log -> human_approval ({', '.join(run['overlay']['rules'])})")
    if run["recommendation"]["status"]:
        put(f"  recommendation ({run['recommendation']['status']}): {run['recommendation']['text'] or '-'}")
        put(f"  citations: {', '.join(run['recommendation']['citations']) or '-'}")
    draft = run["draft"]
    if draft is not None:
        put(f"  procurement draft: {len(draft['lines'])} line(s), total {_money(draft['total_inr'])}, "
            f"{len(draft['in_stock'])} part(s) in stock, {len(draft['notes'])} note(s)")
        for line in draft["lines"]:
            put(f"    {line['part_number']}: {line['quantity']} x {_money(line['unit_cost_inr'])} = "
                f"{_money(line['line_total_inr'])}  ({line['supplier_id']})")
        for note in draft["notes"]:
            put(f"    note: {note['kind']} / {note['code']}" + (f" / {note['part_number']}" if note["part_number"] else ""))
    for action in run["actions"]:
        put(f"  M5 action: {action['action_type']} ({action['status']})")
    if run["approval"]:
        put(f"  decision: {run['approval']['decision']} by {run['approval']['approver']} at {run['approval']['decided_at']}")
    record = run["purchase_record"]
    if record:
        put(f"  MOCK {record['kind']} ({record['status']}): total {_money(record['total_inr'])}, policy authorisation "
            f"level {record['required_authorisation']}; key {record['purchase_key'][:16]}...")
        put(f"  {MOCK_NOTICE}")
    for error in run["errors"]:
        put(f"  error: {error['step']} / {error['kind']}" + (f" / {error['detail']}" if error["detail"] else ""))
    if view["waiting"] and request:
        put()
        put("WAITING FOR A HUMAN DECISION")
        put(f"  record ID:            {request['record_id']}")
        put(f"  recommendation hash:  {request['recommendation_hash']}")
        put(f"  allowed decisions:    {', '.join(request['allowed_decisions'])}")
        procurement = request.get("procurement")
        if procurement and procurement.get("available"):
            put()
            for line in procurement["text"].rstrip().splitlines():
                put(f"  | {line}")
            put()
            if request.get("draft_hash_required"):
                put("  To approve the recommendation AND this exact draft:")
                put(f"    approve {run['run_id']} --record-id {request['record_id']} --hash <recommendation hash> "
                    "--draft-hash <draft hash> --approver <your name>")
            else:
                put("  This draft cannot be confirmed; approving covers the recommendation only.")
        elif procurement:
            put(f"  The stored procurement draft cannot be shown ({procurement.get('problem')}); nothing can be purchased.")
        put(f"  {APPROVER_NOTICE}")
    put(f"  graph invocations by this command: {view['invocations']}")


def print_pending(view: Mapping[str, Any], out: Any) -> None:
    print(f"{len(view['pending'])} team run(s) waiting for a decision (of {view['total_runs']} stored):", file=out)
    for run in view["pending"]:
        print(f"  {run['run_id']}  record {run['record_id']}  route {run['route']}", file=out)
    for run in view["unreadable"]:
        print(f"  {run['run_id']}  UNREADABLE: {run['error']}", file=out)


# ====================================================================== commands


def _run(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    state_dir = Path(args.state_dir)
    paths = offline.StatePaths(state_dir)
    command, lookups = args.command, args.lookups

    def code_for(result: trn.TeamRunResult) -> int:
        return EXIT_RUN_FAILED if result.state["team_status"] == "failed" else EXIT_OK

    if command == "start":
        if args.offline_scenario is None:
            raise Refused(LIVE_DISABLED)
        scenario = offline.load_scenario(args.offline_scenario)
        if offline.saved_scenario(paths, scenario.run_id) is None:
            offline.save_scenario(paths, scenario)  # remembered first, so that an interrupted start can be resumed
        with team_deps(state_dir, scenario, with_pipeline=True, lookups=lookups, run_id=scenario.run_id) as deps:
            result = trn.start_team_run(scenario.record, deps, paths.checkpoints)
        return {**result_view(command, result), "scenario": scenario.name}, code_for(result)

    if command == "pending":
        with team_deps(state_dir, None, with_pipeline=False, lookups="local", run_id=None) as deps:
            runs = list(trn.list_team_runs(deps, paths.checkpoints))
        return {"ok": True, "command": command, "pending": [r for r in runs if r.get("waiting") and not r["error"]],
                "unreadable": [r for r in runs if r["error"]], "total_runs": len(runs)}, EXIT_OK

    run_id = args.run_id
    cp.thread_config(run_id)  # a malformed run ID is refused before any path is built from it
    if command == "status":
        with team_deps(state_dir, None, with_pipeline=False, lookups="local", run_id=run_id) as deps:
            snapshot = trn.load_team_run(run_id, deps, paths.checkpoints)
            waiting = snapshot.waiting and snapshot.state["team_status"] == "awaiting_approval"
            request = trn.approval_request(snapshot.state, deps) if waiting else None
        return {"ok": True, "command": command, "run": run_view(snapshot.state), "waiting": waiting, "request": request,
                "finished": snapshot.finished, "invocations": 0, "mock": True}, EXIT_OK

    scenario = offline.saved_scenario(paths, run_id)
    if command == "resume":
        with team_deps(state_dir, scenario, with_pipeline=scenario is not None, lookups=lookups, run_id=run_id) as deps:
            snapshot = trn.load_team_run(run_id, deps, paths.checkpoints)  # RunNotFound: nothing is started
            if scenario is None and not snapshot.finished and not snapshot.waiting:
                raise Refused("this run stopped before its model-backed steps finished and no offline scenario is "
                              "stored for it; live providers are not enabled, so it cannot be continued here")
            result = trn.resume_team_run(run_id, deps, paths.checkpoints)
    else:  # approve / reject: only the approval and purchase nodes can run, which use no model
        note = args.note if command == "approve" else args.reason
        with team_deps(state_dir, scenario, with_pipeline=False, lookups=lookups, run_id=run_id) as deps:
            result = trn.decide_team_run(run_id, deps, paths.checkpoints, decision=command, record_id=args.record_id,
                                         recommendation_hash_value=args.recommendation_hash, approver=args.approver,
                                         note=note, draft_hash=getattr(args, "draft_hash", None))
    return result_view(command, result), code_for(result)


_ERRORS: tuple[tuple[type[Exception], int], ...] = (
    (RunBusy, EXIT_BUSY),
    (cp.RunNotFound, EXIT_REFUSED), (cp.RunAlreadyExists, EXIT_REFUSED),
    (DecisionRejected, EXIT_REFUSED), (DecisionConflict, EXIT_REFUSED),
    (StateError, EXIT_REFUSED), (TeamStateError, EXIT_REFUSED), (Refused, EXIT_REFUSED),
    (offline.OfflineError, EXIT_REFUSED),
    (cp.CheckpointError, EXIT_STORAGE), (ActionStoreError, EXIT_STORAGE),
    (ProcurementStoreError, EXIT_REFUSED),  # wrong draft hash, another approver's confirmation, an unpassed draft
    (InjectionError, EXIT_REFUSED), (ReliabilityConfigError, EXIT_STORAGE), (ObservabilityConfigError, EXIT_STORAGE),
)


def main(argv: list[str] | None = None, *, out: Any = None, err: Any = None) -> int:
    install_log_redaction()  # Phase 1 fix C-02: once per process, before anything can log
    out, err = out or sys.stdout, err or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exit_request:  # argparse: 0 for --help, 2 for an invalid command line
        return int(exit_request.code or 0)
    global _RELIABILITY
    try:
        _RELIABILITY = reliability_context(args)
        if _RELIABILITY is None:
            view, code = _run(args)
        else:
            # M7.C3: the request span and every model span carry a pseudonymous user_id and a session_id.
            identity = request_identity(args.user or getattr(args, "approver", None), args.session_id)
            with (traced_request(_RELIABILITY, args.command, lookups=args.lookups, **identity.attributes()),
                  use_tracer(_RELIABILITY.tracer, identity, stand_in_models=True)):
                view, code = _run(args)
            view = {**view, "m7": reliability_view(_RELIABILITY, args)}
    except Exception as error:
        code = next((c for cls, c in _ERRORS if isinstance(error, cls)), None)
        if code is None:
            raise
        message = concise(error)
        if args.json:
            print(json.dumps({"ok": False, "command": args.command, "error": type(error).__name__, "message": message,
                              "reason": getattr(error, "code", None), "exit_code": code}, sort_keys=True), file=out)
        else:
            print(f"refused ({type(error).__name__}): {message}" if code in (EXIT_REFUSED, EXIT_BUSY)
                  else f"error ({type(error).__name__}): {message}", file=err)
            print("Nothing was changed.", file=err)
        return code
    if args.json:
        print(json.dumps({**view, "exit_code": code}, sort_keys=True, ensure_ascii=False), file=out)
    elif args.command == "pending":
        print_pending(view, out)
    else:
        print_run(view, out)
    if not args.json and "m7" in view:
        m7 = view["m7"]
        if m7["trace_id"]:
            print(f"  trace {m7['trace_id']} written to <state-dir>/{m7['trace_file']}", file=out)
        for line in m7["fallbacks"]:
            print(f"  SAFE FALLBACK: {line}", file=out)
    return code


def loopback_only() -> None:
    """Refuse every network connection except loopback. On Windows the event loop that talks to the MCP child process
    over its pipes needs one internal loopback socket pair; nothing else is allowed out of this process."""
    original = socket.socket.connect

    def connect(self: socket.socket, address: Any, *args: Any) -> Any:
        host = address[0] if isinstance(address, tuple) and address else None
        if host in _LOOPBACK:
            return original(self, address, *args)
        raise RuntimeError("network access is disabled: the M6 team command line is offline only")

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("network access is disabled: the M6 team command line is offline only")

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]


if __name__ == "__main__":
    loopback_only()
    sys.exit(main())
