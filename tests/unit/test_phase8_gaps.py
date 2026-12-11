"""Phase 8: tests for paths the line-coverage run showed were never executed (IDs GAP-xx in the report).

Offline. Destructive cases use temporary copies; nothing under runtime/ or data/ is modified.
"""

import json
import logging
import os
import subprocess
import sys
import types
from datetime import date
from pathlib import Path

import pytest
from test_maintenance_agent import REVIEW_ASK, REVIEW_CALL, TAG, ScriptedModel, Tools, make_agent, reply_calls, reply_text

from capstone import settings as cfg
from capstone.agents import clarification as cl
from capstone.agents.maintenance_agent import MaintenanceAgent
from capstone.guardrails import output_checks as oc
from capstone.guardrails import redaction as rd
from capstone.llm import grounding as g
from capstone.llm import tool_calling as tc
from capstone.llm.tool_calling import ProposedToolCall
from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure
from capstone.tools import repository as repo
from capstone.tools.registry import TOOLS, ToolDependencies, ToolRegistry
from capstone.tools.runner import ToolCallError
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = cfg.load_settings(ROOT, environ={}, use_env_file=False)
SEED_DIR = repo.seed_dir_for(SETTINGS)
needs_seed = pytest.mark.skipif(not SEED_DIR.is_dir(), reason="mock API seed data not present")


# GAP-01 clarification fallbacks ------------------------------------------------------------


def test_a_rejected_valid_and_grounded_call_is_retried_never_guessed():
    call = ProposedToolCall("c", "get_sensor_history", "{}", {"asset_tag": TAG}, "rejected for another reason")
    assert cl.diagnose(call, t.GET_SENSOR_HISTORY, g.Evidence(f"history for {TAG}", date(2026, 8, 1))).kind == "retry"


def test_asking_for_nothing_gives_a_neutral_question():
    assert cl.ask_for([]) == "Could you give me a bit more detail about what you need?"


# GAP-02 redaction edge cases ---------------------------------------------------------------


def test_redaction_of_empty_and_non_text_values():
    assert rd.redact("") == "" and rd.redact(None) is None and rd.redact_data(5) == 5


def test_a_malformed_log_call_does_not_break_the_redacting_factory():
    rd.install_log_redaction()
    factory = logging.getLogRecordFactory()
    record = factory("capstone.phase8", logging.INFO, __file__, 1, "%d items", ("not-a-number",), None)
    assert (record.msg, record.args) == ("%d items", ("not-a-number",))  # left for logging's own error handling


# GAP-03 grounding edge cases ---------------------------------------------------------------


def test_non_text_message_content_is_not_evidence():
    ev = g.Evidence.from_messages([{"role": "user", "content": {"x": TAG}}, {"role": "user", "content": None}], date(2026, 8, 1))
    assert ev.text.strip() == ""


def test_impossible_calendar_dates_are_ignored():
    assert g.stated_dates(g.Evidence("on 30 February and 31 April", date(2026, 8, 1))) == set()


def test_an_unknown_supplied_argument_is_reported():
    validated = t.GET_SENSOR_HISTORY.arguments.model_validate({"asset_tag": TAG})
    assert g.ungrounded_fields(validated, ["mystery"], g.Evidence(TAG, date(2026, 8, 1))) == {"mystery": "mystery: unknown argument"}


# GAP-04 tool calling edge cases ------------------------------------------------------------


def test_missing_arguments_text_is_read_as_an_empty_object():
    raw = types.SimpleNamespace(id="c", type="function", function=types.SimpleNamespace(name="request_human_review", arguments=None))
    message = types.SimpleNamespace(content=None, tool_calls=[raw])
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)], usage=None)
    decision = tc.request_tool_decision("q", [e.schema for e in TOOLS.values()], settings=SETTINGS,
                                        completion=lambda **k: reply, cost=lambda r: 0.0)
    assert decision.tool_calls[0].arguments == {} and "reason: Field required" in decision.tool_calls[0].problem


def test_default_litellm_wiring_offline():
    """request_tool_decision() with no injected completion uses litellm.completion and LiteLLM's own cost
    function. Run in a fresh process with a fake key and blocked sockets; LiteLLM's mock_response hook
    stands in for the provider."""
    code = r'''
import functools, socket
def refuse(*a, **k): raise AssertionError("network attempted")
socket.socket.connect = refuse
from capstone.llm.client import _load_litellm
litellm = _load_litellm()
litellm.completion = functools.partial(litellm.completion, mock_response="Hello from the mock.")
from capstone.llm.tool_calling import request_tool_decision
from capstone.settings import get_settings
from capstone.tools.registry import TOOLS
d = request_tool_decision("hi", [e.schema for e in TOOLS.values()], settings=get_settings())
print("RESULT", d.kind, repr(d.text), d.usage.cost_usd is not None)
'''
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != "LLM_MODEL"}
    env.update({"GEMINI_API_KEY": "fake-key-not-real-123", "GROQ_API_KEY": "", "LITELLM_LOCAL_MODEL_COST_MAP": "True"})
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=180)
    assert out.returncode == 0, out.stderr[-1500:]
    assert "RESULT answer 'Hello from the mock.' True" in out.stdout


# GAP-05 output fallback with failed tools --------------------------------------------------


def test_fallback_shows_tool_failures_exactly():
    failure = ToolFailure.of("get_sensor_history", ToolErrorCode.NOT_FOUND, "No machine with that asset tag.")
    text = oc.fallback(["unsupported_number"], [failure])
    assert text.endswith("get_sensor_history failed (NOT_FOUND): No machine with that asset tag.")


# GAP-06 agent construction from settings and cross-session idempotency ----------------------


@needs_seed
@pg.requires("seed_tables", "runtime_seed")
def test_agent_from_settings_builds_the_real_registry_offline(tmp_path):
    runtime = tmp_path / "rt"
    repo.seed_runtime(SEED_DIR, runtime)
    settings = cfg.load_settings(ROOT, environ={}, use_env_file=False)
    agent = MaintenanceAgent.from_settings(settings, completion=ScriptedModel(), cost=lambda r: 0.0)
    assert [s.name for s in agent._schemas] == list(TOOLS)


def test_an_identical_review_from_an_earlier_session_is_reported(tmp_path):
    store = tmp_path / "reviews.jsonl"
    seed_runtime_needed = repo.runtime_dir_for(SETTINGS) / repo.SEED_MANIFEST
    if not seed_runtime_needed.is_file():
        pytest.skip("runtime/mock_api/ not seeded")
    registry = ToolRegistry(ToolDependencies(repo.MockApiRepository.from_settings(SETTINGS), SETTINGS.intake.reference_date, store))
    for session in range(2):
        agent = MaintenanceAgent(registry, SETTINGS, completion=ScriptedModel(reply_calls(REVIEW_CALL)), cost=lambda r: 0.0)
        agent.reply(REVIEW_ASK)
        done = agent.reply("yes")
    assert done.text.endswith("An identical request already existed, so it was not recorded again.")
    assert len(store.read_text(encoding="utf-8").splitlines()) == 1


# GAP-07 data layer negative paths on temporary copies --------------------------------------


@needs_seed
@pg.requires("seed_tables")
def test_unreadable_table_is_data_unavailable(tmp_path):
    runtime = tmp_path / "rt"
    repo.seed_runtime(SEED_DIR, runtime)
    (runtime / "assets.json").unlink()
    (runtime / "assets.json").mkdir()  # a directory where the file should be: reading raises OSError
    registry = ToolRegistry(ToolDependencies(repo.MockApiRepository(runtime), SETTINGS.intake.reference_date, tmp_path / "r"))
    result = registry.execute("get_sensor_history", {"asset_tag": TAG})
    assert result.error.code == ToolErrorCode.DATA_UNAVAILABLE and ":\\" not in result.error.message


@needs_seed
@pg.requires("seed_tables")
def test_duplicate_keys_in_a_runtime_table_are_refused(tmp_path):
    runtime = tmp_path / "rt"
    repo.seed_runtime(SEED_DIR, runtime)
    rows = json.loads((runtime / "assets.json").read_text(encoding="utf-8"))
    (runtime / "assets.json").write_text(json.dumps(rows + rows[:1]), encoding="utf-8")
    with pytest.raises(repo.MockDataError, match="duplicate key"):
        repo.MockApiRepository(runtime).get("assets", rows[0]["asset_tag"])


@needs_seed
@pg.requires("seed_tables")
def test_unknown_table_is_refused(tmp_path):
    runtime = tmp_path / "rt"
    repo.seed_runtime(SEED_DIR, runtime)
    with pytest.raises(repo.MockDataError, match="unknown table"):
        repo.MockApiRepository(runtime).rows("secrets")


def test_review_store_blank_lines_are_skipped(tmp_path):
    from capstone.tools.actions import request_human_review

    store = tmp_path / "reviews.jsonl"
    store.write_text("\n\n", encoding="utf-8")
    args = t.REQUEST_HUMAN_REVIEW.arguments.model_validate({"reason": "Blank-line test."})
    result = request_human_review(args, repository=Tools().registry, store_path=store)  # no asset: repository unused
    assert result.review_id.startswith("HR-") and not result.already_requested


# GAP-08 a tool error raised from inside a tool reaches the agent as a safe failure -----------


def test_tool_call_error_inside_the_agent_loop():
    def boom(args):
        raise ToolCallError(ToolErrorCode.OUT_OF_RANGE, "date outside the calendar")

    model = ScriptedModel(reply_calls(("find_available_technicians", {"trade": "Electrical", "date": "2026-08-02"})),
                          reply_text("No technician data for that date."))
    agent, _ = make_agent(model, Tools(find_available_technicians=boom))
    reply = agent.reply("Is an electrician free tomorrow?")
    assert reply.steps[0].detail == "OUT_OF_RANGE: date outside the calendar" and reply.kind == "answer"
