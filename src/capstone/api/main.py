"""M8 FastAPI application. Start it with:

    python -m uvicorn capstone.api.main:app

Configuration (environment variables; ``.env`` is never read):

    PLANTGUARD_STATE_DIR   folder for outputs/, checkpoints/, offline/, logs/, api/ (default: the project's runtime/)
    PLANTGUARD_API_KEY     demonstration key for approve/reject (at least 16 characters; without it they are disabled)
    PLANTGUARD_API_LOOKUPS local (default) or mcp: ERP lookups in process or through the local MCP server

Offline only: no live model is enabled; while the application runs, outgoing connections other than loopback are
refused. The interactive documentation is at /docs, the dashboard at /dashboard.
"""

from __future__ import annotations

import os
import socket
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from capstone.api.routes import error, router
from capstone.api.service import PROJECT_ROOT, PlantGuardService, app_version
from capstone.guardrails.redaction import install_log_redaction

MAX_BODY_BYTES = 16_384
LOOPBACK = ("127.0.0.1", "::1", "localhost")


class _TooLarge(Exception):
    pass


class BodyLimit:
    """ASGI middleware: refuse a request body larger than ``limit`` bytes with 413, whether or not it declares a
    length, before any endpoint reads it."""

    def __init__(self, app: Any, limit: int = MAX_BODY_BYTES) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: dict[str, Any], receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        declared = dict(scope.get("headers") or []).get(b"content-length")
        too_large = error(413, "body_too_large", f"The request body exceeds {self.limit} bytes.")
        if declared is not None and (not declared.isdigit() or int(declared) > self.limit):
            await too_large(scope, receive, send)
            return
        received = 0

        async def limited() -> dict[str, Any]:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise _TooLarge()
            return message

        try:
            await self.app(scope, limited, send)
        except _TooLarge:
            await too_large(scope, receive, send)


def offline_guard() -> Callable[[], None]:
    """Refuse outgoing connections other than loopback; returns the function that undoes it."""
    original_connect, original_create = socket.socket.connect, socket.create_connection

    def connect(self: socket.socket, address: Any, *rest: Any) -> Any:
        host = address[0] if isinstance(address, tuple) and address else None
        if host in LOOPBACK:
            return original_connect(self, address, *rest)
        raise RuntimeError("network access is disabled: the PlantGuard API is offline only")

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(address, tuple) and address and address[0] in LOOPBACK:
            return original_create(address, *args, **kwargs)
        raise RuntimeError("network access is disabled: the PlantGuard API is offline only")

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]

    def restore() -> None:
        socket.socket.connect, socket.create_connection = original_connect, original_create  # type: ignore[method-assign]

    return restore


def create_app(state_dir: Path | str | None = None, *, api_key: str | None = None, lookups: str | None = None,
               evaluation_report: Path | str | None = None, guard_network: bool = True) -> FastAPI:
    """Build the application. Arguments override the environment (tests pass a temporary state folder). Building it
    reads no file and writes nothing."""
    install_log_redaction()  # Phase 1 fix C-02: every log record of this process (messages, tracebacks) is redacted
    environment = os.environ
    service = PlantGuardService(
        Path(state_dir) if state_dir is not None else Path(environment.get("PLANTGUARD_STATE_DIR") or PROJECT_ROOT / "runtime"),
        lookups=lookups or environment.get("PLANTGUARD_API_LOOKUPS", "local"),
        api_key=api_key if api_key is not None else environment.get("PLANTGUARD_API_KEY"),
        **({"evaluation_report": evaluation_report} if evaluation_report is not None else {}))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        restore = offline_guard() if guard_network else None
        try:
            yield
        finally:
            if restore is not None:
                restore()

    app = FastAPI(title="PlantGuard API", version=app_version(), lifespan=lifespan,
                  description="Maintenance requests through the PlantGuard team workflow (offline, mock purchasing "
                              "only). Approve and reject need the demonstration API key in the X-API-Key header; it "
                              "is not authentication. The approver name is an audit record.")
    app.state.service = service
    app.add_middleware(BodyLimit)
    app.include_router(router)
    return app


app = create_app()
