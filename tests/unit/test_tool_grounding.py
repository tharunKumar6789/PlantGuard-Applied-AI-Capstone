"""Regression tests for argument grounding (live finding: for "What would downtime on
VPW-PUMP-CENT-02 cost?" Gemini invented downtime_hours=1, which passed schema validation).

Every test goes through request_tool_decision with a mocked model reply, so it checks the real
path from the user's message to ready_calls. Offline; no keys, no network, nothing executed.
Today is the configured reference date, 2026-08-01 (a Saturday).
"""

import json
import types
from datetime import date

import pytest

from capstone import settings as cfg
from capstone.llm import grounding as g
from capstone.llm import tool_calling as tc
from capstone.tools.registry import TOOLS

SETTINGS = cfg.load_settings(environ={}, use_env_file=False)
SCHEMAS = [entry.schema for entry in TOOLS.values()]
TODAY = SETTINGS.intake.reference_date
TAG = "VPW-PUMP-CENT-02"


def raw_call(name, arguments, call_id="call_1"):
    return types.SimpleNamespace(id=call_id, type="function",
                                 function=types.SimpleNamespace(name=name, arguments=json.dumps(arguments)))


def decide(conversation, *calls, content=None):
    message = types.SimpleNamespace(content=content, tool_calls=list(calls))
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)], usage=None)
    return tc.request_tool_decision(conversation, SCHEMAS, settings=SETTINGS, completion=lambda **kw: reply,
                                    cost=lambda r: 0.0)


def accepted(conversation, name, arguments):
    decision = decide(conversation, raw_call(name, arguments))
    (call,) = decision.tool_calls
    assert call.problem is None, call.problem
    assert decision.ready_calls == (call,)


def rejected(conversation, name, arguments, *expected):
    decision = decide(conversation, raw_call(name, arguments))
    (call,) = decision.tool_calls
    assert call.problem is not None, f"{name} {arguments} should be rejected for {conversation!r}"
    for text in expected:
        assert text in call.problem, call.problem
    assert decision.ready_calls == ()  # a rejected call can never be executed
    return call.problem


# --- the downtime table from the requirement ------------------------------------------------


def test_asset_tag_only_rejects_invented_hours():
    problem = rejected("What would downtime on VPW-PUMP-CENT-02 cost?", "calculate_downtime_cost",
                       {"asset_tag": TAG, "downtime_hours": 1}, "unsupported arguments: downtime_hours=1: not stated")
    assert problem.endswith("Ask the user instead of guessing.")
    assert "asset_tag" not in problem  # the tag itself is grounded


def test_asset_tag_only_without_hours_is_still_a_schema_rejection():
    rejected("What would downtime on VPW-PUMP-CENT-02 cost?", "calculate_downtime_cost", {"asset_tag": TAG}, "no downtime given")


def test_hours_only_rejects_missing_or_invented_machine():
    question = "What would 6 hours of downtime cost?"
    rejected(question, "calculate_downtime_cost", {"downtime_hours": 6}, "exactly one of asset_tag or criticality")
    rejected(question, "calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG}, f"asset_tag='{TAG}': not stated")
    rejected(question, "calculate_downtime_cost", {"downtime_hours": 6, "criticality": "A"}, "criticality='A': not stated")


def test_hours_and_asset_tag_are_accepted():
    accepted("What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?", "calculate_downtime_cost",
             {"downtime_hours": 6, "asset_tag": TAG})


@pytest.mark.parametrize("question", ["Cost of 6 hours of downtime on a criticality B machine?",
                                      "6h downtime, class B asset - what does it cost?",
                                      "A B-class machine was down for six hours. Cost?"])
def test_hours_and_criticality_are_accepted(question):
    accepted(question, "calculate_downtime_cost", {"downtime_hours": 6, "criticality": "B"})


def test_work_order_alone_is_accepted():
    accepted("What did the downtime on work order VPW-WO-00042 cost?", "calculate_downtime_cost", {"work_order_id": "VPW-WO-00042"})


def test_hours_tag_and_invented_extra_values_are_rejected():
    question = "What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?"
    rejected(question, "calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG, "criticality": "A"},
             "exactly one of asset_tag or criticality")  # schema
    rejected(question, "calculate_downtime_cost", {"downtime_hours": 8, "asset_tag": TAG}, "downtime_hours=8")
    decision = decide(question, raw_call("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG}, "a"),
                      raw_call("get_sensor_history", {"asset_tag": TAG, "hours": 48}, "b"))
    assert [c.call_id for c in decision.ready_calls] == ["a"]  # the invented 48-hour history call is dropped


# --- invented values of each kind -----------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "tag"),
    [
        ("Show the vibration history for Pump 02.", TAG),  # nickname only: which pump class is not stated
        ("Show the vibration history for PUMP-CENT-02.", TAG),  # incomplete identifier
        ("Show the vibration history for VPW-PUMP-CENT-03.", TAG),  # a different machine
        ("Show the vibration history for the centrifugal pump.", "VPW-PUMP-CENT-01"),
    ],
)
def test_invented_asset_tags_are_rejected(question, tag):
    rejected(question, "get_sensor_history", {"asset_tag": tag}, "asset_tag=", "not stated")


@pytest.mark.parametrize("question", ["Cost of 6 hours of downtime on a critical machine?",
                                      "Cost of 6 hours of downtime on a class of machines we own?",
                                      "6 hours of downtime on shift B, what does it cost?"])
def test_invented_criticality_is_rejected(question):
    rejected(question, "calculate_downtime_cost", {"downtime_hours": 6, "criticality": "B"}, "criticality='B'")


@pytest.mark.parametrize("work_order", ["VPW-WO-00043", "VPW-WO-00420"])
def test_invented_work_order_ids_are_rejected(work_order):
    rejected("What did work order VPW-WO-00042 cost?", "calculate_downtime_cost", {"work_order_id": work_order}, "work_order_id=")


def test_invented_part_number_is_rejected():
    rejected("Do we have bearings for PUMP-CENT?", "find_spare_parts", {"part_number": "VPW-P-00123"}, "part_number=")
    accepted("Is part VPW-P-00123 in stock?", "find_spare_parts", {"part_number": "VPW-P-00123"})


# --- numbers in unrelated parts of the message ----------------------------------------------


@pytest.mark.parametrize("hours", [2, 5, 3, 1])
def test_numbers_that_are_not_durations_do_not_ground_hours(hours):
    question = "VPW-PUMP-CENT-02 has been down since 5 August and 3 pumps are affected. What will the downtime cost?"
    rejected(question, "calculate_downtime_cost", {"downtime_hours": hours, "asset_tag": TAG}, f"downtime_hours={hours}")


def test_the_duration_is_picked_out_among_other_numbers():
    question = "3 pumps are affected; VPW-PUMP-CENT-02 was down 6 hours on 5 August. What did it cost?"
    accepted(question, "calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG})


@pytest.mark.parametrize(("phrase", "hours"), [("6 hours", 6), ("6h", 6), ("1.5 hrs", 1.5), ("two hours", 2),
                                                ("90 minutes", 1.5), ("an hour", 1), ("half an hour", 0.5),
                                                ("a 4-hour stop", 4), ("2 days", 48)])
def test_duration_formats(phrase, hours):
    accepted(f"Downtime on VPW-PUMP-CENT-02 was {phrase}. Cost?", "calculate_downtime_cost",
             {"downtime_hours": hours, "asset_tag": TAG})


# --- identifier case and formatting ---------------------------------------------------------


@pytest.mark.parametrize("written", ["VPW-PUMP-CENT-02", "vpw-pump-cent-02", "VPW PUMP CENT 02", "vpw_pump_cent_2"])
def test_identifier_case_separators_and_leading_zeros(written):
    accepted(f"Sensor history for {written} please.", "get_sensor_history", {"asset_tag": TAG})


def test_work_order_with_leading_zeros_dropped():
    accepted("Downtime cost for work order vpw-wo-42?", "calculate_downtime_cost", {"work_order_id": "VPW-WO-00042"})


# --- relative and written dates -------------------------------------------------------------


@pytest.mark.parametrize(
    ("phrase", "day"),
    [
        ("tomorrow", date(2026, 8, 2)),
        ("today", date(2026, 8, 1)),
        ("the day after tomorrow", date(2026, 8, 3)),
        ("in 3 days", date(2026, 8, 4)),
        ("on Monday", date(2026, 8, 3)),
        ("next Monday", date(2026, 8, 3)),
        ("next Monday", date(2026, 8, 10)),
        ("on 5 August", date(2026, 8, 5)),
        ("on August 5th", date(2026, 8, 5)),
        ("on 2026-08-05", date(2026, 8, 5)),
    ],
)
def test_dates_from_user_wording(phrase, day):
    accepted(f"Is an electrician free {phrase}?", "find_available_technicians", {"trade": "Electrical", "date": day.isoformat()})


@pytest.mark.parametrize(
    ("phrase", "day"),
    [
        ("tomorrow", date(2026, 8, 3)),
        ("the day after tomorrow", date(2026, 8, 2)),  # "tomorrow" inside it does not count
        ("soon", date(2026, 8, 2)),
        ("on 5 August", date(2026, 8, 6)),
    ],
)
def test_dates_not_from_user_wording_are_rejected(phrase, day):
    rejected(f"Is an electrician free {phrase}?", "find_available_technicians", {"trade": "Electrical", "date": day.isoformat()},
             "date=")


# --- all five tools: grounded values accepted, invented values rejected ----------------------


def test_get_sensor_history():
    accepted("Show VPW-PUMP-CENT-02 readings.", "get_sensor_history", {"asset_tag": TAG, "hours": 24})  # default: no evidence needed
    accepted("Show the last 2 days of VPW-PUMP-CENT-02 readings.", "get_sensor_history", {"asset_tag": TAG, "hours": 48})
    rejected("Show VPW-PUMP-CENT-02 readings.", "get_sensor_history", {"asset_tag": TAG, "hours": 12}, "hours=12")


def test_find_spare_parts():
    accepted("Which bearings do we stock for PUMP-CENT machines?", "find_spare_parts",
             {"asset_code": "PUMP-CENT", "description_contains": "bearing"})
    accepted("Seals for the centrifugal pumps?", "find_spare_parts", {"asset_code": "PUMP-CENT", "description_contains": "seal"})
    accepted("Parts for VPW-PUMP-CENT-02?", "find_spare_parts", {"asset_code": "PUMP-CENT"})
    accepted("Which PUMP-CENT parts are running low? Top 5.", "find_spare_parts",
             {"asset_code": "PUMP-CENT", "at_or_below_reorder_point_only": True, "max_results": 5})
    rejected("Parts for the pumps?", "find_spare_parts", {"asset_code": "PUMP-CENT"}, "asset_code='PUMP-CENT'")
    rejected("Which bearings fit PUMP-CENT?", "find_spare_parts", {"asset_code": "PUMP-CENT", "description_contains": "seal"},
             "words not used by the user: seal")
    rejected("Which PUMP-CENT parts do we have?", "find_spare_parts", {"asset_code": "PUMP-CENT", "at_or_below_reorder_point_only": True},
             "at_or_below_reorder_point_only=True")
    rejected("Which PUMP-CENT parts do we have?", "find_spare_parts", {"asset_code": "PUMP-CENT", "max_results": 5}, "max_results=5")


def test_find_available_technicians():
    accepted("I need 4 hours of electrical work on 5 August, night shift, working at height, LOTO authorised.",
             "find_available_technicians",
             {"trade": "Electrical", "date": "2026-08-05", "hours_needed": 4, "shift": "C",
              "required_certification": "work_at_height", "require_loto_authorised": True})
    question = "Is an electrician free tomorrow?"
    rejected(question, "find_available_technicians", {"trade": "Mechanical", "date": "2026-08-02"}, "trade='Mechanical'")
    rejected(question, "find_available_technicians", {"trade": "Electrical", "date": "2026-08-02", "hours_needed": 4}, "hours_needed=4")
    rejected(question, "find_available_technicians", {"trade": "Electrical", "date": "2026-08-02", "shift": "B"}, "shift='B'")
    rejected(question, "find_available_technicians",
             {"trade": "Electrical", "date": "2026-08-02", "required_certification": "hot_work"}, "required_certification")
    rejected(question, "find_available_technicians",
             {"trade": "Electrical", "date": "2026-08-02", "require_loto_authorised": True}, "require_loto_authorised=True")


REVIEW_QUESTION = "Please ask a supervisor to review Pump 02 (VPW-PUMP-CENT-02); its vibration looks abnormal."


@pytest.mark.parametrize("reason", ["Pump 02 vibration looks abnormal and requires supervisor review.",
                                    "Supervisor review requested: abnormal vibration on Pump 02 (VPW-PUMP-CENT-02)."])
def test_request_human_review_accepts_the_users_facts(reason):
    accepted(REVIEW_QUESTION, "request_human_review", {"reason": reason, "asset_tag": TAG})


@pytest.mark.parametrize(
    ("reason", "added"),
    [
        ("Abnormal vibration on Pump 02 indicates a bearing failure.", "bearing, failure"),
        ("Pump 02 vibration is 9.5 mm/s, above the limit.", "9.5"),
        ("Abnormal vibration on VPW-PUMP-CENT-03.", "VPW-PUMP-CENT-03"),
        ("Supervisor review due to abnormal vibration readings.", "readings"),
    ],
)
def test_request_human_review_rejects_added_facts(reason, added):
    rejected(REVIEW_QUESTION, "request_human_review", {"reason": reason, "asset_tag": TAG}, "reason=", added)


def test_request_human_review_rejects_an_invented_asset_tag():
    rejected("Please ask a supervisor to review the pump vibration.", "request_human_review",
             {"reason": "Review the pump vibration.", "asset_tag": TAG}, "asset_tag=")


# --- what counts as evidence ----------------------------------------------------------------


def test_only_user_messages_are_evidence():
    conversation = [
        {"role": "system", "content": "Example: 6 hours of downtime on VPW-PUMP-CENT-02."},
        {"role": "user", "content": "What would downtime on VPW-PUMP-CENT-02 cost?"},
        {"role": "assistant", "content": "Shall I assume 6 hours?"},
        {"role": "user", "content": "Yes."},
    ]
    decision = decide(conversation, raw_call("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG}))
    assert "downtime_hours=6" in decision.tool_calls[0].problem and decision.ready_calls == ()


def test_a_later_user_message_is_evidence():
    conversation = [
        {"role": "user", "content": "What would downtime on VPW-PUMP-CENT-02 cost?"},
        {"role": "assistant", "content": "How many hours of downtime?"},
        {"role": "user", "content": "6 hours."},
    ]
    decision = decide(conversation, raw_call("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG}))
    assert decision.tool_calls[0].problem is None


def test_the_models_own_text_and_the_tool_descriptions_are_not_evidence():
    # The downtime description's example tag and the model's reply text name values the user did not.
    decision = decide("What would 6 hours of downtime cost?",
                      raw_call("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": "VPW-HYD-PRESS-02"}),
                      content="Using VPW-HYD-PRESS-02 for 6 hours.")
    assert "asset_tag='VPW-HYD-PRESS-02'" in decision.tool_calls[0].problem and decision.ready_calls == ()


def test_content_parts_messages_are_read():
    conversation = [{"role": "user", "content": [{"type": "text", "text": "6 hours of downtime on VPW-PUMP-CENT-02?"}]}]
    decision = decide(conversation, raw_call("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG}))
    assert decision.tool_calls[0].problem is None


# --- coverage and safety of the check itself ------------------------------------------------


def test_every_argument_of_every_tool_has_a_grounding_check():
    fields = {name for s in SCHEMAS for name in s.arguments.model_fields}
    assert fields == set(g.FIELD_CHECKS)


def test_a_field_without_a_check_is_rejected(monkeypatch):
    monkeypatch.setattr(g, "FIELD_CHECKS", {k: v for k, v in g.FIELD_CHECKS.items() if k != "downtime_hours"})
    rejected("6 hours of downtime on VPW-PUMP-CENT-02?", "calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG},
             "downtime_hours=6: cannot be checked")


def test_values_equal_to_defaults_need_no_evidence():
    accepted("Parts for PUMP-CENT?", "find_spare_parts",
             {"asset_code": "PUMP-CENT", "max_results": 20, "at_or_below_reorder_point_only": False})


def test_a_proposed_call_is_rejected_before_any_tool_runs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rejected("Please ask a supervisor to look at the pump.", "request_human_review",
             {"reason": "Pump bearing failure suspected.", "asset_tag": TAG}, "reason=")
    assert list(tmp_path.iterdir()) == []


def test_relative_dates_use_the_configured_reference_date():
    ev = g.Evidence("Is someone free tomorrow?", TODAY)
    assert g.stated_dates(ev) == {date(2026, 8, 2)}
