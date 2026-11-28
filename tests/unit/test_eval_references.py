"""Unit tests for evaluation.references: strict loading of synthetic reference files."""

import json

import pytest

from eval_helpers import confirmed, jsonl
from evaluation.references import (
    ContradictionReference,
    MissingFieldsAdjudication,
    ReferenceFileError,
    TextReadingsReference,
    load_reference,
)

TEXTS = {"PLANTGUARD-00001": "Pump hot, 80C.", "PLANTGUARD-00002": "All fine."}


def write(tmp_path, lines) -> object:
    path = tmp_path / "ref.jsonl"
    path.write_text(lines if isinstance(lines, str) else jsonl(lines), encoding="utf-8")
    return path


def test_missing_file_returns_none(tmp_path):
    assert load_reference(tmp_path / "absent.jsonl", TextReadingsReference, TEXTS) is None


def test_valid_file_loads_and_only_confirmed_lines_count(tmp_path):
    path = write(
        tmp_path,
        [
            confirmed("PLANTGUARD-00001", readings={"temp_c": 80.0}),
            {"record_id": "PLANTGUARD-00002", "readings": {}, "review_status": "proposed"},
        ],
    )
    ref = load_reference(path, TextReadingsReference, TEXTS)
    assert set(ref.entries) == set(TEXTS)
    assert list(ref.confirmed) == ["PLANTGUARD-00001"]
    assert ref.proposed_ids == ["PLANTGUARD-00002"]
    assert ref.confirmed["PLANTGUARD-00001"].readings.temp_c == 80.0
    assert len(ref.sha256) == 64


@pytest.mark.parametrize(
    "lines, message",
    [
        ("{not json\n", "not valid JSON"),
        (jsonl([confirmed("PLANTGUARD-00001"), confirmed("PLANTGUARD-00001")]), "duplicate record_id"),
        (jsonl([confirmed("PLANTGUARD-00009")]), "not in the dataset"),
        (jsonl([confirmed("PLANTGUARD-00001", surprise=1)]), "surprise"),
        (jsonl([{"record_id": "PLANTGUARD-00001", "review_status": "confirmed"}]), "needs a reviewer"),
        (jsonl([confirmed("PLANTGUARD-00001", readings={"temp_c": "hot"})]), "temp_c"),
        (jsonl([confirmed("PLANTGUARD-00001", context={"raw_text": "different text"})]), "does not match"),
    ],
)
def test_malformed_files_are_rejected_with_the_line(tmp_path, lines, message):
    with pytest.raises(ReferenceFileError, match=message) as info:
        load_reference(write(tmp_path, lines), TextReadingsReference, TEXTS)
    assert "line" in str(info.value)


def test_matching_context_is_accepted(tmp_path):
    path = write(tmp_path, [confirmed("PLANTGUARD-00001", context={"raw_text": TEXTS["PLANTGUARD-00001"]})])
    assert load_reference(path, TextReadingsReference, TEXTS).entries


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"label": None}, "needs a label"),
        ({"label": "genuine", "fields": [], "rationale": "x"}, "at least one field"),
        ({"label": "none", "fields": ["temp_c"]}, "cannot list fields"),
        ({"label": "genuine", "fields": ["asset"], "rationale": " "}, "needs a rationale"),
        ({"label": "ambiguous", "rationale": ""}, "needs a rationale"),
        ({"label": "genuine", "fields": ["asset", "asset"], "rationale": "x"}, "must not repeat"),
        ({"label": "genuine", "fields": ["colour"], "rationale": "x"}, "fields"),
    ],
)
def test_contradiction_label_rules(tmp_path, fields, message):
    with pytest.raises(ReferenceFileError, match=message):
        load_reference(write(tmp_path, [confirmed("PLANTGUARD-00001", **fields)]), ContradictionReference, TEXTS)


def test_contradiction_proposed_line_may_have_no_label_and_none_needs_no_rationale(tmp_path):
    path = write(
        tmp_path,
        [
            {"record_id": "PLANTGUARD-00001", "label": None, "review_status": "proposed"},
            confirmed("PLANTGUARD-00002", label="none"),
        ],
    )
    ref = load_reference(path, ContradictionReference, TEXTS)
    assert list(ref.confirmed) == ["PLANTGUARD-00002"]


def test_adjudication_needs_rationale_and_valid_fields(tmp_path):
    good = write(tmp_path, [confirmed("PLANTGUARD-00001", missing_fields=["temp_c"], rationale="value present")])
    assert load_reference(good, MissingFieldsAdjudication, TEXTS).confirmed
    for bad in ({"missing_fields": ["temp_c"]}, {"missing_fields": ["colour"], "rationale": "x"}):
        path = tmp_path / "bad.jsonl"
        path.write_text(json.dumps(confirmed("PLANTGUARD-00001", **bad)) + "\n", encoding="utf-8")
        with pytest.raises(ReferenceFileError):
            load_reference(path, MissingFieldsAdjudication, TEXTS)
