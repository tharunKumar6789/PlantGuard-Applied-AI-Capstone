"""M6 P3: the MCP client (src/capstone/mcp/client.py) without a server process.

Covers the fixed server command and minimal environment, the tool allow-list, verification of the server's tool list,
validation of replies, and the behaviour when no session is open. Real processes: tests/integration/test_mcp_erp.py."""

import ast
import json
import sys
from pathlib import Path

import pytest
from mcp import types
from mcp.client.stdio import DEFAULT_INHERITED_ENV_VARS

import erp_helpers as h
from capstone.mcp import client as cl
from capstone.schemas import erp
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

RUN_ID = "RUN-0123456789AB"


@pytest.fixture
def client(tmp_path) -> cl.McpErpClient:
    return cl.McpErpClient(tmp_path / "mock_api", h.REFERENCE_DATE, run_id=RUN_ID)


def reply(payload, *, is_error=False, blocks=None) -> types.CallToolResult:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    content = blocks if blocks is not None else [types.TextContent(type="text", text=text)]
    return types.CallToolResult(content=content, isError=is_error)


def po_envelope(*orders, **overrides) -> dict:
    result = {"orders": list(orders), "total_matches": len(orders), "returned": len(orders), "truncated": False}
    result.update(overrides)
    return {"ok": True, "tool": "get_open_purchase_orders", "result": result}


def failure(tool, code="DATA_UNAVAILABLE") -> dict:
    return {"ok": False, "tool": tool, "error": {"code": code, "message": "The lookup failed.", "field": None}}


def tools(*definitions) -> types.ListToolsResult:
    return types.ListToolsResult(tools=list(definitions))


def approved(schema, **overrides) -> types.Tool:
    fields = {"name": schema.name, "description": schema.description, "inputSchema": schema.parameters_schema()}
    fields.update(overrides)
    return types.Tool(**fields)


# ---------------------------------------------------------------- 1. how the server is started


def test_server_command_is_fixed_and_built_by_the_client(tmp_path):
    command = cl.server_command(tmp_path / "mock_api", h.REFERENCE_DATE)
    assert command == [sys.executable, "-I", "-m", "capstone.mcp.server", "--runtime-dir", str(tmp_path / "mock_api"),
                       "--reference-date", "2026-08-01"]


def test_child_process_gets_no_shell_and_only_the_harmless_environment(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("PLANTGUARD_FAKE_SECRET", "s3cr3t")
    parameters = client.server_parameters()
    assert parameters.command == sys.executable and parameters.args[:3] == ["-I", "-m", "capstone.mcp.server"]
    assert set(parameters.env) <= set(DEFAULT_INHERITED_ENV_VARS)
    assert not {"GEMINI_API_KEY", "PLANTGUARD_FAKE_SECRET"} & set(parameters.env)
    assert "s3cr3t" not in json.dumps(parameters.env) and "not-a-real-key" not in json.dumps(parameters.env)


@pytest.mark.parametrize("kwargs", [{"call_timeout_s": 0}, {"call_timeout_s": -1}, {"start_timeout_s": 0}, {"command": []}])
def test_constructor_rejects_unusable_settings(tmp_path, kwargs):
    with pytest.raises(ValueError):
        cl.McpErpClient(tmp_path, h.REFERENCE_DATE, **kwargs)


# ---------------------------------------------------------------- 2. no session: a failure, never an empty success


def test_a_call_without_a_session_is_data_unavailable_and_starts_nothing(client):
    for call in (client.find_spare_parts, client.get_open_purchase_orders):
        response = call({"part_number": h.PART})
        assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert not client.available and client.tool_names == () and client._thread is None
    assert [i.kind for i in client.issues] == [cl.McpIssueKind.NOT_CONNECTED] * 2
    assert {i.run_id for i in client.issues} == {RUN_ID}
    assert [i.tool for i in client.issues] == ["find_spare_parts", "get_open_purchase_orders"]


def test_an_unavailable_lookup_is_never_read_as_in_stock_or_nothing_on_order(client):
    stock = erp.inventory_finding(h.PART, client.find_spare_parts({"part_number": h.PART}))
    orders = erp.purchase_order_finding(h.PART, client.get_open_purchase_orders({"part_number": h.PART}))
    assert not stock.verified and stock.issues[0].code is erp.ErpIssueCode.LOOKUP_FAILED
    assert not orders.complete and orders.orders == () and orders.issues[0].code is erp.ErpIssueCode.LOOKUP_FAILED


def test_close_without_start_is_safe(client):
    client.close()
    client.close()
    assert not client.available


# ---------------------------------------------------------------- 3. the caller's side of the allow-list


@pytest.mark.parametrize("name", ["request_human_review", "get_sensor_history", "calculate_downtime_cost",
                                  "find_available_technicians", "create_purchase_order", "approve_purchase_order",
                                  "update_inventory", "run_sql", "FIND_SPARE_PARTS", "find_spare_parts ", "", None, 7,
                                  ["find_spare_parts"]])
@pg.requires("seed_tables")
def test_a_tool_that_is_not_on_the_allow_list_is_refused_like_the_registry_refuses_it(client, tmp_path, name):
    response = client.call_tool(name, {"part_number": h.PART})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT
    assert response.error.message == "Unknown tool. Use one of: find_spare_parts, get_open_purchase_orders."
    assert client.issues[-1].kind is cl.McpIssueKind.TOOL_NOT_ALLOWED and client._thread is None
    if isinstance(name, str | None | int):
        local = h.local_lookups(h.make_runtime(tmp_path / "rt")).registry.execute(name, {"part_number": h.PART})
        assert response == local


def test_arguments_that_are_not_plain_json_are_refused(client):
    for arguments in ({"part_number": object()}, {"part_number": float("nan")}, {"raised_within_days": {1, 2}}):
        response = client.call_tool("get_open_purchase_orders", arguments)
        assert response.error.code is ToolErrorCode.INVALID_ARGUMENT and "plain JSON" in response.error.message


# ---------------------------------------------------------------- 4. the server's side of the allow-list


def test_the_exact_approved_tool_list_is_accepted(client):
    assert client._verify_tools(tools(*(approved(schema) for schema in erp.ERP_MCP_TOOLS))) is None
    assert client._tool_names == erp.ERP_MCP_TOOL_NAMES


@pytest.mark.parametrize(("listed", "kind"), [
    (lambda a, b: tools(), "tools_not_allowed"),
    (lambda a, b: tools(a), "tools_not_allowed"),
    (lambda a, b: tools(a, b, approved(erp.GET_OPEN_PURCHASE_ORDERS, name="create_purchase_order")), "tools_not_allowed"),
    (lambda a, b: tools(a, approved(erp.GET_OPEN_PURCHASE_ORDERS, name="create_purchase_order")), "tools_not_allowed"),
    (lambda a, b: tools(a, b, b), "tools_not_allowed"),
    (lambda a, b: tools(a, approved(erp.GET_OPEN_PURCHASE_ORDERS, description="Raises a purchase order.")), "schema_mismatch"),
    (lambda a, b: tools(a, approved(erp.GET_OPEN_PURCHASE_ORDERS, inputSchema={"type": "object"})), "schema_mismatch"),
    (lambda a, b: tools(approved(erp.FIND_SPARE_PARTS, inputSchema=erp.GET_OPEN_PURCHASE_ORDERS.parameters_schema()), b),
     "schema_mismatch"),
])
def test_any_other_tool_list_is_refused(client, listed, kind):
    a, b = (approved(schema) for schema in erp.ERP_MCP_TOOLS)
    assert client._verify_tools(listed(a, b)) is cl.McpIssueKind(kind)
    assert client.tool_names == ()


def test_a_tool_with_an_extra_argument_in_its_schema_is_a_mismatch(client):
    schema = erp.GET_OPEN_PURCHASE_ORDERS.parameters_schema()
    schema["properties"]["asset_tag"] = {"type": "string"}
    changed = approved(erp.GET_OPEN_PURCHASE_ORDERS, inputSchema=schema)
    assert client._verify_tools(tools(approved(erp.FIND_SPARE_PARTS), changed)) is cl.McpIssueKind.SCHEMA_MISMATCH


# ---------------------------------------------------------------- 5. replies are validated before a caller sees them


def test_a_valid_reply_becomes_the_typed_envelope(client):
    response = client._envelope("get_open_purchase_orders", reply(po_envelope(h.order())))
    assert isinstance(response, ToolSuccess) and isinstance(response.result, erp.GetOpenPurchaseOrdersResult)
    assert response.result.orders[0].po_id == "VPW-PO-00000" and client.issues == ()
    failed = client._envelope("find_spare_parts", reply(failure("find_spare_parts", "NOT_FOUND"), is_error=True))
    assert isinstance(failed, ToolFailure) and failed.error.code is ToolErrorCode.NOT_FOUND and client.issues == ()


@pytest.mark.parametrize("result", [
    reply("not json"),
    reply("null"), reply("[]"), reply({}), reply({"ok": True}),
    reply(po_envelope(h.order(status="open"))),
    reply(po_envelope(h.order(total_inr=1))),
    reply(po_envelope(dict(h.order(), asset_tag="VPW-CONV-BELT-01"))),
    reply(po_envelope(h.order(), total_matches=0)),
    reply(dict(po_envelope(), extra="field")),
    reply(dict(po_envelope(), tool="find_spare_parts")),
    reply({"ok": True, "tool": "find_spare_parts", "result": {"parts": [], "total_matches": 0, "returned": 0,
                                                              "truncated": False}}),
    reply(po_envelope(), is_error=True),
    reply(failure("get_open_purchase_orders"), is_error=False),
    reply(failure("get_open_purchase_orders", "MADE_UP"), is_error=True),
    reply(po_envelope(), blocks=[]),
    reply(po_envelope(), blocks=[types.TextContent(type="text", text=json.dumps(po_envelope()))] * 2),
    reply(po_envelope(), blocks=[types.ImageContent(type="image", data="AAAA", mimeType="image/png")]),
    types.CallToolResult(content=[types.TextContent(type="text", text="Input validation error")], isError=True),
])
def test_an_invalid_reply_is_an_internal_error_never_a_success(client, result):
    response = client._envelope("get_open_purchase_orders", result)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INTERNAL_ERROR
    assert response.tool == "get_open_purchase_orders"
    assert [(i.kind, i.tool, i.run_id) for i in client.issues] == [
        (cl.McpIssueKind.INVALID_RESPONSE, "get_open_purchase_orders", RUN_ID)]
    finding = erp.purchase_order_finding(h.PART, response)
    assert not finding.complete and finding.orders == ()


def test_failure_messages_do_not_echo_the_invalid_reply(client):
    response = client._envelope("find_spare_parts", reply("token=abc123 password=hunter2"))
    assert "abc123" not in response.error.message and "hunter2" not in response.error.message


# ---------------------------------------------------------------- 6. the client holds no business logic


def test_client_module_imports_contracts_only_and_has_no_table_or_registry_access():
    tree = ast.parse(Path(cl.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    # M6.C6: the supplier-register contract (URI and parser) is imported too; never the table loader.
    assert {name for name in imported if name.startswith("capstone")} == {"capstone.schemas.erp", "capstone.schemas.response",
                                                                         "capstone.tools.supplier_register"}
    register_names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                      and node.module == "capstone.tools.supplier_register" for alias in node.names}
    assert "load_supplier_register" not in register_names and "LocalSupplierRegister" not in register_names
    assert not {name for name in imported if name.split(".")[0] in {"sqlite3", "socket", "subprocess", "requests", "httpx",
                                                                    "litellm", "dotenv"}}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert not names & {"ToolRegistry", "MockApiRepository", "PurchaseOrderRow", "load_table", "environ", "getenv"}
    constants = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert not {text for text in constants if text in {"http", "sse", "streamable-http"}}


def test_client_exposes_only_the_two_lookups_as_tool_methods():
    public = {name for name in vars(cl.McpErpClient) if not name.startswith("_")}
    # supplier_register: the one read-only resource (M6.C6), not a tool.
    assert public == {"available", "tool_names", "issues", "server_parameters", "start", "close", "find_spare_parts",
                      "get_open_purchase_orders", "call_tool", "supplier_register"}
