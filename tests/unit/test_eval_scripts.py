"""Unit tests for scripts/run_evaluation.py and scripts/make_review_worksheets.py (synthetic data)."""

import importlib.util
import json
from pathlib import Path

import pytest

from eval_helpers import GIT, RULES, RUN_ID, confirmed, jsonl, raw_record, result_for, write_run
from capstone.schemas import intake as s
from evaluation.references import (
    CONTRADICTIONS_FILE,
    TEXT_READINGS_FILE,
    ContradictionReference,
    TextReadingsReference,
    load_reference,
)

ROOT = Path(__file__).resolve().parents[2]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run_evaluation = load_script("run_evaluation")
worksheets = load_script("make_review_worksheets")


# --- run_evaluation.py ----------------------------------------------------------------------


@pytest.fixture
def synthetic_run(tmp_path):
    raws = [raw_record(1), raw_record(2, missing=["vibration_mm_s"])]
    write_run(tmp_path, raws, [result_for(r) for r in raws])
    return tmp_path, raws


def cli_args(root, *extra):
    return [
        "--run-id", RUN_ID,
        "--runs-dir", str(root / "runs"),
        "--records", str(root / "data" / "records.jsonl"),
        "--reference-dir", str(root / "refs"),
        "--out-dir", str(root / "out"),
        *extra,
    ]


def test_cli_writes_reports_and_returns_2_when_references_are_missing(synthetic_run, capsys):
    root, _ = synthetic_run
    code = run_evaluation.main(cli_args(root), git_info=lambda: GIT)
    out, err = capsys.readouterr()
    assert code == 2
    assert "reference files are missing" in err
    folders = list((root / "out").iterdir())
    assert len(folders) == 1 and folders[0].name.startswith(RUN_ID)
    assert {p.name for p in folders[0].iterdir()} == {"evaluation.json", "evaluation.md"}
    assert "exact-set accuracy 0.5" in out


def test_cli_returns_0_with_complete_confirmed_references(synthetic_run):
    root, raws = synthetic_run
    refs = root / "refs"
    refs.mkdir()
    ids = [r["record_id"] for r in raws]
    (refs / TEXT_READINGS_FILE).write_text(jsonl(confirmed(i, readings={}) for i in ids), encoding="utf-8")
    (refs / CONTRADICTIONS_FILE).write_text(jsonl(confirmed(i, label="none") for i in ids), encoding="utf-8")
    assert run_evaluation.main(cli_args(root), git_info=lambda: GIT) == 0


@pytest.mark.parametrize("extra", [["--run-id", "../bad"], ["--tolerance", "-1"]])
def test_cli_errors_return_1(synthetic_run, capsys, extra):
    root, _ = synthetic_run
    assert run_evaluation.main(cli_args(root, *extra), git_info=lambda: GIT) == 1
    assert "error:" in capsys.readouterr().err


def test_cli_reports_a_malformed_reference_file(synthetic_run, capsys):
    root, _ = synthetic_run
    (root / "refs").mkdir()
    (root / "refs" / TEXT_READINGS_FILE).write_text("{oops\n", encoding="utf-8")
    assert run_evaluation.main(cli_args(root), git_info=lambda: GIT) == 1
    assert "not valid JSON" in capsys.readouterr().err


# --- make_review_worksheets.py ---------------------------------------------------------------


def intake_of(**overrides):
    return s.parse_intake(raw_record(1, **overrides), RULES)[0]


def test_text_without_digits_is_drafted_as_nothing_stated():
    text_line, contra_line = worksheets.draft_entries(intake_of(raw_text="Spindle sounds rough."))
    assert text_line["readings"] == {"vibration_mm_s": None, "temp_c": None, "pressure_bar": None, "current_a": None}
    assert text_line["note"].startswith("auto: no digits")
    assert text_line["review_status"] == contra_line["review_status"] == "proposed"
    assert contra_line["label"] is None and contra_line["fields"] == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Vib at 2.0 mm/s on the DE bearing", {"vibration_mm_s": 2.0}),
        ("CHILLER-03 LOW REFRIGERANT PRESSURE ALARM - 1.2 BAR", {"pressure_bar": 1.2}),
        ("ALARM: CONV-BELT-02 MOTOR OVERLOAD TRIP. CURRENT 45A.", {"current_a": 45.0}),
        ("ANOMALY: IND-OVEN-01 TEMP SENSOR ERROR -273.15C", {"temp_c": -273.15}),
        ("Pump temp 88.5C, limit 90C", {"temp_c": 88.5}),
        ("OIL TEMP EXCEEDED 115C - EMERGENCY SHUTDOWN", {}),  # threshold wording: candidate only
        ("TAG=CNC_MILL_01_VIB_DE on OVEN-04 cell 3", {}),  # tag numbers are not readings
    ],
)
def test_candidate_finder_prefills_only_plain_values(text, expected):
    text_line, _ = worksheets.draft_entries(intake_of(raw_text=text))
    assert {k: v for k, v in text_line["readings"].items() if v is not None} == expected


def test_threshold_and_other_units_are_listed_as_candidates():
    text_line, _ = worksheets.draft_entries(intake_of(raw_text="oil temp exceeded 95C, line at 45 psi"))
    candidates = text_line["context"]["candidates"]
    assert any("temp_c=95" in c and "may be a limit" in c for c in candidates)
    assert any("psi" in c and "convert manually" in c for c in candidates)


def test_worksheets_are_blind_complete_and_loadable(tmp_path, capsys):
    raws = [raw_record(1, raw_text="Temp 50C."), raw_record(2, probable_fault="synthetic secret fault label")]
    nested = raw_record(3)
    nested["readings"] = {**nested["readings"], "ground_truth": nested.pop("ground_truth")}
    records = tmp_path / "records.jsonl"
    records.write_text(jsonl([*raws, nested]), encoding="utf-8")
    before = records.read_bytes()
    out = tmp_path / "refs"
    assert worksheets.main(["--records", str(records), "--out-dir", str(out)]) == 0
    assert records.read_bytes() == before
    texts = {r["record_id"]: r["raw_text"] for r in [*raws, nested]}
    text_ref = load_reference(out / TEXT_READINGS_FILE, TextReadingsReference, texts)
    contra_ref = load_reference(out / CONTRADICTIONS_FILE, ContradictionReference, texts)
    assert set(text_ref.entries) == set(contra_ref.entries) == set(texts)
    assert text_ref.confirmed == {} and contra_ref.confirmed == {}
    written = (out / TEXT_READINGS_FILE).read_text(encoding="utf-8") + (out / CONTRADICTIONS_FILE).read_text(encoding="utf-8")
    for leaked in ("ground_truth", "probable_fault", "synthetic secret fault label", "missing_fields", "priority", "extraction", "text_readings"):
        assert leaked not in written
    assert json.loads(written.splitlines()[0])["readings"]["temp_c"] == 50.0
    assert "wrote 3 proposed lines" in capsys.readouterr().out


def test_worksheets_never_overwrite_existing_files(tmp_path, capsys):
    records = tmp_path / "records.jsonl"
    records.write_text(jsonl([raw_record(1)]), encoding="utf-8")
    out = tmp_path / "refs"
    out.mkdir()
    (out / CONTRADICTIONS_FILE).write_text("human work\n", encoding="utf-8")
    assert worksheets.main(["--records", str(records), "--out-dir", str(out)]) == 1
    assert "refusing to overwrite" in capsys.readouterr().err
    assert (out / CONTRADICTIONS_FILE).read_text(encoding="utf-8") == "human work\n"
    assert not (out / TEXT_READINGS_FILE).exists()
