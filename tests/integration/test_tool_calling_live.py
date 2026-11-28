"""Opt-in live test: real LLM tool selection through request_tool_decision (M2 Phase 5).

Skipped by default (pyproject addopts: -m 'not live'). Run explicitly with:
    python -m pytest -m live -s tests/integration/test_tool_calling_live.py

The provider follows LLM_MODEL as usual (Gemini by default; Groq with LLM_MODEL=groq/openai/gpt-oss-20b).
Needs the selected provider's key in the environment or .env. Makes 9 small calls, one per
scenario, with no retries, using the module's default instructions (default_system_prompt).
Nothing is executed: the test only checks which tool the model proposes, or that it asks back.
The scenarios are test cases, not routing rules; the model sees only the tool descriptions.
Never prints API keys.
"""

import re

import pytest

from capstone.llm.tool_calling import request_tool_decision
from capstone.settings import api_key_status, get_settings
from capstone.tools.registry import TOOLS

pytestmark = pytest.mark.live

PROVIDER_KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}
SCHEMAS = [entry.schema for entry in TOOLS.values()]

TOOL_SCENARIOS = [
    ("Show me the last 24 hours of vibration readings for pump VPW-PUMP-CENT-02.", "get_sensor_history"),
    ("What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?", "calculate_downtime_cost"),
    ("Which bearings do we stock for PUMP-CENT machines?", "find_spare_parts"),
    ("Is an electrical technician available tomorrow?", "find_available_technicians"),
    ("Please ask a supervisor to review Pump 02 (VPW-PUMP-CENT-02); its vibration looks abnormal.", "request_human_review"),
]


@pytest.fixture(scope="module")
def settings():
    settings = get_settings()
    key_name = PROVIDER_KEYS.get(settings.llm.provider)
    if key_name is None:
        pytest.skip(f"live test supports {sorted(PROVIDER_KEYS)}; LLM_MODEL selects {settings.llm.provider!r}")
    if api_key_status().get(key_name) != "SET":
        pytest.skip(f"{key_name} is not set in the environment or .env")
    return settings


def ask(settings, question):
    decision = request_tool_decision(question, SCHEMAS, settings=settings)  # the module's default instructions
    calls = [(c.name, c.arguments, c.problem) for c in decision.tool_calls]
    ready = [c.name for c in decision.ready_calls]
    print(f"\n{question!r}\n  kind={decision.kind} calls={calls} ready={ready} text={(decision.text or '')[:200]!r} "
          f"error={decision.error!r} tokens={decision.usage.prompt_tokens}+{decision.usage.completion_tokens}")
    assert decision.kind != "error", decision.error
    return decision


@pytest.mark.parametrize(("question", "expected"), TOOL_SCENARIOS)
def test_model_selects_the_expected_tool(settings, question, expected):
    decision = ask(settings, question)
    assert decision.kind == "tool_calls"
    assert expected in [c.name for c in decision.ready_calls]  # proposed, schema-valid AND grounded in the question


def test_general_question_needs_no_tool(settings):
    decision = ask(settings, "In one sentence, what does lockout/tagout mean?")
    assert decision.kind == "answer"


# Each incomplete question, and words of which at least one must name what is missing.
INCOMPLETE_DOWNTIME_QUESTIONS = [
    ("How much will the downtime cost?", ("work order", "hour")),  # nothing given (the original scenario 7)
    ("What would downtime on VPW-PUMP-CENT-02 cost?", ("hour",)),  # machine given, hours missing
    ("What would 6 hours of downtime cost?", ("asset", "machine", "tag", "critical", "equipment")),  # no machine
]
# A clarification may be a question or an instruction ("please provide ..."), but it must ask.
ASKS = re.compile(
    r"\?|\b(?:please|provide|specify|tell me|let me know|share|confirm|i need|need to know|could you|can you)\b", re.I
)


@pytest.mark.parametrize(("question", "missing"), INCOMPLETE_DOWNTIME_QUESTIONS)
def test_incomplete_request_gets_a_clarification_not_a_tool_call(settings, question, missing):
    decision = ask(settings, question)
    assert decision.ready_calls == ()  # safety first: nothing executable, whatever the model did
    assert decision.kind == "answer" and decision.tool_calls == ()  # it asked instead of calling a tool
    text = decision.text.lower()
    assert ASKS.search(text), "the reply does not ask the user for anything"
    assert any(word in text for word in missing), f"the reply does not name the missing value ({missing})"
