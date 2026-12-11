"""M8 phase C acceptance: the API as a real server process, started with the documented command
``python -m uvicorn capstone.api.main:app`` on a free localhost port, configured only through environment variables,
and driven by a separate client process over HTTP.

Offline: stand-in models, the real seeded tables read-only, a temporary state folder. The client runs in its own
process so that no socket patching in this test process can affect it.

What is proven: the documented start command serves health, status, the dashboard and the API documentation; a real
request starts a run that waits for a human; the key is enforced over HTTP; the key never appears in a response or
in the server's own output; the project's runtime folders are untouched."""

import hashlib
import json
import os
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from pg_helpers import tree  # noqa: E402  (Phase 2 fix F-08: one shared copy of the snapshot helper)

ROOT = Path(__file__).resolve().parents[2]
KEY = "server-test-key-0123456789abcdef"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
PRODUCTION = [ROOT / "runtime/outputs", ROOT / "runtime/checkpoints", ROOT / "runtime/memory", ROOT / "runtime/logs",
              ROOT / "runtime/mock_api"]
pytestmark = pytest.mark.skipif(not (MEMORY_DB.is_file() and (ROOT / "runtime/qdrant").is_dir()), reason="runtime data not present")

CLIENT = textwrap.dedent("""
    import json, sys, time, urllib.error, urllib.request
    base, key = sys.argv[1], sys.argv[2]

    def call(method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(base + path, data=data, method=method,
                                         headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                return response.status, response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    deadline = time.time() + 120
    while True:
        try:
            status, _ = call("GET", "/health")
            break
        except OSError:
            if time.time() > deadline:
                raise
            time.sleep(0.5)
    results = {}
    for name, method, path, body, headers in (
        ("health", "GET", "/health", None, None), ("status_before", "GET", "/status", None, None),
        ("dashboard", "GET", "/dashboard", None, None), ("openapi", "GET", "/openapi.json", None, None),
        ("docs", "GET", "/docs", None, None),
        ("clarify", "POST", "/runs", {"request": "The oven near the paint shop smells of burning."}, None),
        ("start", "POST", "/runs", {"request": "Belt tracking on VPW-CONV-BELT-01 is slightly off, running normally."}, None),
        ("no_key", "POST", "/runs/RUN-000000000000/approve", {}, None),
        ("wrong_key", "POST", "/runs/RUN-000000000000/approve", {}, {"X-API-Key": "not-the-right-key-000"}),
        ("unknown_run", "POST", "/runs/RUN-000000000000/approve",
         {"record_id": "PLANTGUARD-98999", "recommendation_hash": "a" * 64, "approver": "Asha Rao"}, {"X-API-Key": key}),
        ("runs", "GET", "/runs", None, None), ("status_after", "GET", "/status", None, None)):
        results[name] = call(method, path, body, headers)
    print(json.dumps(results))
""")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture(scope="module")
def served(tmp_path_factory):
    before = ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest())
    state = tmp_path_factory.mktemp("api_server_state")
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("PLANTGUARD_")}
    env.update(PLANTGUARD_STATE_DIR=str(state), PLANTGUARD_API_KEY=KEY, LITELLM_LOCAL_MODEL_COST_MAP="True")
    log = state.parent / "server_output.txt"
    with log.open("wb") as output:
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "capstone.api.main:app", "--host", "127.0.0.1",
                                   "--port", str(port)], cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            client = subprocess.run([sys.executable, "-c", CLIENT, f"http://127.0.0.1:{port}", KEY], capture_output=True,
                                    text=True, timeout=600, cwd=ROOT)
        finally:
            server.terminate()
            server.wait(timeout=60)
    assert client.returncode == 0, client.stderr[-3000:] + log.read_text(encoding="utf-8", errors="replace")[-2000:]
    results = {name: (status, body) for name, (status, body) in json.loads(client.stdout.strip().splitlines()[-1]).items()}
    yield results, state, log.read_text(encoding="utf-8", errors="replace")
    assert ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest()) == before


def test_the_documented_command_serves_health_status_dashboard_and_documentation(served):
    results, _, _ = served
    status, body = results["health"]
    health = json.loads(body)
    assert status == 200 and health["status"] == "ok" and health["checks"]["decisions"]["ok"] is True
    assert results["dashboard"][0] == 200 and 'fetch("/status"' in results["dashboard"][1]
    paths = set(json.loads(results["openapi"][1])["paths"])
    assert {"/health", "/status", "/runs", "/runs/{run_id}", "/runs/{run_id}/approve", "/runs/{run_id}/reject"} <= paths
    assert results["docs"][0] == 200 and "swagger" in results["docs"][1].lower()
    assert json.loads(results["status_before"][1])["counts"]["total_runs"] == 0


def test_a_real_request_through_the_server_starts_a_run_that_waits_and_a_clarification_starts_none(served):
    results, state, _ = served
    status, body = results["clarify"]
    assert status == 200 and json.loads(body)["started"] is False
    status, body = results["start"]
    created = json.loads(body)
    assert status == 201 and created["started"] and created["waiting"] and created["run"]["route"] == "human_approval"
    assert [a["action_type"] for a in created["run"]["actions"]] == ["request_human_review"]
    # Phase 1 fix E-01: the clarified request used no number, so the first started run gets 98001 (numbers are
    # still never reused: see tests/integration/test_api_sequence_allocation_on_runtime_data.py)
    assert created["sequence"] == 98001
    after = json.loads(results["status_after"][1])
    assert after["counts"]["total_runs"] == 1 and after["counts"]["pending_approvals"] == 1
    assert json.loads(results["runs"][1])["runs"][0]["run_id"] == created["run"]["run_id"]
    assert (state / "logs" / "traces.jsonl").is_file() and (state / "api" / "sequence.sqlite3").is_file()


def test_the_key_is_enforced_over_http_and_never_appears_anywhere(served):
    results, state, server_output = served
    assert (results["no_key"][0], json.loads(results["no_key"][1])["error"]) == (401, "api_key_missing")
    assert (results["wrong_key"][0], json.loads(results["wrong_key"][1])["error"]) == (403, "api_key_invalid")
    assert (results["unknown_run"][0], json.loads(results["unknown_run"][1])["error"]) == (404, "run_not_found")
    for name, (_, body) in results.items():
        assert KEY not in body, name
    assert KEY not in server_output and "GET /health" in server_output  # the access log is there; the key is not
    for path in state.rglob("*"):
        if path.is_file() and "index" not in path.parts:
            assert KEY.encode() not in path.read_bytes(), path
