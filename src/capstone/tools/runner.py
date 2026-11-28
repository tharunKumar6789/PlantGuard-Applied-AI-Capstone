"""Shared wrapper that runs a tool function and always returns a response envelope (M2).

run_tool() validates the model's arguments against the tool's argument model, calls the tool
function only when they are valid, checks the result against the tool's result model, and turns
every failure into a ToolFailure (rubric M2.C3: a failing tool reaches the model as an error
message instead of crashing the loop). Messages are short and safe to show to a model; file
names, stack traces and other details go to the log only.

    response = run_tool(CALCULATE_DOWNTIME_COST, calculate_downtime_cost, '{"work_order_id": "VPW-WO-00042"}')
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from capstone.schemas.response import MAX_ERROR_MESSAGE_CHARS, ToolErrorCode, ToolFailure, ToolSuccess
from capstone.schemas.tools import ToolSchema
from capstone.tools.repository import InvalidKeyError, MockDataError, RecordNotFoundError, SeedError

logger = logging.getLogger(__name__)

ToolFunction = Callable[[Any], Any]  # validated arguments model in, result model (or its dict) out

MAX_REPORTED_PROBLEMS = 3  # an argument error message lists at most this many problems
OUT_OF_RANGE_ERROR_TYPES = frozenset({"date_out_of_range"})  # raised by FindAvailableTechniciansArgs


class ToolCallError(Exception):
    """Raised inside a tool function to return a specific error code, e.g. OUT_OF_RANGE when a
    well-formed value is outside the data. The message is shown to the model as written."""

    def __init__(self, code: ToolErrorCode | str, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.code, self.message, self.field = ToolErrorCode(code), message, field


def run_tool(
    schema: ToolSchema,
    function: ToolFunction,
    arguments: str | Mapping[str, Any] | None,
    *,
    context: Mapping[str, Any] | None = None,
) -> ToolSuccess[Any] | ToolFailure:
    """Run one tool call and return its envelope. Never raises for a failing call.

    `arguments` is the JSON text a model sent, or an already parsed mapping. `context` is passed
    to argument validation (e.g. the technician scheduling window).
    """
    try:
        args = _validate_arguments(schema, arguments, context)
    except ValidationError as exc:
        code, field, message = _argument_problem(exc)
        logger.info("tool %s: arguments rejected (%s)", schema.name, code.value)
        return _failure(schema, code, message, field)

    try:
        raw_result = function(args)
    except ToolCallError as exc:
        logger.info("tool %s: %s", schema.name, exc.code.value)
        return _failure(schema, exc.code, exc.message, exc.field)
    except RecordNotFoundError as exc:
        logger.info("tool %s: not found (%s)", schema.name, exc.table)
        return _failure(schema, ToolErrorCode.NOT_FOUND, str(exc))
    except InvalidKeyError as exc:
        logger.info("tool %s: invalid lookup key", schema.name)
        return _failure(schema, ToolErrorCode.INVALID_ARGUMENT, str(exc))
    except (MockDataError, SeedError, OSError):
        logger.error("tool %s: data unavailable", schema.name, exc_info=True)
        return _failure(
            schema,
            ToolErrorCode.DATA_UNAVAILABLE,
            f"The data {schema.name} needs is unavailable right now. Tell the user; do not guess the answer.",
        )
    except Exception:
        logger.error("tool %s: unexpected error", schema.name, exc_info=True)
        return _internal_error(schema)

    try:
        result = _validate_result(schema, raw_result)
    except (ValidationError, TypeError):
        logger.error("tool %s: returned an invalid result", schema.name, exc_info=True)
        return _internal_error(schema)
    logger.info("tool %s: ok", schema.name)
    return ToolSuccess[schema.result](tool=schema.name, result=result)


def _validate_arguments(
    schema: ToolSchema, arguments: str | Mapping[str, Any] | None, context: Mapping[str, Any] | None
) -> BaseModel:
    context = dict(context) if context is not None else None
    if isinstance(arguments, str):  # the JSON text of a model's tool call
        return schema.arguments.model_validate_json(arguments, context=context)
    return schema.arguments.model_validate(arguments, context=context)


def _validate_result(schema: ToolSchema, raw_result: Any) -> BaseModel:
    if isinstance(raw_result, schema.result):
        return raw_result
    if isinstance(raw_result, Mapping):
        return schema.result.model_validate(raw_result)
    raise TypeError(f"{schema.name} returned {type(raw_result).__name__}, expected {schema.result.__name__}")


def _argument_problem(exc: ValidationError) -> tuple[ToolErrorCode, str | None, str]:
    errors = exc.errors(include_input=False, include_url=False)
    code = ToolErrorCode.OUT_OF_RANGE if errors[0]["type"] in OUT_OF_RANGE_ERROR_TYPES else ToolErrorCode.INVALID_ARGUMENT
    first_loc = errors[0]["loc"]
    field = str(first_loc[0]) if first_loc and isinstance(first_loc[0], str) else None
    problems = []
    for error in errors[:MAX_REPORTED_PROBLEMS]:
        where = ".".join(str(p) for p in error["loc"])
        text = error["msg"].removeprefix("Value error, ")
        problems.append(f"{where}: {text}" if where else text)
    more = len(errors) - MAX_REPORTED_PROBLEMS
    message = "Invalid arguments: " + "; ".join(problems) + (f" (+{more} more)" if more > 0 else "")
    if code is ToolErrorCode.OUT_OF_RANGE:
        message = problems[0]
    return code, field, message


def _internal_error(schema: ToolSchema) -> ToolFailure:
    return _failure(
        schema,
        ToolErrorCode.INTERNAL_ERROR,
        f"{schema.name} failed unexpectedly. Tell the user; do not guess the answer.",
    )


def _failure(schema: ToolSchema, code: ToolErrorCode, message: str, field: str | None = None) -> ToolFailure:
    if not message.strip():
        message = f"{schema.name} failed ({code.value})."
    if len(message) > MAX_ERROR_MESSAGE_CHARS:
        message = message[: MAX_ERROR_MESSAGE_CHARS - 3] + "..."
    return ToolFailure.of(schema.name, code, message, field=field)
