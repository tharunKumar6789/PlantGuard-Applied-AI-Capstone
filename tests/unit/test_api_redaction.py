"""M8 phase D.1: the masking of secret-shaped text in the API layer's own copies of a request
(src/capstone/api/redaction.py). Synthetic markers only."""

import dataclasses

import pytest

from capstone.api.redaction import MASK, redact
from capstone.api.service import NOT_ECHOED, scenario_copy_for_file
from capstone.workflows import offline


@pytest.mark.parametrize("secret", [
    "sk-proj-SYNTHETICSYNTHETICSYNTHETIC1234",
    "sk-SYNTHETIC0000000000000000",
    "AKIASYNTHETIC0000000",
    "AIza" + "S" * 35,
    "ghp_" + "S" * 36,
    "xoxb-SYNTHETIC-000000",
    "eyJSYNTHETIC0.eyJSYNTHETIC1.SYNTHETICsig0",
    "-----BEGIN RSA PRIVATE KEY-----\nSYNTHETICSYNTHETIC\n-----END RSA PRIVATE KEY-----",
])
def test_well_known_token_formats_are_masked(secret):
    text, count = redact(f"VPW-CNC-MILL-01 spindle noise; credential {secret} attached.")
    assert secret not in text and MASK in text and count == 1
    assert text.startswith("VPW-CNC-MILL-01 spindle noise; credential ") and text.endswith(" attached.")


@pytest.mark.parametrize("phrase, value", [
    ("my password is {}", "Hunter2-SYNTHETIC-PW"),
    ("Password: {}", "Synthetic.Pass.42"),
    ("passcode={}", "SYNTH-7781"),
    ("the api key is {}", "synthetic-demo-key-7f3a9c0d2e"),
    ("API_KEY = {}", "SYNTHETIC0123"),
    ("client secret: {}", "SyntheticClientSecret"),
    ("Bearer {}", "SYNTHETICbearer0123"),
    ("token was {}", "SYNTHETIC-TOKEN-1"),
])
def test_labelled_secrets_are_masked_and_the_label_and_the_rest_are_kept(phrase, value):
    text, count = redact("Oven door seal worn; " + phrase.format(value) + ". Please check.")
    assert value not in text and count == 1 and text.endswith(". Please check.")
    assert text.startswith("Oven door seal worn; ")


@pytest.mark.parametrize("text", [
    "VPW-CONV-BELT-01 drive pulley seals look worn; the PM-9000 overhaul is due.",
    "Shear pin is broken on VPW-HYD-PRESS-01, secret santa party is not relevant.",
    "Token ring network cabinet is warm; password reset form needed for the HMI user.",
    "Key switch on VPW-IND-OVEN-03 is stiff.",
    "",
])
def test_ordinary_maintenance_wording_is_left_alone(text):
    assert redact(text) == (text, 0)


def test_masking_is_idempotent():
    once, _ = redact("password is Hunter2-SYNTHETIC-PW and sk-proj-SYNTHETICSYNTHETICSYNTHETIC1234")
    assert redact(once) == (once, 0)


def scenario(raw_text):
    record = {"record_id": "PLANTGUARD-98001", "event_id": "VPW-E-098001", "source": "operator_report",
              "received_at": "2026-01-01T00:00:00Z", "raw_text": raw_text, "asset_code": "X", "asset_tag": "Y", "readings": None}
    return offline.OfflineScenario("api-98001", "test", record, dict(offline.EMPTY_EXTRACTION), "extractive")


def test_the_scenario_file_copy_masks_raw_text_only_and_never_changes_the_original():
    original = scenario("Seal worn; my password is Hunter2-SYNTHETIC-PW.")
    copy = scenario_copy_for_file(original)
    assert copy.record["raw_text"] == f"Seal worn; my password is {MASK}."
    assert original.record["raw_text"] == "Seal worn; my password is Hunter2-SYNTHETIC-PW."  # the workflow's record
    assert {k: v for k, v in copy.record.items() if k != "raw_text"} == {k: v for k, v in original.record.items() if k != "raw_text"}
    assert dataclasses.replace(copy, record=original.record) == original and copy.run_id == original.run_id


def test_a_scenario_without_secrets_is_written_unchanged():
    plain = scenario("Seal worn on the oven door.")
    assert scenario_copy_for_file(plain) is plain


def test_the_submit_response_never_carries_the_request_text_or_the_record():
    assert set(NOT_ECHOED) == {"record", "original_request", "request_text"}
