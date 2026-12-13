"""M6 P4: the Procurement and Safety Reviewer roles with their lookups served by the real MCP server process.

Offline: one local child process over stdio, a temporary copy of the seeded tables, no provider. Shows that the two
roles give the same draft and the same verdict whether the lookups run in this process or through the P3 MCP client,
and that the roles write nothing."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import erp_helpers as h  # noqa: E402
import team_helpers as th  # noqa: E402

from capstone.agents import procurement_agent as pa  # noqa: E402
from capstone.agents import safety_reviewer as sr  # noqa: E402
from capstone.mcp.client import McpErpClient  # noqa: E402
from capstone.schemas import erp  # noqa: E402
from capstone.schemas import team as tm  # noqa: E402
from capstone.workflows.config import WorkflowConfig  # noqa: E402
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pg.skip_module_unless("seed_tables")  # the lines below read the data while the module is imported
CONFIG = WorkflowConfig()
ORDERED = {row["part_number"] for row in h.seeded("purchase_orders")}  # any order at all: stay clear of the window


def _inventory() -> list[dict]:
    """The seeded inventory with the stock of two conveyor parts lowered. In the seeded data every conveyor part that
    is below its reorder point already has an order, so a temporary copy is needed to see a purchase line."""
    rows = h.seeded("inventory")
    free = [row for row in rows if row["asset_code"] == th.CLASS and row["part_number"] not in ORDERED]
    free[0]["on_hand"], free[1]["on_hand"] = free[0]["reorder_point"], 0
    return rows


INVENTORY = _inventory()
BELT = [row for row in INVENTORY if row["asset_code"] == th.CLASS]
NEEDED = [row["part_number"] for row in BELT if row["on_hand"] <= row["reorder_point"] and row["part_number"] not in ORDERED]
IN_STOCK = [row["part_number"] for row in BELT if row["on_hand"] > row["reorder_point"]]
DUPLICATE = "VPW-P-00040"  # conveyor part below its reorder point with an order in the seeded table
OTHER_CLASS = next(row["part_number"] for row in INVENTORY if row["asset_code"] == "CHILLER")


@pytest.fixture(scope="module")
def runtime(tmp_path_factory) -> Path:
    return h.make_runtime(tmp_path_factory.mktemp("team_mcp") / "mock_api", inventory=INVENTORY)


@pytest.fixture(scope="module")
def remote(runtime):
    before = h.folder_digest(runtime)
    with McpErpClient(runtime, h.REFERENCE_DATE, run_id="RUN-0123456789AB") as client:
        assert client.available, client.issues
        yield client
        assert client.issues == ()
    assert h.folder_digest(runtime) == before  # neither role wrote, added or removed anything


def state_naming(*parts) -> dict:
    text = "Replace or check " + ", ".join(parts) + f" [{th.CHUNK}]."
    return th.workflow(th.recommendation(text=text))


def both(lookups, state, register=None):
    """``register``: the supplier register for in-process lookups (the MCP client serves its own, erp://suppliers)."""
    pack = th.evidence(state, text="Re-tension the belt after replacement.")
    drafted = pa.ProcurementRole(lookups, register).run(th.procurement_request(state, pack))
    verdict = sr.SafetyReviewer(CONFIG, lookups).run(th.review_request(state, drafted.draft, pack))
    return drafted, verdict


def test_the_seeded_tables_offer_the_cases_these_tests_need():
    assert len(NEEDED) == 2 and len(IN_STOCK) >= 3
    assert DUPLICATE in {row["part_number"] for row in BELT} and DUPLICATE in ORDERED


@pytest.mark.parametrize("parts", [
    lambda: NEEDED[:2] + IN_STOCK[:2],
    lambda: IN_STOCK[:3],
    lambda: [DUPLICATE, NEEDED[0]],
    lambda: [OTHER_CLASS, NEEDED[0]],
    lambda: [h.UNKNOWN_PART, IN_STOCK[0]],
    lambda: [],
])
def test_draft_and_verdict_are_identical_in_process_and_over_mcp(runtime, remote, parts):
    state = state_naming(*parts())
    local_draft, local_verdict = both(h.local_lookups(runtime), state, h.local_register(runtime))
    mcp_draft, mcp_verdict = both(remote, state)
    assert mcp_draft == local_draft and mcp_draft.draft_hash == local_draft.draft_hash
    assert mcp_verdict == local_verdict


def test_lines_over_mcp_carry_the_table_values_and_pass_the_independent_review(runtime, remote):
    state = state_naming(*NEEDED[:2], *IN_STOCK[:2])
    drafted, verdict = both(remote, state)
    stock = {row["part_number"]: row for row in INVENTORY}
    quotes = {row["part_number"]: row for row in h.seeded("part_suppliers")}
    assert [line.part_number for line in drafted.draft.lines] == NEEDED[:2] and len(drafted.draft.lines) == 2
    for line in drafted.draft.lines:
        row, quote = stock[line.part_number], quotes[line.part_number]
        assert line.quantity == max(quote["min_order_quantity"], row["reorder_point"] + 1 - row["on_hand"])
        assert (line.unit_cost_inr, line.supplier_id) == (row["unit_cost_inr"], quote["supplier_id"])
    assert verdict.verdict is tm.Verdict.PASS and verdict.draft_hash == drafted.draft_hash


def test_an_existing_order_found_over_mcp_escalates_and_shows_the_table_rows(remote):
    drafted, verdict = both(remote, state_naming(DUPLICATE))
    note = drafted.draft.notes[0]
    expected = [row for row in h.seeded("purchase_orders") if row["part_number"] == DUPLICATE]
    shown = [order.model_dump(mode="json") for order in note.existing_orders]
    assert note.kind is tm.NoteKind.POSSIBLE_DUPLICATE and shown and all(row in expected for row in shown)
    assert all(tuple(row) == tuple(erp.PurchaseOrderRow.model_fields) for row in shown)  # the 13 fields, no asset field
    assert drafted.draft.lines == () and verdict.verdict is tm.Verdict.ESCALATE


def test_the_roles_sent_only_the_two_read_only_tools(remote):
    assert remote.tool_names == ("find_spare_parts", "get_open_purchase_orders")
    assert not [issue for issue in remote.issues if issue.kind.value == "tool_not_allowed"]
