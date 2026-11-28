"""Batch runner for the Log Intake agent: every record in records.jsonl -> one IntakeResult line.

Layout of one run (evaluation/reports/ is git-ignored):
    <runs_dir>/<run_id>/manifest.json   configuration fingerprint, provenance, sessions
    <runs_dir>/<run_id>/results.jsonl   one IntakeResult per line, appended and flushed per record
    <runs_dir>/<run_id>/summary.json    counts, failure kinds, usage and flag statistics

Ground truth: each raw record goes only to IntakeAgent.process(), whose parse_intake() strips the
answer key. Raw records are never written to the run folder.

Resume: an existing run skips every record_id already in results.jsonl, so completed records never
cost a second API call. retry_failed re-processes only records whose latest result was a provider
error. A resume is refused if the data, prompt, model or intake rules changed. Records are
processed sequentially with a delay between LLM calls, and the run stops after a configurable
number of consecutive provider errors (quota, outage, bad key).
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import os
import platform
import re
import statistics
import subprocess
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from capstone.agents.intake_agent import IntakeAgent
from capstone.schemas.intake import IntakeResult, ResultStatus

logger = logging.getLogger(__name__)

RUNS_DIR = Path("evaluation") / "reports" / "intake_runs"
DEFAULT_DELAY_SECONDS = 4.0
DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS = 5
PROVIDER_ERROR = ": provider error: "  # the client's wording for provider/network/auth failures

RUN_ID_PATTERN = re.compile(r"^\d{8}T\d{6}Z_[A-Za-z0-9.-]+$")  # format produced by _new_run_id()

MANIFEST = "manifest.json"
RESULTS = "results.jsonl"
SUMMARY = "summary.json"


class BatchError(RuntimeError):
    """The batch cannot start or resume safely."""


class RunStatus:
    RUNNING = "running"
    COMPLETED = "completed"
    LIMIT_REACHED = "limit_reached"
    STOPPED_ON_PROVIDER_ERRORS = "stopped_on_provider_errors"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True)
class BatchOptions:
    limit: int | None = None
    delay_seconds: float = DEFAULT_DELAY_SECONDS
    max_consecutive_provider_errors: int = DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS
    retry_failed: bool = False

    def __post_init__(self) -> None:
        if self.limit is not None and self.limit < 1:
            raise ValueError("limit must be at least 1")
        if self.delay_seconds < 0:
            raise ValueError("delay_seconds must not be negative")
        if self.max_consecutive_provider_errors < 1:
            raise ValueError("max_consecutive_provider_errors must be at least 1")


@dataclass(frozen=True)
class BatchOutcome:
    run_id: str
    run_dir: Path
    status: str
    processed: int
    skipped: int
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _Record:
    key: str
    line: int
    raw: Any  # parsed JSON value, or None when the line is not valid JSON
    source: str


def run_batch(
    agent: IntakeAgent,
    *,
    runs_dir: Path,
    records_path: Path | None = None,
    options: BatchOptions | None = None,
    resume_run_id: str | None = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> BatchOutcome:
    """Process every record not yet in the run's results. Never raises for single-record failures."""
    options = options or BatchOptions()
    records_path = records_path or agent.settings.intake.records_path
    data = _read_source(records_path)
    records = _parse_records(data)
    fingerprint = _fingerprint(agent, data)

    if resume_run_id is None:
        run_id = _new_run_id(agent.settings.llm.model, now())
        run_dir = runs_dir / run_id
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            raise BatchError(f"run folder already exists: {run_dir}") from None
        manifest = _new_manifest(run_id, agent, records_path, data, fingerprint, now())
    else:
        run_id = resume_run_id
        run_dir = _resume_dir(runs_dir, run_id)
        manifest = _load_manifest(run_dir)
        _check_fingerprint(manifest["fingerprint"], fingerprint)

    results_path = run_dir / RESULTS
    latest = _latest_results(results_path)
    done = {k for k, r in latest.items() if not (options.retry_failed and _is_provider_failure(r))}
    pending = [r for r in records if r.key not in done]
    skipped = len(records) - len(pending)

    session = {
        "started_at": _iso(now()),
        "finished_at": None,
        "status": RunStatus.RUNNING,
        "options": {
            "limit": options.limit,
            "delay_seconds": options.delay_seconds,
            "max_consecutive_provider_errors": options.max_consecutive_provider_errors,
            "retry_failed": options.retry_failed,
        },
        "processed": 0,
        "skipped_existing": skipped,
    }
    manifest["status"] = RunStatus.RUNNING
    manifest["sessions"].append(session)
    _write_json(run_dir / MANIFEST, manifest)
    logger.info("batch %s: %d records, %d already done, %d pending", run_id, len(records), skipped, len(pending))

    status = RunStatus.COMPLETED
    processed = 0
    consecutive_provider_errors = 0
    previous_called_llm = False
    _end_with_newline(results_path)  # a line cut off by a crash must not swallow the next result
    try:
        with results_path.open("a", encoding="utf-8") as out:
            for record in pending:
                if options.limit is not None and processed >= options.limit:
                    status = RunStatus.LIMIT_REACHED
                    break
                if previous_called_llm and options.delay_seconds > 0:
                    sleep(options.delay_seconds)
                result = _process(agent, record)
                _append(out, result, now())
                processed += 1
                previous_called_llm = result.model is not None
                consecutive_provider_errors = consecutive_provider_errors + 1 if _is_provider_failure(result) else 0
                if consecutive_provider_errors >= options.max_consecutive_provider_errors:
                    status = RunStatus.STOPPED_ON_PROVIDER_ERRORS
                    logger.warning("batch %s: stopped after %d consecutive provider errors", run_id, consecutive_provider_errors)
                    break
    except KeyboardInterrupt:
        status = RunStatus.INTERRUPTED
        logger.warning("batch %s: interrupted; resume with run id %s", run_id, run_id)

    latest = _latest_results(results_path)
    summary = _summary(records, latest)
    _write_json(run_dir / SUMMARY, summary)

    unchanged = _sha256(_read_source(records_path)) == fingerprint["records_sha256"]
    if not unchanged:
        logger.error("batch %s: %s changed during the run", run_id, records_path)
    session.update(finished_at=_iso(now()), status=status, processed=processed)
    manifest.update(status=status, updated_at=_iso(now()), records_unchanged=unchanged, results_in_file=len(latest))
    _write_json(run_dir / MANIFEST, manifest)
    logger.info("batch %s: %s, processed %d, ok %d, failed %d", run_id, status, processed, summary["ok"], summary["failed"])
    return BatchOutcome(run_id, run_dir, status, processed, skipped, summary)


# --- records ------------------------------------------------------------------------------


def _read_source(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise BatchError(f"records file not found: {path}") from None


def _parse_records(data: bytes) -> list[_Record]:
    records: list[_Record] = []
    seen: set[str] = set()
    for number, line in enumerate(data.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            raw = None
        record_id = raw.get("record_id") if isinstance(raw, dict) else None
        key = record_id.strip() if isinstance(record_id, str) and record_id.strip() else f"<line {number}>"
        if key in seen:
            raise BatchError(f"duplicate record_id {key} (line {number}); fix the input before running")
        seen.add(key)
        source = raw.get("source") if isinstance(raw, dict) and isinstance(raw.get("source"), str) else "unknown"
        records.append(_Record(key=key, line=number, raw=raw, source=source))
    return records


def _process(agent: IntakeAgent, record: _Record) -> IntakeResult:
    if record.raw is None:
        return IntakeResult.failed(record.key, [f"input: line {record.line} is not valid JSON"])
    try:
        result = agent.process(record.raw)
    except Exception as exc:  # a bug must not stop the batch; the record is reported as failed
        logger.exception("batch: unexpected error on %s", record.key)
        return IntakeResult.failed(record.key, [f"internal error: {type(exc).__name__}"])
    if result.record_id != record.key:  # e.g. non-string ids reported as <unknown>
        result = result.model_copy(update={"record_id": record.key})
    return result


# --- results file -------------------------------------------------------------------------


def _append(out, result: IntakeResult, processed_at: datetime) -> None:
    line = {**result.model_dump(mode="json"), "processed_at": _iso(processed_at)}
    out.write(json.dumps(line, ensure_ascii=False) + "\n")
    out.flush()
    os.fsync(out.fileno())


def _end_with_newline(path: Path) -> None:
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb+") as fh:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                fh.write(b"\n")


def _latest_results(path: Path) -> dict[str, IntakeResult]:
    """Latest valid result per record_id. Unreadable lines (e.g. cut off by a crash) are skipped."""
    latest: dict[str, IntakeResult] = {}
    if not path.exists():
        return latest
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            payload.pop("processed_at", None)
            result = IntakeResult.model_validate(payload)
        except (json.JSONDecodeError, ValidationError, AttributeError):
            logger.warning("results line %d is unreadable and is ignored", number)
            continue
        latest[result.record_id] = result
    return latest


def _is_provider_failure(result: IntakeResult) -> bool:
    return result.status is ResultStatus.FAILED and any(PROVIDER_ERROR in e for e in result.errors)


# --- manifest -----------------------------------------------------------------------------


def _fingerprint(agent: IntakeAgent, data: bytes) -> dict[str, Any]:
    """Everything that must match for results to belong to the same run. No secrets, no paths."""
    config = agent.rules.config
    prompt = f"{agent.prompt.system}\n\n{agent.prompt.user}".encode()
    return {
        "records_sha256": _sha256(data),
        "prompt_sha256": _sha256(prompt),
        "model": agent.settings.llm.model,
        "temperature": agent.settings.llm.temperature,
        "max_repair_attempts": agent.settings.llm.max_repair_attempts,
        "intake_rules": {
            "reference_date": config.reference_date.isoformat(),
            "max_raw_text_chars": config.max_raw_text_chars,
            "assessment_enabled": config.assessment_enabled,
            "sensor_error_codes": list(config.sensor_error_codes),
            "plausibility": config.plausibility.model_dump(),
            "text_reading_tolerance": config.text_reading_tolerance,
            "pressure_classes": sorted(c.value for c in agent.rules.pressure_classes),
        },
    }


def _new_manifest(
    run_id: str, agent: IntakeAgent, records_path: Path, data: bytes, fingerprint: dict, started: datetime
) -> dict[str, Any]:
    root = agent.settings.project_root
    return {
        "run_id": run_id,
        "status": RunStatus.RUNNING,
        "created_at": _iso(started),
        "updated_at": _iso(started),
        "records_path": _display_path(records_path, root),
        "record_lines": len([line for line in data.decode("utf-8").splitlines() if line.strip()]),
        "fingerprint": fingerprint,
        "llm_request_timeout_seconds": agent.settings.llm.request_timeout_seconds,
        "use_system_truststore": agent.settings.use_system_truststore,
        "git": _git_info(root),
        "versions": _versions(),
        "sessions": [],
    }


def _resume_dir(runs_dir: Path, run_id: str) -> Path:
    """Only generated run ids, and only folders directly inside runs_dir."""
    if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
        raise BatchError(f"invalid run id {run_id!r}; expected a generated id such as 20261030T190001Z_model-name")
    run_dir = (runs_dir / run_id).resolve()
    if run_dir.parent != runs_dir.resolve():
        raise BatchError(f"run id {run_id!r} does not point inside {runs_dir}")
    return run_dir


def _load_manifest(run_dir: Path) -> dict[str, Any]:
    try:
        return json.loads((run_dir / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BatchError(f"no run to resume at {run_dir}") from None
    except json.JSONDecodeError:
        raise BatchError(f"manifest is not valid JSON: {run_dir / MANIFEST}") from None


def _check_fingerprint(saved: dict[str, Any], current: dict[str, Any]) -> None:
    changed = sorted(k for k in set(saved) | set(current) if saved.get(k) != current.get(k))
    if changed:
        raise BatchError(f"cannot resume: {', '.join(changed)} changed since the run started; start a new run")


def _git_info(root: Path) -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            out = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip()

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain")
    return {"commit": commit, "dirty": None if status is None else bool(status)}


def _versions() -> dict[str, str | None]:
    def version(name: str) -> str | None:
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            return None

    return {"python": platform.python_version(), "litellm": version("litellm"), "pydantic": version("pydantic")}


# --- summary ------------------------------------------------------------------------------


def _failure_kind(result: IntakeResult) -> str:
    errors = " ".join(result.errors)
    if PROVIDER_ERROR in errors:
        return "provider_error"
    if errors.startswith("internal error"):
        return "internal_error"
    if errors.startswith("input:"):
        return "input_rejected"
    if errors.startswith("event:"):
        return "event_invalid"
    return "invalid_llm_output"


def _summary(records: list[_Record], latest: dict[str, IntakeResult]) -> dict[str, Any]:
    by_source: dict[str, Counter] = {}
    failure_kinds: Counter = Counter()
    attempts: Counter = Counter()
    check_flags: Counter = Counter()
    reconciliation_flags: Counter = Counter()
    latencies: list[float] = []
    prompt_tokens = completion_tokens = 0
    costs: list[float | None] = []
    failed_ids: list[str] = []

    for record in records:
        result = latest.get(record.key)
        counts = by_source.setdefault(record.source, Counter())
        if result is None:
            counts["not_processed"] += 1
            continue
        counts[result.status.value] += 1
        if result.status is ResultStatus.FAILED:
            failure_kinds[_failure_kind(result)] += 1
            failed_ids.append(record.key)
        if result.model is not None:
            attempts[str(result.attempts)] += 1
        if result.usage is not None:
            prompt_tokens += result.usage.prompt_tokens or 0
            completion_tokens += result.usage.completion_tokens or 0
            if result.usage.latency_seconds is not None:
                latencies.append(result.usage.latency_seconds)
            costs.append(result.usage.cost_usd)
        if result.event is not None:
            check_flags.update(f.code.value for f in result.event.checks.quality_flags)
            reconciliation_flags.update(f.code.value for f in result.event.reconciliation_flags)

    ok = sum(c["ok"] for c in by_source.values())
    failed = sum(c["failed"] for c in by_source.values())
    return {
        "records": len(records),
        "ok": ok,
        "failed": failed,
        "not_processed": len(records) - ok - failed,
        "by_source": {source: dict(sorted(c.items())) for source, c in sorted(by_source.items())},
        "failure_kinds": dict(sorted(failure_kinds.items())),
        "failed_record_ids": failed_ids,
        "attempts": dict(sorted(attempts.items())),
        "usage": {
            "llm_calls_recorded": len(costs),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "known_cost_usd": round(sum(c for c in costs if c is not None), 8) if costs else None,
            "results_with_unknown_cost": sum(c is None for c in costs),
            "cost_complete": bool(costs) and all(c is not None for c in costs),
            "latency_seconds": _latency_stats(latencies),
        },
        "quality_flags": {
            "checks": dict(sorted(check_flags.items())),
            "reconciliation": dict(sorted(reconciliation_flags.items())),
        },
    }


def _latency_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"mean": None, "median": None, "p95": None, "max": None}
    p95 = statistics.quantiles(values, n=20, method="inclusive")[-1] if len(values) > 1 else values[0]
    return {
        "mean": round(statistics.fmean(values), 3),
        "median": round(statistics.median(values), 3),
        "p95": round(p95, 3),
        "max": round(max(values), 3),
    }


# --- helpers ------------------------------------------------------------------------------


def _new_run_id(model: str, started: datetime) -> str:
    slug = re.sub(r"[^A-Za-z0-9.-]+", "-", model.split("/", 1)[-1]).strip("-")
    return f"{started.astimezone(UTC):%Y%m%dT%H%M%SZ}_{slug}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
