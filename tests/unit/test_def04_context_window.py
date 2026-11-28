"""DEF-04 regression tests: bounded model context (6 complete turns, ~8,000 estimated tokens at
characters / 3) with the FULL history kept for grounding, output checks, audit and confirmation state,
and budget-aware tool results (approved decision A). Scripted model; offline; numbered as in the
approved test list (DEF04-01 .. DEF04-16)."""

import json

from test_maintenance_agent import (
    ASSET_RESULT,
    PART,
    REVIEW_ASK,
    REVIEW_CALL,
    TAG,
    ScriptedModel,
    Tools,
    make_agent,
    parts_result,
    reply_calls,
    reply_text,
    tool_call,
)

from capstone.agents.maintenance_agent import (
    AgentLimits,
    estimate_tokens,
    required_context_tokens,
    select_context,
    split_turns,
)

SENSOR = ("get_sensor_history", {"asset_tag": TAG})


def chat(agent, *texts):
    return [agent.reply(t) for t in texts]


def request_tokens(agent, request):
    """Full estimated request: instructions + tool definitions (fixed) + every message after the system one."""
    return agent._fixed_tokens + sum(estimate_tokens(m) for m in request[1:])


def is_contiguous_tail_slice(history, window):
    """window must be history[k:k+len] starting at a user message (whole turns, no gaps, no copies)."""
    n = len(window)
    return any(history[k:k + n] == window and history[k]["role"] == "user" for k in range(len(history) - n + 1))


def tool_rounds_intact(messages):
    """Every assistant tool-call message is followed by exactly its tool results; no orphan results."""
    i = 0
    while i < len(messages):
        m = messages[i]
        if m["role"] == "tool":
            return False  # a result without its call
        if m["role"] == "assistant" and m.get("tool_calls"):
            ids = [c["id"] for c in m["tool_calls"]]
            following = messages[i + 1:i + 1 + len(ids)]
            if [f.get("role") for f in following] != ["tool"] * len(ids) or [f["tool_call_id"] for f in following] != ids:
                return False
            i += 1 + len(ids)
            continue
        i += 1
    return True


def user_texts(request):
    return [m["content"] for m in request if m["role"] == "user"]


# DEF04-01 ------------------------------------------------------------------------------------
def test_01_short_conversations_are_sent_unchanged():
    model = ScriptedModel(reply_text("a"), reply_calls(SENSOR), reply_text("b"), reply_text("c"))
    agent, _ = make_agent(model)
    chat(agent, "Question one?", "Sensor history for VPW-PUMP-CENT-02?", "Question three?")
    assert model.requests[-1][1:] == agent.messages[:-1]  # everything so far, in order, nothing removed
    assert not [e for e in agent.audit.events if e.action == "context_window"]


# DEF04-02 / 03 -------------------------------------------------------------------------------
def test_02_03_long_conversations_keep_exactly_the_newest_six_complete_turns():
    model = ScriptedModel(*[reply_text(f"answer {i}") for i in range(1, 10)])
    agent, _ = make_agent(model)
    chat(agent, *[f"Question {i}?" for i in range(1, 10)])
    assert user_texts(model.requests[-1]) == [f"Question {i}?" for i in range(4, 10)]
    for request in model.requests:
        assert is_contiguous_tail_slice(agent.messages, request[1:])  # whole turns, no gaps, no duplicates
    trimmed = [e for e in agent.audit.events if e.action == "context_window"]
    assert trimmed[-1].status == "trimmed" and (trimmed[-1].details["turns_total"], trimmed[-1].details["turns_sent"]) == (9, 6)


# DEF04-04 / 05 -------------------------------------------------------------------------------
def test_04_05_tool_rounds_and_thought_signatures_stay_whole_and_unchanged():
    replies = []
    for i in range(1, 10):
        replies += [reply_calls(tool_call("get_sensor_history", {"asset_tag": TAG}, f"call_{i}__thought__c2ln{i}",
                                          provider_specific_fields={"thought_signature": f"c2ln{i}"})),
                    reply_text(f"ok {i}")]
    model = ScriptedModel(*replies)
    agent, _ = make_agent(model)
    chat(agent, *[f"Sensor history {i} for VPW-PUMP-CENT-02?" for i in range(1, 10)])
    originals = {c["id"]: c for m in agent.messages if m.get("tool_calls") for c in m["tool_calls"]}
    for request in model.requests:
        body = request[1:]
        assert tool_rounds_intact(body)
        for m in body:
            for c in m.get("tool_calls") or []:
                assert c == originals[c["id"]]  # id and provider_specific_fields exactly as returned
                assert c["provider_specific_fields"]["thought_signature"] == c["id"].split("__thought__")[1]
    assert "call_1__thought__c2ln1" not in json.dumps(model.requests[-1])  # dropped whole, never partially


# DEF04-06 ------------------------------------------------------------------------------------
def test_06_open_clarification_chain_is_kept_even_when_the_budget_forces_trimming():
    model = ScriptedModel(*[r for _ in range(4) for r in (reply_calls(SENSOR), reply_text("normal"))],
                          reply_calls(("calculate_downtime_cost", {})),  # no values: question 1
                          reply_calls(("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 1})),  # question 2
                          reply_calls(("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 6})),
                          reply_text("138,000 INR."))
    agent, tools = make_agent(model)
    chat(agent, *["Sensor history for VPW-PUMP-CENT-02?"] * 4)
    assert agent.reply("How much will the downtime cost?").kind == "clarification"
    assert agent.reply("It was VPW-PUMP-CENT-02.").text == "How many hours was VPW-PUMP-CENT-02 down?"
    pending = [*agent.messages, {"role": "user", "content": "6 hours."}]
    required = required_context_tokens(pending, [*agent._open_turns, False], agent._fixed_tokens)
    agent.limits = AgentLimits(max_context_tokens=required + 400)  # room for the answer step, not for old turns
    reply = agent.reply("6 hours.")
    assert reply.kind == "answer" and tools.calls[-1] == ("calculate_downtime_cost", {"downtime_hours": 6.0, "asset_tag": TAG})
    sent = user_texts(model.requests[-2])
    assert sent == ["How much will the downtime cost?", "It was VPW-PUMP-CENT-02.", "6 hours."]  # chain kept, old turns out


# DEF04-07 ------------------------------------------------------------------------------------
def test_07_pending_confirmation_context_and_state_survive_trimming():
    model = ScriptedModel(*[reply_text(f"a{i}") for i in range(8)], reply_calls(REVIEW_CALL), reply_text("LOTO is lockout/tagout."))
    agent, tools = make_agent(model)
    chat(agent, *[f"Question {i}?" for i in range(8)])
    assert agent.reply(REVIEW_ASK).kind == "confirmation"
    agent.limits = AgentLimits(max_context_tokens=required_context_tokens(
        [*agent.messages, {"role": "user", "content": "What is LOTO?"}], [*agent._open_turns, False], agent._fixed_tokens) + 5)
    agent.reply("What is LOTO?")  # not a confirmation: discarded, but the model must still see that turn
    assert user_texts(model.requests[-1]) == [REVIEW_ASK, "What is LOTO?"] and tools.calls == []
    model2 = ScriptedModel(*[reply_text(f"a{i}") for i in range(8)], reply_calls(REVIEW_CALL))
    agent2, tools2 = make_agent(model2)
    chat(agent2, *[f"Question {i}?" for i in range(8)], REVIEW_ASK)
    assert agent2.reply("yes").kind == "answer" and tools2.calls == [("request_human_review", REVIEW_CALL[1])]


# DEF04-08 ------------------------------------------------------------------------------------
def test_08_grounding_reads_the_full_history_not_the_window():
    model = ScriptedModel(reply_text("Noted."), *[reply_text("ok") for _ in range(7)],
                          reply_calls(("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 6})), reply_text("Done."))
    agent, tools = make_agent(model)
    chat(agent, "VPW-PUMP-CENT-02 was down 6 hours yesterday.", *[f"Filler {i}?" for i in range(7)])
    reply = agent.reply("What did that downtime cost?")
    assert "VPW-PUMP-CENT-02 was down 6 hours yesterday." not in user_texts(model.requests[-2])  # out of the window
    assert reply.kind == "answer" and tools.calls == [("calculate_downtime_cost", {"downtime_hours": 6.0, "asset_tag": TAG})]


# DEF04-09 ------------------------------------------------------------------------------------
def test_09_output_checks_read_tool_results_outside_the_window():
    model = ScriptedModel(reply_calls(("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": TAG})), reply_text("Done."),
                          *[reply_text("ok") for _ in range(7)], reply_text("It was 138,000 INR."), reply_text("It was 99,000 INR."))
    agent, _ = make_agent(model)
    chat(agent, "What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?", *[f"Filler {i}?" for i in range(7)])
    reply = agent.reply("Remind me of that cost.")
    assert '"cost_inr": 138000' not in json.dumps(model.requests[-1])  # the tool result is no longer sent
    assert reply.text == "It was 138,000 INR."  # but the answer is still verified against it
    assert agent.reply("And again?").text != "It was 99,000 INR."  # an unsupported figure is still replaced
    assert ASSET_RESULT["cost_inr"] == 138000


# DEF04-10 ------------------------------------------------------------------------------------
def test_10_audit_and_history_stay_complete():
    model = ScriptedModel(*[reply_text("ok") for _ in range(10)])
    agent, _ = make_agent(model)
    chat(agent, *[f"Question {i}?" for i in range(10)])
    assert [m["content"] for m in agent.messages if m["role"] == "user"] == [f"Question {i}?" for i in range(10)]
    assert sum(e.action == "user_request" for e in agent.audit.events) == 10
    assert sum(e.action == "context_window" for e in agent.audit.events) == 4  # turns 7-10 were trimmed
    assert "Question" not in json.dumps([e.details for e in agent.audit.events])  # still no message text


# DEF04-11 ------------------------------------------------------------------------------------
def test_11_assistant_suggestions_never_become_evidence_in_long_conversations():
    model = ScriptedModel(*[reply_text("ok") for _ in range(7)], reply_text("Shall I assume 6 hours?"),
                          reply_calls(("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 6})))
    agent, tools = make_agent(model)
    chat(agent, *[f"Filler {i}?" for i in range(7)], "What would downtime on VPW-PUMP-CENT-02 cost?")
    reply = agent.reply("Sure, use that.")
    assert reply.text == "How many hours was VPW-PUMP-CENT-02 down?" and tools.calls == []


# DEF04-12 ------------------------------------------------------------------------------------
def test_12_values_seen_only_in_tool_results_never_become_evidence():
    model = ScriptedModel(reply_calls(("find_spare_parts", {"asset_code": "PUMP-CENT"})), reply_text("One part."),
                          *[reply_text("ok") for _ in range(6)],
                          reply_calls(("find_spare_parts", {"part_number": PART["part_number"]})))
    agent, tools = make_agent(model)
    chat(agent, "Parts for PUMP-CENT?", *[f"Filler {i}?" for i in range(6)])
    reply = agent.reply("Is that first part in stock?")
    assert reply.kind == "clarification" and tools.names() == ["find_spare_parts"]


# DEF04-13 ------------------------------------------------------------------------------------
def test_13_every_request_respects_the_full_budget():
    big = parts_result([{**PART, "part_number": f"VPW-P-{i:05d}", "description": "Mechanical seal kit " * 3} for i in range(20)],
                       total=40)
    replies = []
    for i in range(12):
        name = ("find_spare_parts", {"asset_code": "PUMP-CENT"}) if i % 2 else SENSOR
        replies += [reply_calls(name), reply_text("ok")]
    model = ScriptedModel(*replies)
    agent, _ = make_agent(model, Tools(find_spare_parts=big))
    chat(agent, *[("Parts for PUMP-CENT?" if i % 2 else "Sensor history for VPW-PUMP-CENT-02?") for i in range(12)])
    assert all(request_tokens(agent, r) <= agent.limits.max_context_tokens for r in model.requests)
    assert agent.limits == AgentLimits() and (agent.limits.max_history_turns, agent.limits.max_context_tokens) == (6, 8000)


# DEF04-14 ------------------------------------------------------------------------------------
def test_14_required_context_over_budget_stops_safely():
    model = ScriptedModel()
    agent, tools = make_agent(model)
    agent.limits = AgentLimits(max_context_tokens=agent._fixed_tokens + 5)
    reply = agent.reply("Sensor history for VPW-PUMP-CENT-02?")
    assert reply.kind == "stopped" and reply.text.startswith("This request needs more context than I can send at once")
    assert model.requests == [] and tools.calls == []
    assert [e.status for e in agent.audit.events if e.action == "context_window"] == ["over_budget"]


def test_14b_results_that_cannot_fit_even_shortened_stop_with_the_exact_results():
    model = ScriptedModel(reply_calls(SENSOR))
    agent, _ = make_agent(model)
    user = {"role": "user", "content": "Sensor history for VPW-PUMP-CENT-02?"}
    agent.limits = AgentLimits(max_context_tokens=required_context_tokens([user], [False], agent._fixed_tokens) + 60)
    reply = agent.reply(user["content"])
    assert reply.kind == "stopped" and "Here are the exact results gathered so far" in reply.text
    assert reply.tool_results[0].ok and '"asset_tag": "VPW-PUMP-CENT-02"' in reply.text


# DEF04-15 ------------------------------------------------------------------------------------
def test_15_large_results_are_shortened_deterministically_and_disclosed():
    big = parts_result([{**PART, "part_number": f"VPW-P-{i:05d}", "description": f"Seal kit {i}"} for i in range(40)], total=55)

    def run():
        model = ScriptedModel(reply_calls(("find_spare_parts", {"asset_code": "PUMP-CENT"})), reply_text("ok"))
        agent, _ = make_agent(model, Tools(find_spare_parts=big))
        agent.limits = AgentLimits(max_context_tokens=agent._fixed_tokens + 900)
        reply = agent.reply("Parts for PUMP-CENT?")
        return agent, reply, model.requests[-1][-1]["content"]

    agent, reply, observation = run()
    assert observation == run()[2]  # deterministic
    data = json.loads(observation)
    info = data["observation_truncated"]["lists"]["parts"]
    shown = data["untrusted_tool_output"]["result"]["parts"]
    assert info == {"shown": len(shown), "omitted": 40 - len(shown)} and 0 < len(shown) < 40
    assert data["untrusted_tool_output"]["result"]["total_matches"] == 55  # never presented as complete
    assert "only the first items of a list are shown" in data["observation_truncated"]["note"]
    assert len(reply.tool_results[0].result.parts) == 40  # the original stays complete for the caller
    assert [e.status for e in agent.audit.events if e.action == "tool_output_shortened"] == ["context_budget"]


# DEF04-16 ------------------------------------------------------------------------------------
def test_16_request_size_stabilises_once_the_window_is_full():
    model = ScriptedModel(*[r for _ in range(20) for r in (reply_calls(SENSOR), reply_text("ok"))])
    agent, _ = make_agent(model)
    chat(agent, *["Sensor history for VPW-PUMP-CENT-02?"] * 20)
    sizes = [request_tokens(agent, r) for r in model.requests]
    assert sizes[10] > sizes[0]  # grows while the window fills
    for position in (0, 1):
        assert len(set(sizes[10 + position::2])) == 1  # then constant from turn 6 on
    assert max(sizes) <= 8000


# selection function edge cases ---------------------------------------------------------------
def test_selection_function_edge_cases():
    user = lambda t: {"role": "user", "content": t}  # noqa: E731
    msgs = [user("a"), {"role": "assistant", "content": "b"}, user("c")]
    assert select_context([], [], max_turns=6, max_tokens=8000, fixed_tokens=10).ok
    assert required_context_tokens([], [], 10) == 10  # nothing but instructions and tools
    assert split_turns([{"role": "assistant", "content": "x"}, user("y")]) == [[{"role": "assistant", "content": "x"}], [user("y")]]
    chain = select_context(msgs * 4, [True] * 7 + [False], max_turns=6, max_tokens=10**6, fixed_tokens=0)
    assert not chain.ok and chain.required_turns == 8  # a required chain longer than 6 turns is not cut: safe stop
    window = select_context(msgs, [False, False], max_turns=6, max_tokens=10**6, fixed_tokens=0)
    assert window.messages == msgs and window.messages[0] is not msgs[0]  # copies: the history is never aliased
