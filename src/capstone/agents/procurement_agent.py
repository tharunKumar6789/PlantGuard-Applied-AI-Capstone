"""PlantGuard M6 Procurement role: a deterministic purchase *draft* from verified lookups (design:
docs/m6_phase0_design.md §9; decisions M6-D9, D16, D17, D19, D20, D23).

The role proposes; it buys nothing. It has no write path at all: no purchase order, no requisition, no stored draft,
no approval, no message to a supplier. Creating a mock purchase record is a later phase and happens locally, only
after a human approval.

For one request (asset class, recommendation, cited evidence):

1. **Parts** are the part numbers written in the answered recommendation and in the text of the evidence it cites.
   Nothing else is considered; a part the evidence does not name is never added.
2. **Stock** — each part is verified through ``find_spare_parts`` first: exactly one inventory record, for the part
   asked, for the asset's own class, with a usable unit cost. A part that fails gets no purchase line.
3. **Need** — a line is needed only when ``on_hand <= reorder_point``; otherwise the part is listed as in stock.
4. **Existing orders** — only for a verified part that needs a line: ``get_open_purchase_orders(part_number,
   raised_within_days=30)``. Any open order, any order of the last 30 days, or an earlier M6 purchase of the part
   means no line (possible duplicate). The order table has no asset field: an order for the part counts for whichever
   machine it was raised.
5. **Supplier** — only for a line that would be drafted: the part's supplier must be listed with status ``approved``
   in the supplier register, read through the MCP resource ``erp://suppliers`` (policy ``spares-procurement`` §3.0:
   parts are bought "exclusively through" the approved supplier tiers; evaluator feedback M6.C6). A supplier on
   probation drops the line; a register that cannot be read, or a supplier it does not list, means no line ("cannot
   evaluate"), never an assumed approval.
6. **Quantity** = ``max(min_order_quantity, reorder_point + 1 - on_hand)``; line total = quantity x unit cost; one
   total for the whole draft; record kind and required authorisation follow from the total (contract).

Every value in a line is copied from the typed lookup result. A lookup that fails, times out, returns something
invalid, ambiguous, truncated or contradictory is recorded as a note and produces **no** line: it is never read as
"in stock" or "nothing on order", and no quantity, price, supplier or stock level is invented.

The lookups arrive through the ``ErpLookups`` interface: in production the P3 MCP client, in tests a stand-in.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from capstone.agents.team_roles import expect, part_numbers_in
from capstone.schemas.erp import (
    ErpIssueCode,
    InventoryFinding,
    PurchaseOrderFinding,
    SparePartItem,
    inventory_finding,
    purchase_order_finding,
)
from capstone.schemas.state import RecommendationStatus
from capstone.schemas.team import (
    MAX_DRAFT_PARTS,
    DraftNote,
    InStockPart,
    NoteKind,
    ProcurementDraft,
    ProcurementLine,
    ProcurementRequest,
    ProcurementResult,
    TeamRole,
    draft_hash,
    record_kind_for,
    required_authorisation_for,
)
from capstone.tools.erp_lookups import ErpLookups
from capstone.tools.supplier_register import APPROVED, SupplierRegister, SupplierRegisterSource

DUPLICATE_WINDOW_DAYS = 30  # design §9.5, policy §5.2
MAX_ASSESSED_PARTS = MAX_DRAFT_PARTS - 2  # leaves room in the draft's note list for the two notes that name no part

# note codes
EVIDENCE_UNRESOLVED = "evidence_unresolved"
TOO_MANY_PARTS = "too_many_parts"
OPEN_ORDER_LOOKUP_UNUSABLE = "open_order_lookup_unusable"
EXISTING_PURCHASE_ORDER = "existing_purchase_order"
EARLIER_M6_PURCHASE = "earlier_m6_purchase"
SUPPLIER_REGISTER_UNAVAILABLE = "supplier_register_unavailable"
SUPPLIER_NOT_LISTED = "supplier_not_listed"
SUPPLIER_NOT_APPROVED = "supplier_not_approved"


def purchase_quantity(on_hand: int, reorder_point: int, min_order_quantity: int) -> int | None:
    """The smallest order that brings stock on hand above the reorder point, raised to the supplier's minimum order
    quantity. None when no line is needed (stock is above the reorder point) or the inputs are unusable."""
    values = (on_hand, reorder_point, min_order_quantity)
    if any(isinstance(v, bool) or not isinstance(v, int) for v in values):
        return None
    if on_hand < 0 or reorder_point < 0 or min_order_quantity < 1 or on_hand > reorder_point:
        return None
    return max(min_order_quantity, reorder_point + 1 - on_hand)


def _line(part: SparePartItem, quantity: int) -> ProcurementLine:
    return ProcurementLine(
        part_number=part.part_number, description=part.description, quantity=quantity,
        unit_cost_inr=part.unit_cost_inr, line_total_inr=quantity * part.unit_cost_inr, supplier_id=part.supplier_id,
        supplier_tier=part.supplier_tier, lead_time_days=part.lead_time_days, on_hand=part.on_hand,
        reorder_point=part.reorder_point, min_order_quantity=part.min_order_quantity)


class ProcurementRole:
    """Asset class, recommendation and cited evidence in; a ``ProcurementDraft`` and its hash out."""

    name = TeamRole.PROCUREMENT

    def __init__(self, lookups: ErpLookups, suppliers: SupplierRegisterSource | None = None) -> None:
        """``suppliers`` is where the supplier register is read (the MCP client, or the local table). When it is not
        given and the lookups object serves the register itself (the MCP client does), that is used. Without any
        source no purchase line can be drafted: every line that would be needed becomes a "cannot evaluate" note."""
        if not all(callable(getattr(lookups, name, None)) for name in ("find_spare_parts", "get_open_purchase_orders")):
            raise TypeError("the Procurement role needs the two read-only ERP lookups")
        if suppliers is None and callable(getattr(lookups, "supplier_register", None)):
            suppliers = lookups
        if suppliers is not None and not callable(getattr(suppliers, "supplier_register", None)):
            raise TypeError("the supplier register source must offer supplier_register()")
        self._lookups, self._suppliers = lookups, suppliers

    # ---------------------------------------------------------------- lookups (failures are values)

    def _call(self, name: str, arguments: Mapping[str, Any]) -> Any:
        try:
            return getattr(self._lookups, name)(arguments)
        except Exception:  # a lookup must not raise; if one does, it is "no response", never a guess
            return None

    def _stock(self, part_number: str, asset_code: str) -> InventoryFinding:
        return inventory_finding(part_number, self._call("find_spare_parts", {"part_number": part_number}),
                                 asset_code=asset_code)

    def _orders(self, part_number: str) -> PurchaseOrderFinding:
        return purchase_order_finding(part_number, self._call(
            "get_open_purchase_orders", {"part_number": part_number, "raised_within_days": DUPLICATE_WINDOW_DAYS}))

    def _register(self) -> SupplierRegister | None:
        if self._suppliers is None:
            return None
        try:
            register = self._suppliers.supplier_register()
        except Exception:  # a failing source is "unavailable", never "approved"
            return None
        return register if isinstance(register, SupplierRegister) else None

    @staticmethod
    def _supplier_note(register: SupplierRegister | None, part: SparePartItem) -> DraftNote | None:
        """None when the part's supplier is approved; otherwise the note that replaces its line."""
        if register is None:
            return DraftNote(kind=NoteKind.CANNOT_EVALUATE, code=SUPPLIER_REGISTER_UNAVAILABLE,
                             part_number=part.part_number, detail="supplier register (erp://suppliers) unavailable")
        entry = register.entry(part.supplier_id)
        if entry is None:
            return DraftNote(kind=NoteKind.CANNOT_EVALUATE, code=SUPPLIER_NOT_LISTED, part_number=part.part_number,
                             detail=f"supplier {part.supplier_id} is not in the supplier register")
        if entry.status != APPROVED:
            return DraftNote(kind=NoteKind.LINE_DROPPED, code=SUPPLIER_NOT_APPROVED, part_number=part.part_number,
                             detail=f"supplier {part.supplier_id} status {entry.status}; policy section 3.0 allows "
                                    "approved suppliers only")
        return None

    # ---------------------------------------------------------------- the draft

    def run(self, request: ProcurementRequest) -> ProcurementResult:
        request = expect(request, ProcurementRequest)
        lines: list[ProcurementLine] = []
        in_stock: list[InStockPart] = []
        notes: list[DraftNote] = []

        answered = request.recommendation.status is RecommendationStatus.ANSWERED
        texts = [request.recommendation.text, *(item.text for item in request.evidence.items)] if answered else []
        parts = part_numbers_in(texts)
        if answered and request.evidence.unresolved_chunk_ids:
            notes.append(DraftNote(kind=NoteKind.CANNOT_EVALUATE, code=EVIDENCE_UNRESOLVED,
                                   detail=f"{len(request.evidence.unresolved_chunk_ids)} cited excerpt(s) could not be read"))
        if len(parts) > MAX_ASSESSED_PARTS:
            notes.append(DraftNote(kind=NoteKind.CANNOT_EVALUATE, code=TOO_MANY_PARTS,
                                   detail=f"{len(parts)} parts named; only the first {MAX_ASSESSED_PARTS} were assessed"))
            parts = parts[:MAX_ASSESSED_PARTS]
        earlier = set(request.earlier_purchase_part_numbers)
        register: SupplierRegister | None = None
        register_read = False

        for part_number in parts:
            stock = self._stock(part_number, request.asset_code.value)
            if not stock.verified:
                codes = [issue.code for issue in stock.issues]
                dropped = codes == [ErpIssueCode.ASSET_CLASS_MISMATCH]
                notes.append(DraftNote(
                    kind=NoteKind.LINE_DROPPED if dropped else NoteKind.CANNOT_EVALUATE, code=codes[0].value,
                    part_number=part_number, detail=", ".join(code.value for code in codes)))
                continue
            part = stock.part
            quantity = purchase_quantity(part.on_hand, part.reorder_point, part.min_order_quantity)
            if quantity is None:
                in_stock.append(InStockPart(part_number=part.part_number, description=part.description,
                                            on_hand=part.on_hand, reorder_point=part.reorder_point))
                continue
            orders = self._orders(part_number)
            if not orders.complete:
                notes.append(DraftNote(kind=NoteKind.CANNOT_EVALUATE, code=OPEN_ORDER_LOOKUP_UNUSABLE,
                                       part_number=part_number,
                                       detail=", ".join(issue.code.value for issue in orders.issues)))
            elif orders.orders:
                notes.append(DraftNote(kind=NoteKind.POSSIBLE_DUPLICATE, code=EXISTING_PURCHASE_ORDER,
                                       part_number=part_number, existing_orders=orders.orders,
                                       detail=f"{len(orders.orders)} order(s) open or raised in the last "
                                              f"{DUPLICATE_WINDOW_DAYS} days"))
            elif part_number in earlier:
                notes.append(DraftNote(kind=NoteKind.POSSIBLE_DUPLICATE, code=EARLIER_M6_PURCHASE,
                                       part_number=part_number))
            else:
                if not register_read:  # read once per draft, and only when a line would be drafted
                    register, register_read = self._register(), True
                supplier_note = self._supplier_note(register, part)
                if supplier_note is not None:
                    notes.append(supplier_note)
                else:
                    lines.append(_line(part, quantity))

        total = sum(line.line_total_inr for line in lines)
        draft = ProcurementDraft(
            run_id=request.run_id, record_id=request.record_id, asset_tag=request.asset_tag,
            asset_code=request.asset_code, recommendation_hash=request.recommendation_hash, lines=tuple(lines),
            in_stock=tuple(in_stock), notes=tuple(notes), total_inr=total,
            record_kind=record_kind_for(total) if lines else None,
            required_authorisation=required_authorisation_for(total) if lines else None, attempt=request.attempt)
        return ProcurementResult(run_id=request.run_id, record_id=request.record_id, attempt=request.attempt,
                                 draft=draft, draft_hash=draft_hash(draft))
