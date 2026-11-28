"""Unit tests for scripts/import_review_workbook.py on synthetic records and workbooks."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook

from eval_helpers import RULES, jsonl, raw_record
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
    sys.modules[name] = module  # dataclasses look up their module while the script loads
    spec.loader.exec_module(module)
    return module


imp = load_script("import_review_workbook")
worksheets = load_script("make_review_worksheets")

SECRET_FAULT = "synthetic hidden impeller fault"
RAWS = [
    raw_record(1, raw_text="Temp 50C on mill 1, vib 2.0 mm/s."),
    raw_record(2, raw_text="Mill 4 tripped.", probable_fault=SECRET_FAULT),
    raw_record(3, raw_text="Pump noisy.", asset_code="PUMP-CENT", readings=None),
]
IDS = [r["record_id"] for r in RAWS]


def context_cells(line):
    ctx = line["context"]
    readings = ctx["readings"]
    return {
        "record_id": line["record_id"],
        "source": ctx["source"],
        "asset_tag": ctx["asset_tag"],
        "raw_text": ctx["raw_text"],
        "readings block": "ABSENT" if readings is None else "present",
        **{f"structured {k}": None if readings is None else readings[k] for k in imp.READINGS},
    }


def write_workbook(path, text_lines, contra_lines, text_edits=None, contra_edits=None, extra_rows=()):
    """A workbook with the real layout; edits map record_id -> {column: value}."""
    wb = Workbook()
    wb.active.title = "Instructions"
    for name, header, lines, edits, editable in [
        (imp.TEXT_SHEET, imp.TEXT_HEADER, text_lines, text_edits or {}, lambda l: {
            "finder candidates (hints only)": "; ".join(l["context"]["candidates"]),
            "draft note": l["note"],
            **{f"TEXT STATES {k}": l["readings"][k] for k in imp.READINGS},
            "rationale": "", "decision": "Pending", "reviewer": ""}),
        (imp.CONTRA_SHEET, imp.CONTRA_HEADER, contra_lines, contra_edits or {}, lambda l: {
            "label": "", "field 1": "", "field 2": "", "rationale": "", "decision": "Pending", "reviewer": ""}),
    ]:
        ws = wb.create_sheet(name)
        ws.append(list(header))
        for line in lines:
            row = {**context_cells(line), **editable(line), **edits.get(line["record_id"], {})}
            ws.append([row[c] for c in header])
        for sheet, row in extra_rows:
            if sheet == name:
                ws.append(row)
    wb.save(path)


@pytest.fixture
def setup(tmp_path):
    records = tmp_path / "records.jsonl"
    records.write_text(jsonl(RAWS), encoding="utf-8")
    refs = tmp_path / "refs"
    refs.mkdir()
    drafts = [worksheets.draft_entries(s.parse_intake(r, RULES)[0]) for r in RAWS]
    text_lines, contra_lines = [d[0] for d in drafts], [d[1] for d in drafts]
    (refs / TEXT_READINGS_FILE).write_text(jsonl(text_lines), encoding="utf-8")
    (refs / CONTRADICTIONS_FILE).write_text(jsonl(contra_lines), encoding="utf-8")
    return tmp_path, records, refs, text_lines, contra_lines


def run(setup, capsys, *extra, text_edits=None, contra_edits=None, extra_rows=()):
    tmp, records, refs, text_lines, contra_lines = setup
    workbook = refs / imp.WORKBOOK_FILE
    if not workbook.exists():
        write_workbook(workbook, text_lines, contra_lines, text_edits, contra_edits, extra_rows)
    args = ["--records", str(records), "--reference-dir", str(refs), *extra]
    code = imp.main(args, project_root=ROOT)
    out, err = capsys.readouterr()
    return code, out, err


def hashes(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir()) if p.is_file()}


def candidates(refs):
    folder = refs / imp.CANDIDATE_DIR
    return {name: [json.loads(l) for l in (folder / name).read_text(encoding="utf-8").splitlines()]
            for name in (TEXT_READINGS_FILE, CONTRADICTIONS_FILE)}


CONFIRM_TEXT = {"decision": "Confirmed", "reviewer": "A. Reviewer", "rationale": "50 is a reading."}
CONFIRM_GENUINE = {"label": "genuine", "field 1": "asset", "rationale": "Text names mill 4, record is mill 01.",
                   "decision": "Confirmed", "reviewer": "A. Reviewer"}


# --- valid imports --------------------------------------------------------------------------


def test_confirmed_rows_are_imported_into_separate_candidate_files(setup, capsys):
    tmp, records, refs, text_lines, contra_lines = setup
    text_edits = {IDS[0]: {**CONFIRM_TEXT, "TEXT STATES temp_c": 50, "TEXT STATES vibration_mm_s": "2.0"}}
    contra_edits = {IDS[1]: CONFIRM_GENUINE, IDS[0]: {"label": "none", "decision": "Confirmed", "reviewer": "B"}}
    write_workbook(refs / imp.WORKBOOK_FILE, text_lines, contra_lines, text_edits, contra_edits)
    before = hashes(refs)
    code, out, err = run(setup, capsys)
    assert code == 0, err
    assert hashes(refs) == before  # originals and workbook untouched
    assert "Text Reading Review: 3 rows - ready 1, pending 2" in out
    assert "Contradiction Review: 3 rows - ready 2, pending 1" in out
    texts = {r: e for r, e in zip(IDS, candidates(refs)[TEXT_READINGS_FILE], strict=True)}
    assert texts[IDS[0]]["review_status"] == "confirmed" and texts[IDS[0]]["reviewer"] == "A. Reviewer"
    assert texts[IDS[0]]["readings"] == {"vibration_mm_s": 2.0, "temp_c": 50.0, "pressure_bar": None, "current_a": None}
    assert texts[IDS[0]]["note"] == "50 is a reading." and texts[IDS[0]]["context"] == text_lines[0]["context"]
    contras = {e["record_id"]: e for e in candidates(refs)[CONTRADICTIONS_FILE]}
    assert contras[IDS[1]] | {"context": None} == {
        "record_id": IDS[1], "label": "genuine", "fields": ["asset"], "rationale": CONFIRM_GENUINE["rationale"],
        "reviewer": "A. Reviewer", "review_status": "confirmed", "context": None}
    assert contras[IDS[0]]["label"] == "none" and contras[IDS[0]]["fields"] == []
    raw_texts = {r["record_id"]: r["raw_text"] for r in RAWS}
    folder = refs / imp.CANDIDATE_DIR
    assert set(load_reference(folder / TEXT_READINGS_FILE, TextReadingsReference, raw_texts).confirmed) == {IDS[0]}
    assert set(load_reference(folder / CONTRADICTIONS_FILE, ContradictionReference, raw_texts).confirmed) == {IDS[0], IDS[1]}


def test_rows_may_be_sorted_and_unconfirmed_rows_keep_their_draft_line(setup, capsys):
    tmp, records, refs, text_lines, contra_lines = setup
    # A filled-in but Pending row, and a Needs discussion row, are never confirmed.
    text_edits = {IDS[0]: {"TEXT STATES temp_c": 99, "reviewer": "A", "decision": "Pending"},
                  IDS[1]: {"decision": "Needs discussion", "reviewer": "A"}, IDS[2]: {"decision": None}}
    contra_edits = {IDS[1]: {**CONFIRM_GENUINE, "decision": "needs discussion"}}
    write_workbook(refs / imp.WORKBOOK_FILE, text_lines[::-1], contra_lines[::-1], text_edits, contra_edits)
    code, out, err = run(setup, capsys)
    assert code == 0, err
    assert "ready 0, pending 2, needs discussion 1, invalid 0" in out
    written = candidates(refs)
    assert written[TEXT_READINGS_FILE] == text_lines  # unchanged drafts, original order
    assert written[CONTRADICTIONS_FILE] == contra_lines
    assert all(line["review_status"] == "proposed" for lines in written.values() for line in lines)


def test_dry_run_counts_and_writes_nothing(setup, capsys):
    tmp, records, refs, text_lines, contra_lines = setup
    write_workbook(refs / imp.WORKBOOK_FILE, text_lines, contra_lines, {IDS[0]: CONFIRM_TEXT},
                   {IDS[0]: {"decision": "Confirmed"}})  # missing label and reviewer
    code, out, err = run(setup, capsys, "--dry-run")
    assert code == 1
    assert "Text Reading Review: 3 rows - ready 1, pending 2, needs discussion 0, invalid 0" in out
    assert "Contradiction Review: 3 rows - ready 0, pending 2, needs discussion 0, invalid 1" in out
    assert not (refs / imp.CANDIDATE_DIR).exists()

    (refs / imp.WORKBOOK_FILE).unlink()
    write_workbook(refs / imp.WORKBOOK_FILE, text_lines, contra_lines, {IDS[0]: CONFIRM_TEXT})
    code, out, _ = run(setup, capsys, "--dry-run")
    assert code == 0 and "dry run: nothing written." in out
    assert not (refs / imp.CANDIDATE_DIR).exists()


# --- invalid confirmed rows -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("edits", "message"),
    [
        ({"reviewer": ""}, "need a reviewer name"),
        ({"reviewer": "   "}, "need a reviewer name"),
        ({"label": ""}, "need a label"),
        ({"label": "maybe"}, "label 'maybe' is not one of"),
        ({"field 1": ""}, "label genuine needs at least field 1"),
        ({"field 1": "pressure"}, "field 1 'pressure' is not one of"),
        ({"field 2": "asset"}, "field 1 and field 2 must be different"),
        ({"field 1": "", "field 2": "asset"}, "field 2 is filled in but field 1 is empty"),
        ({"label": "none"}, "label none must leave field 1 and field 2 empty"),
        ({"rationale": ""}, "label genuine needs a rationale"),
        ({"label": "ambiguous", "field 1": "", "rationale": " "}, "label ambiguous needs a rationale"),
    ],
)
def test_invalid_confirmed_contradiction_rows_are_rejected(setup, capsys, edits, message):
    code, out, err = run(setup, capsys, contra_edits={IDS[1]: {**CONFIRM_GENUINE, **edits}})
    assert code == 1
    assert f"INVALID:   {IDS[1]} (Contradiction Review): " in err and message in err
    assert "Nothing was written" in err and not (setup[2] / imp.CANDIDATE_DIR).exists()


@pytest.mark.parametrize(
    ("edits", "message"),
    [
        ({"reviewer": None}, "need a reviewer name"),
        ({"TEXT STATES temp_c": "about fifty"}, "'TEXT STATES temp_c': expected a number"),
        ({"TEXT STATES current_a": True}, "'TEXT STATES current_a': expected a number"),
        ({"decision": "Done"}, "decision 'Done' is not one of"),
    ],
)
def test_invalid_text_reading_rows_are_rejected(setup, capsys, edits, message):
    code, _, err = run(setup, capsys, text_edits={IDS[0]: {**CONFIRM_TEXT, **edits}})
    assert code == 1 and f"{IDS[0]} (Text Reading Review): " in err and message in err


def test_confirmed_text_row_may_state_no_readings_and_no_rationale(setup, capsys):
    blank = {f"TEXT STATES {k}": None for k in imp.READINGS}
    code, _, err = run(setup, capsys, text_edits={IDS[1]: {**blank, "decision": "Confirmed", "reviewer": "A"}})
    assert code == 0, err
    line = candidates(setup[2])[TEXT_READINGS_FILE][1]
    assert line["review_status"] == "confirmed" and set(line["readings"].values()) == {None} and line["note"] == ""


# --- sheet structure ------------------------------------------------------------------------


def test_duplicate_missing_and_unknown_record_ids_are_rejected(setup, capsys):
    tmp, records, refs, text_lines, contra_lines = setup
    dup = [{**context_cells(contra_lines[0]), "decision": "Pending"}.get(c) for c in imp.CONTRA_HEADER]
    unknown = [("PLANTGUARD-09999" if c == "record_id" else "x") for c in imp.CONTRA_HEADER]
    write_workbook(refs / imp.WORKBOOK_FILE, text_lines[:2], contra_lines, extra_rows=[
        (imp.CONTRA_SHEET, dup), (imp.CONTRA_SHEET, unknown)])
    code, _, err = run(setup, capsys)
    assert code == 1
    assert f"{IDS[0]} (Contradiction Review): appears 2 times" in err
    assert f"{IDS[2]} (Text Reading Review): missing from the sheet" in err
    assert "PLANTGUARD-09999 (Contradiction Review): record_id is not in the draft reference file" in err


@pytest.mark.parametrize(
    "edits",
    [{"raw_text": "Mill 1 tripped."}, {"asset_tag": "VPW-CNC-MILL-02"}, {"structured temp_c": 41.0}, {"readings block": "ABSENT"}],
)
def test_edited_grey_columns_are_rejected(setup, capsys, edits):
    code, _, err = run(setup, capsys, contra_edits={IDS[1]: edits})
    assert code == 1 and f"{IDS[1]} (Contradiction Review): grey column" in err


def test_renamed_or_extra_columns_stop_the_import(setup, capsys):
    tmp, records, refs, text_lines, contra_lines = setup
    write_workbook(refs / imp.WORKBOOK_FILE, text_lines, contra_lines)
    from openpyxl import load_workbook

    wb = load_workbook(refs / imp.WORKBOOK_FILE)
    wb[imp.CONTRA_SHEET].cell(row=1, column=len(imp.CONTRA_HEADER) + 1, value="gemini prediction")
    wb.save(refs / imp.WORKBOOK_FILE)
    code, _, err = run(setup, capsys)
    assert code == 1 and "columns were renamed, moved or added" in err

    write_workbook(refs / imp.WORKBOOK_FILE, text_lines, contra_lines)  # fresh copy, header intact
    wb = load_workbook(refs / imp.WORKBOOK_FILE)
    wb[imp.CONTRA_SHEET].cell(row=3, column=len(imp.CONTRA_HEADER) + 2, value="pasted model output")
    wb.save(refs / imp.WORKBOOK_FILE)
    code, _, err = run(setup, capsys)
    assert code == 1 and "row 3: data outside the review columns" in err


def test_missing_sheet_or_workbook_is_an_error(setup, capsys):
    code, _, err = run(setup, capsys, "--workbook", str(setup[0] / "nope.xlsx"))
    assert code == 1 and "error:" in err
    wb = Workbook()
    wb.active.title = imp.TEXT_SHEET
    wb.save(setup[2] / imp.WORKBOOK_FILE)
    code, _, err = run(setup, capsys)
    assert code == 1 and "sheet 'Text Reading Review': columns were renamed" in err


# --- leaks and safety -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rationale", "message"),
    [
        ("probable_fault says impeller", "mentions 'probable_fault'"),
        ("Gemini also flagged mill 4.", "mentions 'Gemini'"),
        ("groq said asset", "mentions 'groq'"),
        (f"Looks like a {SECRET_FAULT.upper()}.", "repeats the record's answer-key fault label"),
    ],
)
def test_answer_keys_and_llm_output_cannot_enter_reference_files(setup, capsys, rationale, message):
    code, _, err = run(setup, capsys, contra_edits={IDS[1]: {**CONFIRM_GENUINE, "rationale": rationale}})
    assert code == 1 and f"{IDS[1]} (Contradiction Review): " in err and message in err
    assert not (setup[2] / imp.CANDIDATE_DIR).exists()


def test_candidate_lines_only_carry_reference_fields(setup, capsys):
    code, _, err = run(setup, capsys, text_edits={IDS[0]: CONFIRM_TEXT}, contra_edits={IDS[1]: CONFIRM_GENUINE})
    assert code == 0, err
    written = candidates(setup[2])
    allowed = {TEXT_READINGS_FILE: set(TextReadingsReference.model_fields), CONTRADICTIONS_FILE: set(ContradictionReference.model_fields)}
    for name, lines in written.items():
        assert all(set(line) == allowed[name] for line in lines)
    text = json.dumps(list(written.values()))  # the lines only, not the file names
    for leaked in ("ground_truth", "probable_fault", SECRET_FAULT, "priority", "extraction", "text_readings"):
        assert leaked not in text


def test_originals_are_never_the_output_and_candidates_are_not_overwritten(setup, capsys):
    tmp, records, refs, *_ = setup
    code, _, err = run(setup, capsys, "--out-dir", str(refs))
    assert code == 1 and "must not be the reference folder" in err
    assert run(setup, capsys)[0] == 0
    code, _, err = run(setup, capsys)
    assert code == 1 and "already exist" in err
    assert run(setup, capsys, "--replace-candidates")[0] == 0


def test_drafts_that_are_already_confirmed_are_refused(setup, capsys):
    tmp, records, refs, text_lines, contra_lines = setup
    confirmed = [{**contra_lines[0], "label": "none", "reviewer": "A", "review_status": "confirmed"}, *contra_lines[1:]]
    (refs / CONTRADICTIONS_FILE).write_text(jsonl(confirmed), encoding="utf-8")
    code, _, err = run(setup, capsys)
    assert code == 1 and "already has confirmed lines" in err
