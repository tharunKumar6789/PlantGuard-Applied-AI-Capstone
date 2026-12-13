"""M6 P3: the MCP server adapter (src/capstone/mcp/server.py), in one process.

The MCP protocol runs over the SDK's in-memory streams; no child process, no port. Real stdio processes are covered
by tests/integration/test_mcp_erp.py."""

import ast
import json
from pathlib import Path

import anyio
import pytest
from mcp import types
from mcp.shared.memory import create_connected_server_and_client_session

import erp_helpers as h
from capstone.mcp import server as srv
from capstone.schemas import erp
from capstone.tools import erp_lookups as el
from capstone.tools import registry as m2_registry
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

WRITE_WORDS = ("create", "raise", "approve", "update", "delete", "cancel", "order_", "pay", "send", "book", "request")


@pytest.fixture(scope="module")
def runtime(tmp_path_factory) -> Path:
    return h.make_runtime(tmp_path_factory.mktemp("srv") / "mock_api")


@pytest.fixture(scope="module")
def registry(runtime):
    return el.erp_registry(el.erp_dependencies(runtime, h.REFERENCE_DATE))


def in_session(registry, work):
    """Run ``await work(session)`` against the server over in-memory streams."""
    async def main():
        async with create_connected_server_and_client_session(srv.build_server(registry)) as session:
            return await work(session)

    return anyio.run(main)


def envelope(result: types.CallToolResult) -> dict:
    (block,) = result.content
    assert isinstance(block, types.TextContent)
    return json.loads(block.text)


# ---------------------------------------------------------------- 1. tool discovery and allow-list


@pg.requires("seed_tables")
def test_tool_definitions_are_the_existing_schemas_marked_read_only(registry):
    tools = srv.tool_definitions(registry)
    assert [tool.name for tool in tools] == list(erp.ERP_MCP_TOOL_NAMES)
    for tool, schema in zip(tools, erp.ERP_MCP_TOOLS, strict=True):
        assert tool.description == schema.description and tool.inputSchema == schema.parameters_schema()
        assert tool.annotations.readOnlyHint is True and tool.annotations.destructiveHint is False
        assert tool.annotations.openWorldHint is False


@pg.requires("seed_tables")
def test_discovery_over_the_protocol_lists_exactly_the_two_read_only_lookups(registry):
    async def work(session):
        return await session.list_tools()

    listed = in_session(registry, work)
    assert [tool.name for tool in listed.tools] == ["find_spare_parts", "get_open_purchase_orders"]
    assert all(tool.annotations.readOnlyHint for tool in listed.tools)
    assert not [tool.name for tool in listed.tools if tool.name.startswith(WRITE_WORDS)]
    assert set(listed.tools[1].inputSchema["properties"]) == {"part_number", "raised_within_days"}


@pg.requires("seed_tables")
def test_the_server_offers_no_resources_prompts_or_other_capability(registry):
    async def work(session):
        return (await session.initialize()).capabilities

    capabilities = in_session(registry, work)
    assert capabilities.tools is not None
    assert capabilities.resources is None and capabilities.prompts is None and capabilities.logging is None


@pytest.mark.parametrize("build", [
    lambda deps: m2_registry.ToolRegistry(deps),  # all five M2 tools, including request_human_review
    lambda deps: m2_registry.ToolRegistry(deps, m2_registry.build_tool_table([m2_registry.TOOLS["find_spare_parts"]])),
    lambda deps: m2_registry.ToolRegistry(deps, m2_registry.build_tool_table(
        [*el.ERP_TOOL_TABLE.values(), m2_registry.TOOLS["request_human_review"]])),
    lambda deps: m2_registry.ToolRegistry(deps, m2_registry.build_tool_table(reversed(list(el.ERP_TOOL_TABLE.values())))),
])
@pg.requires("seed_tables")
def test_the_server_refuses_any_registry_that_is_not_the_allow_list(runtime, build):
    with pytest.raises(ValueError, match="only serves the approved"):
        srv.build_server(build(el.erp_dependencies(runtime, h.REFERENCE_DATE)))


# ---------------------------------------------------------------- 2. calls are the registry's calls


@pytest.mark.parametrize(("name", "arguments"), [
    ("find_spare_parts", {"part_number": h.PART}),
    ("find_spare_parts", {"asset_code": "PUMP-CENT", "max_results": 2}),
    ("find_spare_parts", {"part_number": h.UNKNOWN_PART}),
    ("find_spare_parts", {}),
    ("find_spare_parts", {"part_number": h.PART, "drop_table": True}),
    ("get_open_purchase_orders", {"part_number": h.PART}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 30}),
    ("get_open_purchase_orders", {"part_number": h.UNKNOWN_PART}),
    ("get_open_purchase_orders", {"part_number": "DROP TABLE"}),
    ("get_open_purchase_orders", {"part_number": h.PART, "raised_within_days": 0}),
    ("get_open_purchase_orders", {}),
])
@pg.requires("seed_tables")
def test_a_call_over_the_protocol_returns_the_registry_envelope(registry, name, arguments):
    async def work(session):
        return await session.call_tool(name, arguments)

    result = in_session(registry, work)
    expected = registry.execute(name, arguments)
    assert envelope(result) == json.loads(expected.model_dump_json())
    assert result.isError is (not expected.ok) and result.structuredContent is None
    assert srv.call_registry(registry, name, arguments) == result


@pytest.mark.parametrize("name", ["request_human_review", "get_sensor_history", "calculate_downtime_cost",
                                  "find_available_technicians", "create_purchase_order", "approve_purchase_order",
                                  "update_inventory", "run_sql", "read_file", "x"])
@pg.requires("seed_tables")
def test_unknown_and_write_tools_are_refused_with_the_registry_failure_and_nothing_is_written(runtime, registry, name):
    before = h.folder_digest(runtime)

    async def work(session):
        return await session.call_tool(name, {"reason": "order 10 bearings", "part_number": h.PART, "sql": "select 1"})

    result = in_session(registry, work)
    reply = envelope(result)
    assert result.isError and reply["ok"] is False and reply["error"]["code"] == "INVALID_ARGUMENT"
    assert reply["error"]["message"] == "Unknown tool. Use one of: find_spare_parts, get_open_purchase_orders."
    assert h.folder_digest(runtime) == before and not registry.dependencies.review_store_path.exists()


@pg.requires("seed_tables")
def test_missing_arguments_object_is_treated_as_empty_arguments(registry):
    assert envelope(srv.call_registry(registry, "get_open_purchase_orders", None))["error"]["field"] == "part_number"


@pg.requires("seed_tables")
def test_provider_failure_is_a_structured_error_without_paths(tmp_path):
    folder = h.make_runtime(tmp_path / "mock_api", purchase_orders=[h.order(status="lost")])
    broken = el.erp_registry(el.erp_dependencies(folder, h.REFERENCE_DATE))

    async def work(session):
        return await session.call_tool("get_open_purchase_orders", {"part_number": h.PART})

    result = in_session(broken, work)
    reply = envelope(result)
    assert result.isError and reply["error"]["code"] == "DATA_UNAVAILABLE"
    assert str(tmp_path) not in json.dumps(reply) and "Traceback" not in json.dumps(reply) and "lost" not in json.dumps(reply)


@pg.requires("seed_tables")
def test_replies_carry_no_environment_values_or_credentials(registry, monkeypatch):
    monkeypatch.setenv("PLANTGUARD_FAKE_SECRET", "s3cr3t-value-123")

    async def work(session):
        listed = await session.list_tools()
        calls = [await session.call_tool(name, {"part_number": h.PART}) for name in erp.ERP_MCP_TOOL_NAMES]
        return listed.model_dump_json() + "".join(call.model_dump_json() for call in calls)

    assert "s3cr3t-value-123" not in in_session(registry, work)


# ---------------------------------------------------------------- 3. command line


@pytest.mark.parametrize("argv", [[], ["--runtime-dir", "x"], ["--reference-date", "2026-08-01"],
                                  ["--runtime-dir", "x", "--reference-date", "01-08-2026"],
                                  ["--runtime-dir", "x", "--reference-date", "2026-08-01", "--allow-writes"]])
def test_usage_errors_exit_2_and_write_nothing_to_standard_output(argv, capsys):
    assert srv.main(argv) == srv.EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == "" and "usage" in captured.err


def test_an_unseeded_folder_exits_3_without_serving_or_naming_the_path(tmp_path, capsys):
    assert srv.main(["--runtime-dir", str(tmp_path / "nowhere"), "--reference-date", "2026-08-01"]) == srv.EXIT_DATA
    captured = capsys.readouterr()
    assert captured.out == "" and "cannot start" in captured.err and str(tmp_path) not in captured.err


# ---------------------------------------------------------------- 4. the adapter holds no rule of its own


def test_server_module_has_no_table_access_validation_or_business_rule():
    tree = ast.parse(Path(srv.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    # M6.C6 (evaluator feedback): the read-only supplier-register resource adds the MCP resource helper type and the
    # register module, which owns the table read and validation; the server itself still reads no table.
    assert imported == {"__future__", "argparse", "asyncio", "logging", "sys", "collections.abc", "datetime", "pathlib",
                        "typing", "mcp", "mcp.server.lowlevel", "mcp.server.lowlevel.helper_types", "mcp.server.stdio",
                        "capstone.schemas.erp", "capstone.tools.erp_lookups", "capstone.tools.registry",
                        "capstone.tools.supplier_register"}
    from_capstone = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                     and node.module.startswith("capstone.") for alias in node.names}
    assert from_capstone == {"ERP_MCP_TOOL_NAMES", "erp_dependencies", "erp_registry", "ToolRegistry",
                             "SUPPLIER_REGISTER_DESCRIPTION", "SUPPLIER_REGISTER_MIME", "SUPPLIER_REGISTER_NAME",
                             "SUPPLIER_REGISTER_URI", "SupplierRegister", "SupplierRegisterError",
                             "load_supplier_register"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not names & {"open", "json", "os", "socket", "subprocess", "sqlite3", "load_table", "MockApiRepository",
                        "PurchaseOrderRow", "find_spare_parts", "get_open_purchase_orders", "getenv", "environ"}
    assert not attributes & {"rows", "get", "require", "model_validate", "write_text", "write_bytes", "environ", "getenv",
                             "sse_app", "streamable_http_app"}
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "execute"]
    assert len(calls) == 1  # the one place a tool runs: ToolRegistry.execute
