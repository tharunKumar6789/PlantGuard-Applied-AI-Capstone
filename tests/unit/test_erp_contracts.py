"""M6 P2: inventory/ERP contracts (src/capstone/schemas/erp.py). Offline; reads the seed tables, writes nothing.

Covers: the purchase-order and supplier row contracts against every seeded row, each field and cross-field rule,
nulls, unknown fields and strict types; the get_open_purchase_orders arguments and result; the result envelopes; and
the findings for missing, ambiguous and contradictory lookup data."""

import ast
import copy
import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from capstone.schemas import erp
from capstone.schemas import tools as m2
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

SEED = Path(__file__).resolve().parents[2] / "data" / "plantguard" / "mock_api"
PO_FIELDS = ("po_id", "part_number", "supplier_id", "quantity", "unit_cost_inr", "total_inr", "raised_on",
             "expected_delivery_on", "received_on", "status", "raised_by", "approval_tier", "approved_by")
SUPPLIER_FIELDS = ("supplier_id", "supplier_name", "tier", "city", "payment_terms_days", "on_time_delivery_pct", "status")
PART = "VPW-P-00008"


def seeded(table) -> list[dict]:
    return json.loads((SEED / f"{table}.json").read_text(encoding="utf-8"))


def order(**overrides) -> dict:
    row = {"po_id": "VPW-PO-00000", "part_number": PART, "supplier_id": "VPW-SUP-003", "quantity": 10,
           "unit_cost_inr": 9500, "total_inr": 95000, "raised_on": "2026-07-20", "expected_delivery_on": "2026-07-25",
           "received_on": None, "status": "in_transit", "raised_by": "auto_reorder", "approval_tier": "auto",
           "approved_by": "system"}
    row.update(overrides)
    return row


def part(**overrides) -> dict:
    item = {"part_number": PART, "description": "Drive bearing", "asset_code": "CONV-BELT", "on_hand": 2,
            "reorder_point": 5, "at_or_below_reorder_point": True, "unit_cost_inr": 9500, "lead_time_days": 10,
            "supplier_tier": "T1", "criticality": "B", "supplier_id": "VPW-SUP-003", "min_order_quantity": 2}
    item.update(overrides)
    return item


def po_result(*orders, total=None, **overrides) -> dict:
    result = {"orders": list(orders), "total_matches": len(orders) if total is None else total,
              "returned": len(orders), "truncated": False}
    result.update(overrides)
    return result


def po_envelope(*orders, **overrides) -> dict:
    return {"ok": True, "tool": "get_open_purchase_orders", "result": po_result(*orders, **overrides)}


def inv_envelope(*parts, total=None, truncated=False) -> dict:
    return {"ok": True, "tool": "find_spare_parts",
            "result": {"parts": list(parts), "total_matches": len(parts) if total is None else total,
                       "returned": len(parts), "truncated": truncated}}


def failure(tool, code="DATA_UNAVAILABLE") -> dict:
    return {"ok": False, "tool": tool, "error": {"code": code, "message": "The lookup could not be completed.",
                                                 "field": None}}


def bad_order(match, **overrides):
    with pytest.raises(ValidationError, match=match):
        erp.PurchaseOrderRow.model_validate(order(**overrides))


def codes(finding) -> list[str]:
    return [issue.code.value for issue in finding.issues]


# ---------------------------------------------------------------- 1. the contract equals the seeded tables


@pg.requires("seed_tables")
def test_purchase_order_contract_has_exactly_the_13_table_fields_and_no_asset_field():
    assert tuple(erp.PurchaseOrderRow.model_fields) == PO_FIELDS
    assert all(tuple(row) == PO_FIELDS for row in seeded("purchase_orders"))
    assert not [name for name in erp.PurchaseOrderRow.model_fields if "asset" in name]


@pg.requires("seed_tables")
def test_every_seeded_purchase_order_validates_and_round_trips_unchanged():
    rows = seeded("purchase_orders")
    models = [erp.PurchaseOrderRow.model_validate(row) for row in rows]
    assert len(models) == 117 and len({m.po_id for m in models}) == 117
    assert [m.model_dump(mode="json") for m in models] == rows
    assert [erp.PurchaseOrderRow.model_validate_json(m.model_dump_json()) for m in models] == models


@pg.requires("seed_tables")
def test_seeded_value_sets_nulls_and_open_orders_are_as_the_design_records():
    models = [erp.PurchaseOrderRow.model_validate(row) for row in seeded("purchase_orders")]
    assert {m.status for m in models} == {"pending_approval", "approved", "in_transit", "received", "cancelled"}
    assert {m.approval_tier for m in models} == {"auto", "maintenance_manager", "plant_head"}
    assert {m.raised_by for m in models} == {"planner", "auto_reorder"}
    assert sum(m.received_on is None for m in models) == 52
    assert {m.status for m in models if m.approved_by is None} == {"pending_approval", "cancelled"}
    assert sum(m.is_open for m in models) == 47
    assert {m.status for m in models if m.is_open} == set(erp.OPEN_PURCHASE_ORDER_STATUSES)
    assert all(isinstance(m.raised_on, date) for m in models)


@pg.requires("seed_tables")
def test_every_seeded_order_is_for_an_inventory_part_and_a_known_supplier():
    orders = seeded("purchase_orders")
    assert {o["part_number"] for o in orders} <= {p["part_number"] for p in seeded("inventory")}
    assert {o["supplier_id"] for o in orders} <= {s["supplier_id"] for s in seeded("suppliers")}


@pg.requires("seed_tables")
def test_supplier_contract_equals_the_seeded_table():
    rows = seeded("suppliers")
    assert tuple(erp.SupplierRow.model_fields) == SUPPLIER_FIELDS
    models = [erp.SupplierRow.model_validate(row) for row in rows]
    assert len(models) == 12 and [m.model_dump(mode="json") for m in models] == rows
    assert {m.status for m in models} == {"approved", "probation"} and {m.tier for m in models} == {"T1", "T2", "T3"}


@pytest.mark.parametrize("overrides", [{"status": "blocked"}, {"tier": "T4"}, {"supplier_id": "SUP-1"},
                                       {"on_time_delivery_pct": 101}, {"on_time_delivery_pct": -1},
                                       {"payment_terms_days": -1}, {"payment_terms_days": "30"}, {"city": ""},
                                       {"supplier_name": None}, {"rating": 5}])
@pg.requires("seed_tables")
def test_supplier_row_rejects_values_outside_the_table(overrides):
    row = dict(seeded("suppliers")[0], **overrides)
    with pytest.raises(ValidationError):
        erp.SupplierRow.model_validate(row)


# ---------------------------------------------------------------- 2. purchase-order row rules


@pytest.mark.parametrize("field", PO_FIELDS)
def test_every_purchase_order_field_is_required_even_the_nullable_ones(field):
    row = order()
    del row[field]
    with pytest.raises(ValidationError, match=field):
        erp.PurchaseOrderRow.model_validate(row)


def test_unknown_purchase_order_fields_are_refused():
    bad_order("asset_tag", asset_tag="VPW-CONV-BELT-01")
    bad_order("notes", notes="urgent")


@pytest.mark.parametrize("overrides", [
    {"po_id": "PO-1"}, {"po_id": "VPW-PO-0001"}, {"po_id": "vpw-po-00001"}, {"po_id": 1},
    {"part_number": "VPW-P-0008"}, {"part_number": "VPW-P-000088"}, {"part_number": "vpw-p-00008"},
    {"part_number": " VPW-P-00008"}, {"part_number": None},
    {"supplier_id": "VPW-SUP-03"}, {"supplier_id": None},
    {"quantity": 0}, {"quantity": -1}, {"quantity": "10"}, {"quantity": 10.0}, {"quantity": True}, {"quantity": None},
    {"unit_cost_inr": -1}, {"unit_cost_inr": 9500.0}, {"unit_cost_inr": "9500"}, {"total_inr": None},
    {"raised_on": "20-07-2026"}, {"raised_on": "2026-02-30"}, {"raised_on": "2026-07-20T00:00:00"},
    {"raised_on": None}, {"raised_on": 20260720}, {"expected_delivery_on": "soon"}, {"expected_delivery_on": None},
    {"status": "open"}, {"status": "IN_TRANSIT"}, {"status": None},
    {"raised_by": ""}, {"raised_by": None}, {"approval_tier": "manager"}, {"approval_tier": None},
    {"approved_by": ""}, {"approved_by": 7},
])
def test_purchase_order_rejects_invalid_types_formats_and_values(overrides):
    with pytest.raises(ValidationError):
        erp.PurchaseOrderRow.model_validate(order(**overrides))


def test_purchase_order_boundaries():
    assert erp.PurchaseOrderRow.model_validate(order(quantity=1, total_inr=9500)).quantity == 1
    assert erp.PurchaseOrderRow.model_validate(order(unit_cost_inr=0, total_inr=0)).total_inr == 0
    same_day = erp.PurchaseOrderRow.model_validate(order(expected_delivery_on="2026-07-20"))
    assert same_day.expected_delivery_on == same_day.raised_on
    received = erp.PurchaseOrderRow.model_validate(order(status="received", received_on="2026-07-20"))
    assert received.received_on == date(2026, 7, 20) and not received.is_open


def test_contradictory_purchase_order_rows_are_refused():
    bad_order("total_inr must equal", total_inr=95001)
    bad_order("total_inr must equal", quantity=11)
    bad_order("received_on is set exactly when", status="received")
    bad_order("received_on is set exactly when", received_on="2026-07-24")
    bad_order("received_on is set exactly when", status="cancelled", received_on="2026-07-24", approved_by=None)
    bad_order("expected_delivery_on cannot be before", expected_delivery_on="2026-07-19")
    bad_order("received_on cannot be before", status="received", received_on="2026-07-19")
    bad_order("needs approved_by", approved_by=None)
    bad_order("needs approved_by", status="approved", approved_by=None)
    bad_order("needs approved_by", status="received", received_on="2026-07-24", approved_by=None)
    bad_order("awaiting approval cannot have approved_by", status="pending_approval")


@pytest.mark.parametrize(("status", "approved_by", "is_open"), [
    ("pending_approval", None, True), ("approved", "maintenance_manager", True), ("in_transit", "system", True),
    ("cancelled", None, False), ("cancelled", "plant_head", False)])
def test_open_means_neither_received_nor_cancelled(status, approved_by, is_open):
    assert erp.PurchaseOrderRow.model_validate(order(status=status, approved_by=approved_by)).is_open is is_open


def test_rows_are_frozen():
    row = erp.PurchaseOrderRow.model_validate(order())
    with pytest.raises(ValidationError):
        row.quantity = 99


# ---------------------------------------------------------------- 3. get_open_purchase_orders arguments and result


def test_arguments_are_part_number_and_optional_raised_within_days_only():
    assert tuple(erp.GetOpenPurchaseOrdersArgs.model_fields) == ("part_number", "raised_within_days")
    args = erp.GetOpenPurchaseOrdersArgs.model_validate({"part_number": PART})
    assert args.raised_within_days is None
    assert erp.GetOpenPurchaseOrdersArgs.model_validate({"part_number": PART, "raised_within_days": None}) == args
    assert erp.GetOpenPurchaseOrdersArgs.model_validate_json(args.model_dump_json()) == args


@pytest.mark.parametrize("days", [1, 30, 365])
def test_raised_within_days_boundaries_accepted(days):
    assert erp.GetOpenPurchaseOrdersArgs(part_number=PART, raised_within_days=days).raised_within_days == days


@pytest.mark.parametrize("arguments", [
    {}, {"raised_within_days": 30}, {"part_number": None}, {"part_number": "VPW-P-8"}, {"part_number": 8},
    {"part_number": PART, "raised_within_days": 0}, {"part_number": PART, "raised_within_days": 366},
    {"part_number": PART, "raised_within_days": -30}, {"part_number": PART, "raised_within_days": "30"},
    {"part_number": PART, "raised_within_days": 30.0}, {"part_number": PART, "raised_within_days": True},
    {"part_number": PART, "asset_tag": "VPW-CONV-BELT-01"}, {"part_number": PART, "status": "received"},
    {"part_number": PART, "max_results": 5},
])
def test_invalid_missing_and_unknown_arguments_are_refused(arguments):
    with pytest.raises(ValidationError):
        erp.GetOpenPurchaseOrdersArgs.model_validate(arguments)


def test_tool_schema_is_named_typed_and_on_the_read_only_allow_list():
    tool = erp.GET_OPEN_PURCHASE_ORDERS
    assert tool.name == "get_open_purchase_orders"
    assert (tool.arguments, tool.result) == (erp.GetOpenPurchaseOrdersArgs, erp.GetOpenPurchaseOrdersResult)
    schema = tool.parameters_schema()
    assert schema["required"] == ["part_number"] and schema["additionalProperties"] is False
    assert set(schema["properties"]) == {"part_number", "raised_within_days"}
    assert all(prop.get("description") for prop in schema["properties"].values())
    assert "read-only" in tool.description
    assert erp.ERP_MCP_TOOL_NAMES == ("find_spare_parts", "get_open_purchase_orders")


def test_inventory_lookup_contract_is_the_m2_contract_not_a_copy():
    assert erp.FindSparePartsArgs is m2.FindSparePartsArgs and erp.FindSparePartsResult is m2.FindSparePartsResult
    assert erp.SparePartItem is m2.SparePartItem and erp.ERP_MCP_TOOLS[0] is m2.FIND_SPARE_PARTS


def test_result_has_the_rows_and_the_m2_counts_only():
    assert tuple(erp.GetOpenPurchaseOrdersResult.model_fields) == ("orders", "total_matches", "returned", "truncated")
    empty = erp.GetOpenPurchaseOrdersResult.model_validate(po_result())
    assert empty.orders == () and empty.returned == 0 and not empty.truncated
    two = erp.GetOpenPurchaseOrdersResult.model_validate(
        po_result(order(), order(po_id="VPW-PO-00001", raised_on="2026-07-21", expected_delivery_on="2026-07-30")))
    assert [o.po_id for o in two.orders] == ["VPW-PO-00000", "VPW-PO-00001"]
    assert erp.GetOpenPurchaseOrdersResult.model_validate_json(two.model_dump_json()) == two
    assert two.model_dump(mode="json")["orders"][0] == order()


def test_result_counts_order_and_duplicates_are_checked():
    def bad(match, result):
        with pytest.raises(ValidationError, match=match):
            erp.GetOpenPurchaseOrdersResult.model_validate(result)

    later = order(po_id="VPW-PO-00001", raised_on="2026-07-21", expected_delivery_on="2026-07-30")
    bad("returned must equal", po_result(order(), returned=2, total=2))
    bad("total_matches cannot be less", po_result(order(), total=0))
    bad("truncated must be true exactly", po_result(order(), total=3))
    bad("truncated must be true exactly", po_result(order(), truncated=True))
    bad("each order may appear only once", po_result(order(), order()))
    bad("same part", po_result(order(), dict(later, part_number="VPW-P-00009")))
    bad("sorted by raised_on", po_result(later, order()))
    bad("sorted by raised_on", po_result(order(po_id="VPW-PO-00002"), order(po_id="VPW-PO-00001")))
    bad("orders", {"total_matches": 0, "returned": 0, "truncated": False})
    bad("part_number", dict(po_result(), part_number=PART))
    bad("total_inr must equal", po_result(order(total_inr=1)))
    assert erp.GetOpenPurchaseOrdersResult.model_validate(po_result(order(), total=3, truncated=True)).truncated


# ---------------------------------------------------------------- 4. response envelopes


def test_purchase_order_envelope_round_trips_through_json():
    envelope = ToolSuccess[erp.GetOpenPurchaseOrdersResult](
        tool="get_open_purchase_orders", result=erp.GetOpenPurchaseOrdersResult.model_validate(po_result(order())))
    wire = json.loads(envelope.model_dump_json())
    assert wire == po_envelope(order())
    assert erp.parse_purchase_order_response(wire) == envelope
    assert erp.parse_purchase_order_response(envelope) == envelope


def test_inventory_envelope_parses_success_and_failure():
    parsed = erp.parse_inventory_response(inv_envelope(part()))
    assert parsed.ok and parsed.result.parts[0].min_order_quantity == 2
    failed = erp.parse_inventory_response(failure("find_spare_parts", "NOT_FOUND"))
    assert isinstance(failed, ToolFailure) and failed.error.code is ToolErrorCode.NOT_FOUND


@pytest.mark.parametrize("payload", [
    None, "ok", 3, [], {}, {"ok": True}, {"ok": True, "tool": "get_open_purchase_orders"},
    {"ok": "true", "tool": "get_open_purchase_orders", "result": po_result()},
    {"ok": True, "tool": "get_open_purchase_orders", "result": po_result(), "extra": 1},
    {"ok": True, "tool": "get_open_purchase_orders", "result": po_result(order(status="open"))},
    {"ok": True, "tool": "get_open_purchase_orders", "result": po_result(order(total_inr=7))},
    {"ok": False, "tool": "get_open_purchase_orders", "error": {"code": "NOPE", "message": "x"}},
    {"ok": False, "tool": "get_open_purchase_orders", "result": po_result()},
    {"ok": True, "tool": "find_spare_parts", "result": po_result()},
    failure("find_spare_parts"),
])
def test_malformed_or_foreign_purchase_order_responses_are_refused(payload):
    with pytest.raises(erp.ErpContractError):
        erp.parse_purchase_order_response(payload)


def test_an_inventory_response_is_not_accepted_as_a_purchase_order_response_and_vice_versa():
    with pytest.raises(erp.ErpContractError):
        erp.parse_purchase_order_response(inv_envelope(part()))
    with pytest.raises(erp.ErpContractError, match="find_spare_parts"):
        erp.parse_inventory_response(po_envelope(order()))


def test_contract_errors_do_not_echo_row_values():
    with pytest.raises(erp.ErpContractError) as caught:
        erp.parse_purchase_order_response(po_envelope(order(approved_by="s3cret-name", status="open")))
    assert "s3cret-name" not in str(caught.value) and "status" in str(caught.value)


# ---------------------------------------------------------------- 5. inventory findings: missing, ambiguous, contradictory


def test_one_matching_record_is_verified_and_nothing_is_changed():
    finding = erp.inventory_finding(PART, inv_envelope(part()), asset_code="CONV-BELT")
    assert finding.verified and finding.issues == () and finding.part.model_dump(mode="json") == part()
    assert erp.inventory_finding(PART, inv_envelope(part())).verified  # the class check is optional
    assert erp.InventoryFinding.model_validate_json(finding.model_dump_json()) == finding


@pytest.mark.parametrize(("response", "expected"), [
    (None, ["no_response"]),
    ({"ok": True}, ["invalid_response"]),
    ("timeout", ["invalid_response"]),
    (failure("find_spare_parts", "NOT_FOUND"), ["part_not_found"]),
    (failure("find_spare_parts", "DATA_UNAVAILABLE"), ["lookup_failed"]),
    (failure("find_spare_parts", "INTERNAL_ERROR"), ["lookup_failed"]),
    (failure("find_spare_parts", "INVALID_ARGUMENT"), ["lookup_failed"]),
    (failure("get_open_purchase_orders"), ["invalid_response"]),
    (inv_envelope(), ["part_not_found"]),
    (inv_envelope(part(), part(part_number="VPW-P-00009")), ["part_ambiguous"]),
    (inv_envelope(part(), total=2, truncated=True), ["part_ambiguous"]),
    (inv_envelope(part(part_number="VPW-P-00009")), ["part_mismatch"]),
    (inv_envelope(part(asset_code="CHILLER")), ["asset_class_mismatch"]),
    (inv_envelope(part(unit_cost_inr=0)), ["unit_cost_zero"]),
    (inv_envelope(part(part_number="VPW-P-00009", asset_code="CHILLER", unit_cost_inr=0)),
     ["part_mismatch", "asset_class_mismatch", "unit_cost_zero"]),
])
def test_missing_ambiguous_and_mismatched_inventory_data_is_an_explicit_issue(response, expected):
    finding = erp.inventory_finding(PART, response, asset_code="CONV-BELT")
    assert codes(finding) == expected and finding.part is None and not finding.verified


@pytest.mark.parametrize("overrides", [
    {"at_or_below_reorder_point": False},  # the flag contradicts on_hand and reorder_point
    {"on_hand": -1}, {"on_hand": None}, {"on_hand": 2.0}, {"on_hand": "2"},
    {"reorder_point": -1}, {"reorder_point": None}, {"unit_cost_inr": -5}, {"unit_cost_inr": None},
    {"min_order_quantity": 0}, {"min_order_quantity": None}, {"min_order_quantity": 2.5},
    {"supplier_id": None}, {"supplier_tier": "T9"}, {"asset_code": "TURBINE"}, {"lead_time_days": -1},
])
def test_contradictory_or_incomplete_inventory_records_never_verify(overrides):
    finding = erp.inventory_finding(PART, inv_envelope(part(**overrides)), asset_code="CONV-BELT")
    assert codes(finding) == ["invalid_response"] and finding.part is None


def test_a_missing_inventory_field_is_not_defaulted():
    record = part()
    del record["min_order_quantity"]
    assert codes(erp.inventory_finding(PART, inv_envelope(record))) == ["invalid_response"]


def test_failure_details_carry_the_error_code_not_the_provider_message():
    finding = erp.inventory_finding(PART, failure("find_spare_parts", "DATA_UNAVAILABLE"))
    assert finding.issues[0].detail == "DATA_UNAVAILABLE"


def test_inventory_finding_model_rules():
    item = erp.SparePartItem.model_validate(part())
    issue = erp.ErpIssue(code="part_not_found")
    for kwargs in ({"part_number": PART}, {"part_number": PART, "part": item, "issues": (issue,)},
                   {"part_number": "VPW-P-00009", "part": item}, {"part_number": "bad", "issues": (issue,)},
                   {"part_number": PART, "issues": (issue,), "note": "x"}):
        with pytest.raises(ValidationError):
            erp.InventoryFinding(**kwargs)
    with pytest.raises(ValidationError):
        erp.ErpIssue(code="made_up")
    with pytest.raises(ValidationError):
        erp.inventory_finding("not-a-part", None)


# ---------------------------------------------------------------- 6. purchase-order findings


def test_a_successful_empty_lookup_is_complete_and_means_no_order():
    finding = erp.purchase_order_finding(PART, po_envelope())
    assert finding.complete and finding.orders == () and finding.issues == ()


def test_a_successful_lookup_returns_the_rows_unchanged():
    received = order(po_id="VPW-PO-00007", status="received", received_on="2026-07-28", raised_on="2026-07-21",
                     expected_delivery_on="2026-07-30")
    finding = erp.purchase_order_finding(PART, po_envelope(order(), received))
    assert finding.complete and [o.model_dump(mode="json") for o in finding.orders] == [order(), received]
    assert [o.is_open for o in finding.orders] == [True, False]
    assert erp.PurchaseOrderFinding.model_validate_json(finding.model_dump_json()) == finding


@pytest.mark.parametrize(("response", "expected"), [
    (None, ["no_response"]),
    ({}, ["invalid_response"]),
    (po_envelope(order(status="open")), ["invalid_response"]),
    (po_envelope(order(total_inr=1)), ["invalid_response"]),
    (po_envelope(order(received_on="2026-07-24")), ["invalid_response"]),
    (inv_envelope(part()), ["invalid_response"]),
    (failure("get_open_purchase_orders", "DATA_UNAVAILABLE"), ["lookup_failed"]),
    (failure("get_open_purchase_orders", "NOT_FOUND"), ["lookup_failed"]),
    (failure("get_open_purchase_orders", "INVALID_ARGUMENT"), ["lookup_failed"]),
    (po_envelope(order(), total=4, truncated=True), ["result_truncated"]),
    (po_envelope(order(part_number="VPW-P-00009")), ["part_mismatch"]),
])
def test_a_failed_unreadable_or_incomplete_order_lookup_is_never_nothing_on_order(response, expected):
    finding = erp.purchase_order_finding(PART, response)
    assert codes(finding) == expected and not finding.complete and finding.orders == ()


def test_purchase_order_finding_model_rules():
    row = erp.PurchaseOrderRow.model_validate(order())
    issue = erp.ErpIssue(code="lookup_failed")
    for kwargs in ({"part_number": PART, "complete": True, "issues": (issue,)},
                   {"part_number": PART, "complete": False},
                   {"part_number": PART, "complete": False, "orders": (row,), "issues": (issue,)},
                   {"part_number": "VPW-P-00009", "complete": True, "orders": (row,)},
                   {"part_number": PART}):
        with pytest.raises(ValidationError):
            erp.PurchaseOrderFinding(**kwargs)


def test_findings_do_not_change_their_input():
    envelope = po_envelope(order())
    before = copy.deepcopy(envelope)
    erp.purchase_order_finding(PART, envelope)
    erp.inventory_finding(PART, envelope)
    assert envelope == before


# ---------------------------------------------------------------- 7. the module is a contract, not a lookup


def test_module_has_no_io_process_network_or_registry_code():
    tree = ast.parse(Path(erp.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported == {"__future__", "collections.abc", "enum", "typing", "pydantic", "capstone.schemas.intake",
                        "capstone.schemas.response", "capstone.schemas.tools", "capstone.tools.repository"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
              for alias in node.names}
    assert not names & {"open", "Path", "MockApiRepository", "ToolRegistry", "load_table", "exec", "eval"}
