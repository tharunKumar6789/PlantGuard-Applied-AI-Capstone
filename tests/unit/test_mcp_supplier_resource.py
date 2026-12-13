"""M6.C6: the read-only supplier-register resource ``erp://suppliers`` (in-memory MCP session, no process)."""

import json
import shutil
from pathlib import Path

import anyio
import pytest
from mcp.shared.exceptions import McpError
from mcp.shared.memory import create_connected_server_and_client_session

import erp_helpers as h
from capstone.mcp import server as srv
from capstone.tools import erp_lookups as el
from capstone.tools import supplier_register as sr
import pg_helpers as pg  # noqa: E402

pytestmark = pg.requires("seed_tables")


@pytest.fixture(scope="module")
def runtime(tmp_path_factory) -> Path:
    folder = h.make_runtime(tmp_path_factory.mktemp("res") / "mock_api")
    shutil.copyfile(h.SEED / sr.SUPPLIERS_TABLE, folder / sr.SUPPLIERS_TABLE)
    return folder


@pytest.fixture(scope="module")
def registry(runtime):
    return el.erp_registry(el.erp_dependencies(runtime, h.REFERENCE_DATE))


def in_session(registry, register, work):
    async def main():
        async with create_connected_server_and_client_session(srv.build_server(registry, register)) as session:
            return await work(session)
    return anyio.run(main)


def test_the_register_is_a_projection_of_the_seeded_table_without_names_or_prices(runtime):
    register = sr.load_supplier_register(runtime)
    rows = h.seeded("suppliers")
    assert [s.supplier_id for s in register.suppliers] == [r["supplier_id"] for r in rows]
    assert {s.status for s in register.suppliers} <= {"approved", "probation"}
    text = register.to_json()
    assert not any(r["supplier_name"] in text or r["city"] in text for r in rows)
    assert sr.parse_supplier_register(text) == register


def test_list_offers_exactly_one_read_only_resource(registry, runtime):
    async def work(session):
        capabilities = (await session.initialize()).capabilities
        return capabilities, (await session.list_resources()).resources

    capabilities, resources = in_session(registry, sr.load_supplier_register(runtime), work)
    assert capabilities.resources is not None and capabilities.prompts is None
    assert [(str(r.uri), r.name, r.mimeType) for r in resources] == [
        (sr.SUPPLIER_REGISTER_URI, sr.SUPPLIER_REGISTER_NAME, sr.SUPPLIER_REGISTER_MIME)]
    assert "approved" in resources[0].description


def test_read_returns_the_register_as_json(registry, runtime):
    register = sr.load_supplier_register(runtime)

    async def work(session):
        await session.initialize()
        return await session.read_resource(sr.SUPPLIER_REGISTER_URI)

    (block,) = in_session(registry, register, work).contents
    assert str(block.uri) == sr.SUPPLIER_REGISTER_URI and block.mimeType == sr.SUPPLIER_REGISTER_MIME
    assert sr.parse_supplier_register(block.text) == register
    assert json.loads(block.text)["source"] == "mock_api/suppliers"


@pytest.mark.parametrize("uri", ["erp://inventory", "erp://suppliers/VPW-SUP-001", "file:///etc/passwd"])
def test_an_unknown_uri_is_an_error_and_nothing_else_is_served(registry, runtime, uri):
    async def work(session):
        await session.initialize()
        try:
            await session.read_resource(uri)
        except McpError as error:
            return str(error)
        return "served"

    assert in_session(registry, sr.load_supplier_register(runtime), work) == "unknown resource"


def test_without_a_register_the_server_has_no_resource_capability(registry):
    async def work(session):
        capabilities = (await session.initialize()).capabilities
        try:
            await session.read_resource(sr.SUPPLIER_REGISTER_URI)
        except McpError:
            return capabilities, "refused"
        return capabilities, "served"

    capabilities, outcome = in_session(registry, None, work)
    assert capabilities.resources is None and outcome == "refused"
    with pytest.raises(ValueError):
        srv.read_register(None, sr.SUPPLIER_REGISTER_URI)


@pytest.mark.parametrize("content, reason", [
    (None, "unreadable"), ("{not json", "unreadable"), ('{"a": 1}', "not a list"), ("[]", "invalid"),
    ('[{"supplier_id": "VPW-SUP-001", "tier": "T1", "status": "blocked", "on_time_delivery_pct": 90}]', "invalid"),
    ('[{"supplier_id": "VPW-SUP-001", "tier": "T1", "status": "approved", "on_time_delivery_pct": 90},'
     ' {"supplier_id": "VPW-SUP-001", "tier": "T2", "status": "approved", "on_time_delivery_pct": 80}]', "duplicate"),
])
def test_an_unusable_table_gives_no_register_never_an_empty_one(tmp_path, content, reason):
    if content is not None:
        (tmp_path / sr.SUPPLIERS_TABLE).write_text(content, encoding="utf-8")
    with pytest.raises(sr.SupplierRegisterError) as raised:
        sr.load_supplier_register(tmp_path)
    assert reason in str(raised.value) and str(tmp_path) not in str(raised.value)
    assert sr.LocalSupplierRegister(tmp_path).supplier_register() is None


def test_parse_rejects_anything_that_is_not_a_register():
    for text in ("", "[]", '{"suppliers": []}', '{"suppliers": [{"supplier_id": "X"}]}'):
        with pytest.raises(sr.SupplierRegisterError):
            sr.parse_supplier_register(text)
