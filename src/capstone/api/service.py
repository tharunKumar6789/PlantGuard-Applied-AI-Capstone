"""M8 API service: the thin layer between HTTP and the existing PlantGuard components.

Every operation is a call into code that already exists and keeps its own rules:

- a request -> the M8 front door (``front_door.convert``) -> if accepted, the M6 runner (``start_team_run``);
- a decision -> the M6 runner (``decide_team_run``), which confirms the exact procurement draft through the P5 store
  and records the decision through the unchanged M5 ``record_decision``;
- reads -> ``list_team_runs``, ``load_team_run``, ``approval_request``.

The dependencies are the same as the M6 command line uses (the M5 offline dependencies: scripted intake with an empty
extraction, the extractive answer model, the real retrieval on a temporary index, the real seeded tables read-only),
with the M7 guards and tracing switched on. The state folder has the same layout as the command line's, so
``scripts/team_workflow.py --state-dir <same folder>`` can inspect and decide the same runs.

The service decides nothing itself: no route, no approval, no purchase. Operations that run the workflow are
serialised inside one process (the circuit breakers and the trace context are shared by the process); the run lock
and the databases protect against other processes.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import threading
import time
import tomllib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capstone.api import front_door as fd
from capstone.api.sequence import FIRST, LAST, SequenceAllocator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_EVALUATION_REPORT = PROJECT_ROOT / "evaluation" / "reports" / "m8_final" / "results.json"
RECENT_RUNS = 20
MODELS = "offline deterministic stand-ins (scripted intake, extractive answer model); no live model is enabled"


def app_version() -> str:
    try:
        return tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "unknown"


def now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# ====================================================================== views (what the API shows of a run)


def run_view(state: Mapping[str, Any]) -> dict[str, Any]:
    """A stored team run as plain JSON: identifiers, routes, statuses, hashes, the recommendation, the handoffs, the
    review verdicts, the draft summary, the purchase record and the errors. No raw record, no lookup detail."""
    workflow = state["workflow"]
    recommendation = workflow.get("recommendation") or {}
    draft = state.get("procurement_draft")
    approval = workflow.get("approval")
    return {
        "run_id": state["run_id"], "record_id": state["record_id"], "team_status": state["team_status"],
        "route": workflow.get("route"), "outcome": workflow.get("outcome"),
        "risk_reasons": list(workflow.get("risk_reasons", [])), "approval_status": workflow.get("approval_status"),
        "approval": None if approval is None else {k: approval.get(k) for k in ("decision", "approver", "note", "decided_at")},
        "asset": {k: (workflow.get("asset") or {}).get(k) for k in ("asset_tag", "criticality", "known")},
        "recommendation": {"status": recommendation.get("status"), "reason": recommendation.get("reason"),
                           "text": recommendation.get("text", ""),
                           "citations": [c.get("chunk_id") for c in recommendation.get("citations", [])]},
        "recommendation_hash": workflow.get("recommendation_hash"),
        "handoffs": [{"seq": h["seq"], "from": h["from_role"], "to": h["to_role"], "purpose": h["purpose"],
                      "reason_codes": h["reason_codes"]} for h in state.get("handoffs", [])],
        "reviews": [{"attempt": r["attempt"], "verdict": r["verdict"], "reason_codes": r["reason_codes"]}
                    for r in state.get("reviews", [])],
        "overlay": state.get("overlay"),
        "draft": None if draft is None else {
            "draft_hash": state.get("draft_hash"), "total_inr": draft["total_inr"], "record_kind": draft["record_kind"],
            "policy_authorisation_level": draft["required_authorisation"],
            "lines": [{k: line[k] for k in ("part_number", "quantity", "unit_cost_inr", "line_total_inr", "supplier_id")}
                      for line in draft["lines"]],
            "in_stock": [p["part_number"] for p in draft["in_stock"]],
            "notes": [{k: n[k] for k in ("kind", "code", "part_number")} for n in draft["notes"]]},
        "draft_stored": state.get("draft_stored"), "purchase_record": state.get("purchase_record"),
        "actions": [{k: a.get(k) for k in ("action_type", "status")} for a in workflow.get("actions", [])],
        "errors": ([{"step": e.get("node"), "kind": e.get("kind"), "detail": e.get("detail")} for e in workflow.get("errors", [])]
                   + [dict(e) for e in state.get("team_errors", [])]),
    }


def evaluation_summary(path: Path) -> dict[str, Any] | None:
    """The latest M8 evaluation result, reduced to what may be shown: kind, dataset checksum, the safety gate and the
    per-dimension counts. Never the cases: they hold evaluator-side values. None when no result exists or it cannot
    be read."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {"kind": data["kind"],
                "dataset": {k: data["dataset"][k] for k in ("name", "version", "sha256", "cases", "frozen")},
                "finished_at": data["provenance"]["finished_at"],
                "acceptance": {k: data["acceptance"][k] for k in ("gate", "safety_failures", "passed")},
                "dimensions": {name: {k: row[k] for k in ("applicable", "measured", "passed", "failed", "rate")}
                               for name, row in data["summary"].items()},
                "cost": data["cost"]["note"], "results_digest": data["results_digest"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


# ====================================================================== the service


class PlantGuardService:
    def __init__(self, state_dir: Path | str, *, lookups: str = "local", api_key: str | None = None,
                 evaluation_report: Path | str = DEFAULT_EVALUATION_REPORT) -> None:
        if lookups not in ("local", "mcp"):
            raise ValueError("lookups must be local or mcp")
        self.state_dir = Path(state_dir)
        self.lookups = lookups
        self.evaluation_report = Path(evaluation_report)
        self._api_key = api_key if isinstance(api_key, str) and len(api_key) >= 16 else None
        self._key_given = bool(api_key)
        self._run_lock = threading.Lock()  # one workflow operation at a time in this process
        self._context: Any = None  # the M7 reliability context of this process (shared breakers)
        self.sequence = SequenceAllocator(self.state_dir, existing_numbers=self._existing_numbers)
        self.started_at = now_text()

    # ---------------------------------------------------------------- key handling (the key is never returned)

    @property
    def decisions_enabled(self) -> bool:
        return self._api_key is not None

    def key_matches(self, given: str) -> bool:
        import hmac

        return self._api_key is not None and hmac.compare_digest(given.encode("utf-8"), self._api_key.encode("utf-8"))

    # ---------------------------------------------------------------- dependencies

    @property
    def checkpoints(self) -> Path:
        return self.state_dir / "checkpoints"

    def _reliability(self) -> Any:
        from capstone.observability.logging import JsonLinesWriter, load_observability_config
        from capstone.observability.tracing import Tracer
        from capstone.reliability.retries import load_reliability_config
        from capstone.reliability.wiring import ReliabilityContext

        if self._context is None:
            config = load_reliability_config(PROJECT_ROOT / "configs" / "reliability.yaml")
            writer = JsonLinesWriter.for_state_dir(self.state_dir, load_observability_config(
                PROJECT_ROOT / "configs" / "observability.yaml"))
            self._context = ReliabilityContext(config=config, tracer=Tracer(writer))
        return self._context

    @contextmanager
    def _deps(self, scenario: Any, *, with_pipeline: bool, run_id: str | None, guarded: bool) -> Iterator[Any]:
        """The team dependencies of one operation, exactly as the M6 command line builds them."""
        from capstone.agents.rag_agent import CorpusEvidence
        from capstone.rag.index import load_corpus_chunks, load_index_config
        from capstone.reliability.wiring import resilient_team_deps
        from capstone.settings import load_settings
        from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry
        from capstone.tools.procurement_actions import ProcurementStore
        from capstone.tools.repository import MockApiRepository
        from capstone.workflows import offline
        from capstone.workflows.team_graph import TeamDeps

        settings = load_settings(environ={}, use_env_file=False)  # never reads .env
        mock_dir = Path(MockApiRepository.from_settings(settings).runtime_dir)
        reference_date = settings.intake.reference_date
        chunks, _ = load_corpus_chunks(load_index_config())
        with offline.offline_deps(self.state_dir, scenario, with_pipeline=with_pipeline) as m5:
            client = None
            if self.lookups == "mcp" and guarded:
                from capstone.mcp.client import McpErpClient

                client = McpErpClient(mock_dir, reference_date, run_id=run_id) if run_id else McpErpClient(mock_dir, reference_date)
                client.start()
                erp: Any = client
            else:
                erp = LocalErpLookups(erp_registry(erp_dependencies(mock_dir, reference_date)))
            from capstone.tools.supplier_register import LocalSupplierRegister

            # The supplier register (M6.C6): the MCP resource erp://suppliers, or the local table.
            suppliers: Any = client if client is not None else LocalSupplierRegister(mock_dir)
            from capstone.observability.model_calls import TracedAnswerModel

            # M7.C2: each call of the (offline stand-in) answer model becomes a model span.
            nodes = dataclasses.replace(m5.nodes,
                                        answer_model=TracedAnswerModel(m5.nodes.answer_model, stand_in=True))
            try:
                deps = TeamDeps(nodes=nodes, actions=m5.actions, procurement=ProcurementStore(m5.actions, erp),
                                corpus=CorpusEvidence(chunks), lookups=erp, lock_dir=m5.lock_dir,
                                suppliers=suppliers)
                yield resilient_team_deps(deps, self._reliability()) if guarded else deps
            finally:
                if client is not None:
                    client.close()

    @contextmanager
    def _traced(self, command: str, run_id: str | None, *, user: str | None = None,
                session: str | None = None) -> Iterator[Any]:
        """One workflow operation: serialised, with a fresh trace and fallback list on the shared context. M7.C3: the
        request span and the model spans carry a pseudonymous user_id and a session_id (headers
        ``X-PlantGuard-User`` / ``X-PlantGuard-Session``, or the approver for a decision)."""
        from capstone.observability.model_calls import request_identity, use_tracer
        from capstone.observability.tracing import Tracer
        from capstone.reliability.wiring import traced_request

        identity = request_identity(user, session)
        with self._run_lock:
            context = self._reliability()
            context.tracer = Tracer(context.tracer.writer, run_id=run_id)
            context.fallbacks = []
            with (traced_request(context, command, lookups=self.lookups, via="api", **identity.attributes()),
                  use_tracer(context.tracer, identity, stand_in_models=True)):
                yield context

    def _reliability_view(self, context: Any) -> dict[str, Any]:
        return {"trace_id": context.tracer.trace_id, "fallbacks": context.fallback_summaries(),
                "breakers": {d.value: b.state.value for d, b in context.breakers.items()}}

    # ---------------------------------------------------------------- operations

    def _existing_numbers(self) -> list[int]:
        numbers = []
        for run in self.list_runs():
            record = run.get("record_id") or ""
            if record.startswith("PLANTGUARD-") and record[11:].isdigit():
                numbers.append(int(record[11:]))
        return numbers

    def received_at(self) -> datetime:
        """The receipt time written into the record: the mock plant's reference date (configs/app.yaml), at the
        current UTC time of day. The offline plant data end on that date and M1 intake refuses a later date; the real
        submission time is returned separately as ``submitted_at``."""
        from capstone.settings import load_settings

        reference = load_settings(environ={}, use_env_file=False).intake.reference_date
        clock = datetime.now(UTC)
        return datetime(reference.year, reference.month, reference.day, clock.hour, clock.minute, clock.second, tzinfo=UTC)

    def submit(self, request: str, source: str, *, user: str | None = None, session: str | None = None) -> dict[str, Any]:
        """Front door, then - only for a valid record - one new workflow run. Nothing is approved.

        Phase 1 fix E-01: a sequence number is allocated only after the front door has accepted the request. A
        refused, clarified or invalid request uses no number (``"sequence": None``), so unauthenticated junk cannot
        exhaust the 98001-99999 range. The front door is deterministic, so it is run first with a probe number
        (``PROBE_SEQUENCE``, below every real range, never stored) and, once accepted, again with the allocated one."""
        from capstone.rag.index import load_corpus_chunks, load_index_config
        from capstone.schemas.state import run_id_for
        from capstone.settings import load_settings
        from capstone.tools.repository import MockApiRepository
        from capstone.workflows import offline
        from capstone.workflows import team_runner as trn

        submitted = now_text()
        repository = MockApiRepository.from_settings(load_settings(environ={}, use_env_file=False))
        received_at = self.received_at()
        front = fd.convert(request, repository, sequence=PROBE_SEQUENCE, received_at=received_at, source=source)
        number: int | None = None
        if front.accepted:
            # SEC-3: the corpus the run needs is checked before a number is used, so a missing or damaged corpus
            # (VectorIndexError, answered 503 corpus_unavailable) uses no number and writes no scenario file. A
            # failure after this point keeps its number: numbers are never reused.
            load_corpus_chunks(load_index_config())
            number = self.sequence.next()  # only now: the request is a valid, routable record
            front = fd.convert(request, repository, sequence=number, received_at=received_at, source=source)
        # phase D.1: the request text is not echoed back (the sender has it; it may hold something they should not
        # have typed). The record stays out too; the run view below shows what the workflow made of it.
        shown = {k: v for k, v in front.as_json().items() if k not in NOT_ECHOED}
        base = {"ok": True, "front_door": shown, "sequence": number, "submitted_at": submitted}
        if not front.accepted:  # the same keys as a started run, so a client never has to guess
            return {**base, "started": False, "run": None, "waiting": False, "request": None, "invocations": 0,
                    "reliability": None}
        record = front.record
        run_id = run_id_for(record["record_id"])
        scenario = offline.OfflineScenario(f"api-{number}", "Submitted through the M8 API", record,
                                           dict(offline.EMPTY_EXTRACTION), "extractive")
        paths = offline.StatePaths(self.state_dir)
        if offline.saved_scenario(paths, run_id) is None:  # lets the command line resume or inspect this run later
            offline.save_scenario(paths, scenario_copy_for_file(scenario))
        with self._traced("start", run_id, user=user, session=session) as context:
            with self._deps(scenario, with_pipeline=True, run_id=run_id, guarded=True) as deps:
                result = trn.start_team_run(record, deps, self.checkpoints)
            reliability = self._reliability_view(context)
        return {**base, "started": True, "run": run_view(result.state), "waiting": result.waiting,
                "request": result.request, "invocations": result.invocations, "reliability": reliability}

    def decide(self, run_id: str, decision: str, *, record_id: str, recommendation_hash: str, approver: str,
               note: str, draft_hash: str | None, user: str | None = None,
               session: str | None = None) -> dict[str, Any]:
        """Pass the operator's bound decision to the M6 runner, which validates everything and records it through M5.
        Phase 1 fix C-01: the free-text note or reason is stored by M5 as typed, so secret-shaped text in it is
        masked here first (the binding values - record ID, hashes, approver name - are not touched)."""
        from capstone.api.redaction import redact
        from capstone.workflows import offline
        from capstone.workflows import team_runner as trn

        note, _ = redact(note)
        scenario = offline.saved_scenario(offline.StatePaths(self.state_dir), run_id)
        with self._traced(decision, run_id, user=user or approver, session=session) as context:
            with self._deps(scenario, with_pipeline=False, run_id=run_id, guarded=True) as deps:
                result = trn.decide_team_run(run_id, deps, self.checkpoints, decision=decision, record_id=record_id,
                                             recommendation_hash_value=recommendation_hash, approver=approver,
                                             note=note, draft_hash=draft_hash)
            reliability = self._reliability_view(context)
        return {"ok": True, "run": run_view(result.state), "waiting": result.waiting, "request": result.request,
                "invocations": result.invocations, "reliability": reliability}

    def list_runs(self) -> list[dict[str, Any]]:
        """Every stored team run (newest record first). A run whose checkpoint disagrees with the action database is
        listed with its error, never repaired."""
        from capstone.workflows import team_runner as trn

        if not (trn.team_checkpoint_dir(self.checkpoints) / "plantguard_workflow.sqlite3").is_file():
            return []
        with self._deps(None, with_pipeline=False, run_id=None, guarded=False) as deps:
            runs = [dict(run) for run in trn.list_team_runs(deps, self.checkpoints)]
        return sorted(runs, key=lambda run: (run.get("record_id") or "", run["run_id"]), reverse=True)

    def get_run(self, run_id: str) -> dict[str, Any]:
        from capstone.workflows import team_runner as trn

        with self._deps(None, with_pipeline=False, run_id=run_id, guarded=False) as deps:
            snapshot = trn.load_team_run(run_id, deps, self.checkpoints)
            waiting = snapshot.waiting and snapshot.state["team_status"] == "awaiting_approval"
            request = trn.approval_request(snapshot.state, deps) if waiting else None
        return {"ok": True, "run": run_view(snapshot.state), "waiting": waiting, "finished": snapshot.finished,
                "request": request}

    # ---------------------------------------------------------------- health and status

    def health(self) -> dict[str, Any]:
        """Each dependency is actually checked; a check that cannot be made is reported as not ok, with the reason.
        SEC-2: the reason passes through the shared redaction first, so absolute paths (which name the OS user and the
        install layout) and secrets never reach this unauthenticated endpoint; the operator hint is kept."""
        from capstone.guardrails.redaction import redact as redact_text

        checks: dict[str, dict[str, Any]] = {}

        def check(name: str, required: bool, function: Any) -> None:
            started = time.perf_counter()
            try:
                detail = function()
                checks[name] = {"ok": True, "required": required, "detail": detail}
            except Exception as error:  # reported, never hidden
                checks[name] = {"ok": False, "required": required,
                                "detail": f"{type(error).__name__}: {redact_text(str(error))[:200]}"}
            checks[name]["ms"] = round((time.perf_counter() - started) * 1000.0, 1)

        def state_folder() -> str:
            folder = self.state_dir if self.state_dir.exists() else self.state_dir.parent
            if not folder.is_dir() or not os.access(folder, os.W_OK):
                raise PermissionError(f"{folder} is not a writable folder")
            return "writable" if self.state_dir.exists() else "will be created on the first run"

        def mock_tables() -> str:
            from capstone.settings import load_settings
            from capstone.tools.repository import MockApiRepository

            repository = MockApiRepository.from_settings(load_settings(environ={}, use_env_file=False))
            return f"{len(repository.rows('assets'))} assets, {len(repository.rows('inventory'))} inventory rows"

        def corpus() -> str:
            from capstone.rag.index import load_corpus_chunks, load_index_config

            chunks, digest = load_corpus_chunks(load_index_config())
            return f"{len(chunks)} chunks"

        def configuration() -> str:
            from capstone.api.guardrail_config import differences, load_guardrail_config
            from capstone.reliability.retries import load_reliability_config

            load_reliability_config(PROJECT_ROOT / "configs" / "reliability.yaml")
            found = differences(load_guardrail_config(PROJECT_ROOT / "configs" / "guardrails.yaml"))
            if found:
                raise ValueError(f"guardrail description differs from the code: {found[0]}")
            return "reliability limits valid; guardrail description matches the code"

        def action_database() -> str:
            path = self.state_dir / "outputs" / "workflow_actions.sqlite3"
            if not path.is_file():
                return "not created yet"
            conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
            try:
                if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise ValueError("quick_check failed")
            finally:
                conn.close()
            return "readable, integrity check ok"

        def sequence() -> str:
            last = self.sequence.last()
            if self.sequence.path.exists() and last is None:
                raise ValueError("the sequence file exists but holds no valid counter")
            return f"range {FIRST}-{LAST}; last used: {last if last is not None else 'none'}"

        check("state_folder", True, state_folder)
        check("mock_tables", True, mock_tables)
        check("corpus", True, corpus)
        check("configuration", True, configuration)
        check("action_database", True, action_database)
        check("sequence", True, sequence)
        checks["decisions"] = {"ok": self.decisions_enabled, "required": False,
                               "detail": "API key configured" if self.decisions_enabled else
                               ("PLANTGUARD_API_KEY is too short (at least 16 characters)" if self._key_given else
                                "PLANTGUARD_API_KEY is not set: approve and reject are disabled")}
        ready = all(c["ok"] for c in checks.values() if c["required"])
        return {"status": "ok" if ready else "degraded", "version": app_version(), "started_at": self.started_at,
                "offline": True, "models": MODELS, "lookups": self.lookups, "checks": checks}

    def status(self) -> dict[str, Any]:
        """Counts from the stored runs, breaker states of this process, the latest evaluation summary. Values that
        do not exist are reported as unavailable, never estimated."""
        try:
            runs = self.list_runs()
            readable = [r for r in runs if not r.get("error")]
            counts = {
                "total_runs": len(runs),
                "pending_approvals": sum(1 for r in readable if r.get("waiting")),
                "approved": sum(1 for r in readable if r.get("outcome") == "approved_recorded"),
                "rejected": sum(1 for r in readable if r.get("outcome") == "rejected"),
                "auto_logged": sum(1 for r in readable if r.get("outcome") == "logged"),
                "clarification_requested": sum(1 for r in readable if r.get("outcome") == "clarification_requested"),
                "refused": sum(1 for r in readable if r.get("outcome") == "refused"),
                "failed": sum(1 for r in readable if r.get("team_status") == "failed"),
                "unreadable": len(runs) - len(readable)}
            runs_error = None
        except Exception as error:
            runs, counts, runs_error = [], None, f"{type(error).__name__}: {str(error)[:200]}"
        context = self._context
        breakers = ({d.value: b.state.value for d, b in context.breakers.items()} if context is not None else {})
        recent = [{k: r.get(k) for k in ("run_id", "record_id", "team_status", "route", "outcome", "waiting", "error")}
                  for r in runs[:RECENT_RUNS]]
        return {"ok": runs_error is None, "generated_at": now_text(), "version": app_version(),
                "counts": counts, "runs_error": runs_error, "recent_runs": recent,
                "breakers": breakers,
                "breakers_note": "per process: no workflow operation has run in this process yet" if not breakers else
                                 "per process: the states of this API process",
                "evaluation": evaluation_summary(self.evaluation_report),
                "ready": self.health()["status"] == "ok", "decisions_enabled": self.decisions_enabled}


NOT_ECHOED = ("record", "original_request", "request_text")
PROBE_SEQUENCE = 0  # the front door's acceptance check only; below every real range (fixtures start at 90001)


def scenario_copy_for_file(scenario: Any) -> Any:
    """Phase D.1: the scenario as written to ``offline/scenarios/RUN-….json``, with secret-shaped text in the record's
    ``raw_text`` masked. The command line uses that file only for the stand-in model settings and the run ID; the
    workflow's own record (and the original text in the team checkpoint) is not changed."""
    from capstone.api.redaction import redact

    masked, count = redact(scenario.record.get("raw_text") or "")
    if not count:
        return scenario
    return dataclasses.replace(scenario, record={**scenario.record, "raw_text": masked})


def replace_lookups(service: PlantGuardService, lookups: Any) -> PlantGuardService:
    """Tests: use these lookups (a stand-in) instead of the real ones. Returns the same service."""
    original = service._deps

    @contextmanager
    def patched(scenario: Any, *, with_pipeline: bool, run_id: str | None, guarded: bool) -> Iterator[Any]:
        from capstone.reliability.wiring import resilient_team_deps
        from capstone.tools.procurement_actions import ProcurementStore

        with original(scenario, with_pipeline=with_pipeline, run_id=run_id, guarded=False) as deps:
            deps = dataclasses.replace(deps, lookups=lookups, procurement=ProcurementStore(deps.actions, lookups))
            yield resilient_team_deps(deps, service._reliability()) if guarded else deps

    service._deps = patched  # type: ignore[method-assign]
    return service
