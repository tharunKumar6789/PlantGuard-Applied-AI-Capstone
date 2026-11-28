"""Unit tests for the spare-parts lookup (find_spare_parts in src/capstone/tools/lookups.py).

Runs on a small temporary runtime copy through the shared run_tool() wrapper. The inventory is
written in unsorted order on purpose. No LLM.
"""

from functools import partial

import pytest

from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import repository as repo
from capstone.tools.lookups import find_spare_parts
from capstone.tools.runner import run_tool
from test_mock_repository import VALID, write_table

# part number: (description, asset_code, on_hand, reorder_point, supplier_id, min_order_quantity)
PARTS = {  # every description contains "set", so {"description_contains": "set"} matches all six
    "VPW-P-00005": ("Drive-end Bearing set", "CNC-MILL", 2, 5, "VPW-SUP-001", 2),     # below reorder point
    "VPW-P-00001": ("Deep seal set", "CNC-MILL", 20, 5, "VPW-SUP-002", 1),           # above
    "VPW-P-00003": ("Sell bearing set", "PUMP-CENT", 4, 4, "VPW-SUP-003", 5),        # exactly at
    "VPW-P-00002": ("Road seal set", "PUMP-CENT", 30, 10, "VPW-SUP-004", 10),        # above
    "VPW-P-00004": ("Forget valve set", "CHILLER", 0, 2, "VPW-SUP-005", 1),          # below, none in stock
    "VPW-P-00000": ("Show coupling set", "ROBOT-WELD", 3, 11, "VPW-SUP-008", 5),     # below
}
ALL = {"description_contains": "set"}


@pytest.fixture
def store(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    inventory, quotes = [], []
    for number, (text, code, on_hand, reorder, supplier, moq) in PARTS.items():  # unsorted on purpose
        inventory.append({**VALID["inventory"], "part_number": number, "description": text, "asset_code": code,
                          "on_hand": on_hand, "reorder_point": reorder})
        quotes.append({**VALID["part_suppliers"], "part_number": number, "supplier_id": supplier, "min_order_quantity": moq})
    write_table(folder, "inventory", inventory)
    write_table(folder, "part_suppliers", quotes)
    return repo.MockApiRepository(folder)


def call(store, arguments):
    return run_tool(t.FIND_SPARE_PARTS, partial(find_spare_parts, repository=store), arguments)


def found(store, arguments) -> t.FindSparePartsResult:
    response = call(store, arguments)
    assert isinstance(response, ToolSuccess), response
    assert isinstance(response.result, t.FindSparePartsResult)
    return response.result


def numbers(result) -> list[str]:
    return [p.part_number for p in result.parts]


# --- exact part_number ----------------------------------------------------------------------


def test_exact_part_number_returns_that_part_with_its_supplier_terms(store):
    result = found(store, {"part_number": "VPW-P-00003"})
    assert numbers(result) == ["VPW-P-00003"] and (result.total_matches, result.returned, result.truncated) == (1, 1, False)
    part = result.parts[0]
    assert (part.description, part.asset_code.value, part.on_hand, part.reorder_point) == ("Sell bearing set", "PUMP-CENT", 4, 4)
    assert part.at_or_below_reorder_point is True  # 4 <= 4
    assert (part.supplier_id, part.min_order_quantity) == ("VPW-SUP-003", 5)  # from part_suppliers
    assert (part.unit_cost_inr, part.lead_time_days, part.supplier_tier, part.criticality) == (1200, 45, "T2", "B")


def test_unknown_part_number_is_not_found(store):
    response = call(store, {"part_number": "VPW-P-99999"})
    assert isinstance(response, ToolFailure)
    assert (response.error.code, response.error.field) == (ToolErrorCode.NOT_FOUND, "part_number")
    assert response.error.message == "No part VPW-P-99999 exists."


@pytest.mark.parametrize(
    "extra",
    [
        {"asset_code": "CHILLER"},                       # exists, but fits another class
        {"description_contains": "valve"},               # exists, but description differs
        {"at_or_below_reorder_point_only": True},        # exists, but stock is above reorder point
    ],
)
def test_existing_part_that_fails_another_criterion_is_an_empty_success(store, extra):
    result = found(store, {"part_number": "VPW-P-00001", **extra})
    assert (result.parts, result.total_matches, result.returned, result.truncated) == ((), 0, 0, False)


# --- each criterion and AND combinations ----------------------------------------------------


def test_asset_code_alone(store):
    assert numbers(found(store, {"asset_code": "CNC-MILL"})) == ["VPW-P-00001", "VPW-P-00005"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("bearing", ["VPW-P-00003", "VPW-P-00005"]),
        ("BEARING", ["VPW-P-00003", "VPW-P-00005"]),  # case-insensitive: matches "Drive-end Bearing"
        ("seal", ["VPW-P-00001", "VPW-P-00002"]),
        ("end Bear", ["VPW-P-00005"]),                 # any part of the description, spaces included
        ("gearbox", []),
    ],
)
def test_description_search_alone(store, text, expected):
    assert numbers(found(store, {"description_contains": text})) == expected


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"asset_code": "CNC-MILL", "description_contains": "bearing"}, ["VPW-P-00005"]),
        ({"asset_code": "PUMP-CENT", "description_contains": "seal"}, ["VPW-P-00002"]),
        ({"asset_code": "CHILLER", "description_contains": "seal"}, []),
        ({"part_number": "VPW-P-00005", "asset_code": "CNC-MILL", "description_contains": "bearing"}, ["VPW-P-00005"]),
        ({"asset_code": "CNC-MILL", "description_contains": "bearing", "at_or_below_reorder_point_only": True}, ["VPW-P-00005"]),
    ],
)
def test_several_criteria_must_all_match(store, arguments, expected):
    assert numbers(found(store, arguments)) == expected


# --- reorder filter, sorting, max_results ---------------------------------------------------


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"asset_code": "CNC-MILL", "at_or_below_reorder_point_only": True}, ["VPW-P-00005"]),
        ({"asset_code": "PUMP-CENT", "at_or_below_reorder_point_only": True}, ["VPW-P-00003"]),  # at the point counts
        ({"description_contains": "seal", "at_or_below_reorder_point_only": True}, []),
        ({**ALL, "at_or_below_reorder_point_only": True},
         ["VPW-P-00000", "VPW-P-00003", "VPW-P-00004", "VPW-P-00005"]),  # all four parts at or below
    ],
)
def test_reorder_filter(store, arguments, expected):
    result = found(store, arguments)
    assert numbers(result) == expected and all(p.at_or_below_reorder_point for p in result.parts)


def test_reorder_filter_off_returns_parts_above_the_point_too(store):
    result = found(store, {"asset_code": "CNC-MILL"})
    assert [p.at_or_below_reorder_point for p in result.parts] == [False, True]


def test_results_are_sorted_by_part_number_not_file_order(store):
    everything = found(store, {**ALL, "max_results": 50})
    assert numbers(everything) == sorted(PARTS) and numbers(everything) != list(PARTS)


@pytest.mark.parametrize(("max_results", "returned", "truncated"), [(1, 1, True), (5, 5, True), (6, 6, False), (50, 6, False)])
def test_max_results_and_truncation(store, max_results, returned, truncated):
    result = found(store, {**ALL, "max_results": max_results})
    assert (result.total_matches, result.returned, result.truncated) == (6, returned, truncated)
    assert numbers(result) == sorted(PARTS)[:returned]  # the first parts in part_number order


def test_default_max_results_is_20(store):
    assert found(store, ALL).returned == 6  # all six fit under the default of 20


# --- invalid arguments and errors -----------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"at_or_below_reorder_point_only": True},
        {"max_results": 5},
        {"asset_code": "CNC-MILL", "max_results": 0},
        {"asset_code": "CNC-MILL", "max_results": 51},
        {"part_number": "VPW-P-1"},
        {"asset_code": "MILL"},
        {"description_contains": "b"},
        {"description_contains": "  "},
        {"asset_code": "CNC-MILL", "supplier_name": "Acme"},
    ],
)
def test_invalid_arguments_are_rejected_before_any_lookup(store, arguments, monkeypatch):
    monkeypatch.setattr(store, "get", lambda *a: pytest.fail("the repository must not be queried"))
    monkeypatch.setattr(store, "rows", lambda *a: pytest.fail("the repository must not be queried"))
    response = call(store, arguments)
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INVALID_ARGUMENT


def test_missing_inventory_table_is_data_unavailable(store):
    (store.runtime_dir / "inventory.json").unlink()
    response = call(store, {"asset_code": "CNC-MILL"})
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.DATA_UNAVAILABLE
    assert "inventory" not in response.error.message


def remove_supplier_quote(store, part_number):
    quotes = [q for q in repo.load_table("part_suppliers", store.runtime_dir) if q.part_number != part_number]
    write_table(store.runtime_dir, "part_suppliers", [q.model_dump(mode="json") for q in quotes])
    return repo.MockApiRepository(store.runtime_dir)


@pytest.mark.parametrize("arguments", [{"asset_code": "CNC-MILL"}, {"part_number": "VPW-P-00005"}])
def test_missing_supplier_quote_is_data_unavailable(store, arguments, caplog):
    damaged = remove_supplier_quote(store, "VPW-P-00005")
    with caplog.at_level("ERROR", logger="capstone.tools.lookups"):
        response = call(damaged, arguments)
    assert isinstance(response, ToolFailure)
    assert (response.error.code, response.error.field) == (ToolErrorCode.DATA_UNAVAILABLE, None)
    assert response.error.message == (
        "Supplier terms for part VPW-P-00005 are unavailable right now. Tell the user; do not guess them.")
    for detail in ("part_suppliers", ".json", "runtime", "Traceback", str(store.runtime_dir)):
        assert detail not in response.error.message  # no table, file, path or traceback is shown
    assert "VPW-P-00005 exists in inventory but has no row in part_suppliers" in caplog.text  # logged instead


def test_unknown_part_number_stays_not_found_when_quotes_are_missing(store):
    damaged = remove_supplier_quote(store, "VPW-P-00005")
    response = call(damaged, {"part_number": "VPW-P-99999"})
    assert (response.error.code, response.error.field) == (ToolErrorCode.NOT_FOUND, "part_number")


def test_parts_with_quotes_are_unaffected_by_another_parts_missing_quote(store):
    damaged = remove_supplier_quote(store, "VPW-P-00005")
    assert numbers(found(damaged, {"asset_code": "PUMP-CENT"})) == ["VPW-P-00002", "VPW-P-00003"]


# --- schema, envelope, determinism, read-only -----------------------------------------------


def test_results_validate_against_the_approved_schema(store):
    response = call(store, {"asset_code": "PUMP-CENT"})
    again = ToolSuccess[t.FindSparePartsResult].model_validate_json(response.model_dump_json())
    assert again == response and again.tool == "find_spare_parts"
    assert set(again.result.parts[0].model_dump()) == set(t.SparePartItem.model_fields)


def test_results_are_deterministic(store):
    arguments = {**ALL, "max_results": 4}
    first, second = call(store, arguments), call(repo.MockApiRepository(store.runtime_dir), arguments)
    assert first == second and first.model_dump_json() == second.model_dump_json()


def test_the_lookup_never_writes_to_the_runtime_copy(store):
    before = {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()}
    for arguments in ({"part_number": "VPW-P-00003"}, {"asset_code": "CNC-MILL"}, {"description_contains": "seal"}):
        call(store, arguments)
    assert {p.name: p.read_bytes() for p in store.runtime_dir.iterdir()} == before
