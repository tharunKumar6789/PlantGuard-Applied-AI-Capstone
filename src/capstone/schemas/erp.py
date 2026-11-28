"""PlantGuard M6 inventory/ERP contracts: typed lookup inputs, outputs and data findings (design:
docs/m6_phase0_design.md §7, §9.4, §9.5; decisions M6-D14, M6-D23, M6-D25).

Contracts only. This module reads no table, opens no file, starts no process and holds no purchasing rule; the lookup
``get_open_purchase_orders`` itself, its registration and the MCP server and client are later phases.

Four parts:

1. **Inventory lookup** — the existing M2 contract (``FindSparePartsArgs`` → ``FindSparePartsResult``), re-exported
   unchanged so that there is one definition of it.
2. **ERP rows** — ``PurchaseOrderRow`` has exactly the 13 fields of the seeded ``purchase_orders`` table and
   ``SupplierRow`` exactly the 7 fields of ``suppliers``, with the types, value sets and nulls found in every seeded
   row. ``purchase_orders`` has no asset field: an order is tied to a part only.
3. **Purchase-order lookup** — ``GetOpenPurchaseOrdersArgs`` (``part_number``, optional ``raised_within_days``) →
   ``GetOpenPurchaseOrdersResult`` (the rows, unchanged, plus the counts the M2 lookups already use). Responses use
   the existing ``ToolSuccess`` / ``ToolFailure`` envelope.
4. **Findings** — what a caller may conclude from one lookup response: one verified record, or a list of explicit
   issues (missing, ambiguous or contradictory data). A failed or unreadable lookup is never read as "in stock" or
   "nothing on order", and nothing is defaulted.

Row and tool models follow the M2 conventions (``tools/repository.py``, ``schemas/tools.py``): strict types, unknown
fields refused, frozen, nullable columns present-but-null.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError, model_validator

from capstone.schemas.intake import AssetCode
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.schemas.tools import (
    FIND_SPARE_PARTS,
    FindSparePartsArgs,
    FindSparePartsResult,
    SparePartItem,
    ToolSchema,
)
from capstone.tools.repository import IsoDate, NonNegativeInt, PartNumber, SupplierId, SupplierTier, Text

__all__ = [
    "ERP_MCP_TOOLS", "ERP_MCP_TOOL_NAMES", "FIND_SPARE_PARTS", "GET_OPEN_PURCHASE_ORDERS", "ErpContractError",
    "ErpIssue", "ErpIssueCode", "FindSparePartsArgs", "FindSparePartsResult", "GetOpenPurchaseOrdersArgs",
    "GetOpenPurchaseOrdersResult", "InventoryFinding", "InventoryLookupResponse", "PurchaseOrderFinding",
    "PurchaseOrderLookupResponse", "PurchaseOrderRow", "SparePartItem", "SupplierRow", "inventory_finding",
    "parse_inventory_response", "parse_purchase_order_response", "purchase_order_finding",
]

# ---------------------------------------------------------------------------------------- value sets and identifiers

PURCHASE_ORDER_ID_PATTERN = r"^VPW-PO-\d{5}$"
PurchaseOrderId = Annotated[str, StringConstraints(pattern=PURCHASE_ORDER_ID_PATTERN)]

# The five statuses and three tiers present in the seeded table (design §7). Anything else is a data error.
PurchaseOrderStatus = Literal["pending_approval", "approved", "in_transit", "received", "cancelled"]
ApprovalTier = Literal["auto", "maintenance_manager", "plant_head"]
SupplierStatus = Literal["approved", "probation"]

# "Open": not received and not cancelled (design §7, §9.5).
OPEN_PURCHASE_ORDER_STATUSES: frozenset[str] = frozenset({"pending_approval", "approved", "in_transit"})
# Statuses that say an approval happened, so the row must name who approved.
_APPROVED_STATUSES: frozenset[str] = frozenset({"approved", "in_transit", "received"})

MIN_RAISED_WITHIN_DAYS = 1
MAX_RAISED_WITHIN_DAYS = 365
# The seeded table holds at most 3 orders for one part; the cap only gives ``truncated`` a meaning.
MAX_PURCHASE_ORDER_RESULTS = 50
MAX_ISSUE_DETAIL_CHARS = 300


class ErpContractError(ValueError):
    """A lookup response is not a well-formed result envelope for the expected tool."""


class _Row(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


# ---------------------------------------------------------------------------------------- rows


class PurchaseOrderRow(_Row):
    """purchase_orders: one order for one part. Key: po_id. Exactly the 13 fields of the table; no asset field."""

    po_id: PurchaseOrderId = Field(description="Purchase order ID, e.g. VPW-PO-00042.")
    part_number: PartNumber = Field(description="The part that was ordered, e.g. VPW-P-00123.")
    supplier_id: SupplierId = Field(description="The supplier the order was placed with, e.g. VPW-SUP-008.")
    quantity: int = Field(ge=1, description="Units ordered.")
    unit_cost_inr: NonNegativeInt = Field(description="Cost of one unit in rupees (INR).")
    total_inr: NonNegativeInt = Field(description="Order value in rupees (INR): quantity x unit_cost_inr.")
    raised_on: IsoDate = Field(description="Day the order was raised, YYYY-MM-DD.")
    expected_delivery_on: IsoDate = Field(description="Day delivery is expected, YYYY-MM-DD.")
    received_on: IsoDate | None = Field(description="Day the order was received; null unless status is received.")
    status: PurchaseOrderStatus = Field(
        description="pending_approval, approved or in_transit (open orders), received, or cancelled."
    )
    raised_by: Text = Field(description="Who raised the order, e.g. planner or auto_reorder.")
    approval_tier: ApprovalTier = Field(
        description="Sign-off level the order value needs: auto, maintenance_manager or plant_head."
    )
    approved_by: Text | None = Field(description="Who approved the order; null while it awaits approval.")

    @model_validator(mode="after")
    def _consistent(self) -> PurchaseOrderRow:
        if self.total_inr != self.quantity * self.unit_cost_inr:
            raise ValueError("total_inr must equal quantity x unit_cost_inr")
        if (self.received_on is not None) != (self.status == "received"):
            raise ValueError("received_on is set exactly when status is received")
        if self.expected_delivery_on < self.raised_on:
            raise ValueError("expected_delivery_on cannot be before raised_on")
        if self.received_on is not None and self.received_on < self.raised_on:
            raise ValueError("received_on cannot be before raised_on")
        if self.status in _APPROVED_STATUSES and self.approved_by is None:
            raise ValueError(f"a {self.status} order needs approved_by")
        if self.status == "pending_approval" and self.approved_by is not None:
            raise ValueError("an order awaiting approval cannot have approved_by")
        return self

    @property
    def is_open(self) -> bool:
        """True for an order that is neither received nor cancelled."""
        return self.status in OPEN_PURCHASE_ORDER_STATUSES


class SupplierRow(_Row):
    """suppliers: one supplier. Key: supplier_id. Exactly the 7 fields of the table.

    A row contract only: the accepted design has no supplier lookup tool. A part's supplier terms (supplier ID, tier,
    lead time, minimum order quantity) reach callers through ``find_spare_parts``.
    """

    supplier_id: SupplierId
    supplier_name: Text
    tier: SupplierTier
    city: Text
    payment_terms_days: NonNegativeInt
    on_time_delivery_pct: int = Field(ge=0, le=100)
    status: SupplierStatus


# ---------------------------------------------------------------------------------------- get_open_purchase_orders


class _ToolModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class GetOpenPurchaseOrdersArgs(_ToolModel):
    """Arguments for get_open_purchase_orders. Give the exact part number; raised_within_days widens the search to
    orders of any status raised recently."""

    part_number: PartNumber = Field(description="Exact part number, e.g. VPW-P-00123.")
    raised_within_days: int | None = Field(
        default=None,
        ge=MIN_RAISED_WITHIN_DAYS,
        le=MAX_RAISED_WITHIN_DAYS,
        description=(
            f"Optional, {MIN_RAISED_WITHIN_DAYS} to {MAX_RAISED_WITHIN_DAYS}. When given, orders for the part raised "
            "within this many days up to and including today are also returned, whatever their status (received and "
            "cancelled included). When omitted, only open orders are returned."
        ),
    )


class GetOpenPurchaseOrdersResult(_ToolModel):
    """Purchase orders for one part: every open order, plus recent orders when raised_within_days was given."""

    # strict=False only lets a JSON list become this tuple; each order is still validated strictly.
    orders: tuple[PurchaseOrderRow, ...] = Field(
        strict=False,
        description="Matching orders, oldest first (by raised_on, then po_id). Empty when nothing matched.",
    )
    total_matches: NonNegativeInt = Field(description="How many orders matched, before any limit was applied.")
    returned: int = Field(ge=0, le=MAX_PURCHASE_ORDER_RESULTS, description="How many orders are in orders.")
    truncated: bool = Field(description="True when more orders matched than were returned.")

    @model_validator(mode="after")
    def _consistent(self) -> GetOpenPurchaseOrdersResult:
        if self.returned != len(self.orders):
            raise ValueError("returned must equal the number of orders")
        if self.total_matches < self.returned:
            raise ValueError("total_matches cannot be less than returned")
        if self.truncated != (self.total_matches > self.returned):
            raise ValueError("truncated must be true exactly when total_matches is more than returned")
        ids = [order.po_id for order in self.orders]
        if len(ids) != len(set(ids)):
            raise ValueError("each order may appear only once")
        if len({order.part_number for order in self.orders}) > 1:
            raise ValueError("every order must be for the same part")
        keys = [(order.raised_on, order.po_id) for order in self.orders]
        if keys != sorted(keys):
            raise ValueError("orders must be sorted by raised_on, then po_id")
        return self


GET_OPEN_PURCHASE_ORDERS = ToolSchema(
    name="get_open_purchase_orders",
    description=(
        "List purchase orders that already exist for one spare part, by exact part number: every order that is "
        "awaiting approval, approved or in transit and, when raised_within_days is given, every order raised within "
        "that many days whatever its status. Use before proposing to buy a part, to see whether it is already on "
        "order. Orders are recorded per part, not per machine. This is a read-only lookup; it does not raise, "
        "approve, change or cancel an order. Do not use for stock levels (use find_spare_parts), sensor readings, "
        "downtime costs or technician availability."
    ),
    arguments=GetOpenPurchaseOrdersArgs,
    result=GetOpenPurchaseOrdersResult,
)

# The inventory/ERP tools the design allows over MCP (design §7 allow-list). Both are read-only.
ERP_MCP_TOOLS: tuple[ToolSchema, ...] = (FIND_SPARE_PARTS, GET_OPEN_PURCHASE_ORDERS)
ERP_MCP_TOOL_NAMES: tuple[str, ...] = tuple(tool.name for tool in ERP_MCP_TOOLS)

# ---------------------------------------------------------------------------------------- response envelopes

InventoryLookupResponse = ToolSuccess[FindSparePartsResult] | ToolFailure
PurchaseOrderLookupResponse = ToolSuccess[GetOpenPurchaseOrdersResult] | ToolFailure

_INVENTORY_RESPONSE: TypeAdapter[Any] = TypeAdapter(InventoryLookupResponse)
_PURCHASE_ORDER_RESPONSE: TypeAdapter[Any] = TypeAdapter(PurchaseOrderLookupResponse)


def _parse(adapter: TypeAdapter[Any], tool: ToolSchema, payload: Any) -> Any:
    if isinstance(payload, (ToolSuccess, ToolFailure)):
        payload = payload.model_dump(mode="json")
    if not isinstance(payload, Mapping):
        raise ErpContractError(f"{tool.name}: the response must be a JSON object")
    try:
        response = adapter.validate_python(dict(payload))
    except ValidationError as error:
        fields = sorted({".".join(str(part) for part in item["loc"][1:]) or "response" for item in error.errors()})
        raise ErpContractError(f"{tool.name}: the response is not a valid result envelope (fields: {fields})") from None
    if response.tool != tool.name:
        raise ErpContractError(f"{tool.name}: the response is for another tool ({response.tool})")
    return response


def parse_inventory_response(payload: Any) -> InventoryLookupResponse:
    """Validate a ``find_spare_parts`` response (a JSON object or an envelope). Raises ``ErpContractError``."""
    return _parse(_INVENTORY_RESPONSE, FIND_SPARE_PARTS, payload)


def parse_purchase_order_response(payload: Any) -> PurchaseOrderLookupResponse:
    """Validate a ``get_open_purchase_orders`` response (a JSON object or an envelope). Raises ``ErpContractError``."""
    return _parse(_PURCHASE_ORDER_RESPONSE, GET_OPEN_PURCHASE_ORDERS, payload)


# ---------------------------------------------------------------------------------------- findings


class ErpIssueCode(StrEnum):
    """Why a lookup result cannot be used as it stands (design §9.4, §9.5). Each one means: no value is assumed."""

    NO_RESPONSE = "no_response"  # timeout or dead server: nothing came back
    INVALID_RESPONSE = "invalid_response"  # not a valid result envelope for the tool (includes contradictory rows)
    LOOKUP_FAILED = "lookup_failed"  # a ToolFailure other than NOT_FOUND
    PART_NOT_FOUND = "part_not_found"  # missing: no inventory record for the part number
    PART_AMBIGUOUS = "part_ambiguous"  # more than one inventory record, or a truncated result
    PART_MISMATCH = "part_mismatch"  # the record or order returned is for another part number
    ASSET_CLASS_MISMATCH = "asset_class_mismatch"  # the part belongs to another machine class
    UNIT_COST_ZERO = "unit_cost_zero"  # a total cannot be computed from a zero unit cost
    RESULT_TRUNCATED = "result_truncated"  # not every matching order was returned


class _Finding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ErpIssue(_Finding):
    code: ErpIssueCode
    detail: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_ISSUE_DETAIL_CHARS)
    ] | None = None


class InventoryFinding(_Finding):
    """One part's stock lookup: exactly one verified inventory record, or the reasons there is none."""

    part_number: PartNumber
    part: SparePartItem | None = None
    issues: tuple[ErpIssue, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> InventoryFinding:
        if (self.part is None) == (not self.issues):
            raise ValueError("an inventory finding has either one verified part or at least one issue")
        if self.part is not None and self.part.part_number != self.part_number:
            raise ValueError("the verified part must be the part that was looked up")
        return self

    @property
    def verified(self) -> bool:
        return self.part is not None


class PurchaseOrderFinding(_Finding):
    """One part's purchase-order lookup: the complete list of matching orders, or the reasons it is not known."""

    part_number: PartNumber
    complete: bool
    orders: tuple[PurchaseOrderRow, ...] = ()
    issues: tuple[ErpIssue, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> PurchaseOrderFinding:
        if self.complete == bool(self.issues):
            raise ValueError("a purchase-order finding is complete exactly when it has no issue")
        if not self.complete and self.orders:
            raise ValueError("an incomplete purchase-order finding carries no orders")
        if any(order.part_number != self.part_number for order in self.orders):
            raise ValueError("every order must be for the part that was looked up")
        return self


def _issue(code: ErpIssueCode, detail: str | None = None) -> ErpIssue:
    return ErpIssue(code=code, detail=detail[:MAX_ISSUE_DETAIL_CHARS] if detail else None)


def _failure_issue(failure: ToolFailure, *, not_found: ErpIssueCode | None) -> ErpIssue:
    if not_found is not None and failure.error.code is ToolErrorCode.NOT_FOUND:
        return _issue(not_found)
    return _issue(ErpIssueCode.LOOKUP_FAILED, failure.error.code.value)


def inventory_finding(part_number: str, response: Any, *, asset_code: AssetCode | str | None = None) -> InventoryFinding:
    """Classify a ``find_spare_parts`` response for one exact part number.

    ``response`` is the envelope, its JSON object, or ``None`` when nothing came back. ``asset_code`` is the class of
    the run's verified asset; when given, a part of another class is an issue. Never raises for bad lookup data: the
    finding says what is wrong. (An ill-formed ``part_number`` argument is a caller error and does raise.)
    """
    def unusable(*issues: ErpIssue) -> InventoryFinding:
        return InventoryFinding(part_number=part_number, issues=issues)

    if response is None:
        return unusable(_issue(ErpIssueCode.NO_RESPONSE))
    try:
        parsed = parse_inventory_response(response)
    except ErpContractError as error:
        return unusable(_issue(ErpIssueCode.INVALID_RESPONSE, str(error)))
    if isinstance(parsed, ToolFailure):
        return unusable(_failure_issue(parsed, not_found=ErpIssueCode.PART_NOT_FOUND))
    result = parsed.result
    if result.total_matches == 0:
        return unusable(_issue(ErpIssueCode.PART_NOT_FOUND))
    if result.total_matches != 1 or result.truncated:
        return unusable(_issue(ErpIssueCode.PART_AMBIGUOUS, f"{result.total_matches} records matched"))
    part = result.parts[0]
    issues: list[ErpIssue] = []
    if part.part_number != part_number:
        issues.append(_issue(ErpIssueCode.PART_MISMATCH, f"the lookup returned {part.part_number}"))
    if asset_code is not None and part.asset_code.value != str(getattr(asset_code, "value", asset_code)):
        issues.append(_issue(ErpIssueCode.ASSET_CLASS_MISMATCH, f"the part is for {part.asset_code.value}"))
    if part.unit_cost_inr == 0:
        issues.append(_issue(ErpIssueCode.UNIT_COST_ZERO))
    if issues:
        return unusable(*issues)
    return InventoryFinding(part_number=part_number, part=part)


def purchase_order_finding(part_number: str, response: Any) -> PurchaseOrderFinding:
    """Classify a ``get_open_purchase_orders`` response for one exact part number.

    An empty, complete finding means "the lookup succeeded and returned no order". A failed, missing, unreadable or
    truncated response is incomplete: it must never be read as "nothing on order".
    """
    def incomplete(*issues: ErpIssue) -> PurchaseOrderFinding:
        return PurchaseOrderFinding(part_number=part_number, complete=False, issues=issues)

    if response is None:
        return incomplete(_issue(ErpIssueCode.NO_RESPONSE))
    try:
        parsed = parse_purchase_order_response(response)
    except ErpContractError as error:
        return incomplete(_issue(ErpIssueCode.INVALID_RESPONSE, str(error)))
    if isinstance(parsed, ToolFailure):
        return incomplete(_failure_issue(parsed, not_found=None))
    result = parsed.result
    if result.truncated:
        return incomplete(_issue(ErpIssueCode.RESULT_TRUNCATED, f"{result.returned} of {result.total_matches} orders"))
    others = sorted({order.part_number for order in result.orders if order.part_number != part_number})
    if others:
        return incomplete(_issue(ErpIssueCode.PART_MISMATCH, f"the lookup returned orders for {', '.join(others)}"))
    return PurchaseOrderFinding(part_number=part_number, complete=True, orders=result.orders)
