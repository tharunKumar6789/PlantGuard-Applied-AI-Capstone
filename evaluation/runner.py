"""Evaluate a finished intake run offline: stored results vs the answer key and the references.

No LLM is called and nothing is re-processed. The runner
1. reads the run's manifest and checks that records.jsonl still has the hash the run used,
2. rebuilds the run's intake rules (including pressure applicability) from the manifest,
3. splits every record with parse_intake(), keeping labels in memory only,
4. reads the latest stored result per record and refuses an incomplete run,
5. scores missing fields, text readings and contradictions, for all records and without the
   records the prompt was tuned on, and
6. writes evaluation.json and evaluation.md, byte-for-byte identical for identical inputs.

The reports contain answer-key values. They must never be sent to an LLM or indexed for
retrieval (README section 7).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from evaluation import intake_eval as ev
from evaluation.references import (
    ADJUDICATIONS_FILE,
    CONTRADICTIONS_FILE,
    TEXT_READINGS_FILE,
    ContradictionReference,
    MissingFieldsAdjudication,
    ReferenceFile,
    TextReadingsReference,
    load_reference,
)
from evaluation.report import render_json, render_markdown
from capstone.schemas.intake import IntakeDataError, IntakeResult, IntakeRules, parse_intake
from capstone.settings import IntakeConfig, Plausibility

FORMAT_VERSION = 1
EVAL_DIR = Path("evaluation") / "reports" / "intake_eval"
# Run folder layout written by capstone.agents.intake_batch. Not imported from there, because
# that module imports the intake agent and LLM client, which the evaluator must never load.
MANIFEST = "manifest.json"
RESULTS = "results.jsonl"
RUN_ID_PATTERN = re.compile(r"^\d{8}T\d{6}Z_[A-Za-z0-9.-]+$")
JSON_REPORT = "evaluation.json"
MARKDOWN_REPORT = "evaluation.md"

DEFAULT_TOLERANCE = 0.005
# intake-v1 -> intake-v2 was tuned on the 10-record trial, i.e. the first 10 records.
TUNING_RECORD_IDS = tuple(f"PLANTGUARD-{n:05d}" for n in range(10))
DEFAULT_DISCLOSURES = (
    "The intake prompt (intake-v1 -> intake-v2) was tuned on records PLANTGUARD-00000 to "
    "PLANTGUARD-00009; results are also reported without them.",
    "All 200 outputs of the evaluated run were inspected during development, before the "
    "human-reviewed reference files were written.",
)
WARNING = (
    "Contains answer-key values. Never send this report to an LLM or index it for retrieval."
)


class EvaluationError(RuntimeError):
    """The run cannot be evaluated safely."""


@dataclass(frozen=True)
class EvalOptions:
    tolerance: float = DEFAULT_TOLERANCE
    tuning_record_ids: tuple[str, ...] = TUNING_RECORD_IDS
    disclosures: tuple[str, ...] = field(default=DEFAULT_DISCLOSURES)

    def __post_init__(self) -> None:
        if self.tolerance < 0:
            raise ValueError("tolerance cannot be negative")


@dataclass(frozen=True)
class Evaluation:
    eval_id: str
    report: dict[str, Any]


def evaluate(
    run_dir: Path,
    *,
    base_config: IntakeConfig,
    reference_dir: Path,
    project_root: Path,
    records_path: Path | None = None,
    options: EvalOptions | None = None,
    git_info: Callable[[], dict[str, Any]] | None = None,
) -> Evaluation:
    """Score one finished run.

    The run's own intake rules come from its manifest; base_config supplies only the remaining
    settings. The manifest's relative records_path resolves from project_root.
    """
    options = options or EvalOptions()
    root = Path(project_root).resolve()
    manifest_bytes = _read(run_dir / MANIFEST, "manifest")
    manifest = json.loads(manifest_bytes)
    fingerprint = manifest.get("fingerprint") or {}
    if not {"records_sha256", "intake_rules"} <= set(fingerprint):
        raise EvaluationError(f"{run_dir / MANIFEST} has no records_sha256 / intake_rules fingerprint")

    records_path = records_path or root / manifest["records_path"]
    records_bytes = _read(records_path, "records file")
    if _sha256(records_bytes) != fingerprint["records_sha256"]:
        raise EvaluationError(
            f"{records_path.name} has changed since run {manifest.get('run_id')} (records_sha256 differs); "
            "results would not match the data"
        )
    rules = _rules_from_manifest(base_config, fingerprint["intake_rules"])
    results_bytes = _read(run_dir / RESULTS, "results file")
    latest, unreadable = _latest_results(results_bytes)
    records = _load_records(records_bytes, rules, latest)

    raw_texts = {r.record_id: r.intake.raw_text for r in records}
    text_ref = load_reference(reference_dir / TEXT_READINGS_FILE, TextReadingsReference, raw_texts)
    contra_ref = load_reference(reference_dir / CONTRADICTIONS_FILE, ContradictionReference, raw_texts)
    adjudications = load_reference(reference_dir / ADJUDICATIONS_FILE, MissingFieldsAdjudication, raw_texts)

    pressure = sorted(rules.pressure_classes)
    tuning = [rid for rid in options.tuning_record_ids if rid in raw_texts]

    def section(subset: list[ev.EvalRecord]) -> dict[str, Any]:
        return {
            "records": len(subset),
            "missing_fields": ev.score_missing_fields(subset, pressure, adjudications),
            "text_readings": ev.score_text_readings(subset, text_ref, options.tolerance),
            "contradictions": ev.score_contradictions(subset, contra_ref),
        }

    references = {
        "text_readings": _reference_info(text_ref, root),
        "contradictions": _reference_info(contra_ref, root),
        "missing_fields_adjudications": _reference_info(adjudications, root),
    }
    complete = all(
        ref is not None and set(ref.confirmed) == set(raw_texts) for ref in (text_ref, contra_ref)
    )
    inputs = {
        "records_sha256": fingerprint["records_sha256"],
        "results_sha256": _sha256(results_bytes),
        "manifest_sha256": _sha256(manifest_bytes),
        "references": {name: info and info["sha256"] for name, info in references.items()},
    }
    eval_options = {
        "tolerance": options.tolerance,
        "tuning_record_ids": tuning,
        "pressure_classes": pressure,
        "contradiction_detectors": ["llm_only", "system"],
    }
    eval_id = f"{manifest.get('run_id', run_dir.name)}__{_sha256(_canonical({'inputs': inputs, 'options': eval_options}).encode())[:8].lower()}"
    failed = sorted(r.record_id for r in records if r.event is None)
    report = {
        "title": "PlantGuard M1 intake evaluation",
        "format_version": FORMAT_VERSION,
        "eval_id": eval_id,
        "warning": WARNING,
        "disclosures": list(options.disclosures),
        "provenance": {
            "run_id": manifest.get("run_id"),
            "run_status": manifest.get("status"),
            "run_created_at": manifest.get("created_at"),
            "run_updated_at": manifest.get("updated_at"),
            "model": fingerprint.get("model"),
            "prompt_sha256": fingerprint.get("prompt_sha256"),
            "records_path": _display(records_path, root),
            "run_git": manifest.get("git"),
            "evaluator_git": (git_info or (lambda: _git_info(root)))(),
            "inputs": inputs,
            "references": references,
        },
        "options": eval_options,
        "checks": {
            "records": len(records),
            "results_ok": len(records) - len(failed),
            "results_failed": failed,
            "unreadable_result_lines": unreadable,
            "results_for_unknown_records": sorted(set(latest) - set(raw_texts)),
            "stored_vs_recomputed_missing_fields": ev.recompute_mismatches(records, rules),
            "leakage": ev.scan_leakage(
                results_bytes.decode("utf-8"), records, assessment_enabled=rules.config.assessment_enabled
            ),
            "references_complete": complete,
        },
        "results": {
            "all_records": section(records),
            "excluding_tuning_records": section(ev.without(records, tuning)),
        },
    }
    return Evaluation(eval_id=eval_id, report=report)


def write_reports(evaluation: Evaluation, out_root: Path) -> Path:
    """Write evaluation.json and evaluation.md into out_root/<eval_id>/ and return that folder."""
    folder = out_root / evaluation.eval_id
    folder.mkdir(parents=True, exist_ok=True)
    _write_text(folder / JSON_REPORT, render_json(evaluation.report))
    _write_text(folder / MARKDOWN_REPORT, render_markdown(evaluation.report))
    return folder


def run_dir_for(runs_dir: Path, run_id: str) -> Path:
    if not RUN_ID_PATTERN.fullmatch(run_id):
        raise EvaluationError(f"not a valid run id: {run_id!r}")
    run_dir = runs_dir / run_id
    if not run_dir.is_dir():
        raise EvaluationError(f"run folder not found: {run_dir}")
    return run_dir


# --- helpers ------------------------------------------------------------------------------


def _read(path: Path, what: str) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise EvaluationError(f"{what} not found: {path}") from None


def _rules_from_manifest(base: IntakeConfig, saved: dict[str, Any]) -> IntakeRules:
    try:
        config = IntakeConfig.model_validate(
            base.model_dump()
            | {
                "reference_date": date.fromisoformat(saved["reference_date"]),
                "max_raw_text_chars": saved["max_raw_text_chars"],
                "assessment_enabled": saved["assessment_enabled"],
                "sensor_error_codes": tuple(saved["sensor_error_codes"]),
                "plausibility": Plausibility.model_validate(saved["plausibility"]),
                "text_reading_tolerance": saved["text_reading_tolerance"],
            }
        )
        return IntakeRules.from_config(config, saved["pressure_classes"])
    except (KeyError, ValueError) as exc:
        raise EvaluationError(f"manifest intake_rules are incomplete or invalid: {exc}") from None


def _latest_results(data: bytes) -> tuple[dict[str, IntakeResult], int]:
    """Latest valid result per record_id, as the batch reads it, plus the unreadable line count."""
    latest: dict[str, IntakeResult] = {}
    unreadable = 0
    for line in data.decode("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            payload.pop("processed_at", None)
            result = IntakeResult.model_validate(payload)
        except (json.JSONDecodeError, ValidationError, AttributeError):
            unreadable += 1
            continue
        latest[result.record_id] = result
    return latest, unreadable


def _load_records(data: bytes, rules: IntakeRules, latest: dict[str, IntakeResult]) -> list[ev.EvalRecord]:
    records: list[ev.EvalRecord] = []
    seen: set[str] = set()
    for number, line in enumerate(data.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            intake, labels = parse_intake(json.loads(line), rules)
        except (json.JSONDecodeError, ValidationError, IntakeDataError) as exc:
            raise EvaluationError(f"records line {number} cannot be parsed: {type(exc).__name__}") from None
        if labels is None:
            raise EvaluationError(f"{intake.record_id} has no answer key")
        if intake.record_id in seen:
            raise EvaluationError(f"duplicate record_id {intake.record_id}")
        seen.add(intake.record_id)
        records.append(ev.EvalRecord(intake=intake, labels=labels, result=latest.get(intake.record_id)))
    missing = [r.record_id for r in records if r.result is None]
    if missing:
        raise EvaluationError(
            f"the run is incomplete: {len(missing)} record(s) have no result (first: {missing[0]}); "
            "finish it with run_intake_batch.py --resume before evaluating"
        )
    return records


def _reference_info(ref: ReferenceFile | None, root: Path) -> dict[str, Any] | None:
    if ref is None:
        return None
    return {
        "path": _display(ref.path, root),
        "sha256": ref.sha256,
        "entries": len(ref.entries),
        "confirmed": len(ref.confirmed),
    }


def _git_info(root: Path) -> dict[str, Any]:
    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=10, check=True)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip()

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain")
    return {"commit": commit, "dirty": None if status is None else bool(status)}


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def _display(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.name


def _write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
