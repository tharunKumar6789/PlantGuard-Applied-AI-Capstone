"""M5.C1 (evaluator feedback 2026-12-08): the workflow state's audit lists have reducers.

``actions`` and ``errors`` are combined by LangGraph through reducers, so two branches that update them in the same
step both keep their entries. Without a reducer LangGraph refuses such an update (control test below)."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict, get_type_hints

import pytest
from langgraph.errors import InvalidUpdateError
from langgraph.graph import END, START, StateGraph

from capstone.schemas import state as st
from capstone.workflows import approvals as ap
from capstone.workflows import graph as wg
from capstone.workflows import nodes as wn


def err(kind: str, node: str = "context") -> dict[str, Any]:
    return {"node": node, "kind": kind, "detail": None}


def act(action_type: str, status: str = "created") -> dict[str, Any]:
    return {"action_type": action_type, "status": status}


# ---------------------------------------------------------------- the reducers


def test_errors_are_appended_in_order_and_bounded():
    assert st.append_errors([err("a")], [err("b"), err("c")]) == [err("a"), err("b"), err("c")]
    assert st.append_errors(None, [err("a")]) == [err("a")] and st.append_errors([err("a")], None) == [err("a")]
    many = st.append_errors([err(f"k{i}") for i in range(49)], [err("x"), err("y")])
    assert len(many) == st.MAX_LIST_ITEMS and many[0] == err("k1") and many[-2:] == [err("x"), err("y")]


def test_the_same_error_twice_is_kept_twice():
    assert st.append_errors([err("retry")], [err("retry")]) == [err("retry"), err("retry")]


def test_an_action_replaces_the_earlier_entry_of_its_type_and_keeps_the_others():
    current = [act("request_human_review", "created"), act("log_minor_issue")]
    merged = st.upsert_actions(current, [act("request_human_review", "existing")])
    assert merged == [act("log_minor_issue"), act("request_human_review", "existing")]
    assert st.upsert_actions(current, []) == current and st.upsert_actions(None, None) == []


def test_reducers_do_not_modify_their_inputs():
    current, new = [err("a")], [err("b")]
    st.append_errors(current, new)
    st.upsert_actions([act("x")], [act("x", "existing")])
    assert current == [err("a")] and new == [err("b")]


def test_the_channel_type_declares_the_reducers():
    hints = get_type_hints(st.WorkflowStateDict, include_extras=True)
    assert hints["errors"].__metadata__ == (st.append_errors,)
    assert hints["actions"].__metadata__ == (st.upsert_actions,)


def test_apply_update_uses_the_reducers_and_replaces_every_other_field():
    state = {"status": "running", "errors": [err("a")], "actions": [act("x")], "route": None}
    after = st.apply_update(state, {"status": "failed", "errors": [err("b")], "actions": [act("y")]})
    assert after == {"status": "failed", "errors": [err("a"), err("b")], "actions": [act("x"), act("y")], "route": None}
    assert st.apply_update(state, {"route": "auto_log"})["errors"] == [err("a")]


# ---------------------------------------------------------------- two branches in one LangGraph step


def _fan_out(state_type: type) -> Any:
    builder = StateGraph(state_type)
    builder.add_node("sensor", lambda s: {"errors": [err("sensor_history_unavailable")], "actions": [act("a1")]})
    builder.add_node("history", lambda s: {"errors": [err("plant_history_unavailable")], "actions": [act("a2")]})
    builder.add_edge(START, "sensor")
    builder.add_edge(START, "history")
    builder.add_edge("sensor", END)
    builder.add_edge("history", END)
    return builder.compile()


def test_two_parallel_branches_both_keep_their_audit_entries():
    final = _fan_out(st.WorkflowStateDict).invoke({"errors": [err("earlier")], "actions": []})
    assert {e["kind"] for e in final["errors"]} == {"earlier", "sensor_history_unavailable", "plant_history_unavailable"}
    assert len(final["errors"]) == 3 and final["errors"][0] == err("earlier")
    assert sorted(a["action_type"] for a in final["actions"]) == ["a1", "a2"]


def test_control_without_reducers_langgraph_refuses_the_parallel_update():
    class Plain(TypedDict, total=False):
        errors: list[dict[str, Any]]
        actions: list[dict[str, Any]]

    with pytest.raises(InvalidUpdateError):
        _fan_out(Plain).invoke({"errors": [], "actions": []})


def test_control_plain_operator_add_would_duplicate_a_replaced_action():
    class Added(TypedDict, total=False):
        actions: Annotated[list[dict[str, Any]], operator.add]

    builder = StateGraph(Added)
    builder.add_node("again", lambda s: {"actions": [act("request_human_review", "existing")]})
    builder.add_edge(START, "again")
    builder.add_edge("again", END)
    duplicated = builder.compile().invoke({"actions": [act("request_human_review")]})
    assert len(duplicated["actions"]) == 2  # why the action list uses upsert_actions, not operator.add
    assert len(st.upsert_actions([act("request_human_review")], [act("request_human_review", "existing")])) == 1


# ---------------------------------------------------------------- nodes return only what they add


def test_failure_helpers_return_only_the_new_error():
    state = {"errors": [err("a"), err("b")], "status": "running"}
    assert wg._failed(state, "auto_log", "store_unavailable")["errors"] == [
        {"node": "auto_log", "kind": "store_unavailable", "detail": None}]
    assert ap._failed(state, "await_approval", "not_awaiting_approval")["errors"] == [
        {"node": "await_approval", "kind": "not_awaiting_approval", "detail": None}]


def test_merge_outside_the_graph_matches_the_graph_rules():
    state = st.initial_state({"record_id": "PLANTGUARD-00042", "event_id": "VPW-E-000042", "raw_text": "x"})
    state = wn.merge(state, {"errors": [err("intake_exception", "intake")]})
    state = wn.merge(state, {"errors": [err("asset_lookup_failed")]})
    assert [e["kind"] for e in state["errors"]] == ["intake_exception", "asset_lookup_failed"]


# ---------------------------------------------------------------- a new attempt replaces the lists


def test_a_reset_entry_replaces_the_current_list_and_only_an_exact_marker_does():
    current = [err("old")]
    assert st.append_errors(current, [st.RESET_ENTRY, err("new")]) == [err("new")]
    assert st.append_errors(current, [st.RESET_ENTRY]) == []
    assert st.upsert_actions([act("a1")], [dict(st.RESET_ENTRY), act("a2")]) == [act("a2")]
    not_a_marker = {st.RESET_KEY: True, "kind": "x"}
    assert st.append_errors(current, [not_a_marker]) == [err("old"), not_a_marker]
    assert st.append_errors(current, [err("new"), st.RESET_ENTRY]) == [err("old"), err("new"), st.RESET_ENTRY]


def test_fresh_attempt_input_marks_every_reducer_list_and_changes_nothing_else():
    state = st.initial_state({"record_id": "PLANTGUARD-00042", "event_id": "VPW-E-000042", "raw_text": "x"})
    fresh = st.fresh_attempt_input(state)
    assert fresh["actions"] == [st.RESET_ENTRY] and fresh["errors"] == [st.RESET_ENTRY]
    assert {k: v for k, v in fresh.items() if k not in st.REDUCED_FIELDS} == {
        k: v for k, v in state.items() if k not in st.REDUCED_FIELDS}
    assert st.apply_update({"errors": [err("old")], "actions": [act("a1")]}, fresh)["errors"] == []


def test_a_second_input_on_the_same_checkpointed_thread_starts_with_empty_lists():
    from langgraph.checkpoint.memory import InMemorySaver

    builder = StateGraph(st.WorkflowStateDict)
    builder.add_node("fail", lambda s: {"errors": [err("queue_unavailable")], "actions": [act("request_human_review")]})
    builder.add_edge(START, "fail")
    builder.add_edge("fail", END)
    graph = builder.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "RUN-1"}}
    graph.invoke({"errors": [], "actions": []}, config)
    merged = graph.invoke({"errors": [], "actions": []}, config)  # without the marker: the old entries stay
    assert len(merged["errors"]) == 2
    fresh = graph.invoke(st.fresh_attempt_input({"errors": [], "actions": []}), config)
    assert fresh["errors"] == [err("queue_unavailable")] and fresh["actions"] == [act("request_human_review")]
