"""Unit tests for the text-reading extraction scorer, on synthetic records only."""

import pytest

from eval_helpers import confirmed, eval_record, jsonl, raw_record
from evaluation import intake_eval as ev
from evaluation.references import TextReadingsReference, load_reference

TOL = 0.005


def reference(tmp_path, records, lines):
    path = tmp_path / "text.jsonl"
    path.write_text(jsonl(lines), encoding="utf-8")
    return load_reference(path, TextReadingsReference, {r.record_id: r.intake.raw_text for r in records})


def test_missing_reference_is_reported_not_scored():
    assert ev.score_text_readings([eval_record(raw_record(1))], None, TOL) == {
        "available": False,
        "reason": "text readings reference not found",
    }


@pytest.mark.parametrize(
    "expected, predicted, outcome",
    [
        (80.0, 80.0, {"tp": 1}),
        (80.0, 80.004, {"tp": 1}),  # within the rounding tolerance
        (80.0, 80.006, {"fp": 1, "fn": 1}),  # wrong value
        (None, 115.0, {"fp": 1}),  # e.g. a threshold reported as a reading
        (80.0, None, {"fn": 1}),  # missed value
        (None, None, {"tn": 1}),
    ],
)
def test_pair_outcomes(tmp_path, expected, predicted, outcome):
    rec = eval_record(raw_record(1), text_readings={"temp_c": predicted})
    ref = reference(tmp_path, [rec], [confirmed(rec.record_id, readings={"temp_c": expected})])
    out = ev.score_text_readings([rec], ref, TOL)
    temp = out["per_field"]["temp_c"]
    assert {k: temp[k] for k in ("tp", "fp", "fn", "tn")} == {"tp": 0, "fp": 0, "fn": 0, "tn": 0} | outcome
    assert out["per_field"]["current_a"]["tn"] == 1
    if outcome == {"fp": 1, "fn": 1}:
        assert out["wrong_values"] == 1 and out["errors"][0]["error"] == "wrong_value"


def test_metrics_errors_and_coverage(tmp_path):
    records = [
        eval_record(raw_record(1, raw_text="Oil temp exceeded 115C."), text_readings={"temp_c": 115.0}),
        eval_record(raw_record(2, raw_text="Vib 2.0 mm/s, 40C."), text_readings={"vibration_mm_s": 2.0}),
        eval_record(raw_record(3), text_readings={"temp_c": 50.0}),  # proposed reference only
        eval_record(raw_record(4)),  # no reference line
        eval_record(raw_record(5), failed=True),
    ]
    ref = reference(
        tmp_path,
        records,
        [
            confirmed("PLANTGUARD-00001", readings={}),
            confirmed("PLANTGUARD-00002", readings={"vibration_mm_s": 2.0, "temp_c": 40.0}),
            {"record_id": "PLANTGUARD-00003", "readings": {}, "review_status": "proposed"},
            confirmed("PLANTGUARD-00005", readings={}),
        ],
    )
    out = ev.score_text_readings(records, ref, TOL)
    assert out["available"] is True and out["tolerance"] == TOL
    assert out["coverage"] == {
        "records": 5,
        "confirmed_references": 3,
        "proposed_references": 1,
        "without_reference": ["PLANTGUARD-00004"],
        "scored": 2,
        "not_scored": [{"record_id": "PLANTGUARD-00005", "reason": "result failed"}],
    }
    assert out["micro"]["tp"] == 1 and out["micro"]["fp"] == 1 and out["micro"]["fn"] == 1
    assert out["micro"]["precision"] == 0.5 and out["micro"]["recall"] == 0.5
    assert [(e["record_id"], e["field"], e["error"]) for e in out["errors"]] == [
        ("PLANTGUARD-00001", "temp_c", "false_positive"),
        ("PLANTGUARD-00002", "temp_c", "false_negative"),
    ]
