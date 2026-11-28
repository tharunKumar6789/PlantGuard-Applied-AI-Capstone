"""Read-only inventory/ERP lookups for M6 (design: docs/m6_phase0_design.md §7; decisions M6-D14, M6-D25).

``get_open_purchase_orders`` is the one new business function of M6 P3. It reads the runtime copy of the seeded
``purchase_orders`` table and returns the orders for one part: every open order and, when ``raised_within_days`` is
given, every order raised within that many days up to and including the reference date. It never writes, never reads
another table and never changes a row. A table that cannot be read, or a row that does not fit the 13-field contract
(``schemas/erp.PurchaseOrderRow``), is a data error: the tool call fails with DATA_UNAVAILABLE and nothing is guessed.

``ERP_TOOL_TABLE`` joins that function to the existing, unchanged M2 ``find_spare_parts`` entry. ``erp_registry()``
builds the ordinary M2 ``ToolRegistry`` over this table, so local callers and the MCP server run the very same
``ToolRegistry.execute`` call: one validation path, one business function per tool, one error mapping.

``ErpLookups`` is the interface callers use; ``LocalErpLookups`` is the in-process implementation and
``capstone.mcp.client.McpErpClient`` the MCP one.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from capstone.schemas.erp import (
    ERP_MCP_TOOL_NAMES,
    FIND_SPARE_PARTS,
    GET_OPEN_PURCHASE_ORDERS,
    MAX_PURCHASE_ORDER_RESULTS,
    GetOpenPurchaseOrdersArgs,
    GetOpenPurchaseOrdersResult,
    InventoryLookupResponse,
    PurchaseOrderLookupResponse,
    PurchaseOrderRow,
)
from capstone.tools.registry import TOOLS, RegisteredTool, ToolDependencies, ToolRegistry, build_tool_table
from capstone.tools.repository import MockApiRepository, MockDataError
from capstone.tools.runner import ToolFunction

logger = logging.getLogger(__name__)

PURCHASE_ORDERS_TABLE = "purchase_orders"


def load_purchase_orders(directory: Path) -> tuple[PurchaseOrderRow, ...]:
    """Read ``<directory>/purchase_orders.json`` and return its rows as validated, read-only models.

    Raises ``MockDataError`` for the first problem found (missing or unreadable file, not a list, a row that does not
    fit the contract, a repeated ``po_id``). Never modifies the file.
    """
    path = Path(directory) / f"{PURCHASE_ORDERS_TABLE}.json"

    def problem(text: str, *, row: int | None = None, column: str | None = None) -> MockDataError:
        return MockDataError(PURCHASE_ORDERS_TABLE, path, text, row=row, column=column)

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise problem("file not found; run scripts/seed_runtime.py to create the runtime copy") from None
    except UnicodeDecodeError:
        raise problem("file is not valid UTF-8 text") from None
    except OSError as error:
        raise problem(f"cannot read file ({type(error).__name__})") from None
    except json.JSONDecodeError:
        raise problem("not valid JSON") from None
    if not isinstance(data, list):
        raise problem("expected a JSON list of rows")
    if not data:
        raise problem("the table has no rows")

    rows: list[PurchaseOrderRow] = []
    seen: dict[str, int] = {}
    for number, raw in enumerate(data, start=1):
        if not isinstance(raw, dict):
            raise problem("expected a JSON object", row=number)
        try:
            row = PurchaseOrderRow.model_validate(raw)
        except ValidationError as error:
            first = error.errors(include_input=False, include_url=False)[0]
            column = str(first["loc"][0]) if first["loc"] else None
            raise problem(first["msg"].removeprefix("Value error, "), row=number, column=column) from None
        if row.po_id in seen:
            raise problem(f"duplicate key (po_id={row.po_id!r}), first seen at row {seen[row.po_id]}", row=number)
        seen[row.po_id] = number
        rows.append(row)
    logger.debug("loaded %s: %d rows", PURCHASE_ORDERS_TABLE, len(rows))
    return tuple(rows)


def get_open_purchase_orders(
    args: GetOpenPurchaseOrdersArgs, repository: MockApiRepository, reference_date: date
) -> GetOpenPurchaseOrdersResult:
    """Orders for ``args.part_number``: open ones, plus those raised within ``args.raised_within_days`` days up to and
    including ``reference_date``. Sorted by ``raised_on`` then ``po_id``; at most ``MAX_PURCHASE_ORDER_RESULTS``."""
    rows = load_purchase_orders(repository.runtime_dir)
    window = args.raised_within_days

    def recent(row: PurchaseOrderRow) -> bool:
        return window is not None and 0 <= (reference_date - row.raised_on).days <= window

    matches = sorted(
        (row for row in rows if row.part_number == args.part_number and (row.is_open or recent(row))),
        key=lambda row: (row.raised_on, row.po_id),
    )
    shown = matches[:MAX_PURCHASE_ORDER_RESULTS]
    return GetOpenPurchaseOrdersResult(
        orders=tuple(shown), total_matches=len(matches), returned=len(shown), truncated=len(matches) > len(shown)
    )


def _with_repository_and_reference_date(function: Any, deps: ToolDependencies) -> ToolFunction:
    return partial(function, repository=deps.repository, reference_date=deps.reference_date)


# The inventory/ERP tools: the unchanged M2 entry for find_spare_parts and the new read-only lookup. Nothing else.
ERP_TOOL_TABLE: Mapping[str, RegisteredTool] = build_tool_table(
    [
        TOOLS[FIND_SPARE_PARTS.name],
        RegisteredTool(GET_OPEN_PURCHASE_ORDERS, get_open_purchase_orders, _with_repository_and_reference_date),
    ]
)
if tuple(ERP_TOOL_TABLE) != ERP_MCP_TOOL_NAMES:  # the table and the P2 allow-list are one list
    raise RuntimeError("the ERP tool table does not match the approved allow-list")


def erp_dependencies(runtime_dir: Path, reference_date: date) -> ToolDependencies:
    """Dependencies for the two read-only lookups: the seeded runtime tables and "today". No settings, no ``.env``.

    ``review_store_path`` is a required field of the shared M2 dependency record; neither ERP tool uses it and no file
    is created there.
    """
    runtime_dir = Path(runtime_dir)
    return ToolDependencies(
        repository=MockApiRepository(runtime_dir),
        reference_date=reference_date,
        review_store_path=runtime_dir / "unused_by_erp_lookups.jsonl",
    )


def erp_registry(dependencies: ToolDependencies) -> ToolRegistry:
    """The M2 ``ToolRegistry`` restricted to the two inventory/ERP lookups."""
    return ToolRegistry(dependencies, ERP_TOOL_TABLE)


class ErpLookups(Protocol):
    """What a caller needs from the inventory/ERP mocks. Every call returns a result envelope; a failed lookup is a
    ``ToolFailure`` value, never an exception and never an empty success."""

    def find_spare_parts(self, arguments: Mapping[str, Any]) -> InventoryLookupResponse: ...

    def get_open_purchase_orders(self, arguments: Mapping[str, Any]) -> PurchaseOrderLookupResponse: ...


@dataclass(frozen=True)
class LocalErpLookups:
    """The lookups run in this process through ``ToolRegistry.execute``."""

    registry: ToolRegistry

    def __post_init__(self) -> None:
        if self.registry.names() != ERP_MCP_TOOL_NAMES:
            raise ValueError("LocalErpLookups needs the ERP registry (erp_registry())")

    def find_spare_parts(self, arguments: Mapping[str, Any]) -> InventoryLookupResponse:
        return self.registry.execute(FIND_SPARE_PARTS.name, arguments)

    def get_open_purchase_orders(self, arguments: Mapping[str, Any]) -> PurchaseOrderLookupResponse:
        return self.registry.execute(GET_OPEN_PURCHASE_ORDERS.name, arguments)
