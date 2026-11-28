"""Offline regression tests that run the REAL installed litellm.completion() (1.106.6) with tools.

test_tool_calling.py replaces litellm.completion() with a fake, so it could not see that LiteLLM
routes every tool-enabled request through its MCP-gateway check, which imports the optional
`mcp` package (not installed) and failed all live calls before they left the machine. Here the
real completion() runs end to end, using LiteLLM's own supported test hooks instead of a provider:
mock_response (a text reply or an exception) and mock_tool_calls (standard tool-call dicts).
Both are handled inside completion() AFTER the MCP check, so the failing path is exercised.

The scenarios run in one fresh Python process (like the M1 client tests), because settings must
be prepared before LiteLLM is imported and other tests may already have imported it. In that
process no real API key is present (a fake Gemini key, an empty Groq key), every socket
connection is refused, and attempts to import `mcp` are recorded. Nothing is paid for.
"""

import json
import os
import subprocess
import sys

import pytest

from capstone import settings as cfg
from capstone.llm import tool_calling as tc
from capstone.tools.registry import TOOLS

SETTINGS = cfg.load_settings(environ={}, use_env_file=False)
SCHEMAS = [entry.schema for entry in TOOLS.values()]
FAKE_KEY = "fake-gemini-key-not-real-0123456789"

SCENARIOS = r'''
import importlib.abc, json, os, socket, sys
from functools import partial

class Recorder(importlib.abc.MetaPathFinder):
    attempts = []
    def find_spec(self, name, path=None, target=None):
        if name == "mcp" or name.startswith("mcp."):
            self.attempts.append(name)
        return None

def refuse(*args, **kwargs):
    raise AssertionError("a network connection was attempted")

socket.socket.connect = refuse
socket.create_connection = refuse
sys.meta_path.insert(0, Recorder())

from capstone.llm import client as m1_client
from capstone.llm import tool_calling as tc
from capstone.settings import get_settings
from capstone.tools.registry import TOOLS

litellm = m1_client._load_litellm()  # the M1 order: settings and truststore first, then LiteLLM
settings = get_settings()
schemas = [entry.schema for entry in TOOLS.values()]
cost = m1_client._litellm_cost(litellm, settings.llm.model)

def call(name, arguments, call_id="call_1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}

def decide(**mock):
    before = len(Recorder.attempts)
    stated = ("Check pump VPW-PUMP-CENT-02: PUMP-CENT parts, the cost of 6 hours of downtime, "
          "and an Electrical technician on 2026-08-02.")  # grounding needs the user's words
    d = tc.request_tool_decision(stated, schemas, settings=settings, completion=partial(litellm.completion, **mock), cost=cost)
    return {"kind": d.kind, "text": d.text, "error": d.error, "mcp_imports": Recorder.attempts[before:],
            "calls": [[c.call_id, c.name, c.arguments, c.problem] for c in d.tool_calls],
            "prompt_tokens": d.usage.prompt_tokens, "cost_usd": d.usage.cost_usd}

out = {
    "single": decide(mock_response="", mock_tool_calls=[call("find_spare_parts", {"asset_code": "PUMP-CENT"})]),
    "multiple": decide(mock_response="", mock_tool_calls=[
        call("calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": "VPW-PUMP-CENT-02"}, "a"),
        call("find_available_technicians", {"trade": "Electrical", "date": "2026-08-02"}, "b")]),
    "invalid": decide(mock_response="", mock_tool_calls=[call("get_sensor_history", {"asset_tag": "pump 2"})]),
    "review": decide(mock_response="", mock_tool_calls=[call("request_human_review", {"reason": "Check pump."})]),
    "answer": decide(mock_response="Lockout/tagout isolates energy before maintenance."),
    "failure": decide(mock_response=RuntimeError("401 invalid api key " + os.environ["GEMINI_API_KEY"])),
    "rate_limit": decide(mock_response="litellm.RateLimitError"),
}
before = len(Recorder.attempts)
try:  # the same real request without the flag, to document why the flag exists
    litellm.completion(model=settings.llm.model, messages=[{"role": "user", "content": "x"}],
                       tools=tc.tool_definitions(schemas), tool_choice="auto", num_retries=0, mock_response="x")
    out["without_flag"] = {"error": None}
except Exception as exc:
    out["without_flag"] = {"error": type(exc).__name__ + ": " + str(exc)}
out["without_flag"]["mcp_imports"] = Recorder.attempts[before:]
out["key_seen_by_process"] = os.environ.get("GEMINI_API_KEY")
print("RESULT " + json.dumps(out))
'''


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    workdir = tmp_path_factory.mktemp("litellm_offline")
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY") and k != "LLM_MODEL"}
    env.update({"GEMINI_API_KEY": FAKE_KEY, "GROQ_API_KEY": "", "LITELLM_LOCAL_MODEL_COST_MAP": "True"})
    proc = subprocess.run([sys.executable, "-c", SCENARIOS], capture_output=True, text=True, env=env, cwd=workdir, timeout=180)
    assert proc.returncode == 0, proc.stderr[-2000:]
    (line,) = [ln for ln in proc.stdout.splitlines() if ln.startswith("RESULT ")]
    return {"result": json.loads(line[len("RESULT "):]), "output": proc.stdout + proc.stderr, "workdir": workdir}


def test_process_saw_only_the_fake_key(run):
    assert run["result"]["key_seen_by_process"] == FAKE_KEY  # no real key from .env replaced it


def test_tool_enabled_request_does_not_import_mcp(run):
    single = run["result"]["single"]
    assert single["kind"] == "tool_calls", single["error"]
    for name in ("single", "multiple", "invalid", "review", "answer", "failure", "rate_limit"):
        assert run["result"][name]["mcp_imports"] == [], name


def test_without_the_skip_flag_the_installed_litellm_fails_on_mcp(run):
    """Documents why the flag is needed; if a LiteLLM or mcp change makes this fail, review the flag.

    Without `_skip_mcp_handler=True`, LiteLLM 1.106.6 sends a tool-enabled request through its optional MCP
    gateway, which imports `mcp` before anything else happens. Its MCP extras require mcp>=2.2.0,<3, so the
    request fails before it leaves the machine in both reviewed states:
    - mcp not installed (before M6 P1): ModuleNotFoundError for `mcp`;
    - mcp 1.30.0 installed (M6 P1, 2026-11-24): ImportError, because LiteLLM imports `CacheableResult` from
      `mcp.types`, which mcp 1.30.0 does not define. KNOWN LIMITATION: LiteLLM's own MCP bridge and proxy cannot
      be used with mcp 1.30.0; the project does not use them.
    Any other outcome (no error, another exception, another missing name, another version) fails this test.
    """
    from importlib import metadata

    def installed(name):
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None

    expected_by_mcp_version = {
        None: "ModuleNotFoundError: No module named 'mcp'",
        "1.30.0": "ImportError: cannot import name 'CacheableResult' from 'mcp.types' (",
    }
    assert installed("litellm") == "1.106.6", "LiteLLM changed: review the flag and this test"
    mcp_version = installed("mcp")
    assert mcp_version in expected_by_mcp_version, f"mcp {mcp_version} not reviewed: review the flag and this test"

    # 1-3. Without the flag the request fails, and only on the mcp import that LiteLLM's MCP gateway needs.
    without = run["result"]["without_flag"]
    error = without["error"]
    assert error is not None, "LiteLLM no longer fails without the flag: review the flag"
    assert error.startswith(expected_by_mcp_version[mcp_version]), error
    assert without["mcp_imports"][:1] == ["mcp"]  # the import attempt the flag prevents
    if mcp_version is not None:
        assert error.endswith(os.path.join("mcp", "types.py") + ")"), error  # raised by the installed mcp.types
        assert "mcp.types" in without["mcp_imports"]

    # 4. With the flag, the same tool-enabled requests never import mcp and never meet this failure.
    for name in ("single", "multiple", "invalid", "review", "answer", "failure", "rate_limit"):
        result = run["result"][name]
        assert result["mcp_imports"] == [], name
        assert "CacheableResult" not in (result["error"] or ""), name
        assert "No module named 'mcp'" not in (result["error"] or ""), name
    assert run["result"]["single"]["kind"] == "tool_calls"


def test_tool_call_response_is_parsed(run):
    single, multiple = run["result"]["single"], run["result"]["multiple"]
    assert single["calls"] == [["call_1", "find_spare_parts", {"asset_code": "PUMP-CENT"}, None]] and single["text"] is None
    assert multiple["calls"] == [
        ["a", "calculate_downtime_cost", {"downtime_hours": 6, "asset_tag": "VPW-PUMP-CENT-02"}, None],
        ["b", "find_available_technicians", {"trade": "Electrical", "date": "2026-08-02"}, None],
    ]
    assert multiple["prompt_tokens"] > 0 and multiple["cost_usd"] is not None


def test_invalid_tool_arguments_are_reported(run):
    (call,) = run["result"]["invalid"]["calls"]
    assert call[3].startswith("invalid arguments: asset_tag")


def test_normal_answer_without_tool_calls(run):
    answer = run["result"]["answer"]
    assert (answer["kind"], answer["text"], answer["calls"]) == ("answer", "Lockout/tagout isolates energy before maintenance.", [])


def test_provider_failure_is_a_safe_error_without_the_key(run):
    error = run["result"]["failure"]["error"]
    assert run["result"]["failure"]["kind"] == "error" and error.startswith("provider error: ")
    assert FAKE_KEY not in error and "[REDACTED]" in error
    assert "Traceback" not in error and "site-packages" not in error


def test_litellm_rate_limit_error_is_handled(run):
    rate = run["result"]["rate_limit"]
    assert rate["kind"] == "error" and "RateLimitError" in rate["error"]


def test_no_network_no_key_leak_and_nothing_written(run):
    logs = "\n".join(ln for ln in run["output"].splitlines() if not ln.startswith("RESULT "))  # all but our own report
    assert "a network connection was attempted" not in logs
    assert FAKE_KEY not in logs
    assert run["result"]["review"]["calls"][0][3] is None  # a valid review request was only proposed
    assert list(run["workdir"].iterdir()) == []  # no review store or other file created


def test_request_uses_the_flag_and_keeps_the_other_settings():
    seen = {}

    def capture(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop")

    tc.request_tool_decision("q", SCHEMAS, settings=SETTINGS, completion=capture, cost=lambda r: 0.0)
    assert seen["_skip_mcp_handler"] is True
    assert (seen["model"], seen["tool_choice"], seen["num_retries"]) == (SETTINGS.llm.model, "auto", 0)
    assert (seen["temperature"], seen["timeout"]) == (SETTINGS.llm.temperature, SETTINGS.llm.request_timeout_seconds)
