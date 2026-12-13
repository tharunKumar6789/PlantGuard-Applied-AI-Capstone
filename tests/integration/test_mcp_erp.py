"""M6 P3: the MCP server and client as two real processes over stdio (README R3, R6, R7, R9).

Offline: local child processes only, no port, no provider. Every table is a temporary copy; the project's runtime/
folder is never read or written.

Covers: start, discovery and shutdown; local-versus-MCP parity for every tool, argument error and data failure; the
allow-list in both directions; a server that is missing, exits, hangs, dies or answers with something else; no retry;
no write; no secrets in the child's environment; no network activity."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import erp_helpers as h  # noqa: E402

from capstone.mcp.client import McpErpClient, McpIssueKind, server_command  # noqa: E402
from capstone.schemas import erp  # noqa: E402
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess  # noqa: E402
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pg.skip_module_unless("seed_tables")  # a parametrize list below reads the seeded table while the module is imported

STANDIN = Path(__file__).resolve().parents[1] / "fixtures" / "mcp" / "standin_server.py"
RUN_ID = "RUN-0123456789AB"


def standin(mode, state, runtime=None) -> list[str]:
    command = [sys.executable, str(STANDIN), mode, "--state-dir", str(state)]
    if runtime is not None:
        command += ["--runtime-dir", str(runtime), "--reference-date", h.REFERENCE_DATE.isoformat()]
    return command


def alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"], capture_output=True, text=True)
        return f'"{pid}"' in out.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    else:
        os.kill(pid, 9)


def gone(pid: int, seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.2)
    return False


def pid_of(state: Path) -> int:
    return int((state / "pid.txt").read_text(encoding="utf-8"))


def calls(state: Path) -> list[str]:
    path = state / "calls.txt"
    return path.read_text(encoding="utf-8").split() if path.exists() else []


@pytest.fixture(scope="module")
def runtime(tmp_path_factory) -> Path:
    return h.make_runtime(tmp_path_factory.mktemp("mcp") / "mock_api")


@pytest.fixture(scope="module")
def local(runtime):
    return h.local_lookups(runtime)


@pytest.fixture(scope="module")
def remote(runtime):
    """One real server process for the parity tests of this module."""
    before = h.folder_digest(runtime)
    with McpErpClient(runtime, h.REFERENCE_DATE, run_id=RUN_ID) as client:
        assert client.available, client.issues
        yield client
    assert h.folder_digest(runtime) == before  # nothing written, added or removed by any call in this module


# ---------------------------------------------------------------- 1. start, discovery, shutdown


def test_client_starts_the_real_server_and_discovers_exactly_the_two_tools(remote):
    assert remote.available and remote.tool_names == ("find_spare_parts", "get_open_purchase_orders")
    assert remote.tool_names == erp.ERP_MCP_TOOL_NAMES and remote.issues == ()


def test_start_is_idempotent_and_close_ends_the_session_and_the_process(tmp_path, runtime):
    state = tmp_path / "state"
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=standin("real", state, runtime))
    assert client.start() is True and client.start() is True and client.available
    pid = pid_of(state)
    assert alive(pid)
    assert client.find_spare_parts({"part_number": h.PART}).ok
    client.close()
    client.close()
    assert not client.available and client.tool_names == () and gone(pid)
    after = client.get_open_purchase_orders({"part_number": h.PART})
    assert isinstance(after, ToolFailure) and after.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert client.issues[-1].kind is McpIssueKind.NOT_CONNECTED
    assert client.start() is False  # a closed client is not restarted; a new one is created instead


def test_context_manager_opens_and_closes(runtime):
    with McpErpClient(runtime, h.REFERENCE_DATE) as client:
        assert client.available and client.get_open_purchase_orders({"part_number": h.PART}).ok
    assert not client.available


def test_server_run_by_hand_speaks_only_the_protocol_and_exits_when_its_input_closes(runtime):
    done = subprocess.run(server_command(runtime, h.REFERENCE_DATE), input=b"", capture_output=True, timeout=60)
    assert done.returncode == 0 and done.stdout == b""
    usage = subprocess.run([sys.executable, "-I", "-m", "capstone.mcp.server"], input=b"", capture_output=True, timeout=60)
    assert usage.returncode == 2 and usage.stdout == b"" and b"usage" in usage.stderr
    unseeded = subprocess.run(server_command(runtime.parent / "nowhere", h.REFERENCE_DATE), input=b"",
                              capture_output=True, timeout=60)
    assert unseeded.returncode == 3 and unseeded.stdout == b"" and b"nowhere" not in unseeded.stderr


def test_server_ignores_garbage_on_its_input_and_keeps_its_output_clean(runtime):
    done = subprocess.run(server_command(runtime, h.REFERENCE_DATE), capture_output=True, timeout=60,
                          input=b'not json\n{"jsonrpc": "2.0", "method": "tools/call"}\n')
    assert done.returncode == 0
    assert all(line.startswith(b'{"') for line in done.stdout.splitlines())  # protocol messages only
    assert b"VPW-" not in done.stdout  # no data without a completed handshake


# ---------------------------------------------------------------- 2. the same business result through both paths

PARITY = [
    ("find_spare_parts", {"part_number": h.PART}),
    ("find_spare_parts", {"part_number": "VPW-P-00000"}),
    ("find_spare_parts", {"asset_code": "PUMP-CENT"}),
    ("find_spare_parts", {"asset_code": "CONV-BELT", "at_or_below_reorder_point_only": True}),
    ("find_spare_parts", {"description_contains": "seal", "max_results": 3}),
    ("find_spare_parts", {"description_contains": "SEAL", "asset_code": "CHILLER", "max_results": 50}),
    ("find_spare_parts", {"description_contains": "zzzz"}),
    ("find_spare_parts", {"part_number": h.UNKNOWN_PART}),
    ("find_spare_parts", {}),
    ("find_spare_parts", {"at_or_below_reorder_point_only": True}),
    ("find_spare_parts", {"part_number": "VPW-P-8"}),
    ("find_spare_parts", {"part_number": None, "asset_code": "TURBINE"}),
    ("find_spare_parts", {"part_number": h.PART, "max_results": 0}),
    ("find_spare_parts", {"part_number": h.PART, "max_results": 51}),
    ("find_spare_parts", {"part_number": h.PART, "max_results": "5"}),
    ("find_spare_parts", {"description_contains": "a"}),
    ("find_spare_parts", {"part_number": h.PART, "supplier_id": "VPW-SUP-003"}),
    ("find_spare_parts", {"part_number": h.PART, "on_hand": 999}),
    ("get_open_purchase_orders", {"part_number": h.PART}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": None}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 1}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 30}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 365}),
    ("get_open_purchase_orders", {"part_number": h.UNKNOWN_PART}),
    ("get_open_purchase_orders", {"part_number": h.UNKNOWN_PART, "raised_within_days": 365}),
    ("get_open_purchase_orders", {}),
    ("get_open_purchase_orders", {"raised_within_days": 30}),
    ("get_open_purchase_orders", {"part_number": None}),
    ("get_open_purchase_orders", {"part_number": 8}),
    ("get_open_purchase_orders", {"part_number": "vpw-p-00008"}),
    ("get_open_purchase_orders", {"part_number": "VPW-P-00008; DROP TABLE purchase_orders"}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 0}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 366}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": -1}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": "30"}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 30.5}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": True}),
    ("get_open_purchase_orders", {"part_number": h.PART, "asset_tag": "VPW-CONV-BELT-01"}),
    ("get_open_purchase_orders", {"part_number": h.PART, "status": "received"}),
    ("get_open_purchase_orders", {"part_number": h.PART, "quantity": 10, "approve": True}),
]


@pytest.mark.parametrize(("name", "arguments"), PARITY)
def test_local_and_mcp_calls_return_identical_typed_results(remote, local, name, arguments):
    over_mcp = remote.call_tool(name, arguments)
    in_process = local.registry.execute(name, arguments)
    assert over_mcp == in_process and type(over_mcp) is type(in_process)
    assert over_mcp.model_dump_json() == in_process.model_dump_json()
    if isinstance(in_process, ToolSuccess):
        assert type(over_mcp.result) is type(in_process.result) is erp.ERP_MCP_TOOLS[
            erp.ERP_MCP_TOOL_NAMES.index(name)].result


def test_the_parity_cases_cover_successes_empty_results_and_every_error_code_the_tools_produce(local):
    outcomes = set()
    for name, arguments in PARITY:
        response = local.registry.execute(name, arguments)
        outcomes.add((name, response.error.code.value if isinstance(response, ToolFailure)
                      else "empty" if response.result.total_matches == 0 else "found"))
    assert outcomes == {("find_spare_parts", "found"), ("find_spare_parts", "empty"), ("find_spare_parts", "NOT_FOUND"),
                        ("find_spare_parts", "INVALID_ARGUMENT"), ("get_open_purchase_orders", "found"),
                        ("get_open_purchase_orders", "empty"), ("get_open_purchase_orders", "INVALID_ARGUMENT")}


def test_every_seeded_part_gives_the_same_stock_and_orders_through_both_paths(remote, local):
    parts = sorted({row["part_number"] for row in h.seeded("purchase_orders")})
    orders = 0
    for part in parts:
        arguments = {"part_number": part, "raised_within_days": 30}
        over_mcp = remote.get_open_purchase_orders(arguments)
        assert over_mcp == local.get_open_purchase_orders(arguments)
        assert remote.find_spare_parts({"part_number": part}) == local.find_spare_parts({"part_number": part})
        assert erp.purchase_order_finding(part, over_mcp) == erp.purchase_order_finding(
            part, local.get_open_purchase_orders(arguments))
        orders += over_mcp.result.returned
    assert len(parts) == 97 and orders == 47 and remote.issues == ()


def test_typed_methods_and_call_tool_are_the_same_call(remote):
    assert remote.find_spare_parts({"part_number": h.PART}) == remote.call_tool("find_spare_parts", {"part_number": h.PART})
    assert remote.get_open_purchase_orders({"part_number": h.PART}) == remote.call_tool(
        "get_open_purchase_orders", {"part_number": h.PART})
    assert remote.get_open_purchase_orders({}) == remote.call_tool("get_open_purchase_orders", None)


def test_missing_data_is_the_same_explicit_finding_through_both_paths(remote, local):
    for lookups in (remote, local):
        stock = erp.inventory_finding(h.UNKNOWN_PART, lookups.find_spare_parts({"part_number": h.UNKNOWN_PART}))
        assert [i.code.value for i in stock.issues] == ["part_not_found"]
        wrong_class = erp.inventory_finding(h.PART, lookups.find_spare_parts({"part_number": h.PART}), asset_code="CHILLER")
        right = lookups.find_spare_parts({"part_number": h.PART}).result.parts[0].asset_code.value
        assert [i.code.value for i in wrong_class.issues] == (["asset_class_mismatch"] if right != "CHILLER" else [])
        nothing = erp.purchase_order_finding(h.UNKNOWN_PART, lookups.get_open_purchase_orders({"part_number": h.UNKNOWN_PART}))
        assert nothing.complete and nothing.orders == ()


# ---------------------------------------------------------------- 3. provider (data) failures


@pytest.mark.parametrize(("tables", "broken", "working"), [
    ({"purchase_orders": None}, "get_open_purchase_orders", "find_spare_parts"),
    ({"purchase_orders": [h.order(status="lost")]}, "get_open_purchase_orders", "find_spare_parts"),
    ({"purchase_orders": [h.order(), h.order()]}, "get_open_purchase_orders", "find_spare_parts"),
    ({"purchase_orders": [dict(h.order(), asset_tag="VPW-CONV-BELT-01")]}, "get_open_purchase_orders", "find_spare_parts"),
    ({"inventory": None}, "find_spare_parts", "get_open_purchase_orders"),
    ({"part_suppliers": None}, "find_spare_parts", "get_open_purchase_orders"),
    ({"inventory": h.seeded("inventory") + [h.seeded("inventory")[8]]}, "find_spare_parts", "get_open_purchase_orders"),
])
def test_an_unusable_table_is_the_same_data_unavailable_failure_through_both_paths(tmp_path, tables, broken, working):
    folder = h.make_runtime(tmp_path / "mock_api", **tables)
    before = h.folder_digest(folder)
    local = h.local_lookups(folder)
    with McpErpClient(folder, h.REFERENCE_DATE) as remote:
        assert remote.available
        over_mcp = remote.call_tool(broken, {"part_number": h.PART})
        assert over_mcp == local.registry.execute(broken, {"part_number": h.PART})
        assert isinstance(over_mcp, ToolFailure) and over_mcp.error.code is ToolErrorCode.DATA_UNAVAILABLE
        assert str(tmp_path) not in over_mcp.model_dump_json()
        still = remote.call_tool(working, {"part_number": h.PART})
        assert still == local.registry.execute(working, {"part_number": h.PART}) and still.ok
        assert remote.available and remote.issues == ()  # a tool failure is not a transport failure
    assert h.folder_digest(folder) == before


def test_a_table_that_breaks_while_the_server_runs_fails_the_next_call(tmp_path):
    folder = h.make_runtime(tmp_path / "mock_api")
    with McpErpClient(folder, h.REFERENCE_DATE) as remote:
        assert remote.get_open_purchase_orders({"part_number": h.PART}).ok
        (folder / "purchase_orders.json").write_text("[]", encoding="utf-8")
        response = remote.get_open_purchase_orders({"part_number": h.PART})
        assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE


# ---------------------------------------------------------------- 4. the allow-list, both ways


@pytest.mark.parametrize("name", ["request_human_review", "get_sensor_history", "create_purchase_order", "run_sql"])
def test_a_tool_outside_the_allow_list_never_reaches_the_server(tmp_path, runtime, name):
    state = tmp_path / "state"
    with McpErpClient(runtime, h.REFERENCE_DATE, command=standin("empty_success", state)) as client:
        assert client.available
        response = client.call_tool(name, {"reason": "order 10 bearings"})
        assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT
        assert calls(state) == [] and client.issues[-1].kind is McpIssueKind.TOOL_NOT_ALLOWED
        assert client.available  # refusing a name is not a transport problem


@pytest.mark.parametrize(("mode", "kind"), [("extra_tool", McpIssueKind.TOOLS_NOT_ALLOWED),
                                            ("missing_tool", McpIssueKind.TOOLS_NOT_ALLOWED),
                                            ("changed_schema", McpIssueKind.SCHEMA_MISMATCH)])
def test_the_client_refuses_a_server_whose_tools_are_not_exactly_the_approved_ones(tmp_path, runtime, mode, kind):
    state = tmp_path / "state"
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=standin(mode, state), run_id=RUN_ID)
    assert client.start() is False and not client.available and client.tool_names == ()
    assert [(i.kind, i.run_id) for i in client.issues] == [(kind, RUN_ID)]
    for call in (client.find_spare_parts, client.get_open_purchase_orders):
        response = call({"part_number": h.PART})
        assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert calls(state) == [] and gone(pid_of(state))
    client.close()


# ---------------------------------------------------------------- 5. server unavailable, lost, slow or wrong


@pytest.mark.parametrize("command", [
    [str(Path(sys.executable).parent / "no_such_interpreter.exe")],
    [sys.executable, "-I", "-c", "import sys; sys.exit(7)"],
    [sys.executable, "-I", "-c", "print('hello, I am not an MCP server')"],
    [sys.executable, "-I", "-m", "capstone.mcp.server"],  # usage error: exits 2
])
def test_a_server_that_cannot_be_started_makes_the_client_unavailable_not_broken(runtime, command):
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=command, start_timeout_s=10, run_id=RUN_ID)
    assert client.start() is False and not client.available
    assert client.issues and client.issues[0].kind is McpIssueKind.START_FAILED
    response = client.find_spare_parts({"part_number": h.PART})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert not erp.inventory_finding(h.PART, response).verified
    client.close()


def test_a_missing_runtime_folder_is_a_start_failure(tmp_path):
    client = McpErpClient(tmp_path / "nowhere", h.REFERENCE_DATE, start_timeout_s=15)
    assert client.start() is False and client.issues[0].kind is McpIssueKind.START_FAILED
    assert client.get_open_purchase_orders({"part_number": h.PART}).error.code is ToolErrorCode.DATA_UNAVAILABLE
    client.close()


def test_a_server_that_never_completes_the_handshake_times_out_and_is_stopped(tmp_path, runtime):
    state = tmp_path / "state"
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=standin("hang_start", state), start_timeout_s=3)
    began = time.monotonic()
    assert client.start() is False and time.monotonic() - began < 15
    assert client.issues[0].kind is McpIssueKind.START_FAILED
    client.close()
    assert gone(pid_of(state))


def test_a_call_that_is_not_answered_times_out_once_and_is_never_retried(tmp_path, runtime):
    state = tmp_path / "state"
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=standin("hang", state), call_timeout_s=1.5, run_id=RUN_ID)
    assert client.start() is True
    began = time.monotonic()
    response = client.get_open_purchase_orders({"part_number": h.PART})
    assert time.monotonic() - began < 10
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert not erp.purchase_order_finding(h.PART, response).complete
    assert [(i.kind, i.tool, i.run_id) for i in client.issues] == [(McpIssueKind.TIMEOUT, "get_open_purchase_orders", RUN_ID)]
    assert not client.available
    again = client.find_spare_parts({"part_number": h.PART})
    assert again.error.code is ToolErrorCode.DATA_UNAVAILABLE and client.issues[-1].kind is McpIssueKind.NOT_CONNECTED
    assert calls(state) == ["get_open_purchase_orders"]  # one attempt reached the server; nothing was retried
    client.close()
    assert gone(pid_of(state))


def test_a_server_that_dies_during_a_call_is_a_failure_not_an_empty_result(tmp_path, runtime):
    state = tmp_path / "state"
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=standin("die", state), call_timeout_s=5)
    assert client.start() is True
    response = client.find_spare_parts({"part_number": h.PART})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert client.issues[0].kind in (McpIssueKind.SERVER_UNAVAILABLE, McpIssueKind.TIMEOUT) and not client.available
    assert calls(state) == ["find_spare_parts"]
    client.close()


def test_a_real_server_killed_between_calls_fails_the_next_call(tmp_path, runtime):
    state = tmp_path / "state"
    client = McpErpClient(runtime, h.REFERENCE_DATE, command=standin("real", state, runtime), call_timeout_s=5)
    assert client.start() is True and client.get_open_purchase_orders({"part_number": h.PART}).ok
    pid = pid_of(state)
    kill(pid)
    assert gone(pid)
    response = client.get_open_purchase_orders({"part_number": h.PART})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert client.issues[-1].kind in (McpIssueKind.SERVER_UNAVAILABLE, McpIssueKind.TIMEOUT, McpIssueKind.NOT_CONNECTED)
    assert not client.available
    client.close()


@pytest.mark.parametrize("mode", ["malformed", "wrong_tool", "protocol_error"])
def test_a_reply_that_is_not_the_tools_envelope_is_an_internal_error(tmp_path, runtime, mode):
    state = tmp_path / "state"
    with McpErpClient(runtime, h.REFERENCE_DATE, command=standin(mode, state), run_id=RUN_ID) as client:
        assert client.available
        for name in erp.ERP_MCP_TOOL_NAMES:
            response = client.call_tool(name, {"part_number": h.PART})
            assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INTERNAL_ERROR
            assert "hunter2" not in response.model_dump_json() and "502" not in response.model_dump_json()
        assert [i.kind for i in client.issues] == [McpIssueKind.INVALID_RESPONSE] * 2
        assert calls(state) == list(erp.ERP_MCP_TOOL_NAMES)  # each call was sent once


def test_a_well_formed_but_wrong_empty_success_cannot_be_told_apart_and_is_passed_on(tmp_path, runtime):
    """Limit of the client: it validates the shape of a reply, not its truth. The server is trusted local code,
    started from a fixed command; this test documents the boundary."""
    state = tmp_path / "state"
    with McpErpClient(runtime, h.REFERENCE_DATE, command=standin("empty_success", state)) as client:
        response = client.get_open_purchase_orders({"part_number": h.PART})
        assert response.ok and response.result.orders == ()


# ---------------------------------------------------------------- 6. read-only, no secrets, no network


def test_no_file_is_written_by_server_or_client(tmp_path):
    folder = h.make_runtime(tmp_path / "data" / "mock_api")
    before = h.folder_digest(tmp_path)
    with McpErpClient(folder, h.REFERENCE_DATE) as client:
        for name, arguments in PARITY:
            client.call_tool(name, arguments)
        client.call_tool("request_human_review", {"reason": "please order"})
    assert h.folder_digest(tmp_path) == before
    assert sorted(p.name for p in (tmp_path / "data").iterdir()) == ["mock_api"]


def test_the_server_process_does_not_inherit_secrets(tmp_path, runtime, monkeypatch):
    monkeypatch.setenv("PLANTGUARD_FAKE_SECRET", "s3cr3t")
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    state = tmp_path / "state"
    with McpErpClient(runtime, h.REFERENCE_DATE, command=standin("real", state, runtime), start_timeout_s=60) as client:
        assert client.find_spare_parts({"part_number": h.PART}).ok
    names = (state / "env.txt").read_text(encoding="utf-8").split("\n")
    assert "PLANTGUARD_FAKE_SECRET" not in names and "GEMINI_API_KEY" not in names
    assert not [name for name in names if name.endswith(("_API_KEY", "_TOKEN", "_SECRET", "PASSWORD"))]


def test_the_server_makes_no_network_connection(tmp_path, runtime):
    state = tmp_path / "state"
    with McpErpClient(runtime, h.REFERENCE_DATE, command=standin("audited", state, runtime)) as client:
        assert client.available
        for name, arguments in PARITY[:6] + PARITY[18:24]:
            client.call_tool(name, arguments)
    assert (state / "audit_installed.txt").exists()
    assert not (state / "network.txt").exists()
