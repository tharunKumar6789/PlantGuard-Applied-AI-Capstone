"""Phase 8 performance and reliability (offline). Budgets are deliberately generous: they catch gross
regressions (an accidental full-table scan per call, a loop that never stops), not normal jitter.
Measured values are in the Phase 8 report (PERF-xx)."""

import statistics
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
from test_maintenance_agent import ScriptedModel, make_agent, reply_calls, reply_text  # noqa: E402

from capstone import settings as cfg  # noqa: E402
from capstone.agents.maintenance_agent import MaintenanceAgent  # noqa: E402
from capstone.tools import repository as repo  # noqa: E402
from capstone.tools.registry import ToolDependencies, ToolRegistry  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
TAG = "VPW-PUMP-CENT-02"
seeded = pytest.mark.skipif(not (repo.runtime_dir_for(SETTINGS) / repo.SEED_MANIFEST).is_file(), reason="runtime not seeded")


@pytest.fixture(scope="module")
def registry(tmp_path_factory):
    return ToolRegistry(ToolDependencies(repo.MockApiRepository.from_settings(SETTINGS), SETTINGS.intake.reference_date,
                                         tmp_path_factory.mktemp("perf") / "reviews.jsonl"))


@seeded
@pytest.mark.parametrize(("name", "arguments"), [
    ("get_sensor_history", {"asset_tag": TAG, "hours": 720}),
    ("calculate_downtime_cost", {"work_order_id": "VPW-WO-00042"}),
    ("find_spare_parts", {"description_contains": "se", "max_results": 50}),
    ("find_available_technicians", {"trade": "Mechanical", "date": "2026-08-03", "max_results": 40}),
])
@pytest.mark.perf
def test_warm_tool_calls_are_fast(registry, name, arguments):  # PERF-01
    registry.execute(name, arguments)  # warm the table cache
    times = []
    for _ in range(20):
        start = time.perf_counter()
        assert registry.execute(name, arguments).ok
        times.append(time.perf_counter() - start)
    assert statistics.median(times) < 0.05  # measured: 0.02-4.3 ms


@pytest.mark.perf
def test_agent_overhead_per_scripted_workflow_is_small():  # PERF-02
    model = ScriptedModel(*[r for _ in range(5) for r in (reply_calls(("get_sensor_history", {"asset_tag": TAG})), reply_text("ok"))])
    agent, _ = make_agent(model)
    turns = []
    for _ in range(5):
        start = time.perf_counter()
        assert agent.reply("Sensor history for VPW-PUMP-CENT-02?").kind == "answer"
        turns.append(time.perf_counter() - start)
    # Phase 2 fix F-06: the fastest turn is the agent's own overhead; a loaded runner inflates some turns, not all
    assert min(turns) < 1.0  # measured: ~15-45 ms per turn


@pytest.mark.perf
def test_provider_unavailable_stops_at_once_without_retries():  # REL-01
    elapsed = []
    for _ in range(3):  # Phase 2 fix F-06: the fastest of three runs is the behaviour; load inflates single runs
        model = ScriptedModel(ConnectionError("provider unreachable"))
        agent, tools = make_agent(model)
        start = time.perf_counter()
        reply = agent.reply("Sensor history for VPW-PUMP-CENT-02?")
        elapsed.append(time.perf_counter() - start)
        assert reply.kind == "stopped" and len(model.requests) == 1 and tools.calls == []
    assert min(elapsed) < 1.0


@pytest.mark.parametrize("max_iterations", [1, 3, 5])
def test_model_calls_never_exceed_the_iteration_limit(max_iterations):  # REL-02
    model = ScriptedModel(*[reply_calls(("get_sensor_history", {"asset_tag": TAG, "hours": h}))
                            for h in (24, 48, 72, 96, 120, 144)][:max_iterations])
    agent, _ = make_agent(model, max_iterations=max_iterations)
    reply = agent.reply("Sensor history for VPW-PUMP-CENT-02 for 24 hours, 48 hours, 72 hours, 96 hours, 120 hours, 144 hours?")
    assert reply.kind == "stopped" and len(model.requests) == max_iterations


def test_a_long_conversation_keeps_working(registry_or_fake=None):  # REL-03 (growth itself: DEF-04)
    turns = 40
    model = ScriptedModel(*[r for _ in range(turns) for r in (reply_calls(("get_sensor_history", {"asset_tag": TAG})), reply_text("ok"))])
    agent, tools = make_agent(model)
    kinds = {agent.reply("Sensor history for VPW-PUMP-CENT-02?").kind for _ in range(turns)}
    assert kinds == {"answer"} and len(tools.calls) == turns and len(agent.messages) == 4 * turns


@seeded
@pytest.mark.perf
def test_real_registry_agent_turn_budget(registry):  # PERF-03; DEF-04 approved decision A (budget-aware results)
    import json

    from capstone.agents.maintenance_agent import estimate_tokens

    model = ScriptedModel(reply_calls(("get_sensor_history", {"asset_tag": TAG})),
                          reply_calls(("find_spare_parts", {"asset_code": "PUMP-CENT"})),
                          reply_calls(("find_available_technicians", {"trade": "Mechanical", "date": "2026-08-02"})),
                          reply_text("Done."))
    agent = MaintenanceAgent(registry, SETTINGS, completion=model, cost=lambda r: 0.0)
    start = time.perf_counter()
    reply = agent.reply("Check VPW-PUMP-CENT-02, list PUMP-CENT parts and find a mechanic for tomorrow.")
    assert reply.kind == "answer" and len(reply.tool_results) == 3 and time.perf_counter() - start < 2.0
    # every request, including instructions and tool definitions, stays within the approved budget
    budget = agent.limits.max_context_tokens
    assert all(agent._fixed_tokens + sum(estimate_tokens(m) for m in req[1:]) <= budget for req in model.requests)
    # results that did not fit were shortened, disclosed and their counts kept; the user keeps the full results
    shortened = [json.loads(m["content"]) for m in agent.messages if m["role"] == "tool" and "observation_truncated" in m["content"]]
    assert shortened and all(d["untrusted_tool_output"]["result"]["total_matches"] > 0 for d in shortened)
    assert all(info["omitted"] > 0 for d in shortened for info in d["observation_truncated"]["lists"].values())
    assert len(reply.tool_results[1].result.parts) == reply.tool_results[1].result.returned  # nothing lost for the caller
