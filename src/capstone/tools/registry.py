"""Central registry of the five M2 tools, and execution by tool name.

Each entry joins a tool's approved ToolSchema (name, description, argument and result models) to
its Python function and says which dependencies the function needs. ToolRegistry binds the
functions to one shared set of dependencies and runs a call by name through run_tool(), which
validates the arguments, calls the function, checks the result and returns a ToolSuccess or
ToolFailure envelope. Descriptions, argument rules and error mapping are not repeated here.

    registry = ToolRegistry(ToolDependencies.from_settings(settings))
    response = registry.execute("find_spare_parts", '{"asset_code": "PUMP-CENT"}')
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import Any

from capstone.schemas import tools as tool_schemas
from capstone.schemas.response import TOOL_NAME_PATTERN, ToolErrorCode, ToolFailure, ToolSuccess
from capstone.settings import Settings
from capstone.tools.actions import request_human_review, review_store_path
from capstone.tools.calculators import calculate_downtime_cost
from capstone.tools.lookups import find_available_technicians, find_spare_parts, get_sensor_history
from capstone.tools.repository import MockApiRepository
from capstone.tools.runner import ToolFunction, run_tool

logger = logging.getLogger(__name__)

UNKNOWN_TOOL = "unknown_tool"  # the envelope's tool name when a requested name is not even verb_noun


@dataclass(frozen=True)
class ToolDependencies:
    """Everything the tool functions need, created once and shared by all tools.

    repository: the runtime copy of the mock API tables (read by all five tools).
    reference_date: "today" for scheduling (find_available_technicians only).
    review_store_path: the human-review request store (request_human_review only), kept apart
    from the mock API tables.
    """

    repository: MockApiRepository
    reference_date: date
    review_store_path: Path

    @classmethod
    def from_settings(cls, settings: Settings) -> ToolDependencies:
        return cls(
            repository=MockApiRepository.from_settings(settings),
            reference_date=settings.intake.reference_date,
            review_store_path=review_store_path(settings),
        )


Binder = Callable[[Callable[..., Any], ToolDependencies], ToolFunction]


def _with_repository(function: Callable[..., Any], deps: ToolDependencies) -> ToolFunction:
    return partial(function, repository=deps.repository)


def _with_repository_and_reference_date(function: Callable[..., Any], deps: ToolDependencies) -> ToolFunction:
    return partial(function, repository=deps.repository, reference_date=deps.reference_date)


def _with_repository_and_review_store(function: Callable[..., Any], deps: ToolDependencies) -> ToolFunction:
    return partial(function, repository=deps.repository, store_path=deps.review_store_path)


@dataclass(frozen=True)
class RegisteredTool:
    """One tool: its approved schema, its Python function and how its dependencies are passed."""

    schema: tool_schemas.ToolSchema
    function: Callable[..., Any]
    bind: Binder

    @property
    def name(self) -> str:
        return self.schema.name


def build_tool_table(entries: Iterable[RegisteredTool]) -> Mapping[str, RegisteredTool]:
    """A read-only name -> tool table; duplicate names are refused."""
    table: dict[str, RegisteredTool] = {}
    for entry in entries:
        if entry.name in table:
            raise ValueError(f"tool {entry.name!r} is registered twice")
        table[entry.name] = entry
    return MappingProxyType(table)


TOOLS: Mapping[str, RegisteredTool] = build_tool_table(
    [
        RegisteredTool(tool_schemas.GET_SENSOR_HISTORY, get_sensor_history, _with_repository),
        RegisteredTool(tool_schemas.CALCULATE_DOWNTIME_COST, calculate_downtime_cost, _with_repository),
        RegisteredTool(tool_schemas.FIND_SPARE_PARTS, find_spare_parts, _with_repository),
        RegisteredTool(tool_schemas.FIND_AVAILABLE_TECHNICIANS, find_available_technicians, _with_repository_and_reference_date),
        RegisteredTool(tool_schemas.REQUEST_HUMAN_REVIEW, request_human_review, _with_repository_and_review_store),
    ]
)


class ToolRegistry:
    """Runs the registered tools by name with one shared set of dependencies."""

    def __init__(self, dependencies: ToolDependencies, tools: Mapping[str, RegisteredTool] = TOOLS) -> None:
        self.dependencies = dependencies
        self._tools = tools
        self._bound: Mapping[str, ToolFunction] = MappingProxyType(
            {name: entry.bind(entry.function, dependencies) for name, entry in tools.items()}
        )

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)

    def schema(self, name: str) -> tool_schemas.ToolSchema:
        """The approved schema of a registered tool; KeyError for an unknown name."""
        return self._tools[name].schema

    def schemas(self) -> tuple[tool_schemas.ToolSchema, ...]:
        return tuple(entry.schema for entry in self._tools.values())

    def execute(self, name: Any, arguments: str | Mapping[str, Any] | None) -> ToolSuccess[Any] | ToolFailure:
        """Run one tool call by name. Never raises for a failing call; an unknown name is an
        INVALID_ARGUMENT failure that lists the valid names."""
        entry = self._tools.get(name) if isinstance(name, str) else None
        if entry is None:
            logger.warning("unknown tool requested: %.80r", name)
            shown = name if isinstance(name, str) and re.fullmatch(TOOL_NAME_PATTERN, name) else UNKNOWN_TOOL
            return ToolFailure.of(
                shown,
                ToolErrorCode.INVALID_ARGUMENT,
                f"Unknown tool. Use one of: {', '.join(self._tools)}.",
            )
        return run_tool(entry.schema, self._bound[name], arguments)
