"""Scorers for the M1 intake run: missing fields, text readings, contradictions, leakage.

Every scorer takes EvalRecords (the model-safe input, the answer key and the stored result) and
returns a plain dict for the report. Nothing here calls an LLM or reads files; labels arrive in
memory from the runner and are only compared with stored outputs.

- missing_fields is produced by plain code (check_readings) and scored against the answer key,
  "as labelled" (headline), "normalised" ("readings" expanded on both sides) and optionally
  "adjudicated" (confirmed corrections from a separate file).
- text readings and contradictions are produced by the LLM and scored against confirmed
  human-reviewed references (evaluation.references).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from evaluation.metrics import Confusion, ratio, rounded, summarise
from evaluation.references import (
    ContradictionReference,
    MissingFieldsAdjudication,
    ReferenceFile,
    TextReadingsReference,
)
from capstone.schemas.intake import (
    READING_FIELDS,
    GroundTruthLabels,
    IntakeInput,
    IntakeResult,
    IntakeRules,
    MaintenanceEvent,
    QualityFlagCode,
    ResultStatus,
    check_readings,
)

EXCERPT_CHARS = 120
MISSING_FIELD_NAMES = (*READING_FIELDS, "readings")
# A probable_fault label shorter than this is too generic ("leak") to count as a leak signal.
MIN_PHRASE_CHARS = 12
# Answer-key names that must never appear as keys in stored outputs. "missing_fields" is absent
# on purpose: the code's own checks.missing_fields output uses that name.
LABEL_KEYS = ("ground_truth", "probable_fault", "safety_critical", "requires_permit", "priority")


@dataclass(frozen=True)
class EvalRecord:
    """One dataset record for scoring. result is None when the run has no result for it."""

    intake: IntakeInput
    labels: GroundTruthLabels
    result: IntakeResult | None

    @property
    def record_id(self) -> str:
        return self.intake.record_id

    @property
    def event(self) -> MaintenanceEvent | None:
        if self.result is None or self.result.status is not ResultStatus.OK:
            return None
        return self.result.event

    def not_scored_reason(self) -> str | None:
        if self.result is None:
            return "no result in the run"
        if self.result.status is not ResultStatus.OK:
            return "result failed"
        return None


def excerpt(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= EXCERPT_CHARS else flat[: EXCERPT_CHARS - 3] + "..."


def without(records: Iterable[EvalRecord], record_ids: Iterable[str]) -> list[EvalRecord]:
    excluded = set(record_ids)
    return [r for r in records if r.record_id not in excluded]


def _base_error(record: EvalRecord, field: str, error: str) -> dict[str, Any]:
    return {
        "record_id": record.record_id,
        "source": record.intake.source.value,
        "field": field,
        "error": error,
    }


def _skipped(records: Iterable[EvalRecord]) -> list[dict[str, str]]:
    return [
        {"record_id": r.record_id, "reason": reason}
        for r in records
        if (reason := r.not_scored_reason()) is not None
    ]


# --- missing fields -----------------------------------------------------------------------


def _applicable(record: EvalRecord, name: str, pressure_classes: frozenset[str]) -> bool:
    return name != "pressure_bar" or record.intake.asset_code.value in pressure_classes


def _expand_readings(fields: Iterable[str], record: EvalRecord, pressure_classes: frozenset[str]) -> set[str]:
    out = set(fields)
    if "readings" in out:
        out.discard("readings")
        out |= {n for n in READING_FIELDS if _applicable(record, n, pressure_classes)}
    return out


def _missing_view(
    pairs: list[tuple[EvalRecord, set[str], set[str]]], names: tuple[str, ...], pressure_classes: frozenset[str]
) -> dict[str, Any]:
    counts = {n: Confusion() for n in names}
    errors: list[dict[str, Any]] = []
    matched = 0
    for record, expected, predicted in pairs:
        matched += expected == predicted
        for name in names:
            exp, pred = name in expected, name in predicted
            if not exp and not pred and not _applicable(record, name, pressure_classes):
                continue  # pressure on a machine type without a pressure system
            counts[name] = counts[name] + Confusion(
                tp=int(exp and pred), fp=int(pred and not exp), fn=int(exp and not pred), tn=int(not exp and not pred)
            )
            if exp != pred:
                errors.append(
                    _base_error(record, name, "false_positive" if pred else "false_negative")
                    | {
                        "expected": sorted(expected),
                        "predicted": sorted(predicted),
                        "raw_text_excerpt": excerpt(record.intake.raw_text),
                    }
                )
    return summarise(counts) | {
        "exact_set": {"matched": matched, "total": len(pairs), "accuracy": rounded(ratio(matched, len(pairs)))},
        "errors": sorted(errors, key=lambda e: (e["record_id"], e["field"])),
    }


def score_missing_fields(
    records: list[EvalRecord],
    pressure_classes: Iterable[str],
    adjudications: ReferenceFile[MissingFieldsAdjudication] | None = None,
) -> dict[str, Any]:
    """Code-predicted missing_fields vs the answer key, in up to three views."""
    pressure = frozenset(pressure_classes)
    scored = [r for r in records if r.event is not None]
    raw_pairs = [(r, set(r.labels.missing_fields), set(r.event.checks.missing_fields)) for r in scored]
    out: dict[str, Any] = {
        "coverage": {"records": len(records), "scored": len(scored), "not_scored": _skipped(records)},
        "as_labelled": _missing_view(raw_pairs, MISSING_FIELD_NAMES, pressure),
        "normalised": _missing_view(
            [(r, _expand_readings(e, r, pressure), _expand_readings(p, r, pressure)) for r, e, p in raw_pairs],
            READING_FIELDS,
            pressure,
        ),
        "adjudicated": None,
    }
    if adjudications is not None:
        corrections = adjudications.confirmed
        adjusted = [
            (r, set(corrections[r.record_id].missing_fields) if r.record_id in corrections else e, p)
            for r, e, p in raw_pairs
        ]
        out["adjudicated"] = _missing_view(adjusted, MISSING_FIELD_NAMES, pressure) | {
            "corrected_record_ids": sorted(rid for rid in corrections if rid in {r.record_id for r in scored}),
            "unconfirmed_record_ids": adjudications.proposed_ids,
        }
    return out


def recompute_mismatches(records: Iterable[EvalRecord], rules: IntakeRules) -> list[dict[str, Any]]:
    """Records whose stored checks.missing_fields differ from re-running check_readings()."""
    out = []
    for record in records:
        if record.event is None:
            continue
        recomputed = check_readings(record.intake, rules).missing_fields
        if list(recomputed) != list(record.event.checks.missing_fields):
            out.append(
                {
                    "record_id": record.record_id,
                    "stored": list(record.event.checks.missing_fields),
                    "recomputed": list(recomputed),
                }
            )
    return out


# --- text readings ------------------------------------------------------------------------


def _reference_coverage(
    records: list[EvalRecord], reference: ReferenceFile
) -> tuple[list[EvalRecord], dict[str, Any]]:
    ids = {r.record_id for r in records}
    confirmed = reference.confirmed
    scored = [r for r in records if r.event is not None and r.record_id in confirmed]
    coverage = {
        "records": len(records),
        "confirmed_references": sum(rid in ids for rid in confirmed),
        "proposed_references": sum(rid in ids for rid in reference.proposed_ids),
        "without_reference": sorted(ids - set(reference.entries)),
        "scored": len(scored),
        "not_scored": _skipped(r for r in records if r.record_id in confirmed),
    }
    return scored, coverage


def _not_available(name: str) -> dict[str, Any]:
    return {"available": False, "reason": f"{name} not found"}


def score_text_readings(
    records: list[EvalRecord], reference: ReferenceFile[TextReadingsReference] | None, tolerance: float
) -> dict[str, Any]:
    """LLM text_readings vs confirmed reference values, per (record, reading) pair.

    Correct value within tolerance: TP. Value where the text states none: FP. Missed value: FN.
    Both present but different: wrong value, counted as one FP and one FN. Both null: TN.
    """
    if reference is None:
        return _not_available("text readings reference")
    scored, coverage = _reference_coverage(records, reference)
    counts = {n: Confusion() for n in READING_FIELDS}
    errors: list[dict[str, Any]] = []
    for record in scored:
        expected = reference.confirmed[record.record_id].readings
        for name in READING_FIELDS:
            exp = getattr(expected, name)
            pred = getattr(record.event.extraction.text_readings, name)
            if exp is None and pred is None:
                delta, error = Confusion(tn=1), None
            elif exp is None:
                delta, error = Confusion(fp=1), "false_positive"
            elif pred is None:
                delta, error = Confusion(fn=1), "false_negative"
            elif abs(exp - pred) <= tolerance + 1e-9:
                delta, error = Confusion(tp=1), None
            else:
                delta, error = Confusion(fp=1, fn=1), "wrong_value"
            counts[name] = counts[name] + delta
            if error:
                errors.append(
                    _base_error(record, name, error)
                    | {"expected": exp, "predicted": pred, "raw_text_excerpt": excerpt(record.intake.raw_text)}
                )
    return {"available": True, "tolerance": tolerance, "coverage": coverage} | summarise(counts) | {
        "wrong_values": sum(e["error"] == "wrong_value" for e in errors),
        "errors": sorted(errors, key=lambda e: (e["record_id"], e["field"])),
    }


# --- contradictions -----------------------------------------------------------------------


def predicted_conflicts(event: MaintenanceEvent, detector: str) -> dict[str, list[str]]:
    """Fields flagged as conflicting, with the flag details, for one detector.

    llm_only: the LLM's CONTRADICTION flags. system: those plus the code's TEXT_ASSET_MISMATCH and
    the TEXT_READING_MISMATCH flags where a structured value exists. A value stated only in the
    text (no structured value, e.g. PLANTGUARD-00077) is a data gap, not a contradiction.
    """
    found: dict[str, list[str]] = {}
    for flag in event.reconciliation_flags:
        if flag.code is QualityFlagCode.CONTRADICTION:
            pass
        elif detector != "system":
            continue
        elif flag.code is QualityFlagCode.TEXT_ASSET_MISMATCH:
            pass
        elif flag.code is QualityFlagCode.TEXT_READING_MISMATCH:
            if flag.field is None or getattr(event.readings, flag.field) is None:
                continue
        else:
            continue
        found.setdefault(flag.field or "other", []).append(f"{flag.code.value}: {flag.detail}")
    return dict(sorted(found.items()))


def _record_confusion(expected: bool, predicted: bool) -> Confusion:
    return Confusion(
        tp=int(expected and predicted),
        fp=int(predicted and not expected),
        fn=int(expected and not predicted),
        tn=int(not expected and not predicted),
    )


def _score_detector(scored: list[EvalRecord], refs: Mapping[str, ContradictionReference], detector: str) -> dict[str, Any]:
    record_level = Confusion()
    field_level = Confusion()
    as_genuine = Confusion()
    as_none = Confusion()
    errors: list[dict[str, Any]] = []
    field_mismatches: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    for record in scored:
        ref = refs[record.record_id]
        flagged = predicted_conflicts(record.event, detector)
        predicted, expected = set(flagged), set(ref.fields)
        detail = {
            "expected_label": ref.label,
            "expected_fields": sorted(expected),
            "predicted_fields": sorted(predicted),
            "flag_details": [d for details in flagged.values() for d in details],
            "rationale": ref.rationale,
            "raw_text_excerpt": excerpt(record.intake.raw_text),
        }
        if ref.label == "ambiguous":
            as_genuine = as_genuine + _record_confusion(True, bool(predicted))
            as_none = as_none + _record_confusion(False, bool(predicted))
            ambiguous.append({"record_id": record.record_id, **detail})
            continue
        genuine = ref.label == "genuine"
        delta = _record_confusion(genuine, bool(predicted))
        record_level = record_level + delta
        as_genuine = as_genuine + delta
        as_none = as_none + delta
        field_level = field_level + Confusion(
            tp=len(expected & predicted), fp=len(predicted - expected), fn=len(expected - predicted)
        )
        if delta.fp or delta.fn:
            errors.append(
                _base_error(record, ",".join(sorted(expected | predicted)) or "-", "false_positive" if delta.fp else "false_negative")
                | detail
            )
        elif delta.tp and expected != predicted:
            field_mismatches.append({"record_id": record.record_id, **detail})
    return {
        "record_level": record_level.to_dict(),
        "field_level": field_level.to_dict(with_accuracy=False),
        "ambiguous_sensitivity": {
            "count": len(ambiguous),
            "as_genuine": as_genuine.to_dict(),
            "as_none": as_none.to_dict(),
        },
        "errors": sorted(errors, key=lambda e: e["record_id"]),
        "field_mismatches": field_mismatches,
        "ambiguous": ambiguous,
    }


def score_contradictions(
    records: list[EvalRecord], reference: ReferenceFile[ContradictionReference] | None
) -> dict[str, Any]:
    """Contradiction detection vs confirmed human labels, for the LLM alone and the whole system."""
    if reference is None:
        return _not_available("contradiction reference")
    scored, coverage = _reference_coverage(records, reference)
    labels = [reference.confirmed[r.record_id].label for r in scored]
    coverage["labels"] = {name: labels.count(name) for name in ("genuine", "none", "ambiguous")}
    return {
        "available": True,
        "coverage": coverage,
        "llm_only": _score_detector(scored, reference.confirmed, "llm_only"),
        "system": _score_detector(scored, reference.confirmed, "system"),
    }


# --- leakage ------------------------------------------------------------------------------


def scan_leakage(results_text: str, records: Iterable[EvalRecord], *, assessment_enabled: bool) -> dict[str, Any]:
    """Look for answer-key content in stored outputs. Reports record ids only, never phrases.

    Label keys are searched as JSON keys in the whole results file (every line, not only the
    latest per record). Each record's probable_fault label is searched in its own stored result;
    a phrase that also occurs in that record's raw_text is not counted, because the output may
    quote the input.
    """
    keys = ("ground_truth",) if assessment_enabled else LABEL_KEYS
    found_keys = sorted(k for k in keys if f'"{k}"' in results_text)
    checked = also_in_input = 0
    hits: list[str] = []
    for record in records:
        phrase = record.labels.probable_fault.strip().lower()
        if len(phrase) < MIN_PHRASE_CHARS or record.result is None:
            continue
        checked += 1
        if phrase in record.intake.raw_text.lower():
            also_in_input += 1
            continue
        if phrase in record.result.model_dump_json().lower():
            hits.append(record.record_id)
    return {
        "label_keys_checked": list(keys),
        "label_keys_found": found_keys,
        "probable_fault_phrases_checked": checked,
        "phrases_also_in_input_text": also_in_input,
        "records_with_label_phrase_in_output": sorted(hits),
        "clean": not found_keys and not hits,
    }
