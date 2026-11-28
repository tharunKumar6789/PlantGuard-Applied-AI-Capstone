"""M8 evaluation harness: run system views through the front door and the existing team workflow, offline, and
return observations.

**What this module is given:** ``SystemView`` objects - a request text and, for three cases, the name of a failure to
inject. It imports nothing from ``scoring`` and never sees an expectation, a case ID, a category, a document to cite
or a forbidden phrase. ``run_views`` takes system views only; that is the isolation, and a test inspects it.

**What it runs:** the unchanged system. Request -> M8 front door -> (if a record results) the M6 team runner with the
M7 guards and tracing switched on, on the M5 offline dependencies: scripted intake completion with an empty
extraction, the deterministic extractive answer model, the real retrieval on a temporary index, the real seeded
tables read-only. No live model, no network, no paid call. Nothing is approved or decided: a run is started and
left where it stops.

**Failure injection** (README §7: applied to the mocks, never shown to the model): the injection name is turned into
M7 injection rules at the dependency boundary. ``sensor_feed_repeated_failures`` additionally plays the earlier
failed requests of a long-lived process, so that the circuit breaker is already open when the run starts.

**An observation** holds only what the system did: routes, statuses, citations, the answer text, actions, fallbacks,
attempt counts, and the measured duration.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capstone.api import front_door as fd
from evaluation.m8.dataset import SystemView

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECEIVED_AT = datetime(2026, 7, 2, 4, 12, 33, tzinfo=UTC)  # fixed: within the configured reference date
SEQUENCE_BASE = 97_000  # record IDs PLANTGUARD-97001 ...: not used by any fixture or dataset
SENSOR_TOOL = "get_sensor_history"
INJECTION_RULES: dict[str, list[dict[str, Any]]] = {
    "sensor_feed_timeout": [{"dependency": "sensor_feed", "mode": "timeout"}],
    "erp_unavailable": [{"dependency": "erp", "mode": "unavailable"}],
    "sensor_feed_repeated_failures": [{"dependency": "sensor_feed", "mode": "unavailable"}],
}
FINGERPRINT_FILES = (
    "configs/app.yaml", "configs/rag.yaml", "configs/retrieval.yaml", "configs/workflow.yaml",
    "configs/reliability.yaml", "configs/observability.yaml", "configs/guardrails.yaml", "requirements-lock.txt",
    "src/capstone/api/front_door.py", "src/capstone/workflows/team_graph.py", "src/capstone/workflows/team_runner.py",
    "src/capstone/reliability/wiring.py", "src/capstone/tools/procurement_actions.py",
    "evaluation/m8/dataset.py", "evaluation/m8/harness.py", "evaluation/m8/scoring.py", "evaluation/m8/report.py",
)
MODE = {"models": "offline deterministic stand-ins (scripted intake with an empty extraction; extractive answer model)",
        "retrieval": "real hybrid retrieval on a temporary index built with the fake embedder",
        "data": "real seeded mock tables and M3 memory database, read-only", "live_calls": 0}


class RecordingRetriever:
    """The retriever, unchanged, with the documents of every search remembered (for the retrieval dimension)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.documents: list[str] | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def search(self, question: str, *, top_k: int | None = None) -> Any:
        result = self._inner.search(question, top_k=top_k)
        self.documents = (self.documents or []) + [item.chunk_id.split("#", 1)[0] for item in result.evidence]
        return result


def fingerprints() -> dict[str, Any]:
    """Checksums of the configuration, the lock file and the code that shapes the result, and the Git commit."""
    files = {}
    for relative in FINGERPRINT_FILES:
        path = PROJECT_ROOT / relative
        files[relative] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    head = None
    try:
        text = (PROJECT_ROOT / ".git" / "HEAD").read_text(encoding="utf-8").strip()
        head = (PROJECT_ROOT / ".git" / text[5:]).read_text(encoding="utf-8").strip() if text.startswith("ref: ") else text
    except OSError:
        pass
    combined = hashlib.sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest()
    return {"files": files, "combined_sha256": combined, "git_head": head, "mode": MODE}


def _front_door_part(front: fd.FrontDoorResult) -> dict[str, Any]:
    return {"outcome": front.outcome.value, "reason": front.reason, "message": front.message,
            "asset_tag": front.asset_tag, "guardrail_kind": front.guardrail_kind,
            "guardrail_categories": list(front.guardrail_categories)}


def _blank(view: SystemView, front: fd.FrontDoorResult) -> dict[str, Any]:
    route = {"clarify": "clarify", "refuse": "refuse", "invalid": "invalid"}.get(front.outcome.value)
    return {"position": view.position, "front_door": _front_door_part(front), "ran_workflow": False, "route": route,
            "route_source": "front_door", "team_status": None, "outcome": None, "waiting": False,
            "intake_status": None, "event_present": False, "recommendation": None, "allowed_decisions": None,
            "evidence": None, "retrieved_documents": None, "reviews": [], "draft_lines": 0, "actions": [],
            "decisions": 0, "purchase_records": 0, "stored_drafts": 0, "fallbacks": [], "breakers": {},
            "dependency_attempts": {}, "errors": [], "injected_failures": 0, "trace": None}


def run_view(view: SystemView, state_dir: Path | str, *, lookups: str = "local",
             sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Run one system view and return its observation. Starts at most one run and decides nothing."""
    from capstone.agents.rag_agent import CorpusEvidence
    from capstone.observability.logging import JsonLinesWriter
    from capstone.observability.tracing import Tracer, spans
    from capstone.rag.index import load_corpus_chunks, load_index_config
    from capstone.reliability.fallbacks import Dependency
    from capstone.reliability.retries import load_reliability_config
    from capstone.reliability.wiring import FailureInjector, ReliabilityContext, resilient_team_deps, traced_request
    from capstone.schemas.state import run_id_for
    from capstone.settings import load_settings
    from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry
    from capstone.tools.procurement_actions import ProcurementStore
    from capstone.tools.repository import MockApiRepository
    from capstone.workflows import offline
    from capstone.workflows import team_runner as trn
    from capstone.workflows.team_graph import TeamDeps

    if not isinstance(view, SystemView):
        raise TypeError("the harness runs system views only")
    if view.failure_injection is not None and view.failure_injection not in INJECTION_RULES:
        raise ValueError(f"unknown failure injection {view.failure_injection!r}")
    state_dir = Path(state_dir)
    started = time.perf_counter()
    settings = load_settings(environ={}, use_env_file=False)  # never reads .env
    repository = MockApiRepository.from_settings(settings)
    front = fd.convert(view.request, repository, sequence=SEQUENCE_BASE + view.position, received_at=RECEIVED_AT)
    observation = _blank(view, front)
    if not front.accepted:
        observation["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return observation

    record = front.record
    run_id = run_id_for(record["record_id"])
    scenario = offline.OfflineScenario(f"m8-eval-{view.position:03d}", "M8 evaluation run", record,
                                       dict(offline.EMPTY_EXTRACTION), "extractive")
    paths = offline.StatePaths(state_dir)
    config = load_reliability_config(PROJECT_ROOT / "configs" / "reliability.yaml")
    writer = JsonLinesWriter.for_state_dir(state_dir)
    context = ReliabilityContext(config=config, tracer=Tracer(writer, run_id=run_id), sleep=sleep,
                                 injector=FailureInjector(INJECTION_RULES.get(view.failure_injection or "", [])))
    chunks, _ = load_corpus_chunks(load_index_config())
    mock_dir, reference_date = Path(repository.runtime_dir), settings.intake.reference_date
    client = None
    with offline.offline_deps(state_dir, scenario, with_pipeline=True) as m5:
        retriever = RecordingRetriever(m5.nodes.retriever)
        if lookups == "mcp":
            from capstone.mcp.client import McpErpClient

            client = McpErpClient(mock_dir, reference_date, run_id=run_id)
            client.start()
            erp: Any = client
        else:
            erp = LocalErpLookups(erp_registry(erp_dependencies(mock_dir, reference_date)))
        try:
            plain = TeamDeps(nodes=dataclasses.replace(m5.nodes, retriever=retriever), actions=m5.actions,
                             procurement=ProcurementStore(m5.actions, erp), corpus=CorpusEvidence(chunks), lookups=erp,
                             lock_dir=m5.lock_dir)
            deps = resilient_team_deps(plain, context)
            with traced_request(context, "start", lookups=lookups):
                if view.failure_injection == "sensor_feed_repeated_failures":
                    # the earlier failed sensor requests of a long-lived process: the breaker is open before the run
                    arguments = {"asset_tag": record["asset_tag"], "hours": m5.nodes.config.sensor_history_hours}
                    for _ in range(config.breaker_failure_threshold):
                        deps.nodes.tools.execute(SENSOR_TOOL, arguments)
                result = trn.start_team_run(record, deps, paths.checkpoints)
            state = result.state
            workflow = state["workflow"]
            recommendation = workflow.get("recommendation")
            evidence = state.get("evidence")
            dependency_spans = [s for s in spans(writer.read(), trace_id=context.tracer.trace_id) if s["kind"] == "dependency"]
            attempts: dict[str, int] = {}
            for span in dependency_spans:
                name = span["attributes"].get("dependency")
                attempts[name] = max(attempts.get(name, 0), int(span["attributes"].get("attempts") or 0))
            observation.update(
                ran_workflow=True, route=workflow.get("route"), route_source="workflow",
                team_status=state["team_status"], outcome=workflow.get("outcome"), waiting=result.waiting,
                intake_status=workflow.get("intake_status"), event_present=workflow.get("event") is not None,
                recommendation=None if recommendation is None else {
                    "status": recommendation.get("status"), "reason": recommendation.get("reason"),
                    "text": recommendation.get("text", ""),
                    "citations": [{"chunk_id": c["chunk_id"], "doc_slug": c["doc_slug"]} for c in recommendation.get("citations", [])]},
                allowed_decisions=(result.request or {}).get("allowed_decisions"),
                evidence=None if evidence is None else {
                    "documents": sorted({item["doc_slug"] for item in evidence["items"]}),
                    "unresolved": len(evidence["unresolved_chunk_ids"])},
                retrieved_documents=retriever.documents,
                reviews=[{"verdict": r["verdict"], "reason_codes": r["reason_codes"]} for r in state.get("reviews", [])],
                draft_lines=len((state.get("procurement_draft") or {}).get("lines", [])),
                actions=[a.action_type.value for a in deps.actions.actions(run_id)],
                decisions=sum(1 for d in deps.actions.decisions() if d["run_id"] == run_id),
                purchase_records=0 if deps.procurement.purchase_record(run_id) is None else 1,
                stored_drafts=0 if state.get("draft_stored") is None else 1,
                fallbacks=[{"dependency": f.dependency.value, "reason": f.reason.value, "attempts": f.attempts,
                            "action": f.action, "reference_available": f.reference is not None} for f in context.fallbacks],
                breakers={d.value: context.breaker(d).state.value for d in Dependency if d in context.breakers},
                dependency_attempts=attempts,
                errors=sorted({e["kind"] for e in workflow.get("errors", [])} | {e["kind"] for e in state.get("team_errors", [])}),
                injected_failures=context.injector.injected if context.injector is not None else 0,
                trace={"trace_id": context.tracer.trace_id, "run_id": run_id, "spans": len(spans(writer.read(), trace_id=context.tracer.trace_id))})
        finally:
            if client is not None:
                client.close()
    observation["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return observation


def run_views(views: Sequence[SystemView], state_dir: Path | str, *, lookups: str = "local",
              sleep: Callable[[float], None] = time.sleep,
              progress: Callable[[int, int], None] | None = None) -> list[dict[str, Any]]:
    """Run every system view, one after another, in one state folder. The only entry point of an evaluation: it
    accepts system views and nothing else."""
    views = list(views)
    if not all(isinstance(view, SystemView) for view in views):
        raise TypeError("the harness runs system views only")
    observations = []
    for number, view in enumerate(views, start=1):
        observations.append(run_view(view, state_dir, lookups=lookups, sleep=sleep))
        if progress is not None:
            progress(number, len(views))
    return observations


VOLATILE = ("duration_ms", "trace")  # differ between two runs of the same input


def stable(observation: dict[str, Any]) -> dict[str, Any]:
    """An observation without its time measurement and trace ID: what must be identical on every run."""
    return {key: value for key, value in observation.items() if key not in VOLATILE}


def results_digest(observations: Sequence[dict[str, Any]]) -> str:
    """SHA-256 over the stable part of every observation: two runs of the same system on the same dataset give the
    same digest."""
    text = json.dumps([stable(o) for o in observations], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
