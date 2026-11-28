"""Synthetic records, results and run folders for the evaluation tests. Never the real dataset.

Results are built with the real parse_intake() and build_event(), so stored events have exactly
the shape the intake agent writes; only the LLM extraction is supplied by the test.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from capstone import settings as cfg
from capstone.schemas import intake as s
from evaluation.intake_eval import EvalRecord

PRESSURE_CLASSES = ("AIR-COMP", "CHILLER", "HYD-PRESS", "PUMP-CENT")
CONFIG = cfg.load_settings(environ={}, use_env_file=False)
RULES = s.IntakeRules.from_config(CONFIG.intake, PRESSURE_CLASSES)
RUN_ID = "20260101T000000Z_fake-model"
GIT = {"commit": "0" * 40, "dirty": False}

TAGS = {
    "CNC-MILL": "VPW-CNC-MILL-01",
    "CHILLER": "VPW-CHILLER-01",
    "IND-OVEN": "VPW-IND-OVEN-01",
    "PUMP-CENT": "VPW-PUMP-CENT-01",
}
FULL = {"vibration_mm_s": 2.0, "temp_c": 40.0, "pressure_bar": None, "current_a": 10.0}


def raw_record(
    n: int,
    *,
    asset_code: str = "CNC-MILL",
    readings: dict | None | str = "full",
    raw_text: str = "Spindle sounds rough on mill 1.",
    missing: list[str] | None = None,
    probable_fault: str = "synthetic spindle bearing wear",
    source: str = "operator_report",
) -> dict:
    if readings == "full":
        readings = dict(FULL) | ({"pressure_bar": 5.0} if asset_code in PRESSURE_CLASSES else {})
    return {
        "record_id": f"PLANTGUARD-{n:05d}",
        "event_id": f"VPW-E-{n:06d}",
        "source": source,
        "received_at": "2026-07-01T08:00:00Z",
        "raw_text": raw_text,
        "asset_code": asset_code,
        "asset_tag": TAGS[asset_code],
        "readings": readings,
        "ground_truth": {
            "priority": "P3",
            "probable_fault": probable_fault,
            "safety_critical": False,
            "requires_permit": False,
            "missing_fields": missing or [],
        },
    }


def result_for(
    raw: dict,
    *,
    text_readings: dict | None = None,
    contradictions: list[dict] | None = None,
    text_asset_reference: str | None = None,
    failed: bool = False,
) -> s.IntakeResult:
    intake, _labels = s.parse_intake(raw, RULES)
    if failed:
        return s.IntakeResult.failed(intake.record_id, ["attempt 1: provider error: synthetic"], attempts=1)
    extraction = s.TextExtraction(
        text_readings=s.Readings(**(text_readings or {})),
        text_asset_reference=text_asset_reference,
        contradictions=[s.Contradiction(**c) for c in contradictions or []],
    )
    event = s.build_event(intake, extraction, RULES)
    return s.IntakeResult.succeeded(event, attempts=1, model="fake/model")


def eval_record(raw: dict, **result_kwargs) -> EvalRecord:
    intake, labels = s.parse_intake(raw, RULES)
    return EvalRecord(intake=intake, labels=labels, result=result_for(raw, **result_kwargs))


def jsonl(items) -> str:
    return "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in items)


def manifest_rules() -> dict:
    c = RULES.config
    return {
        "reference_date": c.reference_date.isoformat(),
        "max_raw_text_chars": c.max_raw_text_chars,
        "assessment_enabled": c.assessment_enabled,
        "sensor_error_codes": list(c.sensor_error_codes),
        "plausibility": c.plausibility.model_dump(),
        "text_reading_tolerance": c.text_reading_tolerance,
        "pressure_classes": list(PRESSURE_CLASSES),
    }


def write_run(root: Path, raws: list[dict], results: list[s.IntakeResult], *, run_id: str = RUN_ID) -> Path:
    """records.jsonl under root/data and a run folder under root/runs. Returns the run folder."""
    records = root / "data" / "records.jsonl"
    records.parent.mkdir(parents=True, exist_ok=True)
    records.write_text(jsonl(raws), encoding="utf-8", newline="\n")
    run_dir = root / "runs" / run_id
    run_dir.mkdir(parents=True)
    manifest = {
        "run_id": run_id,
        "status": "completed",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:10:00Z",
        "records_path": "data/records.jsonl",
        "fingerprint": {
            "records_sha256": hashlib.sha256(records.read_bytes()).hexdigest().upper(),
            "prompt_sha256": "A" * 64,
            "model": "fake/model",
            "temperature": 0.0,
            "max_repair_attempts": 2,
            "intake_rules": manifest_rules(),
        },
        "git": GIT,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    lines = [r.model_dump(mode="json") | {"processed_at": "2026-01-01T00:00:01Z"} for r in results]
    (run_dir / "results.jsonl").write_text(jsonl(lines), encoding="utf-8", newline="\n")
    return run_dir


def confirmed(record_id: str, **fields) -> dict:
    return {"record_id": record_id, "reviewer": "tester", "review_status": "confirmed"} | fields
