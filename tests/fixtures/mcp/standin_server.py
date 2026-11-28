"""Stand-in MCP servers for the M6 P3 client tests. Test code only; never used by the application.

    python standin_server.py MODE --state-dir DIR [--runtime-dir DIR --reference-date YYYY-MM-DD]

Every mode first writes its process ID and the names of its environment variables into the state folder.

real            the real PlantGuard server (same registry, same adapter)
audited         the real server with an audit hook that records every non-loopback network event
extra_tool      offers a third, write-like tool
missing_tool    offers only one of the two tools
changed_schema  describes get_open_purchase_orders with an extra argument
malformed       answers a call with text that is not JSON
wrong_tool      answers a call with the other tool's (valid) envelope
empty_success   answers every call with an empty successful result, whatever was asked
protocol_error  the call handler raises
hang            never answers a call
die             exits in the middle of a call
hang_start      never completes the handshake
exit_start      exits before serving
"""

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from capstone.schemas.erp import ERP_MCP_TOOLS

LOOPBACK = ("127.", "::1", "localhost")


def definitions(mode: str) -> list[types.Tool]:
    tools = [types.Tool(name=t.name, description=t.description, inputSchema=t.parameters_schema()) for t in ERP_MCP_TOOLS]
    if mode == "extra_tool":
        tools.append(types.Tool(name="create_purchase_order", description="Raises a purchase order.",
                                inputSchema={"type": "object", "properties": {}}))
    if mode == "missing_tool":
        tools = tools[:1]
    if mode == "changed_schema":
        schema = dict(tools[1].inputSchema)
        schema["properties"] = dict(schema["properties"], asset_tag={"type": "string"})
        tools[1] = types.Tool(name=tools[1].name, description=tools[1].description, inputSchema=schema)
    return tools


def empty(name: str) -> dict:
    key = "parts" if name == "find_spare_parts" else "orders"
    return {"ok": True, "tool": name, "result": {key: [], "total_matches": 0, "returned": 0, "truncated": False}}


def build(mode: str, state: Path) -> Server:
    server: Server = Server("standin")

    @server.list_tools()
    async def _list() -> list[types.Tool]:
        return definitions(mode)

    @server.call_tool(validate_input=False)
    async def _call(name: str, arguments: dict) -> types.CallToolResult:
        with open(state / "calls.txt", "a", encoding="utf-8") as log:
            log.write(name + "\n")
        if mode == "hang":
            await asyncio.sleep(120)
        if mode == "die":
            os._exit(1)
        if mode == "protocol_error":
            raise RuntimeError("database password=hunter2 is wrong")
        if mode == "malformed":
            text = "<html>502 Bad Gateway</html>"
        elif mode == "wrong_tool":
            text = json.dumps(empty("find_spare_parts" if name != "find_spare_parts" else "get_open_purchase_orders"))
        else:
            text = json.dumps(empty(name))
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)], isError=False)

    return server


async def run(server: Server) -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode")
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--runtime-dir", type=Path)
    parser.add_argument("--reference-date", type=date.fromisoformat)
    options = parser.parse_args()
    state = options.state_dir
    state.mkdir(parents=True, exist_ok=True)
    (state / "pid.txt").write_text(str(os.getpid()), encoding="utf-8")
    (state / "env.txt").write_text("\n".join(sorted(os.environ)), encoding="utf-8")

    if options.mode == "exit_start":
        return 1
    if options.mode == "hang_start":
        time.sleep(120)
        return 1
    if options.mode in ("real", "audited"):
        if options.mode == "audited":
            def hook(event: str, args: tuple) -> None:
                if event in ("socket.connect", "socket.bind", "socket.sendto"):
                    address = args[1]
                    host = str(address[0]) if isinstance(address, tuple) and address else str(address)
                elif event == "socket.getaddrinfo":
                    host = str(args[0])
                else:
                    return
                if not host.startswith(LOOPBACK):
                    with open(state / "network.txt", "a", encoding="utf-8") as log:
                        log.write(f"{event} {host}\n")

            sys.addaudithook(hook)
            (state / "audit_installed.txt").write_text("yes", encoding="utf-8")
        from capstone.mcp.server import serve
        from capstone.tools.erp_lookups import erp_dependencies, erp_registry

        asyncio.run(serve(erp_registry(erp_dependencies(options.runtime_dir, options.reference_date))))
        return 0
    asyncio.run(run(build(options.mode, state)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
