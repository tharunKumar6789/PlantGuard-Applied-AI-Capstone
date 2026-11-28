"""Unit tests for the tool registry and execution by name (src/capstone/tools/registry.py).

The real registry entries are reused with their tool functions swapped for recording spies, so
the binding of dependencies, argument validation, result validation and error mapping are tested
without any data. The spies return the approved sample results from test_tool_schemas. No LLM.
"""

import dataclasses
import json
from datetime import date

import pytest

from capstone import settings as cfg
from capstone.schemas import tools as t
from capstone.schemas.response import ToolErrorCode, ToolFailure, ToolSuccess
from capstone.tools import actions, calculators, lookups
from capstone.tools import repository as repo
from capstone.tools.registry import TOOLS, UNKNOWN_TOOL, RegisteredTool, ToolDependencies, ToolRegistry, build_tool_table
from capstone.tools.runner import ToolCallError
from test_tool_schemas import CLASS_RESULT, MILL_RESULT, PART, REVIEW, TECHNICIAN, parts_result, technicians_result

NAMES = ["get_sensor_history", "calculate_downtime_cost", "find_spare_parts", "find_available_technicians", "request_human_review"]
SAMPLE_RESULTS = {
    "get_sensor_history": MILL_RESULT,
    "calculate_downtime_cost": CLASS_RESULT,
    "find_spare_parts": parts_result([PART]),
    "find_available_technicians": technicians_result([TECHNICIAN]),
    "request_human_review": REVIEW,
}
VALID_ARGUMENTS = {
    "get_sensor_history": {"asset_tag": "VPW-CNC-MILL-01", "hours": 168},
    "calculate_downtime_cost": {"downtime_hours": 1.5, "criticality": "A"},
    "find_spare_parts": {"asset_code": "ROBOT-WELD", "description_contains": "coupling"},
    "find_available_technicians": {"trade": "Mechanical", "date": "2026-08-05"},
    "request_human_review": {"reason": "Bearing replacement may be safety-critical.", "asset_tag": "VPW-PUMP-CENT-02"},
}


class Spy:
    """Stands in for a tool function: records how it was called and returns a fixed outcome."""

    def __init__(self, outcome):
        self.outcome, self.calls = outcome, []

    def __call__(self, args, **dependencies):
        self.calls.append((args, dependencies))
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


@pytest.fixture
def deps(tmp_path):
    folder = tmp_path / "runtime" / "mock_api"
    folder.mkdir(parents=True)
    (folder / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    return ToolDependencies(repo.MockApiRepository(folder), date(2026, 8, 1), tmp_path / "runtime" / "outputs" / "reviews.jsonl")


def spied_registry(deps, outcomes=None):
    """The real registry with every function replaced by a spy; returns (registry, spies)."""
    spies = {name: Spy((outcomes or {}).get(name, SAMPLE_RESULTS[name])) for name in TOOLS}
    tools = build_tool_table(dataclasses.replace(entry, function=spies[name]) for name, entry in TOOLS.items())
    return ToolRegistry(deps, tools), spies


# --- the registry table ---------------------------------------------------------------------


def test_exactly_the_five_approved_tools_are_registered_in_order():
    assert list(TOOLS) == NAMES


def test_every_entry_uses_the_approved_schema_and_its_python_function():
    expected = {
        "get_sensor_history": (t.GET_SENSOR_HISTORY, lookups.get_sensor_history),
        "calculate_downtime_cost": (t.CALCULATE_DOWNTIME_COST, calculators.calculate_downtime_cost),
        "find_spare_parts": (t.FIND_SPARE_PARTS, lookups.find_spare_parts),
        "find_available_technicians": (t.FIND_AVAILABLE_TECHNICIANS, lookups.find_available_technicians),
        "request_human_review": (t.REQUEST_HUMAN_REVIEW, actions.request_human_review),
    }
    for name, entry in TOOLS.items():
        assert entry.schema is expected[name][0] and entry.function is expected[name][1]
        assert entry.name == entry.schema.name == name


def test_duplicate_registrations_are_refused():
    entry = TOOLS["find_spare_parts"]
    with pytest.raises(ValueError, match="registered twice"):
        build_tool_table([entry, entry])


def test_the_registry_table_cannot_be_changed():
    with pytest.raises(TypeError):
        TOOLS["order_parts"] = TOOLS["find_spare_parts"]


def test_registry_lists_names_and_schemas(deps):
    registry = ToolRegistry(deps)
    assert list(registry.names()) == NAMES
    assert registry.schemas() == tuple(entry.schema for entry in TOOLS.values())
    assert registry.schema("find_spare_parts") is t.FIND_SPARE_PARTS
    with pytest.raises(KeyError):
        registry.schema("order_parts")


# --- dependencies ---------------------------------------------------------------------------


def test_each_tool_receives_exactly_its_dependencies(deps):
    registry, spies = spied_registry(deps)
    for name in NAMES:
        assert isinstance(registry.execute(name, VALID_ARGUMENTS[name]), ToolSuccess), name
    received = {name: spies[name].calls[0][1] for name in NAMES}
    assert received["get_sensor_history"] == {"repository": deps.repository}
    assert received["calculate_downtime_cost"] == {"repository": deps.repository}
    assert received["find_spare_parts"] == {"repository": deps.repository}
    assert received["find_available_technicians"] == {"repository": deps.repository, "reference_date": date(2026, 8, 1)}
    assert received["request_human_review"] == {"repository": deps.repository, "store_path": deps.review_store_path}


def test_all_tools_share_one_repository(deps):
    registry, spies = spied_registry(deps)
    for name in NAMES:
        registry.execute(name, VALID_ARGUMENTS[name])
    assert len({id(spies[name].calls[0][1]["repository"]) for name in NAMES}) == 1


def test_dependencies_from_settings_are_lazy_and_use_the_configured_paths(tmp_path):
    (tmp_path / "mock_api").mkdir()
    (tmp_path / "mock_api" / repo.SEED_MANIFEST).write_text('{"files": {}}', encoding="utf-8")
    settings = cfg.load_settings(environ={}, use_env_file=False).model_copy(update={"runtime_root": tmp_path})
    deps = ToolDependencies.from_settings(settings)
    assert deps.repository.runtime_dir == tmp_path / "mock_api"
    assert deps.review_store_path == tmp_path / "outputs" / actions.HUMAN_REVIEW_FILE
    assert deps.reference_date == settings.intake.reference_date
    ToolRegistry(deps)
    assert not (tmp_path / "outputs").exists()  # building the registry writes nothing
    assert deps.repository._rows == {}  # and loads no table


# --- unknown tool names ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "shown"),
    [("order_parts", "order_parts"), ("get_sensor_histories", "get_sensor_histories"), ("DROP TABLE", UNKNOWN_TOOL),
     ("getSensorHistory", UNKNOWN_TOOL), ("", UNKNOWN_TOOL), (None, UNKNOWN_TOOL), (42, UNKNOWN_TOOL), ("x" * 5000, UNKNOWN_TOOL)],
)
def test_unknown_tool_names_get_a_safe_failure(deps, name, shown):
    registry, spies = spied_registry(deps)
    response = registry.execute(name, {"asset_tag": "VPW-CNC-MILL-01"})
    assert isinstance(response, ToolFailure)
    assert (response.tool, response.error.code, response.error.field) == (shown, ToolErrorCode.INVALID_ARGUMENT, None)
    assert response.error.message == "Unknown tool. Use one of: " + ", ".join(NAMES) + "."
    assert all(not spy.calls for spy in spies.values())


# --- argument validation through the registry ----------------------------------------------

INVALID_ARGUMENTS = [
    ("get_sensor_history", {}),                                                    # missing required
    ("get_sensor_history", {"asset_tag": "VPW-CNC-MILL-01", "hours": "24"}),       # wrong type
    ("get_sensor_history", {"asset_tag": "VPW-CNC-MILL-01", "hours": 721}),        # out of range
    ("get_sensor_history", {"asset_tag": "pump 2"}),                                # bad format
    ("calculate_downtime_cost", {"downtime_hours": 2}),                             # bad combination
    ("calculate_downtime_cost", {"work_order_id": "VPW-WO-00042", "criticality": "A"}),
    ("calculate_downtime_cost", {"downtime_hours": 2, "criticality": "D"}),        # bad enum
    ("find_spare_parts", {"max_results": 5}),                                       # no search criterion
    ("find_spare_parts", {"asset_code": "PUMP"}),
    ("find_spare_parts", {"asset_code": "PUMP-CENT", "supplier_name": "Acme"}),     # unknown field
    ("find_available_technicians", {"date": "2026-08-05"}),
    ("find_available_technicians", {"trade": "Plumbing", "date": "2026-08-05"}),
    ("find_available_technicians", {"trade": "Mechanical", "date": "05/08/2026"}),
    ("find_available_technicians", {"trade": "Mechanical", "date": "2026-08-05", "hours_needed": 9}),
    ("request_human_review", {}),
    ("request_human_review", {"reason": "   "}),
    ("request_human_review", {"reason": "ok", "approved": True}),
]


@pytest.mark.parametrize(("name", "arguments"), INVALID_ARGUMENTS)
def test_invalid_arguments_never_reach_the_function(deps, name, arguments):
    registry, spies = spied_registry(deps)
    response = registry.execute(name, arguments)
    assert isinstance(response, ToolFailure) and response.tool == name
    assert response.error.code is ToolErrorCode.INVALID_ARGUMENT
    assert spies[name].calls == []


@pytest.mark.parametrize("name", NAMES)
def test_unparseable_json_arguments_are_invalid(deps, name):
    registry, spies = spied_registry(deps)
    assert registry.execute(name, '{"broken": ').error.code is ToolErrorCode.INVALID_ARGUMENT
    assert spies[name].calls == []


# --- execution ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_valid_call_runs_the_right_function_with_typed_arguments(deps, name):
    registry, spies = spied_registry(deps)
    response = registry.execute(name, json.dumps(VALID_ARGUMENTS[name]))  # as a model sends it
    assert isinstance(response, ToolSuccess) and response.tool == name
    assert isinstance(response.result, TOOLS[name].schema.result)
    assert [n for n, spy in spies.items() if spy.calls] == [name]  # only that tool ran, once
    (args, _), = spies[name].calls
    assert isinstance(args, TOOLS[name].schema.arguments)
    for field, value in VALID_ARGUMENTS[name].items():
        got = getattr(args, field)
        assert (got.isoformat() if isinstance(got, date) else getattr(got, "value", got)) == value


@pytest.mark.parametrize("code", [ToolErrorCode.NOT_FOUND, ToolErrorCode.OUT_OF_RANGE, ToolErrorCode.DATA_UNAVAILABLE])
@pytest.mark.parametrize("name", NAMES)
def test_expected_tool_errors_keep_their_code(deps, name, code):
    registry, _ = spied_registry(deps, {name: ToolCallError(code, "Explained for the model.", field="x")})
    response = registry.execute(name, VALID_ARGUMENTS[name])
    assert (response.error.code, response.error.message, response.error.field) == (code, "Explained for the model.", "x")


@pytest.mark.parametrize("name", NAMES)
def test_data_layer_errors_become_data_unavailable(deps, name):
    error = repo.MockDataError("telemetry", deps.repository.runtime_dir / "telemetry.json", "not valid JSON", row=3)
    registry, _ = spied_registry(deps, {name: error})
    response = registry.execute(name, VALID_ARGUMENTS[name])
    assert response.error.code is ToolErrorCode.DATA_UNAVAILABLE and ".json" not in response.error.message


@pytest.mark.parametrize("name", NAMES)
def test_unexpected_exceptions_become_a_safe_internal_error(deps, name, caplog):
    registry, _ = spied_registry(deps, {name: RuntimeError(f"secret detail at {deps.review_store_path}")})
    with caplog.at_level("ERROR"):
        response = registry.execute(name, VALID_ARGUMENTS[name])
    assert response.error.code is ToolErrorCode.INTERNAL_ERROR
    assert "secret" not in response.error.message and "Traceback" not in response.error.message
    assert "secret detail" in caplog.text  # logged, not shown


@pytest.mark.parametrize(
    "bad_result", [{"unexpected": 1}, None, "text", t.FindSparePartsResult(parts=(), total_matches=0, returned=0, truncated=False)]
)
@pytest.mark.parametrize("name", ["get_sensor_history", "calculate_downtime_cost", "find_available_technicians", "request_human_review"])
def test_invalid_results_are_rejected_safely(deps, name, bad_result):
    registry, _ = spied_registry(deps, {name: bad_result})
    response = registry.execute(name, VALID_ARGUMENTS[name])
    assert isinstance(response, ToolFailure) and response.error.code is ToolErrorCode.INTERNAL_ERROR


def test_a_result_from_another_tool_is_rejected_for_spare_parts(deps):
    registry, _ = spied_registry(deps, {"find_spare_parts": t.SensorHistoryResult.model_validate(MILL_RESULT)})
    assert registry.execute("find_spare_parts", VALID_ARGUMENTS["find_spare_parts"]).error.code is ToolErrorCode.INTERNAL_ERROR


def test_execute_never_raises_for_failures(deps):
    registry, _ = spied_registry(deps, {"find_spare_parts": ZeroDivisionError()})
    for name, arguments in [("find_spare_parts", VALID_ARGUMENTS["find_spare_parts"]), ("nope", None), ("find_spare_parts", None)]:
        assert isinstance(registry.execute(name, arguments), ToolFailure)


def test_registered_tool_name_comes_from_its_schema():
    entry = RegisteredTool(t.FIND_SPARE_PARTS, lookups.find_spare_parts, TOOLS["find_spare_parts"].bind)
    assert entry.name == "find_spare_parts"
