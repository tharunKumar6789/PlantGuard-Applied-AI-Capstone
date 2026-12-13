"""M6 P4: the Procurement role (src/capstone/agents/procurement_agent.py). Offline; a stand-in provides the two
read-only lookups. No process, no file, no database.

Covers: which parts are considered, verification through find_spare_parts before any order lookup, the quantity
formula and its boundaries, totals and policy thresholds, every "cannot be evaluated" condition, possible duplicates,
determinism, and that the role has no write path."""

import ast
import itertools
from pathlib import Path

import pytest

import team_helpers as th
from team_helpers import P1, P2, P3, P4, FakeErp
from capstone.agents import procurement_agent as pa
from capstone.agents import team_roles as tr
from capstone.schemas import erp
from capstone.schemas import team as tm


def draft_for(lookups=None, state=None, pack=None, **request) -> tm.ProcurementDraft:
    lookups = lookups if lookups is not None else FakeErp()
    result = pa.ProcurementRole(lookups).run(th.procurement_request(state, pack, **request))
    assert isinstance(result, tm.ProcurementResult) and result.draft_hash == tm.draft_hash(result.draft)
    return result.draft


def notes(draft) -> list[tuple[str, str, str | None]]:
    return [(note.kind.value, note.code, note.part_number) for note in draft.notes]


def answer(*numbers) -> dict:
    """A workflow whose recommendation names exactly these parts (the evidence names none)."""
    text = "Replace " + " and ".join(numbers) + f" [{th.CHUNK}]." if numbers else f"Re-tension the belt [{th.CHUNK}]."
    return th.workflow(th.recommendation(text=text))


def bare(state) -> dict:
    return th.evidence(state, text="Re-tension the belt after replacement.")


# ---------------------------------------------------------------- 1. the normal draft


def test_a_part_below_its_reorder_point_gets_one_line_built_from_the_lookup():
    lookups = FakeErp()
    draft = draft_for(lookups)
    assert [line.part_number for line in draft.lines] == [P1] and [p.part_number for p in draft.in_stock] == [P2]
    line, source = draft.lines[0], th.part()
    assert line.quantity == 4 == max(2, 5 + 1 - 2) and line.line_total_inr == 38000 == draft.total_inr
    for field in ("description", "unit_cost_inr", "supplier_id", "supplier_tier", "lead_time_days", "on_hand",
                  "reorder_point", "min_order_quantity"):
        assert getattr(line, field) == source[field]
    assert draft.record_kind is tm.RecordKind.PURCHASE_ORDER
    assert draft.required_authorisation is tm.RequiredAuthorisation.AUTOMATIC and draft.notes == ()
    assert (draft.asset_tag, draft.asset_code.value, draft.attempt) == (th.TAG, th.CLASS, 1)


def test_the_part_is_verified_before_any_order_lookup_and_orders_are_asked_with_the_approved_arguments():
    lookups = FakeErp()
    draft_for(lookups)
    assert lookups.calls == [("find_spare_parts", {"part_number": P1}),
                             ("get_open_purchase_orders", {"part_number": P1, "raised_within_days": 30}),
                             ("find_spare_parts", {"part_number": P2})]  # in stock: no order lookup needed


def test_nothing_to_buy_is_an_empty_draft():
    state = answer()
    lookups = FakeErp()
    draft = draft_for(lookups, state, bare(state))
    assert draft.lines == () and draft.in_stock == () and draft.notes == () and draft.total_inr == 0
    assert draft.record_kind is None and draft.required_authorisation is None and lookups.calls == []


def test_parts_come_from_the_recommendation_and_the_cited_evidence_only():
    state = answer(P3)
    pack = th.evidence(state, text=f"Use seal kit {P4}. See also VPW-P-0010, XVPW-P-00105, VPW-P-001067 and vpw-p-00108.")
    lookups = FakeErp({P3: th.part(P3), P4: th.part(P4), P1: th.part(P1)})
    draft = draft_for(lookups, state, pack)
    assert [line.part_number for line in draft.lines] == [P3, P4]  # order of first appearance
    assert {a["part_number"] for a in lookups.called("find_spare_parts")} == {P3, P4}  # P1 is in stock but not named


def test_part_number_extraction_is_strict_and_ordered():
    text = f"{P2} then {P1}, again {P2}; not VPW-P-1234, VPW-P-123456, AVPW-P-00101, VPW-P-00101-X or VPW-P-00101A."
    assert tr.part_numbers_in([text, f"({P3})."]) == (P2, P1, P3)
    assert tr.part_numbers_in([]) == () and tr.part_numbers_in(["drive bearing, idler set"]) == ()


@pytest.mark.parametrize("status", ["abstained", "refused"])
def test_a_recommendation_that_is_not_an_answer_names_no_part(status):
    rec = th.m5.recommendation(status, reason="weak_evidence", text=f"I won't guess about {P1}.", citations=[])
    state = th.workflow(rec, "human_approval", ["uncertain_no_recommendation"], "pending")
    lookups = FakeErp()
    draft = draft_for(lookups, state, {"items": [], "unresolved_chunk_ids": []})
    assert draft.lines == () and draft.notes == () and lookups.calls == []


# ---------------------------------------------------------------- 2. quantity formula and boundaries


@pytest.mark.parametrize(("on_hand", "reorder_point", "moq", "quantity"), [
    (5, 5, 1, 1),      # at the reorder point: the smallest order that lifts stock above it
    (5, 5, 4, 4),      # ... raised to the minimum order quantity
    (0, 5, 1, 6),      # nothing on hand
    (0, 5, 10, 10),    # minimum order quantity larger than the shortfall
    (4, 5, 2, 2), (3, 5, 2, 3), (2, 5, 2, 4), (0, 0, 1, 1), (0, 15, 5, 16), (14, 15, 10, 10),
])
def test_quantity_is_the_shortfall_plus_one_raised_to_the_minimum_order_quantity(on_hand, reorder_point, moq, quantity):
    assert pa.purchase_quantity(on_hand, reorder_point, moq) == quantity
    lookups = FakeErp({P1: th.part(on_hand=on_hand, reorder_point=reorder_point, min_order_quantity=moq)})
    state = answer(P1)
    line = draft_for(lookups, state, bare(state)).lines[0]
    assert line.quantity == quantity and line.line_total_inr == quantity * 9500
    assert line.on_hand + line.quantity > line.reorder_point and line.quantity >= moq


@pytest.mark.parametrize(("on_hand", "reorder_point"), [(6, 5), (40, 2), (1, 0)])
def test_stock_above_the_reorder_point_needs_no_line(on_hand, reorder_point):
    assert pa.purchase_quantity(on_hand, reorder_point, 1) is None
    state = answer(P1)
    draft = draft_for(FakeErp({P1: th.part(on_hand=on_hand, reorder_point=reorder_point)}), state, bare(state))
    assert draft.lines == () and [(p.part_number, p.on_hand, p.reorder_point) for p in draft.in_stock] == [
        (P1, on_hand, reorder_point)]


def test_quantity_has_no_other_cap_and_is_never_invented_for_unusable_inputs():
    grid = itertools.product(range(0, 20), range(0, 16), range(1, 11))
    for on_hand, reorder_point, moq in grid:
        quantity = pa.purchase_quantity(on_hand, reorder_point, moq)
        if on_hand > reorder_point:
            assert quantity is None
        else:
            assert quantity == max(moq, reorder_point + 1 - on_hand) <= max(moq, reorder_point + 1)
    for bad in ((-1, 5, 1), (2, -1, 1), (2, 5, 0), (2.0, 5, 1), (2, 5, None), (True, 5, 1), ("2", 5, 1)):
        assert pa.purchase_quantity(*bad) is None


# ---------------------------------------------------------------- 3. totals and policy thresholds


@pytest.mark.parametrize(("unit_cost", "kind", "authorisation"), [
    (199_999, "purchase_order", "automatic"), (200_000, "purchase_order", "automatic"),
    (200_001, "purchase_requisition", "maintenance_manager"), (1_000_000, "purchase_requisition", "maintenance_manager"),
    (1_000_001, "purchase_requisition", "plant_head")])
def test_record_kind_and_authorisation_follow_the_draft_total(unit_cost, kind, authorisation):
    lookups = FakeErp({P1: th.part(on_hand=5, reorder_point=5, min_order_quantity=1, unit_cost_inr=unit_cost)})
    state = answer(P1)
    draft = draft_for(lookups, state, bare(state))
    assert draft.total_inr == unit_cost
    assert (draft.record_kind.value, draft.required_authorisation.value) == (kind, authorisation)


def test_several_lines_make_one_total_and_one_record_kind():
    lookups = FakeErp({P1: th.part(P1, on_hand=5, reorder_point=5, min_order_quantity=1, unit_cost_inr=150_000),
                       P2: th.part(P2, on_hand=5, reorder_point=5, min_order_quantity=1, unit_cost_inr=150_000)})
    draft = draft_for(lookups)
    assert len(draft.lines) == 2 and draft.total_inr == 300_000
    assert draft.record_kind is tm.RecordKind.PURCHASE_REQUISITION  # never split to stay under the threshold


# ---------------------------------------------------------------- 4. cannot be evaluated: no line, nothing invented

UNUSABLE_STOCK = {
    "unknown part": ("missing", "part_not_found"),
    "lookup failed": (th.failure("find_spare_parts", "DATA_UNAVAILABLE"), "lookup_failed"),
    "internal error": (th.failure("find_spare_parts", "INTERNAL_ERROR"), "lookup_failed"),
    "no response": (None, "no_response"),
    "lookup raised": (TimeoutError("server gone"), "no_response"),
    "not an envelope": ("<html>502</html>", "invalid_response"),
    "other tool's envelope": (th.failure("get_open_purchase_orders"), "invalid_response"),
    "two records": ([th.part(P1), th.part(P3)], "part_ambiguous"),
    "another part returned": (th.part(P3), "part_mismatch"),
    "zero unit cost": (th.part(unit_cost_inr=0), "unit_cost_zero"),
    "negative stock": (th.part(on_hand=-1), "invalid_response"),
    "stock missing": (th.part(on_hand=None), "invalid_response"),
    "stock not an integer": (th.part(on_hand=2.5), "invalid_response"),
    "reorder point missing": (th.part(reorder_point=None), "invalid_response"),
    "minimum order quantity zero": (th.part(min_order_quantity=0), "invalid_response"),
    "supplier missing": (th.part(supplier_id=None), "invalid_response"),
    "supplier tier unknown": (th.part(supplier_tier="T9"), "invalid_response"),
    "price missing": (th.part(unit_cost_inr=None), "invalid_response"),
    "price negative": (th.part(unit_cost_inr=-10), "invalid_response"),
    "contradictory reorder flag": (th.part(at_or_below_reorder_point=False), "invalid_response"),
    "unknown machine class": (th.part(asset_code="TURBINE"), "invalid_response"),
}


@pytest.mark.parametrize("case", sorted(UNUSABLE_STOCK))
def test_unusable_stock_data_gives_a_note_no_line_and_no_order_lookup(case):
    reply, code = UNUSABLE_STOCK[case]
    lookups = FakeErp({} if reply == "missing" else {P1: reply})
    state = answer(P1)
    draft = draft_for(lookups, state, bare(state))
    assert draft.lines == () and draft.in_stock == () and draft.total_inr == 0 and draft.record_kind is None
    assert notes(draft) == [("cannot_evaluate", code, P1)]
    assert lookups.called("get_open_purchase_orders") == []  # never relied on without a verified part
    assert len(draft.blocking_notes) == 1


def test_a_part_of_another_machine_class_is_dropped_with_a_note():
    lookups = FakeErp({P1: th.part(asset_code="CHILLER"), P2: th.stocked()})
    draft = draft_for(lookups)
    assert draft.lines == () and notes(draft) == [("line_dropped", "asset_class_mismatch", P1)]
    assert draft.blocking_notes == () and lookups.called("get_open_purchase_orders") == []


UNUSABLE_ORDERS = {
    "lookup failed": th.failure("get_open_purchase_orders", "DATA_UNAVAILABLE"),
    "no response": None,
    "lookup raised": ConnectionError("pipe closed"),
    "not an envelope": {"ok": True},
    "contradictory row": [th.order(total_inr=1)],
    "row with an asset field": [dict(th.order(), asset_tag=th.TAG)],
    "row for another part": [th.order(P3)],
    "truncated": {"ok": True, "tool": "get_open_purchase_orders",
                  "result": {"orders": [], "total_matches": 3, "returned": 0, "truncated": True}},
    "inventory envelope": {"ok": True, "tool": "find_spare_parts",
                           "result": {"parts": [], "total_matches": 0, "returned": 0, "truncated": False}},
}


@pytest.mark.parametrize("case", sorted(UNUSABLE_ORDERS))
def test_a_failed_order_lookup_is_never_read_as_nothing_on_order(case):
    lookups = FakeErp({P1: th.part()}, orders={P1: UNUSABLE_ORDERS[case]})
    state = answer(P1)
    draft = draft_for(lookups, state, bare(state))
    assert draft.lines == () and notes(draft) == [("cannot_evaluate", "open_order_lookup_unusable", P1)]
    assert draft.total_inr == 0 and draft.blocking_notes


def test_an_unreadable_cited_excerpt_is_noted():
    state = th.workflow()
    draft = draft_for(FakeErp(), state, th.evidence(state, unresolved=[th.CHUNK]))
    assert ("cannot_evaluate", "evidence_unresolved", None) in notes(draft)
    assert [line.part_number for line in draft.lines] == [P1]  # parts named in the answer itself are still assessed


def test_one_bad_part_does_not_hide_or_alter_the_others():
    lookups = FakeErp({P1: th.part(), P2: th.failure("find_spare_parts"), P3: th.stocked(P3)})
    state = answer(P1, P2, P3)
    draft = draft_for(lookups, state, bare(state))
    assert [l.part_number for l in draft.lines] == [P1] and [p.part_number for p in draft.in_stock] == [P3]
    assert notes(draft) == [("cannot_evaluate", "lookup_failed", P2)]


def test_more_parts_than_the_draft_can_hold_is_noted_not_truncated_silently():
    numbers = [f"VPW-P-{n:05d}" for n in range(200, 200 + pa.MAX_ASSESSED_PARTS + 3)]
    state = answer(P1)
    pack = th.evidence(state, text="Spares: " + ", ".join(numbers))
    lookups = FakeErp({number: th.stocked(number) for number in [P1, *numbers]})
    draft = draft_for(lookups, state, pack)
    assert ("cannot_evaluate", "too_many_parts", None) in notes(draft)
    assert len(draft.in_stock) == pa.MAX_ASSESSED_PARTS and draft.blocking_notes


# ---------------------------------------------------------------- 5. possible duplicate procurement


@pytest.mark.parametrize("row", [
    th.order(status="pending_approval", approved_by=None),
    th.order(status="approved", approved_by="maintenance_manager"),
    th.order(status="in_transit"),
    th.order(status="received", received_on="2026-07-28"),                      # raised within the 30 days
    th.order(status="cancelled", approved_by=None),                             # cancelled, but within the 30 days
])
def test_any_existing_order_for_the_part_means_no_line_and_the_orders_are_shown(row):
    lookups = FakeErp({P1: th.part()}, orders={P1: [row]})
    state = answer(P1)
    draft = draft_for(lookups, state, bare(state))
    assert draft.lines == () and notes(draft) == [("possible_duplicate", "existing_purchase_order", P1)]
    assert [o.model_dump(mode="json") for o in draft.notes[0].existing_orders] == [row]
    assert not hasattr(draft.notes[0].existing_orders[0], "asset_tag")  # an order is tied to a part, not a machine


def test_an_earlier_m6_purchase_of_the_part_means_no_line():
    state = answer(P1)
    draft = draft_for(FakeErp({P1: th.part()}), state, bare(state), earlier=[P1, P3])
    assert draft.lines == () and notes(draft) == [("possible_duplicate", "earlier_m6_purchase", P1)]
    other = draft_for(FakeErp({P1: th.part()}), state, bare(state), earlier=[P3])
    assert [line.part_number for line in other.lines] == [P1]


def test_a_part_in_stock_is_not_checked_for_orders():
    lookups = FakeErp({P1: th.stocked(P1)}, orders={P1: [th.order()]})
    state = answer(P1)
    draft = draft_for(lookups, state, bare(state))
    assert draft.notes == () and [p.part_number for p in draft.in_stock] == [P1]
    assert lookups.called("get_open_purchase_orders") == []


# ---------------------------------------------------------------- 6. determinism, binding, attempts


def test_the_same_request_gives_the_same_draft_and_hash():
    request = th.procurement_request()
    before = request.model_dump(mode="json")
    first = pa.ProcurementRole(FakeErp()).run(request)
    second = pa.ProcurementRole(FakeErp()).run(request)
    assert first == second and first.draft_hash == second.draft_hash and request.model_dump(mode="json") == before


def test_the_draft_is_bound_to_run_record_recommendation_and_attempt():
    state = th.workflow()
    result = pa.ProcurementRole(FakeErp()).run(th.procurement_request(state, attempt=2))
    draft = result.draft
    assert (draft.run_id, draft.record_id, draft.recommendation_hash, draft.attempt) == (
        state["run_id"], state["record_id"], state["recommendation_hash"], 2)
    assert result.attempt == 2
    assert tm.draft_hash(draft) != pa.ProcurementRole(FakeErp()).run(th.procurement_request(state)).draft_hash


def test_a_changed_lookup_changes_the_draft_hash():
    state = answer(P1)
    one = pa.ProcurementRole(FakeErp({P1: th.part()})).run(th.procurement_request(state, bare(state)))
    two = pa.ProcurementRole(FakeErp({P1: th.part(on_hand=1)})).run(th.procurement_request(state, bare(state)))
    assert one.draft_hash != two.draft_hash and two.draft.lines[0].quantity == 5


def test_the_role_accepts_only_its_typed_request_and_needs_both_lookups():
    role = pa.ProcurementRole(FakeErp())
    for bad in (None, {}, th.workflow(), th.procurement_request().model_dump()):
        with pytest.raises(TypeError, match="ProcurementRequest"):
            role.run(bad)

    class OnlyStock:
        def find_spare_parts(self, arguments): ...

    for lookups in (None, object(), OnlyStock()):
        with pytest.raises(TypeError, match="two read-only ERP lookups"):
            pa.ProcurementRole(lookups)


# ---------------------------------------------------------------- 7. no write path


def test_the_role_only_ever_calls_the_two_read_only_lookups():
    class Recording(FakeErp):
        def __getattr__(self, name):  # any other attribute the role reached for would be recorded here
            self.calls.append(("OTHER", {"name": name}))
            raise AttributeError(name)

    lookups = Recording({P1: th.part(), P2: th.failure("find_spare_parts"), P3: th.stocked(P3)},
                        orders={P1: [th.order()]})
    state = answer(P1, P2, P3)
    pa.ProcurementRole(lookups).run(th.procurement_request(state, bare(state)))
    assert {name for name, _ in lookups.calls} == {"find_spare_parts", "get_open_purchase_orders"}
    assert all(set(arguments) <= {"part_number", "raised_within_days"} for _, arguments in lookups.calls)


def test_module_has_no_write_store_approval_or_network_code():
    tree = ast.parse(Path(pa.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported == {"__future__", "collections.abc", "typing", "capstone.agents.team_roles", "capstone.schemas.erp",
                        "capstone.schemas.state", "capstone.schemas.team", "capstone.tools.erp_lookups",
                        "capstone.tools.supplier_register"}  # M6.C6: the read-only supplier register (resource)
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not names & {"open", "write_text", "write_bytes", "sqlite3", "ActionStore", "record_decision", "request_review",
                        "log_minor_issue", "execute", "subprocess", "socket", "requests", "McpErpClient", "SafetyReviewer",
                        "ManualRagRole", "approve", "approved"}
    functions = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert not {name for name in functions if name.startswith(("create", "approve", "send", "store", "write", "pay"))}


def test_the_stand_in_matches_the_real_lookup_contract():
    lookups = FakeErp(orders={P1: [th.order()]})
    assert erp.parse_inventory_response(lookups.find_spare_parts({"part_number": P1})).ok
    assert erp.parse_purchase_order_response(lookups.get_open_purchase_orders({"part_number": P1})).ok
    assert erp.parse_inventory_response(lookups.find_spare_parts({"part_number": P4})).error.code.value == "NOT_FOUND"


# ---------------------------------------------------------------- 8. the supplier register (M6.C6, resource erp://suppliers)


def test_an_approved_supplier_keeps_its_line_and_the_register_is_read_once_per_draft():
    lookups = FakeErp({P1: th.part(), P3: th.part(P3)})
    state = answer(P1, P3)
    draft = pa.ProcurementRole(lookups).run(th.procurement_request(state, bare(state))).draft
    assert [line.part_number for line in draft.lines] == [P1, P3] and draft.notes == ()
    assert lookups.register_reads == 1


def test_a_probation_supplier_drops_the_line_with_a_policy_note():
    lookups = FakeErp({P1: th.part(supplier_id=th.PROBATION_SUPPLIER), P3: th.part(P3)})
    state = answer(P1, P3)
    draft = pa.ProcurementRole(lookups).run(th.procurement_request(state, bare(state))).draft
    assert [line.part_number for line in draft.lines] == [P3]
    assert notes(draft) == [("line_dropped", pa.SUPPLIER_NOT_APPROVED, P1)]
    assert "probation" in draft.notes[0].detail and draft.total_inr == draft.lines[0].line_total_inr


def test_a_supplier_missing_from_the_register_cannot_be_evaluated():
    draft = draft_for(FakeErp({P1: th.part(supplier_id="VPW-SUP-099"), P2: th.stocked()}))
    assert draft.lines == () and notes(draft) == [("cannot_evaluate", pa.SUPPLIER_NOT_LISTED, P1)]
    assert draft.record_kind is None and draft.total_inr == 0


@pytest.mark.parametrize("register", [None, RuntimeError("resource read failed"), "not a register", {"suppliers": []}])
def test_an_unavailable_register_never_counts_as_approved(register):
    draft = draft_for(FakeErp(register=register))
    assert draft.lines == () and notes(draft) == [("cannot_evaluate", pa.SUPPLIER_REGISTER_UNAVAILABLE, P1)]


def test_no_register_source_means_no_line_and_a_separate_source_is_preferred():
    class LookupsOnly:
        def __init__(self):
            self.inner = FakeErp()

        def find_spare_parts(self, arguments):
            return self.inner.find_spare_parts(arguments)

        def get_open_purchase_orders(self, arguments):
            return self.inner.get_open_purchase_orders(arguments)

    state = th.workflow()
    request = th.procurement_request(state)
    assert notes(pa.ProcurementRole(LookupsOnly()).run(request).draft) == [
        ("cannot_evaluate", pa.SUPPLIER_REGISTER_UNAVAILABLE, P1)]
    source = th.StaticRegister()
    lookups = FakeErp(register=None)
    draft = pa.ProcurementRole(lookups, source).run(request).draft
    assert [line.part_number for line in draft.lines] == [P1] and source.reads == 1 and lookups.register_reads == 0
    with pytest.raises(TypeError, match="supplier_register"):
        pa.ProcurementRole(FakeErp(), object())


def test_the_register_is_not_read_when_no_line_would_be_drafted():
    lookups = FakeErp({P2: th.stocked()})
    draft_for(lookups, state=answer(P2), pack=bare(answer(P2)))
    assert lookups.register_reads == 0
