"""M1.A2: the same records through two providers, with latency, tokens and cost side by side.

The comparison is built on run_batch(): one ordinary intake run per model, in one folder, over one
subset file holding the first N records of records.jsonl byte for byte. Every model therefore
receives exactly the same inputs through the same provider-agnostic gateway, with the same prompt,
Pydantic validation and bounded repair. The subset file lives in a temporary folder and is deleted
afterwards: raw records (which carry the answer key) are never written under evaluation/reports/.

Layout of one comparison (evaluation/reports/ is git-ignored):
    <out_dir>/<run_id of model 1>/   manifest.json, results.jsonl, summary.json (run_batch layout)
    <out_dir>/<run_id of model 2>/
    <out_dir>/comparison.json        inputs, configuration, per-model totals, per-record rows
    <out_dir>/comparison.md          the same, readable, with the methodology and the limitations

Cost is LiteLLM's list price for the token counts (the bundled price map, so reproducible), not a
provider invoice; the rates used are recorded with the results. A provider that reports no token
counts for a call leaves that call's cost unknown, and the comparison says so instead of guessing.
"""

from __future__ import annotations

import json
import logging
import re
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from capstone.agents.intake_agent import IntakeAgent
from capstone.agents.intake_batch import (
    DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS,
    MANIFEST,
    RESULTS,
    BatchError,
    BatchOptions,
    BatchOutcome,
    _failure_kind,
    _sha256,
    run_batch,
)
from capstone.schemas.intake import IntakeResult, ResultStatus
from capstone.settings import Settings

logger = logging.getLogger(__name__)

DEFAULT_MODELS: tuple[str, str] = ("gemini/gemini-flash-lite-latest", "groq/openai/gpt-oss-20b")
DEFAULT_COUNT = 20
DEFAULT_DELAY_SECONDS = 15.0  # Groq's free tier allows 8,000 tokens a minute; one intake call is about 1,700
DEFAULT_RETRY_PASSES = 1
DEFAULT_RETRY_WAIT_SECONDS = 60.0
COMPARISON_JSON = "comparison.json"
COMPARISON_MD = "comparison.md"
_ORG_ID = re.compile(r"org_[0-9a-z]+")  # Groq quotes its organisation id in rate-limit messages
_REQUEST_ID = re.compile(r"req_[0-9a-z]+")

PriceLookup = Callable[[str], dict[str, Any]]
AgentFactory = Callable[[Settings], IntakeAgent]


class CompareError(RuntimeError):
    """The comparison cannot start safely."""


@dataclass(frozen=True)
class CompareOptions:
    models: Sequence[str] = DEFAULT_MODELS
    count: int = DEFAULT_COUNT
    delay_seconds: float = DEFAULT_DELAY_SECONDS
    max_consecutive_provider_errors: int = DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS
    retry_passes: int = DEFAULT_RETRY_PASSES
    retry_wait_seconds: float = DEFAULT_RETRY_WAIT_SECONDS

    def __post_init__(self) -> None:
        if len(self.models) < 2 or len(set(self.models)) != len(self.models):
            raise ValueError("at least two different models are needed")
        if self.count < 1:
            raise ValueError("count must be at least 1")
        if self.delay_seconds < 0 or self.retry_wait_seconds < 0:
            raise ValueError("delays must not be negative")
        if self.retry_passes < 0:
            raise ValueError("retry_passes must not be negative")


@dataclass(frozen=True)
class CompareOutcome:
    out_dir: Path
    comparison: dict[str, Any]
    runs: tuple[BatchOutcome, ...]


def select_records(data: bytes, count: int) -> tuple[bytes, list[str]]:
    """The first `count` non-blank lines of records.jsonl, byte for byte, and their record ids."""
    lines: list[bytes] = []
    ids: list[str] = []
    for raw_line in data.splitlines(keepends=True):
        if not raw_line.strip():
            continue
        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError:
            raise CompareError(f"records line {len(lines) + 1} is not valid JSON; fix the input first") from None
        record_id = record.get("record_id") if isinstance(record, dict) else None
        if not isinstance(record_id, str) or not record_id.strip():
            raise CompareError(f"records line {len(lines) + 1} has no record_id; fix the input first")
        lines.append(raw_line if raw_line.endswith(b"\n") else raw_line + b"\n")
        ids.append(record_id.strip())
        if len(lines) == count:
            break
    if len(lines) < count:
        raise CompareError(f"only {len(lines)} records available, {count} requested")
    return b"".join(lines), ids


def with_model(settings: Settings, model: str) -> Settings:
    """The same settings with another LiteLLM model string (the only thing that changes per provider)."""
    return settings.model_copy(update={"llm": settings.llm.model_copy(update={"model": model})})


def compare(
    settings: Settings,
    *,
    out_dir: Path,
    records_path: Path | None = None,
    options: CompareOptions | None = None,
    agent_factory: AgentFactory = IntakeAgent,
    price_lookup: PriceLookup | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> CompareOutcome:
    """Run every model over the same records and write comparison.json and comparison.md."""
    options = options or CompareOptions()
    records_path = records_path or settings.intake.records_path
    try:
        data = records_path.read_bytes()
    except FileNotFoundError:
        raise CompareError(f"records file not found: {records_path}") from None
    subset, record_ids = select_records(data, options.count)
    try:
        out_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise CompareError(f"comparison folder already exists: {out_dir}") from None

    started = now()
    runs: list[BatchOutcome] = []
    with tempfile.TemporaryDirectory(prefix="plantguard-intake-compare-") as tmp:
        subset_path = Path(tmp) / "records_subset.jsonl"
        subset_path.write_bytes(subset)
        for model in options.models:
            runs.append(_run_model(settings, model, subset_path, out_dir, options, agent_factory, sleep, now))
    # the subset file is gone here; the runs' manifests carry its fingerprint

    sources = _sources(subset)
    manifests = {run.run_id: json.loads((run.run_dir / MANIFEST).read_text(encoding="utf-8")) for run in runs}
    same_inputs = all(
        m["fingerprint"]["records_sha256"] == _sha256(subset) and m["record_lines"] == len(record_ids)
        for m in manifests.values()
    )
    comparison = {
        "created_at": _iso(started),
        "finished_at": _iso(now()),
        "inputs": {
            "records_path": _display(records_path, settings.project_root),
            "records_sha256": _sha256(data),
            "subset": "the first records of the file, byte for byte, in file order",
            "count": len(record_ids),
            "subset_sha256": _sha256(subset),
            "record_ids": record_ids,
            "sources": {record_id: sources.get(record_id, "unknown") for record_id in record_ids},
            "by_source": dict(sorted(Counter(sources.values()).items())),
            "same_inputs_for_every_model": same_inputs,
        },
        "configuration": {
            "temperature": settings.llm.temperature,
            "request_timeout_seconds": settings.llm.request_timeout_seconds,
            "max_repair_attempts": settings.llm.max_repair_attempts,
            "delay_seconds_between_calls": float(options.delay_seconds),
            "max_consecutive_provider_errors": options.max_consecutive_provider_errors,
            "retry_passes_for_provider_errors": options.retry_passes,
            "retry_wait_seconds": options.retry_wait_seconds,
            "prompt_sha256": next(iter(manifests.values()))["fingerprint"]["prompt_sha256"],
            "cost_source": (
                "LiteLLM list price for the reported token counts (bundled price map, "
                "LITELLM_LOCAL_MODEL_COST_MAP=True); not a provider invoice"
            ),
        },
        "models": [{"run_id": run.run_id} for run in runs],
        "records": [],
    }
    comparison = _fill_from_runs(out_dir, comparison, price_lookup)
    _write(out_dir, comparison)
    return CompareOutcome(out_dir, comparison, tuple(runs))


def rebuild(out_dir: Path, *, price_lookup: PriceLookup | None = None) -> dict[str, Any]:
    """Recompute comparison.json and comparison.md from the run folders already in `out_dir`.

    No provider is called: the inputs and configuration blocks are kept, every per-model and
    per-record figure is read again from the runs' manifest.json and results.jsonl.
    """
    try:
        comparison = json.loads((out_dir / COMPARISON_JSON).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CompareError(f"no {COMPARISON_JSON} in {out_dir}") from None
    except json.JSONDecodeError:
        raise CompareError(f"{COMPARISON_JSON} in {out_dir} is not valid JSON") from None
    comparison["rebuilt_at"] = _iso(datetime.now(UTC))
    comparison = _fill_from_runs(out_dir, comparison, price_lookup)
    _write(out_dir, comparison)
    return comparison


def _fill_from_runs(out_dir: Path, comparison: dict[str, Any], price_lookup: PriceLookup | None) -> dict[str, Any]:
    record_ids: list[str] = comparison["inputs"]["record_ids"]
    sources: dict[str, str] = comparison["inputs"].get("sources") or {}
    run_ids = [m["run_id"] for m in comparison["models"]]
    run_dirs = {run_id: out_dir / run_id for run_id in run_ids}
    for run_id, run_dir in run_dirs.items():
        if not (run_dir / MANIFEST).is_file():
            raise CompareError(f"run folder {run_id} has no {MANIFEST} in {out_dir}")
    manifests = {r: json.loads((d / MANIFEST).read_text(encoding="utf-8")) for r, d in run_dirs.items()}
    lines = {r: _all_results(d / RESULTS) for r, d in run_dirs.items()}
    comparison["models"] = [
        _model_block(run_id, manifests[run_id], lines[run_id], record_ids, price_lookup) for run_id in run_ids
    ]
    comparison["records"] = [
        _record_row(record_id, sources.get(record_id, "unknown"), run_ids, lines) for record_id in record_ids
    ]
    return comparison


def _write(out_dir: Path, comparison: dict[str, Any]) -> None:
    _write_json(out_dir / COMPARISON_JSON, comparison)
    (out_dir / COMPARISON_MD).write_text(render_markdown(comparison), encoding="utf-8", newline="\n")
    logger.info("comparison written to %s", out_dir)


def _run_model(settings, model, subset_path, out_dir, options, agent_factory, sleep, now) -> BatchOutcome:
    agent = agent_factory(with_model(settings, model))
    if agent.settings.llm.model != model:
        raise CompareError(f"agent for {model} is configured for {agent.settings.llm.model}")
    batch_options = BatchOptions(
        delay_seconds=options.delay_seconds,
        max_consecutive_provider_errors=options.max_consecutive_provider_errors,
    )
    logger.info("comparison: %s over %s", model, subset_path.name)
    outcome = run_batch(agent, runs_dir=out_dir, records_path=subset_path, options=batch_options, sleep=sleep, now=now)
    for _ in range(options.retry_passes):
        if outcome.summary["failure_kinds"].get("provider_error", 0) == 0 and outcome.summary["not_processed"] == 0:
            break
        logger.info("comparison: %s had provider errors; retrying after %.0f s", model, options.retry_wait_seconds)
        sleep(options.retry_wait_seconds)
        try:
            outcome = run_batch(
                agent,
                runs_dir=out_dir,
                records_path=subset_path,
                options=BatchOptions(
                    delay_seconds=options.delay_seconds,
                    max_consecutive_provider_errors=options.max_consecutive_provider_errors,
                    retry_failed=True,
                ),
                resume_run_id=outcome.run_id,
                sleep=sleep,
                now=now,
            )
        except BatchError as exc:  # the retry pass must never lose the first pass
            logger.warning("comparison: retry pass for %s refused: %s", model, exc)
            break
    return outcome


# --- reading the runs ---------------------------------------------------------------------


def _all_results(path: Path) -> list[IntakeResult]:
    """Every valid result line in file order: the first pass and every retry (unreadable lines are skipped)."""
    out: list[IntakeResult] = []
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else []:
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            payload.pop("processed_at", None)
            out.append(IntakeResult.model_validate(payload))
        except (json.JSONDecodeError, ValidationError, AttributeError):
            continue
    return out


def _latest(lines: list[IntakeResult]) -> dict[str, IntakeResult]:
    """Latest result per record id (the same rule as the batch runner)."""
    return {r.record_id: r for r in lines}


def _first(lines: list[IntakeResult]) -> dict[str, IntakeResult]:
    first: dict[str, IntakeResult] = {}
    for r in lines:
        first.setdefault(r.record_id, r)
    return first


def _is_provider_failure(result: IntakeResult) -> bool:
    return result.status is ResultStatus.FAILED and _failure_kind(result) == "provider_error"


def _sources(subset: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in subset.decode("utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            source = record.get("source")
            out[str(record["record_id"]).strip()] = source if isinstance(source, str) else "unknown"
    return out


def _model_block(
    run_id: str, manifest: dict, lines: list[IntakeResult], ids: list[str], price_lookup: PriceLookup | None
) -> dict[str, Any]:
    model = manifest["fingerprint"]["model"]
    latest, first = _latest(lines), _first(lines)
    rows = [latest.get(i) for i in ids]
    called = [r for r in rows if r is not None and r.model is not None]
    ok = [r for r in rows if r is not None and r.status is ResultStatus.OK]
    failed = [r for r in rows if r is not None and r.status is ResultStatus.FAILED]
    prompt = sum((r.usage.prompt_tokens or 0) for r in called if r.usage)
    completion = sum((r.usage.completion_tokens or 0) for r in called if r.usage)
    costs = [r.usage.cost_usd if r.usage else None for r in called]
    known = [c for c in costs if c is not None]
    ok_known = [r.usage.cost_usd for r in ok if r.usage and r.usage.cost_usd is not None]
    latency_ok = [r.usage.latency_seconds for r in ok if r.usage and r.usage.latency_seconds is not None]
    latency_all = [r.usage.latency_seconds for r in called if r.usage and r.usage.latency_seconds is not None]
    mean_known = round(sum(ok_known) / len(ok_known), 8) if ok_known else None
    # the first pass and the retries, read from every line of results.jsonl
    first_rows = [first.get(i) for i in ids]
    first_failed = [r for r in first_rows if r is not None and r.status is ResultStatus.FAILED]
    resent = [r.record_id for r in first_failed if _is_provider_failure(r)]
    all_calls = [r for r in lines if r.model is not None]
    sessions = manifest.get("sessions", [])
    first_calls = [r for r in first_rows if r is not None and r.model is not None]
    retry_calls = [r for r in all_calls if first.get(r.record_id) is not r]
    end_to_end: dict[str, float] = {}
    for r in all_calls:
        if r.usage and r.usage.latency_seconds is not None:
            end_to_end[r.record_id] = end_to_end.get(r.record_id, 0.0) + r.usage.latency_seconds
    served = Counter(m for r in all_calls if r.usage for m in r.usage.served_models)
    fingerprints = Counter(f for r in all_calls if r.usage for f in r.usage.system_fingerprints)
    return {
        "model": model,
        "provider": model.split("/", 1)[0],
        "run_id": run_id,
        "status": manifest.get("status"),
        "sessions": len(sessions),
        "records": len(ids),
        "ok": len(ok),
        "failed": len(failed),
        "not_processed": len(ids) - len(ok) - len(failed),
        "failure_kinds": dict(sorted(Counter(_failure_kind(r) for r in failed).items())),
        "failed_record_ids": [r.record_id for r in failed],
        "first_pass": {
            "ok": sum(1 for r in first_rows if r is not None and r.status is ResultStatus.OK),
            "failed": len(first_failed),
            "failure_kinds": dict(sorted(Counter(_failure_kind(r) for r in first_failed).items())),
            "failed_record_ids": [r.record_id for r in first_failed],
            "errors": sorted({_public_error(r.errors) for r in first_failed}),
        },
        "retry_passes": {
            "sessions": max(len(sessions) - 1, 0),
            "records_resent": resent,
            "recovered": [i for i in resent if latest[i].status is ResultStatus.OK],
            "still_failed": [i for i in resent if latest[i].status is ResultStatus.FAILED],
        },
        "attempts": dict(sorted(Counter(str(r.attempts) for r in called).items())),
        "llm_calls_recorded": len(called),
        "llm_calls_including_retries": len(all_calls),
        "provider_errors_total": sum(1 for r in all_calls if _is_provider_failure(r)),
        "tokens": {
            "prompt_total": prompt,
            "completion_total": completion,
            "prompt_mean_per_call": round(prompt / len(called), 1) if called else None,
            "completion_mean_per_call": round(completion / len(called), 1) if called else None,
            "note": "totals over the latest result of every record; a provider error reports no tokens",
        },
        "latency_seconds": {
            "first_attempt_all": _stats(_latencies(first_calls)),
            "first_attempt_ok": _stats(_latencies([r for r in first_calls if r.status is ResultStatus.OK])),
            "first_attempt_failed": _stats(_latencies([r for r in first_calls if r.status is ResultStatus.FAILED])),
            "retry_calls": _stats(_latencies(retry_calls)),
            "every_call_made": _stats(_latencies(all_calls)),
            "end_to_end_per_record": _stats(list(end_to_end.values())),
            "ok_records": _stats(latency_ok),
            "all_llm_calls": _stats(latency_all),
            "note": (
                "every figure is wall-clock time of one structured call, repair attempts inside it summed; the pacing "
                "delay and the retry wait are excluded. first_attempt_* cover the first pass only (failures included); "
                "retry_calls the re-sent calls; every_call_made both; end_to_end_per_record sums every call a record "
                "needed; ok_records and all_llm_calls use the latest result per record (a retried record counts its "
                "retry only), as the side-by-side table did before 2026-12-10"
            ),
        },
        "cost_usd": {
            "known_total": round(sum(known), 8) if known else None,
            "calls_with_unknown_cost": len(costs) - len(known),
            "records_with_unknown_cost": [r.record_id for r in called if not r.usage or r.usage.cost_usd is None],
            "complete": bool(costs) and len(known) == len(costs),
            "ok_records_with_known_cost": len(ok_known),
            "mean_per_ok_record_with_known_cost": mean_known,
            "extrapolated_200_records": round(mean_known * 200, 6) if mean_known is not None else None,
            "note": (
                "known_total is the plain sum of the stored cost_usd of the records whose cost is known; a record is "
                "unknown (null) when any attempt of its call returned no token counts, and no part of such a record, "
                "not even a priced attempt, is estimated or added. mean_per_ok_record_with_known_cost divides "
                "known_total's OK share by ok_records_with_known_cost; the extrapolation multiplies that mean by 200 "
                "and is a list-price estimate"
            ),
        },
        "served_models": {
            "from_responses": dict(sorted(served.items())),
            "system_fingerprints": dict(sorted(fingerprints.items())),
            "note": (
                "model identifiers the provider put in its replies (response.model / system_fingerprint), counted "
                "per received reply; empty when the run predates their capture (before 2026-12-10) or the provider "
                "sent none. Never inferred from the configured name"
            ),
        },
        "price_per_million_tokens_usd": _prices(model, price_lookup),
    }


def _latencies(results: list[IntakeResult]) -> list[float]:
    return [r.usage.latency_seconds for r in results if r.usage and r.usage.latency_seconds is not None]


def _record_row(
    record_id: str, source: str, run_ids: Sequence[str], lines: dict[str, list[IntakeResult]]
) -> dict[str, Any]:
    row: dict[str, Any] = {"record_id": record_id, "source": source, "by_model": {}}
    for run_id in run_ids:
        latest, first = _latest(lines[run_id]), _first(lines[run_id])
        result = latest.get(record_id)
        if result is None:
            row["by_model"][run_id] = {"status": "not_processed"}
            continue
        usage = result.usage
        failed = result.status is ResultStatus.FAILED
        first_result = first[record_id]
        row["by_model"][run_id] = {
            "model": result.model,
            "status": result.status.value,
            "attempts": result.attempts,
            "prompt_tokens": usage.prompt_tokens if usage else None,
            "completion_tokens": usage.completion_tokens if usage else None,
            "latency_seconds": round(usage.latency_seconds, 3) if usage and usage.latency_seconds is not None else None,
            "cost_usd": round(usage.cost_usd, 8) if usage and usage.cost_usd is not None else None,
            "failure_kind": _failure_kind(result) if failed else None,
            "error": _public_error(result.errors) if failed else None,
            "resent_after_provider_error": first_result is not result and _is_provider_failure(first_result),
            "first_pass_error": _public_error(first_result.errors) if first_result.status is ResultStatus.FAILED else None,
            "quality_flags": sorted({f.code.value for f in result.event.checks.quality_flags}) if result.event else None,
        }
    return row


def _public_error(errors: Sequence[str]) -> str:
    text = "; ".join(errors)
    text = _ORG_ID.sub("org_[REDACTED]", text)
    text = _REQUEST_ID.sub("req_[REDACTED]", text)
    return text[:200]


def _prices(model: str, price_lookup: PriceLookup | None) -> dict[str, Any]:
    if price_lookup is None:
        return {"input": None, "output": None, "source": "not looked up"}
    try:
        entry = price_lookup(model) or {}
    except Exception as exc:  # the price map must never break the comparison
        return {"input": None, "output": None, "source": f"lookup failed: {type(exc).__name__}"}
    per_token_in, per_token_out = entry.get("input_cost_per_token"), entry.get("output_cost_per_token")
    return {
        "input": round(per_token_in * 1_000_000, 4) if per_token_in is not None else None,
        "output": round(per_token_out * 1_000_000, 4) if per_token_out is not None else None,
        "source": entry.get("source", "LiteLLM bundled price map"),
    }


def _stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"n": 0, "mean": None, "median": None, "p95": None, "min": None, "max": None}
    p95 = statistics.quantiles(values, n=20, method="inclusive")[-1] if len(values) > 1 else values[0]
    return {
        "n": len(values),
        "mean": round(statistics.fmean(values), 3),
        "median": round(statistics.median(values), 3),
        "p95": round(p95, 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }


# --- markdown -----------------------------------------------------------------------------


def render_markdown(c: dict[str, Any]) -> str:
    models = c["models"]
    inp, cfg = c["inputs"], c["configuration"]
    head = "| | " + " | ".join(f"`{m['model']}`" for m in models) + " |\n|---|" + "---|" * len(models) + "\n"

    def row(label: str, cell: Callable[[dict[str, Any]], Any]) -> str:
        return f"| {label} | " + " | ".join(_cell(cell(m)) for m in models) + " |\n"

    def cost_total(m: dict[str, Any]) -> str:
        text = _usd(m["cost_usd"]["known_total"])
        if not m["cost_usd"]["complete"]:
            text += f" ({m['cost_usd']['calls_with_unknown_cost']} call(s) with unknown cost)"
        return text

    def cost_mean(m: dict[str, Any]) -> str:
        cu = m["cost_usd"]
        text = _usd(cu["mean_per_ok_record_with_known_cost"])
        if cu["ok_records_with_known_cost"] < m["ok"]:
            text += f" (over {cu['ok_records_with_known_cost']} of {m['ok']} OK records)"
        return text

    def first_pass(m: dict[str, Any]) -> str:
        fp = m["first_pass"]
        if not fp["failed"]:
            return f"{fp['ok']} OK, 0 failed"
        return f"{fp['ok']} OK, {fp['failed']} failed ({fp['failure_kinds']}: {', '.join(fp['failed_record_ids'])})"

    def retries(m: dict[str, Any]) -> str:
        rp = m["retry_passes"]
        if not rp["records_resent"]:
            return "none needed" if not rp["sessions"] else f"{rp['sessions']} pass(es), nothing to re-send"
        return f"{rp['sessions']} pass(es): {len(rp['records_resent'])} re-sent, {len(rp['recovered'])} recovered, {len(rp['still_failed'])} still failed"

    def prices(m: dict[str, Any]) -> str:
        p = m["price_per_million_tokens_usd"]
        return f"{p['input']} / {p['output']}"

    lines = [
        "# Intake provider comparison (M1.A2)\n\n",
        f"Created {c['created_at']}, finished {c['finished_at']}. ",
        f"{inp['count']} records, the first {inp['count']} of `{inp['records_path']}` in file order ",
        f"(file sha256 `{inp['records_sha256'][:12]}…`, subset sha256 `{inp['subset_sha256'][:12]}…`), by source: ",
        ", ".join(f"{k} {v}" for k, v in inp["by_source"].items()) + ". ",
        "Same inputs for every model: **" + ("yes" if inp["same_inputs_for_every_model"] else "NO") + "**.\n\n",
        "## Side by side\n\n",
        head,
        row("Run", lambda m: f"`{m['run_id']}`"),
        row("Status / sessions", lambda m: f"{m['status']} / {m['sessions']}"),
        row("Final: OK / failed / not processed", lambda m: f"**{m['ok']}** / {m['failed']} / {m['not_processed']}"),
        row("Final failure kinds", lambda m: m["failure_kinds"] or "none"),
        row("First pass", first_pass),
        row("Retry passes (provider errors only)", retries),
        row("LLM calls made, retries included (provider errors)", lambda m: f"{m['llm_calls_including_retries']} ({m['provider_errors_total']})"),
        row("Attempts per record (first try / with repair)", lambda m: m["attempts"]),
        row("Prompt tokens, total (mean per call)", lambda m: f"{m['tokens']['prompt_total']:,} ({m['tokens']['prompt_mean_per_call']})"),
        row("Completion tokens, total (mean per call)", lambda m: f"{m['tokens']['completion_total']:,} ({m['tokens']['completion_mean_per_call']})"),
        row("Latency, first attempt, failures included: mean / median / p95 / max (s)", lambda m: _lat(m["latency_seconds"]["first_attempt_all"])),
        row("Latency, first attempt, OK only (s)", lambda m: _lat(m["latency_seconds"]["first_attempt_ok"])),
        row("Latency, first attempt, failed only (s)", lambda m: _lat(m["latency_seconds"]["first_attempt_failed"])),
        row("Latency, retry calls (s)", lambda m: _lat(m["latency_seconds"]["retry_calls"])),
        row("Latency, every call made (s)", lambda m: _lat(m["latency_seconds"]["every_call_made"])),
        row("Latency, end to end per record, all its calls summed (s)", lambda m: _lat(m["latency_seconds"]["end_to_end_per_record"])),
        row("Latency, latest result per OK record (s)", lambda m: _lat(m["latency_seconds"]["ok_records"])),
        row("Cost, known total (USD)", cost_total),
        row("Records with unknown cost (stored as null, nothing estimated)", lambda m: ", ".join(m["cost_usd"]["records_with_unknown_cost"]) or "none"),
        row("Cost per OK record with known cost (USD)", cost_mean),
        row("Extrapolated to 200 records (USD, list price)", lambda m: _usd(m["cost_usd"]["extrapolated_200_records"])),
        row("List price per million tokens, in / out (USD)", prices),
        row("Served model id from the responses (count of replies)", lambda m: m["served_models"]["from_responses"] or "not recorded in this run"),
        row("System fingerprint from the responses (count of replies)", lambda m: m["served_models"]["system_fingerprints"] or "none reported or not recorded"),
        "\n## Methodology\n\n",
        "- One ordinary intake run per model (`run_batch`, the M1 batch runner), in this folder, over one subset file ",
        "holding the selected records byte for byte. Each run records the subset's sha256 in its manifest.\n",
        "- Every call goes through `complete_structured()` (LiteLLM): the same prompt (sha256 `",
        cfg["prompt_sha256"][:12], "…`), JSON mode, Pydantic validation of every reply and at most ",
        f"{cfg['max_repair_attempts']} repair attempts, temperature {cfg['temperature']}, timeout {cfg['request_timeout_seconds']} s.\n",
        f"- Calls are sequential with {cfg['delay_seconds_between_calls']} s between them, the same for every model. ",
        f"A run stops after {cfg['max_consecutive_provider_errors']} consecutive provider errors; up to ",
        f"{cfg['retry_passes_for_provider_errors']} retry pass(es) after {cfg['retry_wait_seconds']} s re-send only the records that ",
        "failed with a provider error (the manifest lists every session).\n",
        "- Latency is the wall-clock time of one structured call including any repair attempt inside it; the pacing delay ",
        "and the retry wait are excluded. The first-attempt rows cover the first pass with its failures; the retry row the ",
        "re-sent calls; the end-to-end row sums every call a record needed; the latest-result row counts a retried record ",
        "by its retry only.\n",
        "- Cost per record is the stored `cost_usd` of that record. A record whose call had an attempt without token counts ",
        "(for example a reply rejected by the provider's JSON mode) is stored as null and listed as unknown; nothing is ",
        "estimated for it and the known total excludes it entirely, priced attempts included. The per-record mean divides ",
        "the known total over the OK records that have a known cost.\n",
        "- Served model identifiers come only from the providers' replies (`response.model`, `system_fingerprint`); ",
        "runs made before their capture show them as not recorded.\n",
        "- Tokens are the counts the provider reports in the response (`usage.prompt_tokens`, `usage.completion_tokens`); ",
        "reasoning tokens, where a model produces them, are inside the completion count.\n",
        f"- Cost: {cfg['cost_source']}. A call without reported token counts has an unknown cost and is counted as such.\n",
        "- Raw records are never copied into this folder; `results.jsonl` holds every result line in order, the first ",
        "pass and every retry, with the extracted events and the error texts. The table counts the latest result per record.\n",
        "\n## Per record\n\n",
        _record_table(c),
        "\n## Limitations\n\n",
        "- Cost is a list-price computation, not a bill; free tiers may bill nothing. Provider prices change; the rates used are recorded above.\n",
        f"- One pass of {inp['count']} records measures latency on one day from one network; p95 over this many calls is indicative only.\n",
        "- Output quality is not scored here (that is the M1 reference-label review); only validation outcome, flags and cost/latency are compared.\n",
    ]
    return "".join(lines)


def _record_table(c: dict[str, Any]) -> str:
    models = c["models"]
    header = "| record | source | " + " | ".join(
        f"{m['provider']}: status (attempts) · tokens in/out · s · USD" for m in models
    ) + " |\n"
    header += "|---|---|" + "---|" * len(models) + "\n"
    rows = []
    for r in c["records"]:
        cells = []
        for m in models:
            b = r["by_model"].get(m["run_id"], {"status": "not_processed"})
            if b["status"] == "not_processed":
                cells.append("not processed")
                continue
            cells.append(
                f"{b['status']} ({b['attempts']}) · {b['prompt_tokens']}/{b['completion_tokens']} · "
                f"{b['latency_seconds']} · {_usd(b['cost_usd'])}"
                + (f" · {b['failure_kind']}" if b["failure_kind"] else "")
                + (" · re-sent after a provider error" if b.get("resent_after_provider_error") else "")
            )
        rows.append(f"| {r['record_id']} | {r['source']} | " + " | ".join(cells) + " |\n")
    return header + "".join(rows)


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|")


def _lat(s: dict[str, Any], short: bool = False) -> str:
    if not s["n"]:
        return "n/a"
    if short:
        return f"{s['mean']} / {s['p95']} (n={s['n']})"
    return f"{s['mean']} / {s['median']} / {s['p95']} / {s['max']} (n={s['n']})"


def _usd(value: float | None) -> str:
    return "unknown" if value is None else f"{value:.6f}"


# --- helpers ------------------------------------------------------------------------------


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _display(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
