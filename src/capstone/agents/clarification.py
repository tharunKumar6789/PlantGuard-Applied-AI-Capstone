"""Turn a rejected tool call into either a question for the user or feedback for the model (M2 Phase 6).

A proposed call that failed Phase 5 checks falls into one of two kinds:

* "clarify": the user has not given a value the tool needs (a required field is missing, a
  combination rule is unmet, or a value is not stated by the user). The agent asks the user,
  with a question written here from the validation and grounding results, so it never depends on
  the model wording it well and never fills a value in.
* "retry": the call is malformed (bad JSON, unknown tool, a value in the wrong format) or a
  free-text value adds words the user did not use. The model gets the problem back once more.

Nothing here executes a tool or changes a value; it only reads the proposed arguments.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from capstone.llm.grounding import (
    Evidence,
    check_criticality,
    check_hours,
    check_identifier,
    ungrounded_fields,
)
from capstone.llm.tool_calling import ProposedToolCall
from capstone.schemas.tools import ToolSchema

# Ungrounded free-text fields: the user did say something; the model added to it. Retry first.
RETRY_FIELDS = frozenset({"reason", "description_contains"})

# What to ask for, per argument (examples come from the tool descriptions).
FIELD_PHRASES: Mapping[str, str] = {
    "asset_tag": "the machine's full asset tag (for example VPW-PUMP-CENT-02)",
    "hours": "how many hours of sensor history you need (1 to 720)",
    "work_order_id": "the work order ID (for example VPW-WO-00042)",
    "downtime_hours": "how many hours the machine was down",
    "criticality": "the criticality class (A, B or C)",
    "part_number": "the part number (for example VPW-P-00123)",
    "asset_code": "the machine class (for example PUMP-CENT)",
    "description_contains": "a word from the part description (for example bearing)",
    "at_or_below_reorder_point_only": "whether you only want parts at or below their reorder point",
    "max_results": "how many results you want",
    "trade": "the trade needed (Mechanical, Electrical, Instrumentation, Hydraulics or Robotics)",
    "date": "the date of the job (for example 2026-08-05 or tomorrow)",
    "hours_needed": "how many hours of work are needed (1 to 8)",
    "shift": "the shift (A, B or C)",
    "required_certification": "the permit certification needed (hot work, confined space, work at height, "
    "high voltage or pressure system)",
    "require_loto_authorised": "whether the technician must be authorised for lockout/tagout (LOTO)",
    "reason": "what the reviewer should look at, and why",
}

_ASSET_TAG = re.compile(r"\bvpw-[a-z]+(?:-[a-z]+)*-\d{2}\b", re.IGNORECASE)


@dataclass(frozen=True)
class Diagnosis:
    kind: Literal["clarify", "retry"]
    fields: tuple[str, ...] = ()  # the values to ask the user for ("clarify")


def diagnose(call: ProposedToolCall, schema: ToolSchema | None, evidence: Evidence) -> Diagnosis:
    """Why a rejected call cannot run, as an action for the agent (call.problem is not None)."""
    if schema is None or call.arguments is None:
        return Diagnosis("retry")  # unknown tool, unreadable call or arguments
    try:
        validated = schema.arguments.model_validate(call.arguments)
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        missing = [str(e["loc"][0]) for e in errors if e["type"] == "missing" and e["loc"]]
        rule = [e for e in errors if e["type"] == "value_error" and not e["loc"]]  # combination rules
        if len(missing) + len(rule) < len(errors):
            return Diagnosis("retry")  # a value in the wrong format: let the model correct it
        return Diagnosis("clarify", tuple(missing) + (("<rule>",) if rule else ()))
    unsupported = ungrounded_fields(validated, call.arguments, evidence)
    if not unsupported:
        return Diagnosis("retry")  # rejected for a reason not recognised here: never guess
    if set(unsupported) <= RETRY_FIELDS:
        return Diagnosis("retry")
    return Diagnosis("clarify", tuple(name for name in unsupported if name not in RETRY_FIELDS))


def clarification_question(call: ProposedToolCall, diagnosis: Diagnosis, evidence: Evidence) -> str:
    """The question to ask the user, built only from the user's words and the checks' results."""
    arguments = call.arguments or {}
    if call.name == "calculate_downtime_cost":
        return _downtime_question(arguments, evidence)
    if call.name == "find_spare_parts" and "<rule>" in diagnosis.fields:
        return "Which part number, machine class (for example PUMP-CENT) or part description should I search for?"
    return ask_for([f for f in diagnosis.fields if f != "<rule>"])


def ask_for(fields: Sequence[str]) -> str:
    phrases = list(dict.fromkeys(FIELD_PHRASES.get(f, f.replace("_", " ")) for f in fields))
    if not phrases:
        return "Could you give me a bit more detail about what you need?"
    joined = phrases[0] if len(phrases) == 1 else ", ".join(phrases[:-1]) + " and " + phrases[-1]
    return f"Please tell me {joined}."


def _downtime_question(arguments: Mapping[str, Any], ev: Evidence) -> str:
    """Ask for exactly what the downtime rule still needs, using only values the user stated."""
    tag = _stated(arguments.get("asset_tag"), check_identifier, ev) or _single_tag_in(ev)
    hours = arguments.get("downtime_hours")
    hours = hours if isinstance(hours, (int, float)) and hours > 0 and check_hours(float(hours), ev) is None else None
    crit = arguments.get("criticality")
    crit = crit if crit in ("A", "B", "C") and check_criticality(crit, ev) is None else None
    if tag and crit:
        return f"Should I use the asset tag {tag} or the criticality class {crit}? Please choose one."
    if hours and not (tag or crit):
        return "Which asset tag or criticality class (A, B or C) should I use?"
    if tag and not hours:
        return f"How many hours was {tag} down?"
    if crit and not hours:
        return f"How many hours of downtime should I calculate for a criticality {crit} machine?"
    return ("Please give the work order ID (for example VPW-WO-00042), or the downtime hours together "
            "with the asset tag or the criticality class (A, B or C).")


def _stated(value: Any, check: Any, ev: Evidence) -> str | None:
    return value if isinstance(value, str) and check(value, ev) is None else None


def _single_tag_in(ev: Evidence) -> str | None:
    """The asset tag the user wrote, when there is exactly one (used only to word the question)."""
    tags = {m.group(0).upper() for m in _ASSET_TAG.finditer(ev.text)}
    return tags.pop() if len(tags) == 1 else None
