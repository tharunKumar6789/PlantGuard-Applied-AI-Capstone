"""Unit tests for the contradiction scorer and the leakage scan, on synthetic records only."""

import json

from eval_helpers import confirmed, eval_record, jsonl, raw_record
from evaluation import intake_eval as ev
from evaluation.references import ContradictionReference, load_reference

ASSET = [{"field": "asset", "description": "Text names a different machine."}]


def reference(tmp_path, records, lines):
    path = tmp_path / "contra.jsonl"
    path.write_text(jsonl(lines), encoding="utf-8")
    return load_reference(path, ContradictionReference, {r.record_id: r.intake.raw_text for r in records})


def genuine(rid, *fields):
    return confirmed(rid, label="genuine", fields=list(fields), rationale="reviewed conflict")


def counts(d):
    return {k: d[k] for k in ("tp", "fp", "fn", "tn") if k in d}


def test_missing_reference_is_reported_not_scored():
    assert ev.score_contradictions([eval_record(raw_record(1))], None)["available"] is False


def test_record_level_confusion_for_the_llm(tmp_path):
    records = [
        eval_record(raw_record(1), contradictions=ASSET),  # genuine, flagged: TP
        eval_record(raw_record(2), contradictions=ASSET),  # none, flagged: FP
        eval_record(raw_record(3)),  # genuine, not flagged: FN
        eval_record(raw_record(4)),  # none, not flagged: TN
    ]
    ref = reference(
        tmp_path,
        records,
        [genuine("PLANTGUARD-00001", "asset"), confirmed("PLANTGUARD-00002", label="none"), genuine("PLANTGUARD-00003", "temp_c"), confirmed("PLANTGUARD-00004", label="none")],
    )
    out = ev.score_contradictions(records, ref)
    llm = out["llm_only"]
    assert counts(llm["record_level"]) == {"tp": 1, "fp": 1, "fn": 1, "tn": 1}
    assert counts(llm["field_level"]) == {"tp": 1, "fp": 1, "fn": 1}
    assert [(e["record_id"], e["error"]) for e in llm["errors"]] == [
        ("PLANTGUARD-00002", "false_positive"),
        ("PLANTGUARD-00003", "false_negative"),
    ]
    assert llm["errors"][0]["flag_details"] == ["CONTRADICTION: Text names a different machine."]
    assert out["coverage"]["labels"] == {"genuine": 2, "none": 2, "ambiguous": 0}


def test_ambiguous_is_excluded_from_headline_with_sensitivity(tmp_path):
    records = [eval_record(raw_record(1), contradictions=ASSET), eval_record(raw_record(2))]
    ref = reference(
        tmp_path, records, [confirmed("PLANTGUARD-00001", label="ambiguous", rationale="oven limits unclear"), confirmed("PLANTGUARD-00002", label="none")]
    )
    llm = ev.score_contradictions(records, ref)["llm_only"]
    assert counts(llm["record_level"]) == {"tp": 0, "fp": 0, "fn": 0, "tn": 1}
    sens = llm["ambiguous_sensitivity"]
    assert sens["count"] == 1
    assert counts(sens["as_genuine"]) == {"tp": 1, "fp": 0, "fn": 0, "tn": 1}
    assert counts(sens["as_none"]) == {"tp": 0, "fp": 1, "fn": 0, "tn": 1}
    assert llm["ambiguous"][0]["record_id"] == "PLANTGUARD-00001"


def test_detected_with_wrong_field_is_a_record_tp_and_a_field_mismatch(tmp_path):
    records = [eval_record(raw_record(1), contradictions=[{"field": "temp_c", "description": "Text says 90C."}])]
    llm = ev.score_contradictions(records, reference(tmp_path, records, [genuine("PLANTGUARD-00001", "asset")]))["llm_only"]
    assert counts(llm["record_level"])["tp"] == 1
    assert counts(llm["field_level"]) == {"tp": 0, "fp": 1, "fn": 1}
    assert llm["field_mismatches"][0]["record_id"] == "PLANTGUARD-00001"


def test_system_adds_code_mismatches_but_not_data_gaps(tmp_path):
    value_conflict = eval_record(raw_record(1, raw_text="Temp 99C."), text_readings={"temp_c": 99.0})  # reading is 40
    data_gap = eval_record(
        raw_record(2, raw_text="OIL TEMP WARNING: 78.4C", readings=dict(vibration_mm_s=1.0, temp_c=None, pressure_bar=None, current_a=2.0)),
        text_readings={"temp_c": 78.4},
    )
    asset = eval_record(raw_record(3, raw_text="CNC_MILL_04 fault"), text_asset_reference="CNC_MILL_04")
    records = [value_conflict, data_gap, asset]
    for r in records:  # the code flags exist in the stored events
        assert any(f.code.value.startswith("TEXT_") for f in r.event.reconciliation_flags)
    ref = reference(
        tmp_path,
        records,
        [genuine("PLANTGUARD-00001", "temp_c"), confirmed("PLANTGUARD-00002", label="none"), genuine("PLANTGUARD-00003", "asset")],
    )
    out = ev.score_contradictions(records, ref)
    assert counts(out["llm_only"]["record_level"]) == {"tp": 0, "fp": 0, "fn": 2, "tn": 1}
    assert counts(out["system"]["record_level"]) == {"tp": 2, "fp": 0, "fn": 0, "tn": 1}
    assert ev.predicted_conflicts(data_gap.event, "system") == {}


def test_proposed_lines_are_not_scored(tmp_path):
    records = [eval_record(raw_record(1), contradictions=ASSET)]
    ref = reference(tmp_path, records, [{"record_id": "PLANTGUARD-00001", "label": "genuine", "fields": ["asset"], "review_status": "proposed"}])
    out = ev.score_contradictions(records, ref)
    assert out["coverage"]["scored"] == 0 and out["coverage"]["proposed_references"] == 1
    assert counts(out["llm_only"]["record_level"]) == {"tp": 0, "fp": 0, "fn": 0, "tn": 0}


# --- leakage scan -------------------------------------------------------------------------


def results_text(records):
    return jsonl(r.result.model_dump(mode="json") for r in records)


def test_leakage_scan_clean_on_normal_outputs():
    records = [eval_record(raw_record(1)), eval_record(raw_record(2, probable_fault="leak"))]
    out = ev.scan_leakage(results_text(records), records, assessment_enabled=False)
    assert out["clean"] is True
    assert out["probable_fault_phrases_checked"] == 1  # "leak" is too short to check
    assert "missing_fields" not in out["label_keys_checked"]  # the code's own output field


def test_leakage_scan_finds_label_keys_and_phrases_but_reports_ids_only():
    phrase = "synthetic spindle bearing wear"
    leaked = eval_record(raw_record(1), contradictions=[{"field": "other", "description": f"Probably {phrase}."}])
    quoted = eval_record(raw_record(2, raw_text=f"Operator suspects {phrase}."), contradictions=[{"field": "other", "description": f"Text says {phrase}."}])
    text = results_text([leaked, quoted]) + json.dumps({"ground_truth": {}}) + "\n"
    out = ev.scan_leakage(text, [leaked, quoted], assessment_enabled=False)
    assert out["label_keys_found"] == ["ground_truth"]
    assert out["records_with_label_phrase_in_output"] == ["PLANTGUARD-00001"]
    assert out["phrases_also_in_input_text"] == 1
    assert out["clean"] is False
    assert phrase not in json.dumps(out)


def test_leakage_scan_checks_only_ground_truth_when_assessment_is_enabled():
    records = [eval_record(raw_record(1))]
    out = ev.scan_leakage('{"priority": "P1"}', records, assessment_enabled=True)
    assert out["label_keys_checked"] == ["ground_truth"] and out["label_keys_found"] == []
