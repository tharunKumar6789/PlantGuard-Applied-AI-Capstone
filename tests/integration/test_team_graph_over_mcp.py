"""M6 P6: the team graph with its lookups through the real MCP server (a child process over stdio), compared with
the same run using the lookups in process (src/capstone/workflows/team_graph.py, team_runner.py).

Both read the real seeded inventory and purchase-order tables, read-only. The M4 answer is a stand-in that cites a
real chunk. Sockets are not blocked in this module: on Windows the MCP client's event loop needs its internal
loopback socket pair. Action database, checkpoints and locks are under pytest's temporary directory.

What is proven: a team run gives the same state, the same draft and the same mock purchase record whichever way the
lookups travel; the MCP server offers the two read-only lookups and nothing else; a server that is not available
buys nothing and sends the run to a human."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import team_run_helpers as h  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
import pg_helpers as pg  # noqa: E402

from capstone.mcp.client import McpErpClient  # noqa: E402
from capstone.schemas import team as tm  # noqa: E402
from capstone.schemas.erp import ERP_MCP_TOOL_NAMES  # noqa: E402
from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry  # noqa: E402
from capstone.workflows import team_runner as trn  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pg.requires("runtime_seed")  # team_run_helpers.team_deps reads the seeded runtime copy
MOCK = ROOT / "runtime" / "mock_api"
REFERENCE_DATE = tn.SETTINGS.intake.reference_date
ROBOT_CHUNK = "manual-robot-weld#s2-01"  # names four parts; two are below their reorder point in the seeded tables


def robot_record() -> dict:
    return h.record(77, "VPW-ROBOT-WELD-01", asset_code="ROBOT-WELD", raw_text="Weld torch feed slightly uneven, no alarm.",
                    readings={"vibration_mm_s": 1.0, "temp_c": 35.0, "pressure_bar": None, "current_a": 12.0})


def local_lookups():
    return LocalErpLookups(erp_registry(erp_dependencies(MOCK, REFERENCE_DATE)))


def table_bytes():
    return {name: (MOCK / name).read_bytes() for name in ("inventory.json", "purchase_orders.json", "part_suppliers.json")}


def decide(result, deps, folder, decision="approve"):
    state, request = result.state, result.request
    needed = decision == "approve" and request["draft_hash_required"]
    return trn.decide_team_run(
        state["run_id"], deps, folder / "checkpoints", decision=decision, record_id=state["record_id"],
        recommendation_hash_value=state["workflow"]["recommendation_hash"], approver=h.ASHA,
        note="" if decision == "approve" else "Not now.",
        draft_hash=request["procurement"]["draft_hash"] if needed else None)


def comparable(state):
    """A team state without the two values that carry a wall-clock time (the M5 decision time)."""
    plain = json.loads(json.dumps(state))
    if plain["workflow"].get("approval"):
        plain["workflow"]["approval"]["decided_at"] = "-"
    return plain


@pytest.mark.parametrize("raw, chunk", [(robot_record(), ROBOT_CHUNK), (h.record(), h.CHUNK)], ids=["robot_weld", "conveyor"])
def test_a_team_run_is_the_same_through_the_mcp_server_and_in_process(tmp_path, monkeypatch, raw, chunk):
    tn.patch_answer(monkeypatch, h.cite(chunk))
    before = table_bytes()
    local_deps = h.team_deps(tmp_path / "local", local_lookups())
    local = trn.start_team_run(raw, local_deps, tmp_path / "local" / "checkpoints")
    with McpErpClient(MOCK, REFERENCE_DATE, run_id=local.state["run_id"]) as client:
        assert client.start() is True
        mcp_deps = h.team_deps(tmp_path / "mcp", client)
        remote = trn.start_team_run(raw, mcp_deps, tmp_path / "mcp" / "checkpoints")
        assert remote.state == local.state and remote.waiting == local.waiting
        assert remote.state["procurement_draft"] is not None and remote.state["draft_hash"] == local.state["draft_hash"]
        if local.waiting:
            assert remote.request == local.request
            local_done, remote_done = decide(local, local_deps, tmp_path / "local"), decide(remote, mcp_deps, tmp_path / "mcp")
            assert comparable(remote_done.state) == comparable(local_done.state)
            assert remote_done.state["purchase_record"] == local_done.state["purchase_record"]
            assert remote_done.state["team_errors"] == local_done.state["team_errors"]
        assert client.issues == ()
    assert table_bytes() == before  # the lookups never write the mock tables
    assert h.rows(tmp_path / "mcp", "m6_purchase_lines") == h.rows(tmp_path / "local", "m6_purchase_lines")


def test_the_robot_weld_run_buys_exactly_the_parts_below_their_reorder_point_once_approved(tmp_path, monkeypatch):
    tn.patch_answer(monkeypatch, h.cite(ROBOT_CHUNK))
    with McpErpClient(MOCK, REFERENCE_DATE) as client:
        client.start()
        deps = h.team_deps(tmp_path, client)
        waiting = trn.start_team_run(robot_record(), deps, tmp_path / "checkpoints")
        out = waiting.output
        assert waiting.waiting and out.route.value == "human_approval" and out.draft_line_count >= 1
        lines = {line["part_number"]: line["quantity"] for line in waiting.state["procurement_draft"]["lines"]}
        inventory = {row["part_number"]: row for row in json.loads((MOCK / "inventory.json").read_text(encoding="utf-8"))}
        assert all(inventory[part]["on_hand"] <= inventory[part]["reorder_point"] for part in lines)
        if out.final_verdict is tm.Verdict.PASS:
            done = decide(waiting, deps, tmp_path)
            record = done.output.purchase_record
            assert record is not None and record.total_inr == out.draft_total_inr and done.output.errors == ()
            assert {row[1]: row[2] for row in h.rows(tmp_path, "m6_purchase_lines")} == lines
            (recheck,) = h.rows(tmp_path, "m6_rechecks")  # the store's own re-check also went through the MCP server
            assert recheck[4] == "verified"
        else:  # the reviewer escalated: the draft is stored as escalated and can never be bought
            assert waiting.state["draft_stored"] is None or waiting.state["draft_stored"]["verdict"] == "escalated"
            assert decide(waiting, deps, tmp_path).output.purchase_record is None
            assert h.rows(tmp_path, "m6_purchase_records") == []


def test_the_mcp_server_offers_the_two_read_only_lookups_and_refuses_anything_else(tmp_path):
    with McpErpClient(MOCK, REFERENCE_DATE) as client:
        assert client.start() is True
        for name in ("create_purchase_order", "ensure_purchase_record", "confirm_draft", "store_draft", "record_decision"):
            reply = client.call_tool(name, {"run_id": "RUN-000000000000"})
            assert reply.ok is False, name
        assert client.find_spare_parts({"part_number": "VPW-P-00017"}).ok is True
    assert ERP_MCP_TOOL_NAMES == ("find_spare_parts", "get_open_purchase_orders")


def test_a_server_that_never_started_buys_nothing_and_the_run_waits_for_a_human(tmp_path, monkeypatch):
    tn.patch_answer(monkeypatch, h.cite(ROBOT_CHUNK))
    dead = McpErpClient(MOCK, REFERENCE_DATE)  # never started: every lookup is a typed failure
    deps = h.team_deps(tmp_path, dead)
    waiting = trn.start_team_run(robot_record(), deps, tmp_path / "checkpoints")
    out = waiting.output
    assert waiting.waiting and out.final_verdict is tm.Verdict.ESCALATE and out.draft_line_count == 0
    assert "procurement_data_unusable" in out.review_reason_codes and h.rows(tmp_path, "m6_drafts") == []
    assert "log_minor_issue" not in h.action_types(tmp_path)


def test_a_server_lost_after_the_approval_means_approved_but_not_created(tmp_path, monkeypatch):
    tn.patch_answer(monkeypatch, h.cite(h.CHUNK))
    lookups = h.erp()
    deps = h.team_deps(tmp_path, lookups)
    waiting = trn.start_team_run(h.record(), deps, tmp_path / "checkpoints")
    dead = McpErpClient(MOCK, REFERENCE_DATE)  # the server is gone when the purchase is to be created
    late = h.team_deps(tmp_path, dead)
    done = decide(waiting, late, tmp_path)
    assert done.output.outcome.value == "approved_recorded" and done.output.purchase_record is None
    assert [(e.kind, e.detail) for e in done.output.errors] == [("approved_but_not_created", "recheck_not_verified")]
    assert h.rows(tmp_path, "m6_purchase_records") == [] and len(h.rows(tmp_path, "decisions")) == 1
