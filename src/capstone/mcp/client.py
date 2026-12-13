"""PlantGuard inventory/ERP MCP client: the two read-only lookups through a local stdio MCP server (design:
docs/m6_phase0_design.md §7; decisions M6-D2–D4, D16, D26).

    with McpErpClient(runtime_dir, reference_date, run_id=run_id) as lookups:
        response = lookups.find_spare_parts({"part_number": "VPW-P-00123"})

The client starts ``python -m capstone.mcp.server`` as a child process (current interpreter, isolated mode, minimal
environment, no port), keeps one session for its lifetime and offers the same ``ErpLookups`` interface as the
in-process ``LocalErpLookups``. It adds no lookup, validation or business rule: arguments go to the server as given
and each reply is checked against the typed P2 result envelope before a caller sees it.

Safety rules:

- **Allow-list both ways.** Only the approved tool names can be called. If the server offers any other tool, lacks one,
  or describes one differently from the approved schema, the client stops and every call fails.
- **Failures stay failures.** A server that does not start, dies, times out or sends an invalid reply gives a
  ``ToolFailure`` (``DATA_UNAVAILABLE`` or ``INTERNAL_ERROR``) — never an exception, never an empty success. Nothing
  is retried here. After a timeout or a lost connection the client is unavailable until a new one is started.
- ``issues`` records what went wrong on the transport (kind, tool, run ID) for the caller's log.
- **One read-only resource.** ``supplier_register()`` reads ``erp://suppliers`` (evaluator feedback M6.C6) and returns
  the typed register, or None when it is missing, refused or invalid; it is never an empty register.

Public methods are synchronous. The MCP session runs on one background thread with its own event loop.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import re
import sys
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Self

import anyio
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import get_default_environment, stdio_client
from mcp.shared.exceptions import McpError

from capstone.schemas.erp import (
    ERP_MCP_TOOLS,
    FIND_SPARE_PARTS,
    GET_OPEN_PURCHASE_ORDERS,
    ErpContractError,
    InventoryLookupResponse,
    PurchaseOrderLookupResponse,
    parse_inventory_response,
    parse_purchase_order_response,
)
from capstone.schemas.response import TOOL_NAME_PATTERN, ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools.supplier_register import (
    SUPPLIER_REGISTER_URI,
    SupplierRegister,
    SupplierRegisterError,
    parse_supplier_register,
)

logger = logging.getLogger(__name__)

SERVER_MODULE = "capstone.mcp.server"
DEFAULT_CALL_TIMEOUT_S = 5.0
DEFAULT_START_TIMEOUT_S = 20.0
_GRACE_S = 5.0  # how much longer than a timeout the calling thread waits for the session thread to answer
UNKNOWN_TOOL = "unknown_tool"  # same placeholder the tool registry uses for a name that is not verb_noun
_RESOURCE = "resource:"  # request-queue prefix that marks a resource read instead of a tool call

_SCHEMAS = {tool.name: tool for tool in ERP_MCP_TOOLS}
_PARSERS = {FIND_SPARE_PARTS.name: parse_inventory_response,
            GET_OPEN_PURCHASE_ORDERS.name: parse_purchase_order_response}


class McpIssueKind(StrEnum):
    START_FAILED = "start_failed"  # the server process could not be started or did not answer in time
    TOOLS_NOT_ALLOWED = "tools_not_allowed"  # the server's tool list is not exactly the allow-list
    SCHEMA_MISMATCH = "schema_mismatch"  # a tool is described differently from the approved schema
    NOT_CONNECTED = "not_connected"  # called before start(), after close(), or after an earlier failure
    TIMEOUT = "timeout"
    SERVER_UNAVAILABLE = "server_unavailable"  # the connection was lost during a call
    INVALID_RESPONSE = "invalid_response"  # the reply is not a valid result envelope for the tool
    TOOL_NOT_ALLOWED = "tool_not_allowed"  # the caller asked for a tool that is not on the allow-list
    RESOURCE_UNAVAILABLE = "resource_unavailable"  # the server refused the resource read or does not offer it


@dataclass(frozen=True)
class McpIssue:
    kind: McpIssueKind
    tool: str | None = None
    run_id: str | None = None


def server_command(runtime_dir: Path, reference_date: date) -> list[str]:
    """The fixed server command: this interpreter, isolated mode, the server module, the two settings."""
    return [sys.executable, "-I", "-m", SERVER_MODULE, "--runtime-dir", str(Path(runtime_dir)),
            "--reference-date", reference_date.isoformat()]


class McpErpClient:
    """The inventory/ERP lookups over MCP. Implements ``capstone.tools.erp_lookups.ErpLookups``."""

    def __init__(self, runtime_dir: Path, reference_date: date, *, run_id: str | None = None,
                 call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S, start_timeout_s: float = DEFAULT_START_TIMEOUT_S,
                 command: Sequence[str] | None = None) -> None:
        """``command`` replaces the server command (tests use it to start a stand-in server); by default the client
        builds the fixed command itself."""
        if call_timeout_s <= 0 or start_timeout_s <= 0:
            raise ValueError("timeouts must be positive")
        self._command = list(command) if command is not None else server_command(runtime_dir, reference_date)
        if not self._command:
            raise ValueError("the server command cannot be empty")
        self.run_id = run_id
        self._call_timeout_s, self._start_timeout_s = float(call_timeout_s), float(start_timeout_s)
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._requests: asyncio.Queue[Any] | None = None
        self._connected = False
        self._started = False
        self._tool_names: tuple[str, ...] = ()
        self._issues: list[McpIssue] = []

    # ------------------------------------------------------------------ state

    @property
    def available(self) -> bool:
        """True while a verified session is open."""
        return self._connected

    @property
    def tool_names(self) -> tuple[str, ...]:
        """The tools the server offered, once verified against the allow-list; empty otherwise."""
        return self._tool_names if self._connected else ()

    @property
    def issues(self) -> tuple[McpIssue, ...]:
        return tuple(self._issues)

    def server_parameters(self) -> StdioServerParameters:
        """How the child process is started: no shell, and only the SDK's short list of harmless environment
        variables (no API keys or other secrets of this process are passed on)."""
        return StdioServerParameters(command=self._command[0], args=self._command[1:], env=get_default_environment())

    # ------------------------------------------------------------------ lifecycle

    def start(self) -> bool:
        """Start the server and verify its tools. Returns ``available``; never raises for a server problem."""
        with self._lock:
            if self._started:
                return self._connected
            self._started = True
            self._thread = threading.Thread(target=self._thread_main, name="plantguard-mcp-client", daemon=True)
            self._thread.start()
            if not self._ready.wait(self._start_timeout_s + _GRACE_S):
                self._note(McpIssueKind.START_FAILED)
                self._connected = False
                self._stop_session()
            return self._connected

    def close(self) -> None:
        """End the session and the server process. Safe to call more than once."""
        with self._lock:
            self._connected = False
            self._stop_session()
            thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(self._start_timeout_s + _GRACE_S)

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------ lookups

    def find_spare_parts(self, arguments: Mapping[str, Any]) -> InventoryLookupResponse:
        return self.call_tool(FIND_SPARE_PARTS.name, arguments)

    def get_open_purchase_orders(self, arguments: Mapping[str, Any]) -> PurchaseOrderLookupResponse:
        return self.call_tool(GET_OPEN_PURCHASE_ORDERS.name, arguments)

    def call_tool(self, name: Any, arguments: Mapping[str, Any] | None) -> ToolSuccess[Any] | ToolFailure:
        """Call one allow-listed tool. Always returns a result envelope."""
        if not isinstance(name, str) or name not in _SCHEMAS:
            shown = name if isinstance(name, str) and re.fullmatch(TOOL_NAME_PATTERN, name) else UNKNOWN_TOOL
            self._note(McpIssueKind.TOOL_NOT_ALLOWED, shown)
            return ToolFailure.of(shown, ToolErrorCode.INVALID_ARGUMENT,
                                  f"Unknown tool. Use one of: {', '.join(_SCHEMAS)}.")
        try:
            payload = json.loads(json.dumps(dict(arguments or {}), allow_nan=False))
        except (TypeError, ValueError):
            return ToolFailure.of(name, ToolErrorCode.INVALID_ARGUMENT, "Invalid arguments: they must be plain JSON values.")
        with self._lock:
            if not self._connected or self._loop is None or self._requests is None:
                self._note(McpIssueKind.NOT_CONNECTED, name)
                return self._unavailable(name)
            future: concurrent.futures.Future[tuple[str, Any]] = concurrent.futures.Future()
            self._loop.call_soon_threadsafe(self._requests.put_nowait, (name, payload, future))
            try:
                status, result = future.result(self._call_timeout_s + _GRACE_S)
            except concurrent.futures.TimeoutError:
                status, result = McpIssueKind.TIMEOUT.value, None
            if status != "ok":
                self._connected = False  # no retry and no further call on a session in an unknown state
                self._stop_session()
                self._note(McpIssueKind(status), name)
                return self._unavailable(name)
        return self._envelope(name, result)

    # ------------------------------------------------------------------ read-only resource

    def supplier_register(self) -> SupplierRegister | None:
        """Read ``erp://suppliers`` over the session. None when it cannot be read or is not a valid register."""
        label = "supplier_register"
        with self._lock:
            if not self._connected or self._loop is None or self._requests is None:
                self._note(McpIssueKind.NOT_CONNECTED, label)
                return None
            future: concurrent.futures.Future[tuple[str, Any]] = concurrent.futures.Future()
            self._loop.call_soon_threadsafe(self._requests.put_nowait, (_RESOURCE + SUPPLIER_REGISTER_URI, None, future))
            try:
                status, result = future.result(self._call_timeout_s + _GRACE_S)
            except concurrent.futures.TimeoutError:
                status, result = McpIssueKind.TIMEOUT.value, None
            if status not in ("ok", McpIssueKind.RESOURCE_UNAVAILABLE.value):
                self._connected = False  # timeout or lost connection: as for a tool call, the session is ended
                self._stop_session()
                self._note(McpIssueKind(status), label)
                return None
        if status != "ok":
            self._note(McpIssueKind.RESOURCE_UNAVAILABLE, label)
            return None
        try:
            (block,) = result.contents
            if not isinstance(block, types.TextResourceContents) or str(block.uri) != SUPPLIER_REGISTER_URI:
                raise SupplierRegisterError("unexpected resource content")
            return parse_supplier_register(block.text)
        except (SupplierRegisterError, ValueError, TypeError):
            self._note(McpIssueKind.INVALID_RESPONSE, label)
            return None

    # ------------------------------------------------------------------ internals

    def _note(self, kind: McpIssueKind, tool: str | None = None) -> None:
        self._issues.append(McpIssue(kind, tool, self.run_id))
        logger.warning("mcp client: %s (tool=%s, run=%s)", kind.value, tool, self.run_id)

    @staticmethod
    def _unavailable(name: str) -> ToolFailure:
        return ToolFailure.of(
            name, ToolErrorCode.DATA_UNAVAILABLE,
            f"The data {name} needs is unavailable right now. Tell the user; do not guess the answer.")

    def _envelope(self, name: str, result: types.CallToolResult) -> ToolSuccess[Any] | ToolFailure:
        """Check a reply against the tool's typed result envelope. Anything else is a failure, never a guess."""
        try:
            (block,) = result.content
            if not isinstance(block, types.TextContent):
                raise ErpContractError("the reply is not text")
            response = _PARSERS[name](json.loads(block.text))
            if bool(result.isError) != (not response.ok):
                raise ErpContractError("the reply's error flag contradicts its content")
        except (ErpContractError, ValueError, TypeError):
            self._note(McpIssueKind.INVALID_RESPONSE, name)
            return ToolFailure.of(name, ToolErrorCode.INTERNAL_ERROR,
                                  f"{name} failed unexpectedly. Tell the user; do not guess the answer.")
        return response

    def _stop_session(self) -> None:
        loop, requests = self._loop, self._requests
        if loop is not None and requests is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(requests.put_nowait, None)
            except RuntimeError:  # the loop closed in between
                pass

    def _verify_tools(self, listed: types.ListToolsResult) -> McpIssueKind | None:
        offered = {tool.name: tool for tool in listed.tools}
        if len(offered) != len(listed.tools) or set(offered) != set(_SCHEMAS):
            return McpIssueKind.TOOLS_NOT_ALLOWED
        for name, schema in _SCHEMAS.items():
            if offered[name].inputSchema != schema.parameters_schema() or offered[name].description != schema.description:
                return McpIssueKind.SCHEMA_MISMATCH
        self._tool_names = tuple(tool.name for tool in listed.tools)
        return None

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._session_main())
        except BaseException:  # the session ended abnormally; the reason is already recorded or logged below
            logger.debug("mcp client: session thread ended with an error", exc_info=True)
        finally:
            self._connected = False
            self._ready.set()

    async def _session_main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._requests = asyncio.Queue()
        try:
            with open(os.devnull, "w", encoding="utf-8") as errlog:  # the server's stderr is not part of the protocol
                async with stdio_client(self.server_parameters(), errlog=errlog) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as session:
                        try:
                            with anyio.fail_after(self._start_timeout_s):
                                await session.initialize()
                                listed = await session.list_tools()
                        except Exception:
                            self._note(McpIssueKind.START_FAILED)
                            return
                        problem = self._verify_tools(listed)
                        if problem is not None:
                            self._note(problem)
                            return
                        self._connected = True
                        self._ready.set()
                        await self._serve_requests(session)
        except Exception:
            if not self._ready.is_set():
                self._note(McpIssueKind.START_FAILED)
        finally:
            self._connected = False
            self._ready.set()
            self._fail_pending()

    async def _serve_requests(self, session: ClientSession) -> None:
        assert self._requests is not None
        while True:
            item = await self._requests.get()
            if item is None:
                return
            name, payload, future = item
            if name.startswith(_RESOURCE):
                try:
                    with anyio.fail_after(self._call_timeout_s):
                        result = await session.read_resource(name[len(_RESOURCE):])
                except TimeoutError:
                    future.set_result((McpIssueKind.TIMEOUT.value, None))
                    return
                except McpError:  # the server answered with an error: the session itself is still healthy
                    future.set_result((McpIssueKind.RESOURCE_UNAVAILABLE.value, None))
                    continue
                except Exception:
                    future.set_result((McpIssueKind.SERVER_UNAVAILABLE.value, None))
                    return
                future.set_result(("ok", result))
                continue
            try:
                with anyio.fail_after(self._call_timeout_s):
                    result = await session.call_tool(name, payload)
            except TimeoutError:
                future.set_result((McpIssueKind.TIMEOUT.value, None))
                return
            except Exception:
                future.set_result((McpIssueKind.SERVER_UNAVAILABLE.value, None))
                return
            future.set_result(("ok", result))

    def _fail_pending(self) -> None:
        requests = self._requests
        while requests is not None and not requests.empty():
            item = requests.get_nowait()
            if item is not None and not item[2].done():
                item[2].set_result((McpIssueKind.SERVER_UNAVAILABLE.value, None))
