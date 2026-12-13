"""PlantGuard inventory/ERP MCP server: the two read-only lookups and one read-only resource over local stdio (design:
docs/m6_phase0_design.md §7; decisions M6-D2–D4, D14, D16, D26; resource added for evaluator feedback M6.C6).

    python -m capstone.mcp.server --runtime-dir <runtime>/mock_api --reference-date 2026-08-01

The server is a thin adapter around the existing ``ToolRegistry``:

- it offers exactly the tools of the approved allow-list (``find_spare_parts``, ``get_open_purchase_orders``), each
  with its existing name, description and argument schema;
- every call is passed, unchanged, to ``ToolRegistry.execute(name, arguments)`` — the same call local code makes — and
  the ``ToolSuccess`` / ``ToolFailure`` envelope it returns is sent back as JSON.

- it offers one read-only resource, ``erp://suppliers`` (the supplier register: ID, tier, status, on-time delivery),
  built once at start from the same seeded runtime folder (``capstone.tools.supplier_register``). If that table is
  unusable the server still serves the two lookups but offers no resource capability, so a reader gets
  "unavailable", never an empty register.

It holds no lookup, validation or business rule of its own, has no write path, takes its two settings from the command
line (it reads no settings file and no ``.env``), opens no port and writes only protocol messages to standard output.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.stdio import stdio_server

from capstone.schemas.erp import ERP_MCP_TOOL_NAMES
from capstone.tools.erp_lookups import erp_dependencies, erp_registry
from capstone.tools.registry import ToolRegistry
from capstone.tools.supplier_register import (
    SUPPLIER_REGISTER_DESCRIPTION,
    SUPPLIER_REGISTER_MIME,
    SUPPLIER_REGISTER_NAME,
    SUPPLIER_REGISTER_URI,
    SupplierRegister,
    SupplierRegisterError,
    load_supplier_register,
)

logger = logging.getLogger(__name__)

SERVER_NAME = "plantguard-erp"
SERVER_VERSION = "1"
EXIT_USAGE = 2
EXIT_DATA = 3


def tool_definitions(registry: ToolRegistry) -> list[types.Tool]:
    """The registry's tools as MCP tool definitions: existing name, description and argument schema, marked read-only."""
    return [
        types.Tool(
            name=schema.name,
            description=schema.description,
            inputSchema=schema.parameters_schema(),
            annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                                              openWorldHint=False),
        )
        for schema in registry.schemas()
    ]


def call_registry(registry: ToolRegistry, name: str, arguments: Mapping[str, Any] | None) -> types.CallToolResult:
    """One MCP tool call: run it through the registry and wrap the envelope. Nothing is decided here."""
    response = registry.execute(name, arguments or {})
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=response.model_dump_json())], isError=not response.ok
    )


def resource_definitions(register: SupplierRegister | None) -> list[types.Resource]:
    """The read-only resources on offer: the supplier register when it could be built, otherwise none."""
    if register is None:
        return []
    return [types.Resource(uri=SUPPLIER_REGISTER_URI, name=SUPPLIER_REGISTER_NAME,
                           description=SUPPLIER_REGISTER_DESCRIPTION, mimeType=SUPPLIER_REGISTER_MIME)]


def read_register(register: SupplierRegister | None, uri: Any) -> list[ReadResourceContents]:
    """One resource read. Any URI other than the supplier register, or no register, is an error for the client."""
    if str(uri) != SUPPLIER_REGISTER_URI:
        raise ValueError("unknown resource")
    if register is None:
        raise ValueError("resource unavailable")
    return [ReadResourceContents(content=register.to_json(), mime_type=SUPPLIER_REGISTER_MIME)]


def build_server(registry: ToolRegistry, register: SupplierRegister | None = None) -> Server:
    """An MCP server over ``registry`` (and the supplier register, if given). Refuses a registry that is not exactly
    the approved allow-list."""
    if registry.names() != ERP_MCP_TOOL_NAMES:
        raise ValueError("the MCP server only serves the approved inventory/ERP lookups")
    server: Server = Server(SERVER_NAME, version=SERVER_VERSION)

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        return tool_definitions(registry)

    # validate_input=False: arguments are validated once, by the registry, exactly as for a local call.
    @server.call_tool(validate_input=False)
    async def _call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
        return call_registry(registry, name, arguments)

    if register is None:
        return server  # no register: no resource capability at all (the M6 server exactly)

    @server.list_resources()
    async def _list_resources() -> list[types.Resource]:
        return resource_definitions(register)

    @server.read_resource()
    async def _read_resource(uri: Any) -> list[ReadResourceContents]:
        return read_register(register, uri)

    return server


async def serve(registry: ToolRegistry, register: SupplierRegister | None = None) -> None:
    """Serve one client over standard input and output until it disconnects."""
    server = build_server(registry, register)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m capstone.mcp.server", description=__doc__.splitlines()[0])
    parser.add_argument("--runtime-dir", required=True, type=Path, help="folder holding the seeded mock API tables")
    parser.add_argument("--reference-date", required=True, type=date.fromisoformat, help="'today' as YYYY-MM-DD")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        options = _parse(argv)
    except SystemExit as stop:  # argparse has already written the reason to standard error
        return EXIT_USAGE if stop.code else 0
    try:
        registry = erp_registry(erp_dependencies(options.runtime_dir, options.reference_date))
    except Exception as error:  # no seeded runtime copy: say so on standard error, never on the protocol stream
        print(f"plantguard-erp: cannot start ({type(error).__name__})", file=sys.stderr)
        return EXIT_DATA
    try:
        register: SupplierRegister | None = load_supplier_register(options.runtime_dir)
    except SupplierRegisterError as error:  # the lookups still work; the resource is simply not offered
        print(f"plantguard-erp: supplier register unavailable ({error})", file=sys.stderr)
        register = None
    asyncio.run(serve(registry, register))
    return 0


if __name__ == "__main__":
    sys.exit(main())
