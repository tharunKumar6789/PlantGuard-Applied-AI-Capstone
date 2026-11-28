"""Unit tests for the missing_fields scorer, on synthetic records only."""

from eval_helpers import PRESSURE_CLASSES, RULES, confirmed, eval_record, jsonl, raw_record
from evaluation import intake_eval as ev
from evaluation.references import MissingFieldsAdjudication, load_reference


def score(records, adjudications=None):
    return ev.score_missing_fields(records, PRESSURE_CLASSES, adjudications)


def test_exact_match_counts_true_negatives_and_skips_non_applicable_pressure():
    out = score([eval_record(raw_record(1))])  # CNC mill: no pressure system
    view = out["as_labelled"]
    assert view["exact_set"] == {"matched": 1, "total": 1, "accuracy": 1.0}
    assert view["per_field"]["temp_c"] == {"tp": 0, "fp": 0, "fn": 0, "tn": 1, "precision": None, "recall": None, "f1": None, "accuracy": 1.0}
    assert view["per_field"]["pressure_bar"]["tn"] == 0  # not applicable, not counted
    assert view["per_field"]["readings"]["tn"] == 1
    assert view["errors"] == []


def test_true_positive_false_positive_and_false_negative():
    records = [
        eval_record(raw_record(1, readings=dict(vibration_mm_s=1.0, temp_c=30.0, pressure_bar=None, current_a=None), missing=["current_a"])),
        eval_record(raw_record(2, missing=["vibration_mm_s"])),  # value present but labelled missing
        eval_record(raw_record(3, readings=dict(vibration_mm_s=1.0, temp_c=None, pressure_bar=None, current_a=5.0))),
    ]
    view = score(records)["as_labelled"]
    assert view["per_field"]["current_a"]["tp"] == 1
    assert view["per_field"]["vibration_mm_s"]["fn"] == 1
    assert view["per_field"]["temp_c"]["fp"] == 1
    assert view["micro"]["tp"] == 1 and view["micro"]["fp"] == 1 and view["micro"]["fn"] == 1
    assert view["exact_set"]["matched"] == 1
    errors = {(e["record_id"], e["field"], e["error"]) for e in view["errors"]}
    assert errors == {("PLANTGUARD-00002", "vibration_mm_s", "false_negative"), ("PLANTGUARD-00003", "temp_c", "false_positive")}
    first = view["errors"][0]
    assert first["expected"] == ["vibration_mm_s"] and first["predicted"] == [] and first["raw_text_excerpt"]


def test_pressure_counts_for_pressure_machine_types():
    chiller = eval_record(raw_record(1, asset_code="CHILLER", readings=dict(vibration_mm_s=1.0, temp_c=5.0, pressure_bar=None, current_a=3.0)))
    view = score([chiller])["as_labelled"]
    assert view["per_field"]["pressure_bar"]["fp"] == 1  # code says missing, label does not


def test_readings_convention_differs_as_labelled_but_matches_normalised():
    rec = eval_record(raw_record(1, readings=None, missing=["vibration_mm_s", "temp_c", "current_a"]))
    out = score([rec])
    assert out["as_labelled"]["exact_set"]["matched"] == 0
    assert out["as_labelled"]["per_field"]["readings"]["fp"] == 1
    assert out["as_labelled"]["per_field"]["temp_c"]["fn"] == 1
    assert out["normalised"]["exact_set"]["matched"] == 1
    assert "readings" not in out["normalised"]["per_field"]
    assert out["normalised"]["per_field"]["temp_c"]["tp"] == 1
    assert out["normalised"]["per_field"]["pressure_bar"]["tp"] == 0  # CNC mill: not applicable


def test_answer_key_nested_in_readings_is_used():
    raw = raw_record(87, asset_code="CHILLER", missing=["current_a"])
    raw["readings"] = {"vibration_mm_s": 4.0, "temp_c": 2.1, "pressure_bar": 3.0, "ground_truth": raw.pop("ground_truth")}
    view = score([eval_record(raw)])["as_labelled"]
    assert view["per_field"]["current_a"]["tp"] == 1
    assert view["exact_set"]["matched"] == 1


def test_failed_and_missing_results_are_not_scored_but_listed():
    failed = eval_record(raw_record(1), failed=True)
    absent = ev.EvalRecord(intake=failed.intake.model_copy(update={"record_id": "PLANTGUARD-00002"}), labels=failed.labels, result=None)
    out = score([failed, absent, eval_record(raw_record(3))])
    assert out["coverage"]["scored"] == 1
    assert out["coverage"]["not_scored"] == [
        {"record_id": "PLANTGUARD-00001", "reason": "result failed"},
        {"record_id": "PLANTGUARD-00002", "reason": "no result in the run"},
    ]
    assert out["as_labelled"]["exact_set"]["total"] == 1


def test_adjudicated_view_applies_only_confirmed_corrections(tmp_path):
    records = [eval_record(raw_record(1, missing=["vibration_mm_s"])), eval_record(raw_record(2, missing=["temp_c"]))]
    path = tmp_path / "adj.jsonl"
    path.write_text(
        jsonl(
            [
                confirmed("PLANTGUARD-00001", missing_fields=[], rationale="vibration value is present"),
                {"record_id": "PLANTGUARD-00002", "missing_fields": [], "rationale": "draft", "review_status": "proposed"},
            ]
        ),
        encoding="utf-8",
    )
    ref = load_reference(path, MissingFieldsAdjudication, {r.record_id: r.intake.raw_text for r in records})
    out = score(records, ref)
    assert out["as_labelled"]["exact_set"]["matched"] == 0  # headline unchanged
    adj = out["adjudicated"]
    assert adj["exact_set"]["matched"] == 1
    assert adj["corrected_record_ids"] == ["PLANTGUARD-00001"]
    assert adj["unconfirmed_record_ids"] == ["PLANTGUARD-00002"]
    assert score(records)["adjudicated"] is None


def test_recompute_detects_edited_stored_checks():
    good = eval_record(raw_record(1))
    event = good.result.event
    tampered_event = event.model_copy(update={"checks": event.checks.model_copy(update={"missing_fields": ["temp_c"]})})
    tampered = ev.EvalRecord(good.intake, good.labels, good.result.model_copy(update={"event": tampered_event}))
    assert ev.recompute_mismatches([good], RULES) == []
    assert ev.recompute_mismatches([tampered], RULES) == [{"record_id": "PLANTGUARD-00001", "stored": ["temp_c"], "recomputed": []}]
