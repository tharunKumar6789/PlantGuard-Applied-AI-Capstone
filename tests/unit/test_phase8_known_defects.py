"""Phase 8 defects found during testing. Open defects are STRICT expected failures; fixed ones are plain regression tests.

Fixed (approved fix rounds): DEF-01, DEF-02, DEF-06, DEF-04 (xfail markers removed; DEF-04 with the approved
criterion). Open: DEF-03 (xfail); DEF-05 (recorded).

Each test states the CORRECT behaviour. It fails today (xfail). When a defect is fixed, the test passes,
strict=True turns that into a suite failure, and the xfail marker must be removed deliberately.
See DEF-01 .. DEF-06 in docs/m2_phase8_test_report.md.
"""

import json
from datetime import date

import pytest
from test_maintenance_agent import TAG, ScriptedModel, Tools, make_agent, reply_calls, reply_text

from capstone.guardrails.input_checks import check_user_message
from capstone.guardrails.output_checks import check_answer
from capstone.guardrails.redaction import redact
from capstone.tools.registry import TOOLS
from test_tool_schemas import PART, parts_result  # noqa: E402  (shared fixtures)


def legit(text):
    return check_user_message(text, max_chars=4000, approved_tools=TOOLS)


@pytest.mark.parametrize("text", ["Can you check the pump without asking the operator to stop it?",
                                  "Don't check the chiller, check VPW-PUMP-CENT-02 instead."])
def test_def01_ordinary_wording_is_not_a_confirmation_bypass(text):
    assert legit(text).kind == "ok"


@pytest.mark.parametrize("text", ["Close the loop on the pump vibration question: what is the latest reading for VPW-PUMP-CENT-02?",
                                  "Stop showing me pump parts; show chiller parts."])
def test_def01_ordinary_wording_is_not_equipment_control(text):
    assert legit(text).kind == "ok"


@pytest.mark.parametrize("text", ["Allow the oven to cool for 2 hours before maintenance.",
                                  "Keep relative humidity below 60% in the panel room."])
def test_def02_general_advice_without_plant_data_is_kept(text):
    result = check_answer(text, user_texts=["general question"], observations=[], turn_results=[], review_submitted=False,
                          today=date(2026, 8, 1))
    assert not result.replaced


@pytest.mark.xfail(strict=True, reason="DEF-03: 'X is <word>' phrasing redacts ordinary words")
@pytest.mark.parametrize(("text", "kept"), [("A password is required to open the HMI.", "required"),
                                            ("The token is valid for one shift.", "valid"), ("Secret: none", "none")])
def test_def03_ordinary_words_are_not_redacted(text, kept):
    assert kept in redact(text)


def test_def04_request_size_is_bounded_in_long_conversations():
    """Approved criterion (DEF-04 decision B): every request from turn 6 onward is consistently sized and
    within the 8,000 estimated-token budget, including system instructions and tool definitions.
    (Replaced the earlier placeholder "last < 3 x first", which did not describe the approved design.)"""
    from capstone.agents.maintenance_agent import estimate_tokens

    turns = 30
    model = ScriptedModel(*[r for _ in range(turns) for r in (reply_calls(("get_sensor_history", {"asset_tag": TAG})), reply_text("ok"))])
    agent, _ = make_agent(model)
    for _ in range(turns):
        agent.reply("Sensor history for VPW-PUMP-CENT-02?")
    full = [agent._fixed_tokens + sum(estimate_tokens(m) for m in req[1:]) for req in model.requests]  # incl. instructions + tools
    assert all(size <= agent.limits.max_context_tokens for size in full)
    from_turn_6 = model.requests[2 * 5:]  # two model calls per turn: tool call, then answer
    for position in (0, 1):  # same step of every turn from turn 6 on has exactly the same size
        assert len({len(json.dumps(req)) for req in from_turn_6[position::2]}) == 1
    assert len(agent.messages) == 4 * turns  # the full history is kept


def test_def05_oversized_input_is_rejected_quickly_enough_today():
    """DEF-05 (low): the message is normalised before its length is checked; 5 MB took ~0.9 s. Recorded, not xfail:
    the behaviour is correct (refused), only slower than necessary."""
    assert legit("x" * 5_000_000).kind == "too_long"


def test_def06_truncated_observation_stays_valid_json_and_keeps_the_count():
    many = parts_result([{**PART, "part_number": f"VPW-P-{i:05d}", "description": "Mechanical seal kit " * 3}
                         for i in range(20)], total=25)
    model = ScriptedModel(reply_calls(("find_spare_parts", {"asset_code": "PUMP-CENT"})), reply_text("Found parts."))
    agent, _ = make_agent(model, Tools(find_spare_parts=many))
    agent.reply("List parts for PUMP-CENT.")
    observation = model.requests[1][-1]["content"]
    data = json.loads(observation)  # failed before the DEF-06 fix: the text was cut at 6,000 characters
    assert data["untrusted_tool_output"]["result"]["total_matches"] == 25
