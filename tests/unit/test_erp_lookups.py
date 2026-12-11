"""M6 P3: the read-only purchase-order lookup and the ERP tool table (src/capstone/tools/erp_lookups.py).

Offline. Every table is a temporary copy; the project's runtime/ folder is never read or written."""

import ast
from datetime import date
from functools import partial
from pathlib import Path

import pytest

import erp_helpers as h
from capstone.schemas import erp
from capstone.schemas import tools as m2
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import erp_lookups as el
from capstone.tools import lookups as m2_lookups
from capstone.tools import registry as m2_registry
from capstone.tools.repository import MockDataError
from capstone.tools.runner import run_tool
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

REF = h.REFERENCE_DATE

# One part with every kind of order, around the reference date 2026-08-01.
ORDERS = [
    h.order(po_id="VPW-PO-00010", raised_on="2026-06-01", status="pending_approval", approved_by=None),
    h.order(po_id="VPW-PO-00011", raised_on="2026-05-01", status="approved", approved_by="maintenance_manager"),
    h.order(po_id="VPW-PO-00012", raised_on="2026-07-20", status="in_transit"),
    h.received("VPW-PO-00013", "2026-07-22"),                      # 10 days before
    h.received("VPW-PO-00014", "2026-08-01"),                      # on the reference date
    h.received("VPW-PO-00015", "2026-07-02"),                      # exactly 30 days before
    h.received("VPW-PO-00016", "2026-07-01"),                      # 31 days before
    h.order(po_id="VPW-PO-00017", raised_on="2026-07-25", status="cancelled", approved_by=None),
    h.order(po_id="VPW-PO-00018", raised_on="2026-01-05", status="cancelled", approved_by=None),
    h.received("VPW-PO-00019", "2026-08-02", expected_delivery_on="2026-08-30"),   # dated after the reference date
    h.order(po_id="VPW-PO-00020", part_number=h.OTHER_PART, raised_on="2026-07-30"),
    h.order(po_id="VPW-PO-00009", raised_on="2026-07-20", status="approved", approved_by="system"),  # same day as 12
]
OPEN_IDS = ["VPW-PO-00011", "VPW-PO-00010", "VPW-PO-00009", "VPW-PO-00012"]  # by raised_on, then po_id


@pytest.fixture
def runtime(tmp_path) -> Path:
    return h.make_runtime(tmp_path / "mock_api", purchase_orders=ORDERS)


@pytest.fixture(scope="module")
def seeded_runtime(tmp_path_factory) -> Path:
    return h.make_runtime(tmp_path_factory.mktemp("erp") / "mock_api")


def lookup(folder, arguments, reference_date=REF):
    return h.local_lookups(folder, reference_date).get_open_purchase_orders(arguments)


def ids(response) -> list[str]:
    assert isinstance(response, ToolSuccess), response
    assert isinstance(response.result, erp.GetOpenPurchaseOrdersResult)
    return [o.po_id for o in response.result.orders]


# ---------------------------------------------------------------- 1. matching rule


@pg.requires("seed_tables")
def test_without_a_window_only_open_orders_are_returned_in_order(runtime):
    response = lookup(runtime, {"part_number": h.PART})
    assert ids(response) == OPEN_IDS
    assert {o.status for o in response.result.orders} == {"pending_approval", "approved", "in_transit"}
    assert (response.result.total_matches, response.result.returned, response.result.truncated) == (4, 4, False)


@pg.requires("seed_tables")
def test_a_window_adds_recent_orders_of_any_status_up_to_and_including_the_reference_date(runtime):
    got = ids(lookup(runtime, {"part_number": h.PART, "raised_within_days": 30}))
    assert got == ["VPW-PO-00011", "VPW-PO-00010", "VPW-PO-00015", "VPW-PO-00009", "VPW-PO-00012", "VPW-PO-00013",
                   "VPW-PO-00017", "VPW-PO-00014"]
    assert "VPW-PO-00016" not in got and "VPW-PO-00018" not in got  # 31 days and older, not open
    assert "VPW-PO-00019" not in got  # raised after the reference date and not open


@pytest.mark.parametrize(("days", "recent"), [
    (1, {"VPW-PO-00014"}), (9, {"VPW-PO-00014", "VPW-PO-00017"}), (10, {"VPW-PO-00014", "VPW-PO-00017", "VPW-PO-00013"}),
    (29, {"VPW-PO-00014", "VPW-PO-00017", "VPW-PO-00013"}),
    (31, {"VPW-PO-00014", "VPW-PO-00017", "VPW-PO-00013", "VPW-PO-00015", "VPW-PO-00016"}),
    (365, {"VPW-PO-00014", "VPW-PO-00017", "VPW-PO-00013", "VPW-PO-00015", "VPW-PO-00016", "VPW-PO-00018"})])
@pg.requires("seed_tables")
def test_window_boundaries(runtime, days, recent):
    got = set(ids(lookup(runtime, {"part_number": h.PART, "raised_within_days": days})))
    assert got == set(OPEN_IDS) | recent


@pg.requires("seed_tables")
def test_the_window_is_anchored_on_the_reference_date_not_on_the_clock(runtime):
    assert "VPW-PO-00016" in ids(lookup(runtime, {"part_number": h.PART, "raised_within_days": 30}, date(2026, 7, 31)))
    assert "VPW-PO-00019" in ids(lookup(runtime, {"part_number": h.PART, "raised_within_days": 1}, date(2026, 8, 2)))
    assert ids(lookup(runtime, {"part_number": h.PART}, date(2031, 1, 1))) == OPEN_IDS  # open orders do not expire


@pg.requires("seed_tables")
def test_orders_of_other_parts_are_never_returned(runtime):
    assert ids(lookup(runtime, {"part_number": h.OTHER_PART, "raised_within_days": 365})) == ["VPW-PO-00020"]
    assert "VPW-PO-00020" not in ids(lookup(runtime, {"part_number": h.PART, "raised_within_days": 365}))


@pg.requires("seed_tables")
def test_a_part_without_orders_is_an_empty_success_not_a_failure(runtime):
    response = lookup(runtime, {"part_number": h.UNKNOWN_PART, "raised_within_days": 30})
    assert ids(response) == [] and response.result.total_matches == 0 and not response.result.truncated
    assert erp.purchase_order_finding(h.UNKNOWN_PART, response).complete


@pg.requires("seed_tables")
def test_rows_are_returned_unchanged(runtime):
    response = lookup(runtime, {"part_number": h.PART, "raised_within_days": 365})
    by_id = {row["po_id"]: row for row in ORDERS}
    assert [o.model_dump(mode="json") for o in response.result.orders] == [by_id[i] for i in ids(response)]


@pg.requires("seed_tables")
def test_more_matches_than_the_cap_are_reported_as_truncated(tmp_path):
    many = [h.order(po_id=f"VPW-PO-{n:05d}") for n in range(erp.MAX_PURCHASE_ORDER_RESULTS + 1)]
    folder = h.make_runtime(tmp_path / "mock_api", purchase_orders=many)
    response = lookup(folder, {"part_number": h.PART})
    assert (response.result.total_matches, response.result.returned, response.result.truncated) == (51, 50, True)
    assert ids(response) == [f"VPW-PO-{n:05d}" for n in range(50)]
    finding = erp.purchase_order_finding(h.PART, response)
    assert not finding.complete and finding.issues[0].code is erp.ErpIssueCode.RESULT_TRUNCATED


# ---------------------------------------------------------------- 2. the seeded table


@pg.requires("seed_tables")
def test_seeded_open_orders_are_found_for_every_part(seeded_runtime):
    rows = h.seeded("purchase_orders")
    lookups = h.local_lookups(seeded_runtime)
    total_open = total_recent = 0
    for part in sorted({row["part_number"] for row in rows}):
        expected = sorted((row for row in rows if row["part_number"] == part and row["status"] in
                           erp.OPEN_PURCHASE_ORDER_STATUSES), key=lambda row: (row["raised_on"], row["po_id"]))
        response = lookups.get_open_purchase_orders({"part_number": part})
        assert [o.model_dump(mode="json") for o in response.result.orders] == expected
        total_open += response.result.returned
        total_recent += lookups.get_open_purchase_orders({"part_number": part, "raised_within_days": 30}).result.returned
    assert total_open == 47 and total_recent == 47  # design §7: the open orders are the orders of the last 30 days


@pg.requires("seed_tables")
def test_loader_reads_the_seeded_table(seeded_runtime):
    rows = el.load_purchase_orders(seeded_runtime)
    assert len(rows) == 117 and [row.model_dump(mode="json") for row in rows] == h.seeded("purchase_orders")


# ---------------------------------------------------------------- 3. data errors: nothing is guessed


@pytest.mark.parametrize(("rows", "problem"), [
    (None, "file not found"),
    ([], "no rows"),
    ({"orders": []}, "expected a JSON list"),
    (["VPW-PO-00000"], "expected a JSON object"),
    ([{k: v for k, v in h.order().items() if k != "approved_by"}], "approved_by"),
    ([dict(h.order(), asset_tag="VPW-CONV-BELT-01")], "asset_tag"),
    ([h.order(status="open")], "status"),
    ([h.order(quantity="10")], "quantity"),
    ([h.order(raised_on="20/07/2026")], "raised_on"),
    ([h.order(total_inr=1)], "total_inr must equal"),
    ([h.order(received_on="2026-07-21")], "received_on is set exactly"),
    ([h.order(), h.order()], "duplicate key"),
])
@pg.requires("seed_tables")
def test_an_unusable_table_is_a_data_error_through_every_path(tmp_path, rows, problem):
    folder = h.make_runtime(tmp_path / "mock_api", purchase_orders=rows)
    with pytest.raises(MockDataError, match=problem):
        el.load_purchase_orders(folder)
    response = lookup(folder, {"part_number": h.PART})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert str(tmp_path) not in response.error.message and "purchase_orders.json" not in response.error.message
    finding = erp.purchase_order_finding(h.PART, response)
    assert not finding.complete and finding.orders == () and finding.issues[0].code is erp.ErpIssueCode.LOOKUP_FAILED


@pg.requires("seed_tables")
def test_a_bad_row_for_another_part_still_fails_the_lookup(tmp_path):
    folder = h.make_runtime(tmp_path / "mock_api", purchase_orders=[h.order(), h.order(
        po_id="VPW-PO-00001", part_number=h.OTHER_PART, status="lost")])
    assert lookup(folder, {"part_number": h.PART}).error.code is ToolErrorCode.DATA_UNAVAILABLE


@pg.requires("seed_tables")
def test_not_valid_json_and_not_utf8_are_data_errors(tmp_path):
    folder = h.make_runtime(tmp_path / "mock_api")
    (folder / "purchase_orders.json").write_text("[{", encoding="utf-8")
    assert lookup(folder, {"part_number": h.PART}).error.code is ToolErrorCode.DATA_UNAVAILABLE
    (folder / "purchase_orders.json").write_bytes(b"\xff\xfe\x00[")
    assert lookup(folder, {"part_number": h.PART}).error.code is ToolErrorCode.DATA_UNAVAILABLE


@pg.requires("seed_tables")
def test_the_table_is_read_again_on_every_call(runtime):
    lookups = h.local_lookups(runtime)
    assert lookups.get_open_purchase_orders({"part_number": h.PART}).ok
    (runtime / "purchase_orders.json").unlink()
    assert lookups.get_open_purchase_orders({"part_number": h.PART}).error.code is ToolErrorCode.DATA_UNAVAILABLE


# ---------------------------------------------------------------- 4. arguments (validated once, by the registry)


@pytest.mark.parametrize(("arguments", "field"), [
    ({}, "part_number"), ({"part_number": "VPW-P-8"}, "part_number"), ({"part_number": None}, "part_number"),
    ({"part_number": h.PART, "raised_within_days": 0}, "raised_within_days"),
    ({"part_number": h.PART, "raised_within_days": 366}, "raised_within_days"),
    ({"part_number": h.PART, "raised_within_days": "30"}, "raised_within_days"),
    ({"part_number": h.PART, "raised_within_days": 30.5}, "raised_within_days"),
    ({"part_number": h.PART, "asset_tag": "VPW-CONV-BELT-01"}, "asset_tag"),
    ({"part_number": h.PART, "status": "received"}, "status"),
])
@pg.requires("seed_tables")
def test_invalid_arguments_are_refused_before_the_table_is_read(tmp_path, arguments, field):
    folder = h.make_runtime(tmp_path / "mock_api", purchase_orders=None)  # no table: a read would be DATA_UNAVAILABLE
    response = lookup(folder, arguments)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT
    assert response.error.field == field and response.tool == "get_open_purchase_orders"


@pg.requires("seed_tables")
def test_arguments_may_be_json_text_as_for_every_m2_tool(runtime):
    assert ids(lookup(runtime, '{"part_number": "VPW-P-00008"}')) == OPEN_IDS
    assert lookup(runtime, "not json").error.code is ToolErrorCode.INVALID_ARGUMENT


# ---------------------------------------------------------------- 5. the tool table reuses M2 and adds one lookup


def test_tool_table_is_the_allow_list_and_reuses_the_m2_entry_unchanged():
    assert tuple(el.ERP_TOOL_TABLE) == erp.ERP_MCP_TOOL_NAMES == ("find_spare_parts", "get_open_purchase_orders")
    assert el.ERP_TOOL_TABLE["find_spare_parts"] is m2_registry.TOOLS["find_spare_parts"]
    assert el.ERP_TOOL_TABLE["find_spare_parts"].function is m2_lookups.find_spare_parts
    assert el.ERP_TOOL_TABLE["find_spare_parts"].schema is m2.FIND_SPARE_PARTS
    assert el.ERP_TOOL_TABLE["get_open_purchase_orders"].schema is erp.GET_OPEN_PURCHASE_ORDERS
    assert el.ERP_TOOL_TABLE["get_open_purchase_orders"].function is el.get_open_purchase_orders
    with pytest.raises(TypeError):
        el.ERP_TOOL_TABLE["create_purchase_order"] = el.ERP_TOOL_TABLE["find_spare_parts"]


def test_the_m2_registry_is_not_changed_by_m6():
    assert tuple(m2_registry.TOOLS) == ("get_sensor_history", "calculate_downtime_cost", "find_spare_parts",
                                        "find_available_technicians", "request_human_review")
    assert "get_open_purchase_orders" not in m2_registry.TOOLS


@pg.requires("seed_tables")
def test_erp_registry_is_the_m2_registry_class_over_two_tools(seeded_runtime):
    registry = el.erp_registry(el.erp_dependencies(seeded_runtime, REF))
    assert type(registry) is m2_registry.ToolRegistry and registry.names() == erp.ERP_MCP_TOOL_NAMES
    for name in ("request_human_review", "get_sensor_history", "create_purchase_order", "approve_purchase", "", None, 7):
        response = registry.execute(name, {"part_number": h.PART})
        assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT
        assert response.error.message == "Unknown tool. Use one of: find_spare_parts, get_open_purchase_orders."


@pg.requires("seed_tables")
def test_find_spare_parts_through_the_erp_registry_equals_the_m2_call(seeded_runtime):
    deps = el.erp_dependencies(seeded_runtime, REF)
    for arguments in ({"part_number": h.PART}, {"asset_code": "CONV-BELT", "at_or_below_reorder_point_only": True},
                      {"part_number": h.UNKNOWN_PART}, {}, {"description_contains": "seal", "max_results": 3}):
        direct = run_tool(m2.FIND_SPARE_PARTS, partial(m2_lookups.find_spare_parts, repository=deps.repository), arguments)
        assert el.erp_registry(deps).execute("find_spare_parts", arguments) == direct
        assert h.local_lookups(seeded_runtime).find_spare_parts(arguments) == direct


@pg.requires("seed_tables")
def test_supplier_terms_come_through_the_spare_parts_lookup(seeded_runtime):
    part = h.local_lookups(seeded_runtime).find_spare_parts({"part_number": h.PART}).result.parts[0]
    quote = next(row for row in h.seeded("part_suppliers") if row["part_number"] == h.PART)
    assert (part.supplier_id, part.min_order_quantity) == (quote["supplier_id"], quote["min_order_quantity"])
    assert erp.inventory_finding(h.PART, h.local_lookups(seeded_runtime).find_spare_parts({"part_number": h.PART})).verified


@pg.requires("seed_tables")
def test_missing_and_duplicated_inventory_records_are_never_silently_resolved(tmp_path):
    missing = h.local_lookups(h.make_runtime(tmp_path / "a")).find_spare_parts({"part_number": h.UNKNOWN_PART})
    assert missing.error.code is ToolErrorCode.NOT_FOUND
    assert [i.code.value for i in erp.inventory_finding(h.UNKNOWN_PART, missing).issues] == ["part_not_found"]
    inventory = h.seeded("inventory")
    doubled = h.make_runtime(tmp_path / "b", inventory=inventory + [inventory[8]])
    ambiguous = h.local_lookups(doubled).find_spare_parts({"part_number": inventory[8]["part_number"]})
    assert ambiguous.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert [i.code.value for i in erp.inventory_finding(inventory[8]["part_number"], ambiguous).issues] == ["lookup_failed"]
    no_table = h.local_lookups(h.make_runtime(tmp_path / "c", inventory=None)).find_spare_parts({"part_number": h.PART})
    assert no_table.error.code is ToolErrorCode.DATA_UNAVAILABLE


@pg.requires("seed_tables")
def test_local_lookups_need_the_erp_registry(seeded_runtime):
    deps = el.erp_dependencies(seeded_runtime, REF)
    with pytest.raises(ValueError, match="ERP registry"):
        el.LocalErpLookups(m2_registry.ToolRegistry(deps))
    with pytest.raises(Exception):
        el.erp_dependencies(seeded_runtime.parent / "nowhere", REF)


# ---------------------------------------------------------------- 6. read-only


@pg.requires("seed_tables")
def test_lookups_write_nothing_and_create_no_file(runtime):
    before = h.folder_digest(runtime)
    lookups = h.local_lookups(runtime)
    for arguments in ({"part_number": h.PART}, {"part_number": h.PART, "raised_within_days": 365}, {"part_number": "x"}):
        lookups.get_open_purchase_orders(arguments)
        lookups.find_spare_parts(arguments)
    lookups.registry.execute("request_human_review", {"reason": "please order"})
    assert h.folder_digest(runtime) == before
    assert not lookups.registry.dependencies.review_store_path.exists()
    assert sorted(p.name for p in runtime.parent.iterdir()) == ["mock_api"]


def test_module_has_no_write_call_and_reads_only_the_purchase_order_table():
    source = Path(el.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    attributes = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert not attributes & {"write_text", "write_bytes", "unlink", "mkdir", "rename", "replace", "touch", "execute"} - {"execute"}
    assert not names & {"open", "sqlite3", "subprocess", "socket", "shutil", "os"}
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)} | {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert not {name for name in imported if name.split(".")[0] in {"sqlite3", "subprocess", "socket", "mcp", "requests",
                                                                    "httpx", "litellm", "os", "shutil"}}
    tables = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
              and node.value in {"inventory", "part_suppliers", "suppliers", "work_orders", "purchase_orders"}}
    assert tables == {"purchase_orders"}
