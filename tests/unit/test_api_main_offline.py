"""Phase 2 fix F-02: src/capstone/api/main.py on synthetic inputs, without the private data package.

What is proven: the body-size middleware refuses an oversized body with 413 before the endpoint reads it, whether
the length is declared, undeclared or malformed, and passes non-HTTP scopes through untouched; the offline guard
refuses every connection except loopback and can be undone; building the application reads no file, writes nothing,
installs the log redaction, honours the environment and the explicit arguments, and the lifespan installs the guard
only while the application runs."""

import asyncio
import json
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from capstone.api import main as api_main
from capstone.guardrails import redaction as rd

# ---------------------------------------------------------------- the ASGI harness (no server, no network)


class Inner:
    """A minimal ASGI application that reads the whole body and answers 200 with its length."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, scope, receive, send):
        self.calls += 1
        if scope["type"] != "http":
            await send({"type": "passthrough", "scope": scope["type"]})
            return
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": str(len(body)).encode()})


def call(app, chunks=(b"",), headers=(), scope_type="http"):
    messages = [{"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1} for i, chunk in enumerate(chunks)]
    sent = []

    async def receive():
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {"type": scope_type, "method": "POST", "path": "/runs", "headers": list(headers), "query_string": b""}
    asyncio.run(app(scope, receive, send))
    if scope_type != "http":
        return sent
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body


def refused(result):
    status, body = result
    return status == 413 and json.loads(body) == {"ok": False, "error": "body_too_large", "reason": None,
                                                   "message": "The request body exceeds 100 bytes."}


# ---------------------------------------------------------------- BodyLimit


def test_a_declared_length_over_the_limit_is_refused_before_the_endpoint_runs():
    inner = Inner()
    assert refused(call(api_main.BodyLimit(inner, limit=100), (b"x" * 10,), [(b"content-length", b"101")]))
    assert inner.calls == 0


def test_a_malformed_declared_length_is_refused():
    inner = Inner()
    assert refused(call(api_main.BodyLimit(inner, limit=100), (b"x",), [(b"content-length", b"ten")]))
    assert refused(call(api_main.BodyLimit(inner, limit=100), (b"x",), [(b"content-length", b"-1")]))
    assert inner.calls == 0


def test_an_undeclared_body_is_cut_off_the_moment_it_exceeds_the_limit():
    inner = Inner()
    assert refused(call(api_main.BodyLimit(inner, limit=100), (b"a" * 60, b"b" * 60, b"c" * 60)))
    assert inner.calls == 1  # the endpoint started reading and was stopped mid-body


def test_a_body_within_the_limit_passes_unchanged():
    inner = Inner()
    assert call(api_main.BodyLimit(inner, limit=100), (b"a" * 40, b"b" * 60)) == (200, b"100")
    assert call(api_main.BodyLimit(inner, limit=100), (b"",)) == (200, b"0")
    assert call(api_main.BodyLimit(inner, limit=100), (b"a" * 100,), [(b"content-length", b"100")]) == (200, b"100")
    assert inner.calls == 3


def test_non_http_scopes_pass_through_untouched():
    inner = Inner()
    assert call(api_main.BodyLimit(inner, limit=1), scope_type="lifespan") == [{"type": "passthrough", "scope": "lifespan"}]
    assert call(api_main.BodyLimit(inner, limit=1), scope_type="websocket") == [{"type": "passthrough", "scope": "websocket"}]
    assert inner.calls == 2


def test_the_default_limit_is_sixteen_kilobytes():
    inner = Inner()
    status, _ = call(api_main.BodyLimit(inner), (b"x" * (api_main.MAX_BODY_BYTES + 1),))
    assert api_main.MAX_BODY_BYTES == 16_384 and status == 413


# ---------------------------------------------------------------- offline_guard


def test_the_offline_guard_refuses_every_address_but_loopback_and_can_be_undone():
    original = (socket.socket.connect, socket.create_connection)
    restore = api_main.offline_guard()
    try:
        assert (socket.socket.connect, socket.create_connection) != original
        with pytest.raises(RuntimeError, match="offline only"):
            socket.create_connection(("example.com", 80))
        with pytest.raises(RuntimeError, match="offline only"):
            socket.socket().connect(("10.0.0.1", 80))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with socket.create_connection(("127.0.0.1", listener.getsockname()[1]), timeout=5) as client:
                assert client.getpeername()[0] == "127.0.0.1"  # loopback is allowed
    finally:
        restore()
    assert (socket.socket.connect, socket.create_connection) == original


# ---------------------------------------------------------------- create_app


def test_building_the_application_reads_no_file_writes_nothing_and_installs_the_redaction(tmp_path):
    state = tmp_path / "state"
    app = api_main.create_app(state, api_key="k" * 16, guard_network=False)
    assert app.title == "PlantGuard API" and app.state.service.state_dir == state
    assert app.state.service.decisions_enabled is True and rd.log_redaction_installed()
    assert sorted(p.name for p in tmp_path.iterdir()) == []  # nothing created, not even the state folder


def test_the_environment_configures_the_application_and_arguments_override_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANTGUARD_STATE_DIR", str(tmp_path / "from_env"))
    monkeypatch.setenv("PLANTGUARD_API_KEY", "e" * 20)
    monkeypatch.setenv("PLANTGUARD_API_LOOKUPS", "local")
    from_env = api_main.create_app(guard_network=False)
    assert from_env.state.service.state_dir == tmp_path / "from_env" and from_env.state.service.decisions_enabled
    explicit = api_main.create_app(tmp_path / "explicit", api_key="", guard_network=False)
    assert explicit.state.service.state_dir == tmp_path / "explicit" and explicit.state.service.decisions_enabled is False
    monkeypatch.delenv("PLANTGUARD_STATE_DIR")
    assert api_main.create_app(guard_network=False).state.service.state_dir == api_main.PROJECT_ROOT / "runtime"


def test_the_lifespan_installs_the_offline_guard_only_while_the_application_runs(tmp_path):
    original = (socket.socket.connect, socket.create_connection)
    app = api_main.create_app(tmp_path / "s", api_key=None, guard_network=True)
    assert (socket.socket.connect, socket.create_connection) == original  # building does not guard
    with TestClient(app) as client:
        assert (socket.socket.connect, socket.create_connection) != original
        with pytest.raises(RuntimeError, match="offline only"):
            socket.create_connection(("example.com", 443))
        index = client.get("/").json()
        assert index == {"service": "PlantGuard API", "dashboard": "/dashboard", "docs": "/docs", "health": "/health",
                         "status": "/status"}
        assert client.get("/dashboard").headers["content-type"].startswith("text/html")
    assert (socket.socket.connect, socket.create_connection) == original  # undone on shutdown


def test_without_the_guard_the_lifespan_changes_no_socket_function(tmp_path):
    original = (socket.socket.connect, socket.create_connection)
    with TestClient(api_main.create_app(tmp_path / "s", api_key=None, guard_network=False)):
        assert (socket.socket.connect, socket.create_connection) == original


def test_the_module_level_application_exists_for_uvicorn():
    assert api_main.app.title == "PlantGuard API" and Path(api_main.__file__).name == "main.py"
