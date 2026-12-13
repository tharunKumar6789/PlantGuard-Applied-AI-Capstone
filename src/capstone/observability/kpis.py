"""M7 per-run KPI table from a local trace file (evaluator feedback M7.C4: "a per-run KPI table").

Reads the span lines that ``capstone.observability.tracing`` writes and summarises them per run ID: requests (root
``request`` spans) and how many succeeded, model calls, tokens and cost, request latency, dependency calls, retries,
fallbacks and failed spans. Only what the trace holds is counted: a model span whose tokens or cost were not reported
adds to ``*_not_reported`` instead of being counted as zero, and spans of stand-in models are counted separately so a
zero stand-in cost is never shown as a real price.

    python scripts/trace_kpis.py <state>/logs/traces.jsonl [--out DIR]
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

KPI_COLUMNS = (
    "run_id", "requests", "requests_ok", "request_success_rate", "request_latency_ms_max", "request_latency_ms_mean",
    "model_calls", "model_calls_failed", "stand_in_model_calls", "prompt_tokens", "completion_tokens", "total_tokens",
    "tokens_not_reported", "cost_usd", "cost_not_reported", "dependency_calls", "dependency_calls_failed",
    "dependency_attempts", "retries", "fallbacks", "failed_spans", "users", "sessions")


def read_spans(path: Path | str) -> list[dict[str, Any]]:
    """The span lines of a JSON-lines trace file (other line types and unreadable lines are skipped)."""
    spans: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("type") == "span":
            spans.append(record)
    return spans


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def run_kpis(spans: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One KPI row per run ID (spans without a run ID are grouped under ``"-"``), ordered by run ID."""
    groups: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for span in spans:
        groups[str(span.get("run_id") or "-")].append(span)
    rows = []
    for run_id in sorted(groups):
        rows.append(_row(run_id, groups[run_id]))
    return rows


def _row(run_id: str, spans: list[Mapping[str, Any]]) -> dict[str, Any]:
    requests = [s for s in spans if s.get("kind") == "request"]
    models = [s for s in spans if s.get("kind") == "model"]
    dependencies = [s for s in spans if s.get("kind") == "dependency"]
    attempts = [s for s in spans if s.get("kind") == "attempt"]
    latencies = [v for v in (_number(s.get("duration_ms")) for s in requests) if v is not None]
    ok = sum(1 for s in requests if s.get("status") == "ok")

    prompt = completion = cost = 0.0
    tokens_missing = cost_missing = stand_in = 0
    for span in models:
        attributes = span.get("attributes") or {}
        if attributes.get("stand_in") is True:
            stand_in += 1
        p, c = _number(attributes.get("prompt_tokens")), _number(attributes.get("completion_tokens"))
        if p is None or c is None:
            tokens_missing += 1
        prompt += p or 0.0
        completion += c or 0.0
        value = _number(attributes.get("cost_usd"))
        if value is None:
            cost_missing += 1
        else:
            cost += value

    dependency_attempts = 0
    for span in dependencies:
        counted = _number((span.get("attributes") or {}).get("attempts"))
        dependency_attempts += int(counted) if counted is not None else 0
    if not dependency_attempts:
        dependency_attempts = len(attempts)
    fallbacks = sum(int(_number((s.get("attributes") or {}).get("fallbacks")) or 0) for s in requests)
    users = sorted({str((s.get("attributes") or {}).get("user_id")) for s in requests + models
                    if (s.get("attributes") or {}).get("user_id")})
    sessions = sorted({str((s.get("attributes") or {}).get("session_id")) for s in requests + models
                       if (s.get("attributes") or {}).get("session_id")})
    return {
        "run_id": run_id,
        "requests": len(requests),
        "requests_ok": ok,
        "request_success_rate": round(ok / len(requests), 4) if requests else None,
        "request_latency_ms_max": round(max(latencies), 3) if latencies else None,
        "request_latency_ms_mean": round(sum(latencies) / len(latencies), 3) if latencies else None,
        "model_calls": len(models),
        "model_calls_failed": sum(1 for s in models if s.get("status") != "ok"),
        "stand_in_model_calls": stand_in,
        "prompt_tokens": int(prompt),
        "completion_tokens": int(completion),
        "total_tokens": int(prompt + completion),
        "tokens_not_reported": tokens_missing,
        "cost_usd": round(cost, 8),
        "cost_not_reported": cost_missing,
        "dependency_calls": len(dependencies),
        "dependency_calls_failed": sum(1 for s in dependencies if s.get("status") != "ok"),
        "dependency_attempts": dependency_attempts,
        "retries": max(0, dependency_attempts - len(dependencies)),
        "fallbacks": fallbacks,
        "failed_spans": sum(1 for s in spans if s.get("status") != "ok"),
        "users": users,
        "sessions": sessions,
    }


def render_markdown(rows: list[dict[str, Any]], *, source: str) -> str:
    """The KPI table as Markdown. Costs of stand-in model calls are zero by construction (no provider was called)."""
    lines = [f"# Per-run KPIs from `{source}`", "",
             "Counted from the trace's span lines only. `*_not_reported`: model calls whose tokens or cost the "
             "provider did not report (not counted as zero). `stand_in_model_calls`: deterministic offline models, "
             "whose cost is zero because no provider was called.", "",
             "| " + " | ".join(KPI_COLUMNS) + " |", "|" + "---|" * len(KPI_COLUMNS)]
    for row in rows:
        cells = [", ".join(row[c]) if isinstance(row[c], list) else ("-" if row[c] is None else str(row[c]))
                 for c in KPI_COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
