"""M6.C6: the supplier-register resource across two real processes (client and server over stdio, offline)."""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import erp_helpers as h  # noqa: E402

from capstone.mcp.client import McpErpClient, McpIssueKind  # noqa: E402
from capstone.tools import supplier_register as sr  # noqa: E402
import pg_helpers as pg  # noqa: E402

pytestmark = pg.requires("seed_tables")


def runtime(tmp_path, suppliers="seed") -> Path:
    folder = h.make_runtime(tmp_path / "mock_api", suppliers=None)  # the table is set below (None: absent)
    if suppliers == "seed":
        shutil.copyfile(h.SEED / sr.SUPPLIERS_TABLE, folder / sr.SUPPLIERS_TABLE)
    elif suppliers is not None:
        (folder / sr.SUPPLIERS_TABLE).write_text(suppliers, encoding="utf-8")
    return folder


def test_the_client_reads_the_register_from_the_server_process(tmp_path):
    folder = runtime(tmp_path)
    with McpErpClient(folder, h.REFERENCE_DATE, run_id="RUN-0123456789AB") as client:
        assert client.available
        first, second = client.supplier_register(), client.supplier_register()
        lookup = client.find_spare_parts({"part_number": h.PART})
    assert first == second == sr.load_supplier_register(folder)
    assert lookup.ok and not client.issues


@pytest.mark.parametrize("suppliers", [None, "{broken", "[]"])
def test_an_unusable_table_leaves_the_lookups_working_and_the_register_unavailable(tmp_path, suppliers):
    folder = runtime(tmp_path, suppliers)
    with McpErpClient(folder, h.REFERENCE_DATE) as client:
        assert client.available
        assert client.supplier_register() is None
        assert client.available  # a refused read does not end the session
        assert client.find_spare_parts({"part_number": h.PART}).ok
    assert [issue.kind for issue in client.issues] == [McpIssueKind.RESOURCE_UNAVAILABLE]


def test_reading_without_a_session_is_not_connected(tmp_path):
    client = McpErpClient(runtime(tmp_path), h.REFERENCE_DATE)
    assert client.supplier_register() is None
    assert [issue.kind for issue in client.issues] == [McpIssueKind.NOT_CONNECTED]


def test_the_server_reads_the_table_once_at_start(tmp_path):
    folder = runtime(tmp_path)
    with McpErpClient(folder, h.REFERENCE_DATE) as client:
        before = client.supplier_register()
        (folder / sr.SUPPLIERS_TABLE).write_text("{changed on disk", encoding="utf-8")
        assert client.supplier_register() == before  # a snapshot: nothing is re-read or written while serving
