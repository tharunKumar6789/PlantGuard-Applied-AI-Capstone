"""Shared builders for the M6 P3 tests: temporary runtime copies of the three inventory/ERP tables.

Nothing here touches the project's runtime/ folder: every folder is created under a pytest temporary directory from
the read-only seed tables in data/plantguard/mock_api.
"""

import hashlib
import json
import shutil
from datetime import date
from pathlib import Path

from capstone.tools import repository as repo
from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry
from capstone.tools.supplier_register import SUPPLIERS_TABLE, LocalSupplierRegister

SEED = Path(__file__).resolve().parents[2] / "data" / "plantguard" / "mock_api"
ERP_TABLES = ("inventory", "part_suppliers", "purchase_orders")
REFERENCE_DATE = date(2026, 8, 1)
PART, OTHER_PART, UNKNOWN_PART = "VPW-P-00008", "VPW-P-00009", "VPW-P-99999"


def seeded(table) -> list[dict]:
    return json.loads((SEED / f"{table}.json").read_text(encoding="utf-8"))


def write_table(folder: Path, table: str, rows) -> None:
    (folder / f"{table}.json").write_text(json.dumps(rows), encoding="utf-8")


def make_runtime(folder: Path, **tables) -> Path:
    """A runtime folder with the three ERP tables and the supplier table behind the ``erp://suppliers`` register (M6.C6):
    seed copies unless ``tables`` gives rows (or None to omit one)."""
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    for table in ERP_TABLES:
        if table not in tables:
            shutil.copyfile(SEED / f"{table}.json", folder / f"{table}.json")
        elif tables[table] is not None:
            write_table(folder, table, tables[table])
    if "suppliers" not in tables:
        shutil.copyfile(SEED / SUPPLIERS_TABLE, folder / SUPPLIERS_TABLE)
    elif tables["suppliers"] is not None:
        write_table(folder, "suppliers", tables["suppliers"])
    return folder


def local_lookups(folder: Path, reference_date: date = REFERENCE_DATE) -> LocalErpLookups:
    return LocalErpLookups(erp_registry(erp_dependencies(folder, reference_date)))


def local_register(folder: Path) -> LocalSupplierRegister:
    """The supplier register read in process from ``folder``, as ``--lookups local`` does."""
    return LocalSupplierRegister(folder)


def order(**overrides) -> dict:
    row = {"po_id": "VPW-PO-00000", "part_number": PART, "supplier_id": "VPW-SUP-003", "quantity": 10,
           "unit_cost_inr": 9500, "total_inr": 95000, "raised_on": "2026-07-20", "expected_delivery_on": "2026-08-25",
           "received_on": None, "status": "in_transit", "raised_by": "auto_reorder", "approval_tier": "auto",
           "approved_by": "system"}
    row.update(overrides)
    return row


def received(po_id, raised_on, **overrides) -> dict:
    return order(po_id=po_id, raised_on=raised_on, status="received", received_on=raised_on, **overrides)


def folder_digest(folder: Path) -> dict[str, str]:
    """Every file under ``folder`` with its SHA-256, to prove that nothing was written, added or removed."""
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob("*")) if path.is_file()}
