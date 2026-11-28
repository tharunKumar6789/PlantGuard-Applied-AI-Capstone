"""Shared response models for agent tools (M2).

Every tool returns one envelope, so the agent loop and the model always see the same shape:

    {"ok": true,  "tool": "get_sensor_history", "result": {...}}
    {"ok": false, "tool": "get_sensor_history",
     "error": {"code": "NOT_FOUND", "message": "...", "field": "asset_tag"}}

A failing tool returns a ToolFailure instead of raising, so the error reaches the model as a
message it can act on (rubric M2.C3). Messages are short and safe to show to a model: no stack
traces, file paths or answer keys. Answer, citation, route and action-result models for later
milestones will also live here.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ResultT = TypeVar("ResultT", bound=BaseModel)

# verb_noun in snake_case, e.g. get_sensor_history (rubric M2.C2).
TOOL_NAME_PATTERN = r"^[a-z]+(?:_[a-z]+)+$"
MAX_ERROR_MESSAGE_CHARS = 500  # a short sentence or two for the model, never a log dump

ToolName = Annotated[str, StringConstraints(pattern=TOOL_NAME_PATTERN)]


class ToolErrorCode(StrEnum):
    """Why a tool call failed. The model reads the code and the message to decide what to do next."""

    INVALID_ARGUMENT = "INVALID_ARGUMENT"  # wrong type or format, out-of-range value, bad combination
    NOT_FOUND = "NOT_FOUND"  # an exact ID (asset, part, work order) that does not exist
    OUT_OF_RANGE = "OUT_OF_RANGE"  # well-formed but outside the data, e.g. a date past the calendar
    DATA_UNAVAILABLE = "DATA_UNAVAILABLE"  # the runtime data is missing or broken; details are logged
    INTERNAL_ERROR = "INTERNAL_ERROR"  # anything unexpected; details are logged, never shown


class _Frozen(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class ToolError(_Frozen):
    """What went wrong, in terms the model can act on."""

    code: Annotated[ToolErrorCode, Field(strict=False)] = Field(description="Machine-readable error category.")
    message: Annotated[str, StringConstraints(min_length=1, max_length=MAX_ERROR_MESSAGE_CHARS)] = Field(
        description="One or two plain sentences: what was wrong and how to correct the call."
    )
    field: str | None = Field(default=None, description="The argument that caused the error, if one did.")


class ToolSuccess(_Frozen, Generic[ResultT]):
    """A successful tool call: ok is always true and result holds the tool's typed result."""

    ok: Literal[True] = True
    tool: ToolName
    result: ResultT


class ToolFailure(_Frozen):
    """A failed tool call: ok is always false and error says why. Returned, never raised."""

    ok: Literal[False] = False
    tool: ToolName
    error: ToolError

    @classmethod
    def of(cls, tool: str, code: ToolErrorCode | str, message: str, *, field: str | None = None) -> ToolFailure:
        """Shorthand: ToolFailure.of("find_spare_parts", ToolErrorCode.NOT_FOUND, "No part ...", field="part_number")."""
        return cls(tool=tool, error=ToolError(code=code, message=message, field=field))


ToolResponse = ToolSuccess[ResultT] | ToolFailure
