"""Shared builders for the M6 P4 role tests: a stand-in for the two ERP lookups and typed requests built on the M5
state builders. Offline; nothing here opens a file, a database or a process."""

import copy

import test_workflow_state as m5
from capstone.schemas import state as st
from capstone.schemas import team as tm
from capstone.tools.supplier_register import SupplierEntry, SupplierRegister

TAG, CLASS = "VPW-CONV-BELT-01", "CONV-BELT"
P1, P2, P3, P4 = "VPW-P-00101", "VPW-P-00102", "VPW-P-00103", "VPW-P-00104"
CHUNK, SLUG = "manual-conv-belt#s4-01", "manual-conv-belt"
ANSWER = f"Replace the drive bearing {P1} and check the idler set {P2} [{CHUNK}]."
EXCERPT = f"Drive pulley bearing: part {P1}. Idler set: part {P2}. Re-tension after replacement."


def part(number=P1, **overrides) -> dict:
    """One inventory record as find_spare_parts returns it: below its reorder point by default."""
    item = {"part_number": number, "description": "Drive bearing", "asset_code": CLASS, "on_hand": 2,
            "reorder_point": 5, "at_or_below_reorder_point": True, "unit_cost_inr": 9500, "lead_time_days": 10,
            "supplier_tier": "T1", "criticality": "B", "supplier_id": "VPW-SUP-003", "min_order_quantity": 2}
    item.update(overrides)
    if "at_or_below_reorder_point" not in overrides and isinstance(item["on_hand"], int) and isinstance(
            item["reorder_point"], int):
        item["at_or_below_reorder_point"] = item["on_hand"] <= item["reorder_point"]
    return item


def stocked(number=P2, **overrides) -> dict:
    return part(number, **{"description": "Idler set", "on_hand": 9, "reorder_point": 4, "unit_cost_inr": 1200,
                           **overrides})


def order(number=P1, **overrides) -> dict:
    row = {"po_id": "VPW-PO-00900", "part_number": number, "supplier_id": "VPW-SUP-003", "quantity": 10,
           "unit_cost_inr": 9500, "total_inr": 95000, "raised_on": "2026-07-20", "expected_delivery_on": "2026-08-25",
           "received_on": None, "status": "in_transit", "raised_by": "auto_reorder", "approval_tier": "auto",
           "approved_by": "system"}
    row.update(overrides)
    return row


# The supplier register the stand-in serves (M6.C6): the fakes' supplier is approved; one supplier is on probation.
APPROVED_SUPPLIER, PROBATION_SUPPLIER = "VPW-SUP-003", "VPW-SUP-012"
REGISTER = SupplierRegister(suppliers=(
    SupplierEntry(supplier_id=APPROVED_SUPPLIER, tier="T1", status="approved", on_time_delivery_pct=93),
    SupplierEntry(supplier_id=PROBATION_SUPPLIER, tier="T3", status="probation", on_time_delivery_pct=80)))


class StaticRegister:
    """A supplier register source that returns ``register`` (or raises it, if it is an exception)."""

    def __init__(self, register=REGISTER):
        self.register, self.reads = register, 0

    def supplier_register(self):
        self.reads += 1
        if isinstance(self.register, Exception):
            raise self.register
        return self.register


def failure(tool, code="DATA_UNAVAILABLE") -> dict:
    return {"ok": False, "tool": tool, "error": {"code": code, "message": "The lookup failed.", "field": None}}


class FakeErp:
    """Stand-in for the two read-only lookups. ``parts`` maps a part number to its inventory record (or to a raw
    reply: a failure envelope, None, text, an exception to raise); ``orders`` maps a part number to its order rows
    (or to a raw reply). A part that is not listed does not exist. Every call is recorded."""

    def __init__(self, parts=None, orders=None, register=REGISTER):
        self.parts = {P1: part(), P2: stocked()} if parts is None else dict(parts)
        self.orders = dict(orders or {})
        self.register, self.register_reads = register, 0
        self.calls: list[tuple[str, dict]] = []

    def supplier_register(self):
        """The read-only supplier register, as the MCP client serves it (resource erp://suppliers)."""
        self.register_reads += 1  # counted apart from ``calls``, which records the two lookups only
        return self._reply(self.register)

    @staticmethod
    def _reply(value):
        if isinstance(value, Exception):
            raise value
        return copy.deepcopy(value)

    def find_spare_parts(self, arguments):
        self.calls.append(("find_spare_parts", dict(arguments)))
        number = arguments.get("part_number")
        if number not in self.parts:
            return failure("find_spare_parts", "NOT_FOUND")
        value = self.parts[number]
        if isinstance(value, dict) and "part_number" in value:
            value = [value]
        if isinstance(value, list):
            return {"ok": True, "tool": "find_spare_parts", "result": {
                "parts": copy.deepcopy(value), "total_matches": len(value), "returned": len(value), "truncated": False}}
        return self._reply(value)

    def get_open_purchase_orders(self, arguments):
        self.calls.append(("get_open_purchase_orders", dict(arguments)))
        value = self.orders.get(arguments.get("part_number"), [])
        if isinstance(value, list):
            return {"ok": True, "tool": "get_open_purchase_orders", "result": {
                "orders": copy.deepcopy(value), "total_matches": len(value), "returned": len(value), "truncated": False}}
        return self._reply(value)

    def called(self, tool) -> list[dict]:
        return [arguments for name, arguments in self.calls if name == tool]


def recommendation(text=ANSWER, **overrides) -> dict:
    return m5.recommendation(text=text, citations=[{"chunk_id": CHUNK, "doc_slug": SLUG, "source": "section 4"}], **overrides)


def workflow(rec=None, route="auto_log", reasons=("minor_c_asset",), approval="not_required", criticality="C") -> dict:
    """A routed M5 state for the conveyor, with the given recommendation."""
    return m5.routed(route, list(reasons), approval, criticality, rec or recommendation())


def flagged_workflow() -> dict:
    """A routed state whose record has an impossible reading (an M1 quality flag)."""
    record = m5.raw_record(readings={"vibration_mm_s": -4.0, "temp_c": 40.0, "pressure_bar": None, "current_a": 9.0})
    state = m5.with_context("C", record)
    rec = recommendation()
    state.update(question="VPW-CONV-BELT-01: belt tracking off. Causes and corrective actions?", recommendation=rec,
                 recommendation_hash=st.recommendation_hash(rec), route="human_approval", risk_reasons=["data_quality"],
                 approval_status="pending")
    return state


def evidence(state, text=EXCERPT, asset_code=CLASS, unresolved=()) -> dict:
    cited = (state.get("recommendation") or {}).get("citations", [])
    return {"items": [{"chunk_id": c["chunk_id"], "doc_slug": c["doc_slug"], "asset_code": asset_code, "text": text}
                      for c in cited if c["chunk_id"] not in unresolved],
            "unresolved_chunk_ids": list(unresolved)}


def procurement_request(state=None, pack=None, attempt=1, earlier=()) -> tm.ProcurementRequest:
    state = state or workflow()
    return tm.ProcurementRequest(
        run_id=state["run_id"], record_id=state["record_id"], attempt=attempt, asset_tag=state["asset"]["asset_tag"],
        asset_code=state["asset"]["asset_code"], recommendation=state["recommendation"],
        recommendation_hash=state["recommendation_hash"], evidence=pack if pack is not None else evidence(state),
        earlier_purchase_part_numbers=list(earlier))


def review_request(state, draft, pack=None, attempt=1, revision_count=None, handoff_count=4, **overrides) -> tm.ReviewRequest:
    fields = dict(run_id=state["run_id"], record_id=state["record_id"], attempt=attempt, workflow=state,
                  evidence=pack if pack is not None else evidence(state), draft=draft,
                  draft_hash=tm.draft_hash(draft) if draft is not None else None,
                  revision_count=attempt - 1 if revision_count is None else revision_count, handoff_count=handoff_count)
    fields.update(overrides)
    return tm.ReviewRequest(**fields)


def changed(draft: tm.ProcurementDraft, **overrides) -> tm.ProcurementDraft:
    """A copy of a draft with fields replaced and re-validated (for building drafts a correct role would not produce)."""
    data = draft.model_dump(mode="json")
    data.update(overrides)
    return tm.ProcurementDraft.model_validate(data)


def changed_line(draft: tm.ProcurementDraft, index=0, **overrides) -> tm.ProcurementDraft:
    data = draft.model_dump(mode="json")
    data["lines"][index].update(overrides)
    line = data["lines"][index]
    if "line_total_inr" not in overrides:
        line["line_total_inr"] = line["quantity"] * line["unit_cost_inr"]
    total = sum(item["line_total_inr"] for item in data["lines"])
    data.update(total_inr=total, record_kind=tm.record_kind_for(total).value,
                required_authorisation=tm.required_authorisation_for(total).value)
    return tm.ProcurementDraft.model_validate(data)
