"""PlantGuard supplier register: read-only reference data served as the MCP resource ``erp://suppliers``.

Evaluator feedback M6.C6 (2026-12-08): the MCP server exposed tools only, so the agents could not read inventory
reference data as read-only context. The supplier register is that context. The spares procurement policy
(``spares-procurement`` §3.0) says every spare part "shall be acquired exclusively through" the approved supplier
tiers; the mock ``suppliers`` table records each supplier's tier and status (``approved`` or ``probation``). The
Procurement role reads the register through MCP and drafts a purchase line only for a supplier whose status is
``approved`` (``capstone.agents.procurement_agent``).

The register is a projection of the seeded ``suppliers`` table: identifier, tier, status and on-time delivery. It
holds no names of people, no prices and nothing writable. A table that is missing, unreadable or invalid gives no
register at all (never an empty or partial one), so a caller can never mistake "unknown" for "approved".
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SUPPLIER_REGISTER_URI = "erp://suppliers"
SUPPLIER_REGISTER_NAME = "supplier_register"
SUPPLIER_REGISTER_MIME = "application/json"
SUPPLIER_REGISTER_DESCRIPTION = (
    "Read-only supplier register (spares procurement policy section 3.0): supplier ID, tier, status and on-time "
    "delivery percentage. Only suppliers with status 'approved' may receive a purchase line.")
SUPPLIERS_TABLE = "suppliers.json"
APPROVED = "approved"
MAX_SUPPLIERS = 500


class SupplierEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    supplier_id: str = Field(pattern=r"^VPW-SUP-[0-9]{3}$")
    tier: Literal["T1", "T2", "T3"]
    status: Literal["approved", "probation"]
    on_time_delivery_pct: int = Field(ge=0, le=100)


class SupplierRegister(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["mock_api/suppliers"] = "mock_api/suppliers"
    suppliers: tuple[SupplierEntry, ...] = Field(min_length=1, max_length=MAX_SUPPLIERS)

    def entry(self, supplier_id: str) -> SupplierEntry | None:
        return next((s for s in self.suppliers if s.supplier_id == supplier_id), None)

    def to_json(self) -> str:
        return self.model_dump_json()


class SupplierRegisterError(Exception):
    """The register could not be built or read. The message names the reason, never file contents."""


def load_supplier_register(runtime_dir: Path) -> SupplierRegister:
    """The register from the seeded ``suppliers`` table. Raises ``SupplierRegisterError`` when it is unusable."""
    path = Path(runtime_dir) / SUPPLIERS_TABLE
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SupplierRegisterError(f"supplier table unreadable ({type(error).__name__})") from None
    if not isinstance(rows, list):
        raise SupplierRegisterError("supplier table is not a list")
    try:
        entries = tuple(SupplierEntry(supplier_id=r["supplier_id"], tier=r["tier"], status=r["status"],
                                      on_time_delivery_pct=r["on_time_delivery_pct"]) for r in rows)
        register = SupplierRegister(suppliers=entries)
    except (KeyError, TypeError, ValidationError) as error:
        raise SupplierRegisterError(f"supplier table invalid ({type(error).__name__})") from None
    if len({s.supplier_id for s in register.suppliers}) != len(register.suppliers):
        raise SupplierRegisterError("supplier table has duplicate supplier IDs")
    return register


def parse_supplier_register(text: str) -> SupplierRegister:
    """A register received as resource text. Raises ``SupplierRegisterError`` for anything that is not one."""
    try:
        return SupplierRegister.model_validate_json(text)
    except ValidationError:
        raise SupplierRegisterError("resource content is not a supplier register") from None


class SupplierRegisterSource(Protocol):
    """Where the Procurement role reads the register: the MCP client (production) or the local table."""

    def supplier_register(self) -> SupplierRegister | None: ...


@dataclass(frozen=True)
class LocalSupplierRegister:
    """The register read in process from the seeded runtime folder (``--lookups local``)."""

    runtime_dir: Path

    def supplier_register(self) -> SupplierRegister | None:
        try:
            return load_supplier_register(self.runtime_dir)
        except SupplierRegisterError:
            return None
