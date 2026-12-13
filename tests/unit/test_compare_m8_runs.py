"""scripts/compare_m8_runs.py: a re-run matches the committed final M8 run when only timings and trace IDs differ."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("compare_m8_runs", ROOT / "scripts" / "compare_m8_runs.py")
cm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cm)
REFERENCE = json.loads((ROOT / "evaluation" / "reports" / "m8_final" / "results.json").read_text(encoding="utf-8"))


def write(folder: Path, results: dict) -> Path:
    folder.mkdir(parents=True)
    (folder / "results.json").write_text(json.dumps(results), encoding="utf-8")
    return folder


def test_only_timings_and_trace_ids_may_differ():
    rerun = copy.deepcopy(REFERENCE)
    for case in rerun["cases"]:
        case["observation"]["duration_ms"] = 1.0
        if isinstance(case["observation"].get("trace"), dict):
            case["observation"]["trace"]["trace_id"] = "other"
    result = cm.compare(REFERENCE, rerun)
    assert result["matches"] and result["summary_identical"] and result["cases"] == len(REFERENCE["cases"])


def test_any_other_change_or_a_missing_case_is_reported():
    changed = copy.deepcopy(REFERENCE)
    first = changed["cases"][0]
    first["observation"]["outcome"] = "changed-by-test"
    missing = copy.deepcopy(REFERENCE)
    gone = missing["cases"].pop()["case_id"]
    assert cm.compare(REFERENCE, changed)["cases_differing_beyond_timing_and_trace_id"] == {
        first["case_id"]: [".observation.outcome"]}
    assert not cm.compare(REFERENCE, changed)["matches"]
    assert cm.compare(REFERENCE, missing)["cases_differing_beyond_timing_and_trace_id"] == {gone: ["(case missing)"]}


def test_the_command_line_exits_1_on_a_mismatch_and_writes_the_report(tmp_path):
    same = write(tmp_path / "same", REFERENCE)
    summary_changed = copy.deepcopy(REFERENCE)
    summary_changed["summary"] = {**summary_changed["summary"], "changed_by_test": True}
    other = write(tmp_path / "other", summary_changed)
    assert cm.main([str(same), "--out", str(tmp_path / "out")]) == 0
    assert cm.main([str(same), str(other)]) == 1
    report = json.loads((tmp_path / "out" / "comparison.json").read_text(encoding="utf-8"))
    assert report["runs"]["same"]["matches"] and report["reference"] == "evaluation/reports/m8_final/results.json"
