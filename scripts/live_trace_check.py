"""M7.C2 / C4: one traced request for a compressor alarm, with the real model's tokens and cost in its model span.

    python scripts/live_trace_check.py --stand-in                         # offline check, $0 (stand-in model)
    python scripts/live_trace_check.py --confirm-paid-call [--out DIR]    # ONE live request (owner approval)

The request is the M1 intake of alarm record ``PLANTGUARD-00027`` (``AIR_COMP_PRESS_HIGH tag=AIR-COMP-02
val=14.8bar limit=10.0bar``) through the unmodified ``IntakeAgent`` and ``complete_structured``: the client opens
one ``model`` span per attempt and fills in the prompt and completion tokens the provider reported and the cost
from LiteLLM's local price map. Everything runs inside one ``request`` span of a local trace file; the per-run KPI
table (``capstone.observability.kpis``) is then built from that file.

At most ``1 + max_repair_attempts`` model calls (the client's own repair loop); never retried by this script. Without
``--confirm-paid-call`` or ``--stand-in`` nothing is sent. ``--stand-in`` uses a scripted reply labelled
``stand_in`` (cost zero by construction), only to test this script offline.

Written to ``--out`` (default ``evaluation/reports/m7_live_trace/<UTC time>_<mode>/``, refused if it exists):
``traces.jsonl`` (the spans: the operator name never reaches it, only a pseudonymous user ID), ``kpis.json``,
``kpis.md`` and ``summary.json``. No API key, prompt text or model reply text is written.
"""

from __future__ import annotations

import argparse
import json
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

RECORD_ID = "PLANTGUARD-00027"
RUN_ID = "LIVE-TRACE-AIR-COMP-00027"
OPERATOR, SESSION = "Asha Demo", "m7-live-check"
DEFAULT_ROOT = PROJECT_ROOT / "evaluation" / "reports" / "m7_live_trace"


def _record(settings: Any) -> dict[str, Any]:
    for line in settings.intake.records_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            raw = json.loads(line)
            if raw.get("record_id") == RECORD_ID:
                return raw
    raise SystemExit(f"record {RECORD_ID} not found in {settings.intake.records_path} (data package needed)")


def _stand_in_completion(**_: Any) -> Any:
    reply = {"text_readings": {}, "text_asset_reference": None, "contradictions": []}  # minimal valid extraction
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(
        content=json.dumps(reply)))], usage=types.SimpleNamespace(prompt_tokens=0, completion_tokens=0),
        model="stand-in")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--confirm-paid-call", action="store_true", help="send ONE live request (paid)")
    mode.add_argument("--stand-in", action="store_true", help="offline: scripted stand-in reply, $0")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    from capstone.agents.intake_agent import IntakeAgent
    from capstone.observability import kpis
    from capstone.observability.logging import JsonLinesWriter
    from capstone.observability.model_calls import request_identity, use_tracer
    from capstone.observability.tracing import Tracer
    from capstone.settings import get_settings

    settings = get_settings()
    live = bool(args.confirm_paid_call)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or DEFAULT_ROOT / f"{stamp}_{'live' if live else 'stand_in'}"
    if out.exists():
        raise SystemExit(f"{out} exists: choose a new --out folder")
    out.mkdir(parents=True)
    raw = _record(settings)

    agent = IntakeAgent(settings) if live else IntakeAgent(settings, completion=_stand_in_completion,
                                                           cost=lambda response: 0.0)
    trace_file = out / "traces.jsonl"
    tracer = Tracer(JsonLinesWriter(trace_file), run_id=RUN_ID)
    identity = request_identity(OPERATOR, SESSION)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with use_tracer(tracer, identity, stand_in_models=not live):
        with tracer.span("intake.compressor_alarm", "request", record_id=RECORD_ID, user_id=identity.user_id,
                         session_id=identity.session_id, live_model=live) as span:
            result = agent.process(raw)
            span.set(intake_status=result.status.value)
    finished = datetime.now(timezone.utc).isoformat(timespec="seconds")

    spans = kpis.read_spans(trace_file)
    rows = kpis.run_kpis(spans)
    (out / "kpis.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    (out / "kpis.md").write_text(kpis.render_markdown(rows, source="traces.jsonl"), encoding="utf-8")
    model_spans = [s for s in spans if s.get("kind") == "model"]
    summary = {
        "record_id": RECORD_ID, "run_id": RUN_ID, "mode": "live" if live else "stand_in",
        "configured_model": settings.llm.model, "started_utc": started, "finished_utc": finished,
        "intake_status": result.status.value, "attempts": result.attempts, "model_calls": len(model_spans),
        "model_spans": [{k: (s.get("attributes") or {}).get(k) for k in
                         ("model", "served_model", "attempt", "prompt_tokens", "completion_tokens", "total_tokens",
                          "cost_usd", "stand_in")} | {"status": s.get("status"), "duration_ms": s.get("duration_ms")}
                        for s in model_spans],
        "kpi_row": rows[0] if len(rows) == 1 else rows,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    row = summary["kpi_row"] if isinstance(summary["kpi_row"], dict) else {}
    print(f"out={out}")
    print(f"mode={summary['mode']} model={settings.llm.model} intake_status={summary['intake_status']} "
          f"model_calls={summary['model_calls']} prompt_tokens={row.get('prompt_tokens')} "
          f"completion_tokens={row.get('completion_tokens')} cost_usd={row.get('cost_usd')} "
          f"cost_not_reported={row.get('cost_not_reported')} stand_in_model_calls={row.get('stand_in_model_calls')}")
    return 0 if model_spans else 1


if __name__ == "__main__":
    raise SystemExit(main())
