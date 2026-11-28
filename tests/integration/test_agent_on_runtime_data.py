"""The Phase 6 agent with the REAL tools on the seeded runtime data (offline: the model is scripted).

Checks that what the agent executes and observes is exactly what the registry returns for the
same call, and that a confirmed human review writes only to a temporary store, never to
runtime/outputs. Runtime data is only read.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
from test_maintenance_agent import ScriptedModel, reply_calls, reply_text  # noqa: E402

from capstone import settings as cfg  # noqa: E402
from capstone.agents.maintenance_agent import MaintenanceAgent  # noqa: E402
from capstone.tools import repository as repo  # noqa: E402
from capstone.tools.registry import ToolDependencies, ToolRegistry  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
RUNTIME_DIR = repo.runtime_dir_for(SETTINGS)
TAG = "VPW-PUMP-CENT-02"

pytestmark = pytest.mark.skipif(
    not (RUNTIME_DIR / repo.SEED_MANIFEST).is_file(), reason="runtime/mock_api/ not seeded on this machine"
)


@pytest.fixture
def registry(tmp_path):
    deps = ToolDependencies(repo.MockApiRepository.from_settings(SETTINGS), SETTINGS.intake.reference_date,
                            tmp_path / "human_review_requests.jsonl")
    return ToolRegistry(deps)


def run(registry, model, *messages):
    agent = MaintenanceAgent(registry, SETTINGS, completion=model, cost=lambda r: 0.0)
    return agent, [agent.reply(m) for m in messages]


def test_downtime_after_clarification_matches_the_registry(registry):
    model = ScriptedModel(
        reply_calls(("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 1})),
        reply_calls(("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 6})),
        reply_text("Done."),
    )
    _, (first, second) = run(registry, model, "Calculate downtime cost for VPW-PUMP-CENT-02.", "6 hours.")
    assert first.text == "How many hours was VPW-PUMP-CENT-02 down?" and first.tool_results == ()
    (result,) = second.tool_results
    assert result == registry.execute("calculate_downtime_cost", {"asset_tag": TAG, "downtime_hours": 6})
    assert result.ok and result.result.cost_inr > 0
    observed = json.loads(model.requests[2][-1]["content"])["untrusted_tool_output"]
    assert observed == json.loads(result.model_dump_json())


def test_sequential_real_lookups(registry):
    model = ScriptedModel(
        reply_calls(("get_sensor_history", {"asset_tag": TAG, "hours": 24})),
        reply_calls(("find_spare_parts", {"asset_code": "PUMP-CENT", "description_contains": "bearing"})),
        reply_calls(("find_available_technicians", {"trade": "Mechanical", "date": "2026-08-02"})),
        reply_text("Summary."),
    )
    _, (reply,) = run(registry, model, "Check VPW-PUMP-CENT-02 over the last 24 hours, find PUMP-CENT bearings "
                                       "and a mechanic for tomorrow.")
    assert [r.tool for r in reply.tool_results] == ["get_sensor_history", "find_spare_parts", "find_available_technicians"]
    assert all(r.ok for r in reply.tool_results)
    assert reply.tool_results[0].result.asset_tag == TAG
    assert all("BEARING" in p.description.upper() for p in reply.tool_results[1].result.parts)


def test_unknown_machine_is_a_real_not_found(registry):
    model = ScriptedModel(reply_calls(("get_sensor_history", {"asset_tag": "VPW-PUMP-CENT-09"})), reply_text("Not found."))
    _, (reply,) = run(registry, model, "Sensor history for VPW-PUMP-CENT-09?")
    assert reply.tool_results[0].error.code == "NOT_FOUND"


def test_confirmed_review_writes_only_to_the_temporary_store(registry, tmp_path):
    outputs = sorted(p.name for p in (ROOT / "runtime" / "outputs").iterdir())
    call = ("request_human_review", {"reason": "Vibration looks abnormal.", "asset_tag": TAG})
    model = ScriptedModel(reply_calls(call), reply_calls(call))
    agent, (ask, done) = run(registry, model, "Please ask a supervisor to review VPW-PUMP-CENT-02; its vibration looks abnormal.",
                             "yes")
    assert ask.kind == "confirmation" and done.text.startswith("Submitted for human review. Review ID: HR-")
    store = tmp_path / "human_review_requests.jsonl"
    assert len(store.read_text(encoding="utf-8").splitlines()) == 1
    again = agent.reply("Please ask a supervisor to review VPW-PUMP-CENT-02; its vibration looks abnormal.")
    assert "already submitted" in again.text and len(store.read_text(encoding="utf-8").splitlines()) == 1
    assert sorted(p.name for p in (ROOT / "runtime" / "outputs").iterdir()) == outputs
