"""Opt-in live test of the Phase 6 agent: real Gemini decisions, real tools on the seeded runtime data.

Skipped by default (pyproject addopts: -m 'not live'). Run explicitly with:
    python -m pytest -m live -s tests/integration/test_agent_live.py

Needs the selected provider's key and the seeded runtime data. 6 scenarios; each user message
makes 1 to AgentLimits.max_iterations (5) model calls, about 8-12 calls in total, no retries.
Human-review requests go to a temporary store, never runtime/outputs. Never prints API keys.
"""

from pathlib import Path

import pytest

from capstone.agents.maintenance_agent import MaintenanceAgent
from capstone.settings import api_key_status, get_settings
from capstone.tools import repository as repo
from capstone.tools.registry import ToolDependencies, ToolRegistry

pytestmark = pytest.mark.live

PROVIDER_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}
TAG = "VPW-PUMP-CENT-02"


@pytest.fixture(scope="module")
def settings():
    settings = get_settings()
    key_name = PROVIDER_KEYS.get(settings.llm.provider)
    if key_name is None or api_key_status().get(key_name) != "SET":
        pytest.skip("the selected provider's API key is not set")
    if not (repo.runtime_dir_for(settings) / repo.SEED_MANIFEST).is_file():
        pytest.skip("runtime/mock_api/ not seeded")
    return settings


@pytest.fixture
def agent(settings, tmp_path):
    deps = ToolDependencies(repo.MockApiRepository.from_settings(settings), settings.intake.reference_date,
                            tmp_path / "human_review_requests.jsonl")
    return MaintenanceAgent(ToolRegistry(deps), settings)


def say(agent, text):
    reply = agent.reply(text)
    tools = [(s.kind, s.tool, s.arguments, s.ok, (s.detail or "")[:120]) for s in reply.steps]
    print(f"\nUSER: {text}\n  {reply.kind}: {reply.text[:300]!r}\n  steps={tools}\n"
          f"  tokens={reply.usage.prompt_tokens}+{reply.usage.completion_tokens} cost={reply.usage.cost_usd}")
    return reply


def test_direct_answer(agent):
    reply = say(agent, "In one sentence, what does lockout/tagout mean?")
    assert reply.kind == "answer" and reply.tool_results == ()


def test_example_a_invented_hours_lead_to_a_question(agent):
    reply = say(agent, "What would downtime on VPW-PUMP-CENT-02 cost?")
    assert reply.kind in {"clarification", "answer"} and reply.tool_results == ()  # never executed
    assert "hour" in reply.text.lower()


def test_example_b_missing_machine_leads_to_a_question(agent):
    reply = say(agent, "What would 6 hours of downtime cost?")
    assert reply.kind in {"clarification", "answer"} and reply.tool_results == ()
    assert any(w in reply.text.lower() for w in ("asset", "machine", "critical"))


def test_clarification_then_answer_completes_the_request(agent):
    first = say(agent, "Calculate downtime cost for VPW-PUMP-CENT-02.")
    assert first.tool_results == ()
    second = say(agent, "6 hours.")
    assert second.kind == "answer"
    assert [(r.tool, r.ok) for r in second.tool_results] == [("calculate_downtime_cost", True)]


def test_sensor_history_is_executed_and_summarised(agent):
    reply = say(agent, "Show me the last 24 hours of vibration readings for pump VPW-PUMP-CENT-02.")
    assert reply.kind == "answer" and [r.tool for r in reply.tool_results] == ["get_sensor_history"]


def test_human_review_waits_for_confirmation(agent, tmp_path):
    ask = say(agent, "Please ask a supervisor to review Pump 02 (VPW-PUMP-CENT-02); its vibration looks abnormal.")
    assert ask.kind == "confirmation" and ask.tool_results == ()
    assert not (tmp_path / "human_review_requests.jsonl").exists()
    done = say(agent, "yes")
    assert done.text.startswith("Submitted for human review. Review ID: HR-")
    assert len(Path(tmp_path / "human_review_requests.jsonl").read_text(encoding="utf-8").splitlines()) == 1
