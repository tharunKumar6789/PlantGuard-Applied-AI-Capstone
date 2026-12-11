"""M3 fixes for the §19 live-retest defects (2026-11-20; offline, temporary databases only).

T7 / A2 — subject aliasing: "Pump P-101" and "P-101" are ONE fact subject, so the update supersedes the old value and
only the latest value is recalled. Subjects without exactly one equipment code are kept as named.
T5 / C3 — unexplained rejections: an ordinary argument mistake (e.g. the whole preference sentence as the subject) is
rejected as ``invalid_arguments`` with the field and the constraint (never the value), so the model can correct it;
unknown fields (e.g. an owner) stay ``not_authorised`` and unexplained."""

import json

import pytest

from capstone.memory.policy import fact_subject, normalise_subject
from capstone.memory.tools import (EXPLAINED_REASONS, MEMORY_TOOL_SCHEMAS, execute_memory_call, parse_memory_call,
                                   memory_observation)
from memory_helpers import make_manager
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

T1 = "Pump P-101 is a critical asset."
T7A = "Update: P-101 is now a standby asset."
T5 = "Please always mention the machine's criticality class when you give a downtime cost."


@pytest.fixture
def env(tmp_path):
    manager, store, clock, audit = make_manager(tmp_path)
    yield manager, store, clock
    store.close()


def session(manager, *texts):
    ctx = manager.sessions.create("user-a")
    for text in texts:
        manager.sessions.append(ctx, {"role": "user", "content": text})
    return ctx


# --- T7 ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("named, key", [
    ("P-101", "P-101"), ("Pump P-101", "P-101"), ("pump  p-101", "P-101"), ("P-101 pump", "P-101"),
    ("Centrifugal Pump P-101", "P-101"), ("VPW-PUMP-CENT-02", "VPW-PUMP-CENT-02"),
    ("pump VPW-PUMP-CENT-02", "VPW-PUMP-CENT-02"),
    ("P-101 bearing 2", "P-101 BEARING 2"),  # a digit word beside the code: kept as named
    ("P-101 and P-102", "P-101 AND P-102"),  # two codes: kept
    ("downtime cost", "DOWNTIME COST"), ("pump", "PUMP"), ("P-1010", "P-1010"),
])
def test_fact_subject_key(named, key):
    assert fact_subject(normalise_subject(named)) == key


@pg.requires("runtime_seed")
def test_update_with_the_bare_code_supersedes_the_class_named_fact(env):
    manager, store, clock = env
    p1 = session(manager, T1)
    first = manager.remember_fact(p1, "Pump P-101", "criticality", "critical asset",
                                  user_messages=manager.sessions.user_messages(p1), turn=None)
    clock.advance(seconds=60)
    p2 = session(manager, T7A)
    second = manager.remember_fact(p2, "P-101", "criticality", "standby asset",
                                   user_messages=manager.sessions.user_messages(p2), turn=None)
    assert (first.status, second.status) == ("stored", "superseded")
    rows = [r for r in manager.records(p2) if r.kind == "semantic"]
    active = [r for r in rows if r.status == "active"]
    assert len(active) == 1 and active[0].version == 2 and active[0].supersedes_id == first.memory_id
    clock.advance(seconds=60)
    p3 = session(manager)
    recalled = manager.recall(p3, "What is the criticality of pump P-101?").text
    assert "standby asset" in recalled and "critical asset" not in recalled


@pg.requires("runtime_seed")
def test_the_reverse_order_also_supersedes_and_forget_uses_the_same_key(env):
    manager, store, clock = env
    p1 = session(manager, "P-101 is a critical asset.")
    manager.remember_fact(p1, "P-101", "criticality", "critical asset",
                          user_messages=manager.sessions.user_messages(p1), turn=None)
    p2 = session(manager, "Pump P-101 is now a standby asset.", "Please forget the criticality of pump P-101.")
    msgs = manager.sessions.user_messages(p2)
    assert manager.remember_fact(p2, "pump P-101", "criticality", "standby asset", user_messages=msgs,
                                 turn=None).status == "superseded"
    assert manager.forget_fact(p2, "Pump P-101", "criticality", user_messages=msgs, turn=None,
                               confirmed=True).status == "deleted"
    assert [r for r in manager.records(p2) if r.kind == "semantic" and r.status == "active"] == []


@pg.requires("runtime_seed")
def test_the_subject_must_still_be_written_by_the_user(env):
    manager, store, clock = env
    p1 = session(manager, "The pump is a critical asset.")  # no P-101 in the user's words
    result = manager.remember_fact(p1, "Pump P-101", "criticality", "critical asset",
                                   user_messages=manager.sessions.user_messages(p1), turn=None)
    assert result.status == "rejected" and result.reason == "not_grounded"


@pg.requires("runtime_seed")
def test_different_machines_stay_separate(env):
    manager, store, clock = env
    ctx = session(manager, "Pump P-101 is a critical asset. Pump P-102 is a standby asset.")
    msgs = manager.sessions.user_messages(ctx)
    assert manager.remember_fact(ctx, "Pump P-101", "criticality", "critical asset", user_messages=msgs,
                                 turn=None).status == "stored"
    assert manager.remember_fact(ctx, "Pump P-102", "criticality", "standby asset", user_messages=msgs,
                                 turn=None).status == "stored"


# --- T5 ------------------------------------------------------------------------------------------


@pg.requires("runtime_seed")
def test_whole_sentence_as_subject_is_explained_without_its_value(env):
    manager, store, clock = env
    ctx = session(manager, T5)
    arguments = {"subject": "mention the machine's criticality class when you give a downtime cost",
                 "attribute": "preference", "value": "mention the machine's criticality class"}
    call = parse_memory_call("remember_fact", json.dumps(arguments))
    assert call.explainable and call.problem.startswith("invalid arguments: subject")
    result = execute_memory_call(manager, ctx, call, user_messages=manager.sessions.user_messages(ctx), turn=None,
                                 confirmed=False)
    assert (result.status, result.reason) == ("rejected", "invalid_arguments")
    message = json.loads(memory_observation("remember_fact", result))["memory_tool_result"]
    assert message["reason"] == "invalid_arguments" and "invalid_arguments" in EXPLAINED_REASONS
    assert "at most 64 characters" in message["detail"] and "not the whole sentence" in message["detail"]
    assert "criticality class" not in message["detail"]  # the proposed value is never echoed
    assert manager.records(ctx) == []


@pg.requires("runtime_seed")
def test_the_corrected_call_is_stored(env):
    manager, store, clock = env
    ctx = session(manager, T5)
    arguments = {"subject": "downtime cost", "attribute": "preference",
                 "value": "mention the machine's criticality class"}
    result = execute_memory_call(manager, ctx, parse_memory_call("remember_fact", json.dumps(arguments)),
                                 user_messages=manager.sessions.user_messages(ctx), turn=None, confirmed=False)
    assert result.status == "stored"


@pytest.mark.parametrize("arguments, hint", [
    ({"subject": "P-101", "value": "critical asset"}, "attribute is missing"),
    ({"subject": "P-101", "attribute": "colour", "value": "red"}, "attribute must be one of"),
    ({"subject": "", "attribute": "note", "value": "x"}, "subject is empty"),
])
def test_other_argument_mistakes_are_explained(arguments, hint):
    call = parse_memory_call("remember_fact", json.dumps(arguments))
    assert call.explainable and hint in call.problem


@pytest.mark.parametrize("text", ['{"subject": "P-101", "attribute": "note", "value": "x", "user_id": "user-b"}',
                                  "not json", "[1, 2]"])
@pg.requires("runtime_seed")
def test_unknown_fields_and_unparseable_arguments_stay_unexplained(env, text):
    manager, store, clock = env
    ctx = session(manager, "P-101 note x")
    call = parse_memory_call("remember_fact", text)
    assert not call.explainable
    result = execute_memory_call(manager, ctx, call, user_messages=["P-101 note x"], turn=None, confirmed=False)
    assert result.reason == "not_authorised"
    assert "detail" not in json.loads(memory_observation("remember_fact", result))["memory_tool_result"] or \
        json.loads(memory_observation("remember_fact", result))["memory_tool_result"]["detail"] is None


def test_subject_description_tells_the_model_to_keep_it_short():
    schema = next(s for s in MEMORY_TOOL_SCHEMAS if s.name == "remember_fact")
    description = schema.arguments.model_fields["subject"].description
    assert "at most 64 characters" in description and "never the whole sentence" in description
