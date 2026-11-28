"""End-to-end tests for evaluation.runner and evaluation.report on a synthetic run folder."""

import hashlib
import json

import pytest

from eval_helpers import CONFIG, GIT, RUN_ID, confirmed, jsonl, raw_record, result_for, write_run
from evaluation import runner
from evaluation.references import CONTRADICTIONS_FILE, TEXT_READINGS_FILE
from evaluation.report import render_json, render_markdown


def synthetic_raws():
    return [
        raw_record(0, raw_text="Tuning record, 2.0 mm/s."),  # 00000 and 00001 are tuning ids
        raw_record(1, readings=dict(vibration_mm_s=1.0, temp_c=30.0, pressure_bar=None, current_a=None), missing=["current_a"]),
        raw_record(12, raw_text="Mill 4 tripped.", missing=["vibration_mm_s"]),
    ]


def synthetic_results(raws):
    return [
        result_for(raws[0], text_readings={"vibration_mm_s": 2.0}),
        result_for(raws[1]),
        result_for(raws[2], text_asset_reference="mill 4", contradictions=[{"field": "asset", "description": "Text names mill 4."}]),
    ]


@pytest.fixture
def project(tmp_path):
    raws = synthetic_raws()
    run_dir = write_run(tmp_path, raws, synthetic_results(raws))
    refs = tmp_path / "refs"
    refs.mkdir()
    return tmp_path, run_dir, refs, raws


def write_complete_references(refs):
    (refs / TEXT_READINGS_FILE).write_text(
        jsonl(
            [
                confirmed("PLANTGUARD-00000", readings={"vibration_mm_s": 2.0}),
                confirmed("PLANTGUARD-00001", readings={}),
                confirmed("PLANTGUARD-00012", readings={}),
            ]
        ),
        encoding="utf-8",
    )
    (refs / CONTRADICTIONS_FILE).write_text(
        jsonl(
            [
                confirmed("PLANTGUARD-00000", label="none"),
                confirmed("PLANTGUARD-00001", label="none"),
                confirmed("PLANTGUARD-00012", label="genuine", fields=["asset"], rationale="mill 4 vs mill 1"),
            ]
        ),
        encoding="utf-8",
    )


def run_eval(root, run_dir, refs, **kwargs):
    return runner.evaluate(run_dir, base_config=CONFIG.intake, reference_dir=refs, project_root=root, git_info=lambda: GIT, **kwargs)


def test_evaluates_all_sections_with_and_without_tuning_records(project):
    root, run_dir, refs, _ = project
    write_complete_references(refs)
    evaluation = run_eval(root, run_dir, refs)
    report = evaluation.report
    assert evaluation.eval_id.startswith(f"{RUN_ID}__") and len(evaluation.eval_id) == len(RUN_ID) + 10
    assert report["checks"]["references_complete"] is True
    assert report["checks"]["leakage"]["clean"] is True
    assert report["checks"]["stored_vs_recomputed_missing_fields"] == []
    assert report["options"]["tuning_record_ids"] == ["PLANTGUARD-00000", "PLANTGUARD-00001"]
    assert report["options"]["pressure_classes"] == ["AIR-COMP", "CHILLER", "HYD-PRESS", "PUMP-CENT"]
    all_r, no_tuning = report["results"]["all_records"], report["results"]["excluding_tuning_records"]
    assert all_r["records"] == 3 and no_tuning["records"] == 1
    assert all_r["missing_fields"]["as_labelled"]["exact_set"] == {"matched": 2, "total": 3, "accuracy": 0.6667}
    assert all_r["text_readings"]["micro"]["tp"] == 1 and no_tuning["text_readings"]["micro"]["tp"] == 0
    assert all_r["contradictions"]["llm_only"]["record_level"]["tp"] == 1
    assert all_r["contradictions"]["system"]["record_level"]["tp"] == 1
    assert len(report["disclosures"]) == 2 and "PLANTGUARD-00009" in report["disclosures"][0]
    assert report["provenance"]["evaluator_git"] == GIT and report["provenance"]["records_path"] == "data/records.jsonl"


def test_reports_are_byte_identical_on_rerun_and_inputs_unchanged(project, tmp_path):
    root, run_dir, refs, _ = project
    write_complete_references(refs)
    files = [root / "data" / "records.jsonl", run_dir / "manifest.json", run_dir / "results.jsonl", *refs.iterdir()]
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    first = runner.write_reports(run_eval(root, run_dir, refs), tmp_path / "out1")
    second = runner.write_reports(run_eval(root, run_dir, refs), tmp_path / "out2")
    assert first.name == second.name
    for name in (runner.JSON_REPORT, runner.MARKDOWN_REPORT):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files} == before
    assert not list(first.glob("*.tmp"))
    assert json.loads((first / runner.JSON_REPORT).read_text(encoding="utf-8"))["warning"] == runner.WARNING


def test_eval_id_changes_when_a_reference_changes(project):
    root, run_dir, refs, _ = project
    write_complete_references(refs)
    first = run_eval(root, run_dir, refs).eval_id
    path = refs / TEXT_READINGS_FILE
    path.write_text(path.read_text(encoding="utf-8").replace('"readings": {}', '"readings": {}, "note": "x"', 1), encoding="utf-8")
    assert run_eval(root, run_dir, refs).eval_id != first


def test_missing_references_are_reported_as_incomplete(project):
    root, run_dir, refs, _ = project
    report = run_eval(root, run_dir, refs).report
    assert report["checks"]["references_complete"] is False
    assert report["results"]["all_records"]["text_readings"]["available"] is False
    assert report["results"]["all_records"]["contradictions"]["available"] is False
    assert report["provenance"]["references"]["text_readings"] is None
    md = render_markdown(report)
    assert "Not scored: text readings reference not found." in md


def test_refuses_when_records_changed_since_the_run(project):
    root, run_dir, refs, raws = project
    path = root / "data" / "records.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(runner.EvaluationError, match="records_sha256"):
        run_eval(root, run_dir, refs)


def test_refuses_an_incomplete_run(tmp_path):
    raws = synthetic_raws()
    run_dir = write_run(tmp_path, raws, synthetic_results(raws)[:2])
    with pytest.raises(runner.EvaluationError, match="incomplete"):
        run_eval(tmp_path, run_dir, tmp_path)


def test_failed_results_are_counted_and_latest_line_wins(tmp_path):
    raws = synthetic_raws()
    results = synthetic_results(raws)
    run_dir = write_run(tmp_path, raws, [result_for(raws[1], failed=True), *results])
    with (run_dir / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"cut off\n')
    report = run_eval(tmp_path, run_dir, tmp_path).report
    assert report["checks"]["results_failed"] == []  # the later ok line replaced the failure
    assert report["checks"]["unreadable_result_lines"] == 1

    run_dir2 = write_run(tmp_path / "b", raws, [*results[:2], result_for(raws[2], failed=True)])
    report2 = run_eval(tmp_path / "b", run_dir2, tmp_path).report
    assert report2["checks"]["results_failed"] == ["PLANTGUARD-00012"]
    assert report2["results"]["all_records"]["missing_fields"]["coverage"]["scored"] == 2


def test_rules_and_pressure_classes_come_from_the_manifest(project):
    root, run_dir, refs, _ = project
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["fingerprint"]["intake_rules"]["pressure_classes"] = ["CNC-MILL"]
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    report = run_eval(root, run_dir, refs).report
    assert report["options"]["pressure_classes"] == ["CNC-MILL"]
    # The stored events were built without CNC pressure; recomputing with the manifest rules differs.
    assert report["checks"]["stored_vs_recomputed_missing_fields"]
    del manifest["fingerprint"]["intake_rules"]["plausibility"]
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(runner.EvaluationError, match="intake_rules"):
        run_eval(root, run_dir, refs)


def test_run_dir_for_rejects_bad_ids(tmp_path):
    with pytest.raises(runner.EvaluationError, match="not a valid run id"):
        runner.run_dir_for(tmp_path, "../escape")
    with pytest.raises(runner.EvaluationError, match="not found"):
        runner.run_dir_for(tmp_path, RUN_ID)


def test_renderers_are_deterministic_and_show_key_sections(project):
    root, run_dir, refs, _ = project
    write_complete_references(refs)
    report = run_eval(root, run_dir, refs).report
    assert render_json(report) == render_json(json.loads(render_json(report)))
    md = render_markdown(report)
    assert md.startswith("# PlantGuard M1 intake evaluation\n") and md.endswith("\n")
    for heading in ("## Disclosures", "## Integrity checks", "As labelled (headline)", "Normalised", "### Excluding tuning records", "llm_only: per record", "system: per field"):
        assert heading in md
    assert runner.WARNING in md
    assert "PLANTGUARD-00012" in md  # listed as a missing_fields false negative
