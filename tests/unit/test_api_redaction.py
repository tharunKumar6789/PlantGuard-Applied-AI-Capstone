"""M8 phase D.1: the masking of secret-shaped text in the API layer's own copies of a request
(src/capstone/api/redaction.py). Synthetic markers only."""

import dataclasses

import pytest

from capstone.api.redaction import MASK, redact
from capstone.api.service import NOT_ECHOED, scenario_copy_for_file
from capstone.workflows import offline


@pytest.mark.parametrize("secret", [
    "sk-" + "proj-" + "SYNTHETIC" * 3 + "1234",  # synthetic markers, split so no scanner flags them
    "sk-" + "SYNTHETIC" + "0" * 16,
    "AKIA" + "SYNTHETIC" + "0" * 7,
    "AIza" + "S" * 35,
    "ghp_" + "S" * 36,
    "xoxb-" + "SYNTHETIC-000000",
    "eyJSYNTHETIC0.eyJSYNTHETIC1.SYNTHETICsig0",
    "-----BEGIN RSA " + "PRIVATE KEY-----\nSYNTHETICSYNTHETIC\n-----END RSA " + "PRIVATE KEY-----",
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
    once, _ = redact("password is Hunter2-SYNTHETIC-PW and " + "sk-" + "proj-" + "SYNTHETIC" * 3 + "1234")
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


# ---------------------------------------------------------------- Phase 1 fix C-01: one secret masking for stored text


def test_secret_environment_values_are_masked_whatever_their_format(monkeypatch):
    monkeypatch.setenv("PLANTGUARD_API_KEY", "demo-key-for-tests-0123456789")
    monkeypatch.setenv("GEMINI_API_KEY", "plainlookingvalue99")
    monkeypatch.setenv("PLANT_DB_PASSWORD", "Correct Horse Battery")
    text, count = redact("Seal worn; keys demo-key-for-tests-0123456789 and plainlookingvalue99, Correct Horse Battery. Check.")
    assert text == f"Seal worn; keys {MASK} and {MASK}, {MASK}. Check." and count == 1


def test_short_environment_values_and_unrelated_variables_are_not_masked(monkeypatch):
    monkeypatch.setenv("PLANTGUARD_API_KEY", "short")  # below 8 characters: masking it would hit ordinary words
    monkeypatch.setenv("PLANTGUARD_STATE_DIR", "conveyor")  # not a secret variable name
    assert redact("short conveyor belt") == ("short conveyor belt", 0)


@pytest.mark.parametrize("phrase, value", [
    ("gsk_{}", "a1B2" * 10),
    ("GEMINI_API_KEY={}", "whatever-value-123"),
    ("the auth token: {}", "abcd1234efgh"),
    ("access_token = {}", "SYNTHETIC-ACCESS"),
    ("pwd: {}", "Hunter2-SYNTHETIC"),
])
def test_credential_formats_and_prefixed_labels_are_masked_and_punctuation_kept(phrase, value):
    text, count = redact("Oven door seal worn; " + phrase.format(value) + ". Please check.")
    assert value not in text and MASK in text and count == 1
    assert text.startswith("Oven door seal worn; ") and text.endswith(". Please check.")


@pytest.mark.parametrize("text", [
    r"See the manual at C:\manuals\pump.pdf and the log in /var/log/plantguard/x.log.",
    "Vibration 4.2 mm/s on VPW-PUMP-CENT-02, 72,000 INR, shift A 06:00-14:00, 2026-08-02.",
    "Use 24 h of history; flow 3.5 m3/h; 1/2 inch seal; criticality A: high; token ring cabinet warm.",
])
def test_paths_readings_and_technical_wording_are_kept_in_the_stored_copy(text):
    assert redact(text) == (text, 0)


def test_the_scenario_copy_masks_an_environment_secret(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "plain-looking-groq-value")
    copy = scenario_copy_for_file(scenario("Seal worn; use plain-looking-groq-value to log in."))
    assert copy.record["raw_text"] == f"Seal worn; use {MASK} to log in."


def test_the_decision_note_is_masked_before_it_reaches_the_runner_and_plain_notes_pass(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from capstone.api.service import PlantGuardService
    from capstone.workflows import team_runner as trn

    seen = []

    def decide_team_run(run_id, deps, checkpoints, **kwargs):
        seen.append(kwargs)
        state = {"run_id": run_id, "record_id": kwargs["record_id"], "team_status": "completed", "handoffs": [], "reviews": [],
                 "workflow": {"approval": {"decision": kwargs["decision"], "approver": kwargs["approver"], "note": kwargs["note"]},
                              "actions": [], "errors": []}}
        return SimpleNamespace(state=state, waiting=False, request=None, invocations=0)

    monkeypatch.setattr(trn, "decide_team_run", decide_team_run)
    monkeypatch.setenv("GEMINI_API_KEY", "plain-looking-gemini-value")
    service = PlantGuardService(tmp_path / "state", api_key="demo-key-for-tests-0123456789")

    @contextmanager
    def no_context(*args, **kwargs):
        yield SimpleNamespace(tracer=SimpleNamespace(trace_id="0" * 32), fallback_summaries=lambda: [], breakers={})

    service._traced = service._deps = no_context  # type: ignore[method-assign]
    common = dict(record_id="PLANTGUARD-98001", recommendation_hash="a" * 64, approver="Asha Rao", draft_hash=None)
    service.decide("RUN-000000000001", "reject", note="unsafe; password: Hunter9-SYNTH and plain-looking-gemini-value.", **common)
    service.decide("RUN-000000000002", "approve", note="Go ahead after the LOTO check at 06:00.", **common)
    assert seen[0]["note"] == f"unsafe; password: {MASK} and {MASK}." and seen[0]["approver"] == "Asha Rao"
    assert seen[1]["note"] == "Go ahead after the LOTO check at 06:00."  # ordinary notes are stored as typed
    assert seen[0]["record_id"] == "PLANTGUARD-98001" and seen[0]["recommendation_hash_value"] == "a" * 64
