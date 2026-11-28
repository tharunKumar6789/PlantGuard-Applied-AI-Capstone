"""Tool authorisation (M2 Phase 7): the last check immediately before a tool runs.

authorize() allows a call only if ALL of these hold:
- the tool is one of the five approved PlantGuard tools (an explicit allow-list, independent of
  what happens to be registered) and it is registered;
- the call passed Phase 5 schema validation and grounding (problem is None);
- every argument name belongs to the tool's approved argument model;
- a side-effecting tool (request_human_review) has the user's explicit confirmation and has not
  already been done in this conversation.
It never changes a call or a tool's business rules; it only allows or denies.
"""

from __future__ import annotations

from dataclasses import dataclass

from capstone.llm.tool_calling import ProposedToolCall
from capstone.schemas.tools import ToolSchema

APPROVED_TOOLS = frozenset(
    {"get_sensor_history", "calculate_downtime_cost", "find_spare_parts", "find_available_technicians",
     "request_human_review"}
)
SIDE_EFFECT_TOOLS = frozenset({"request_human_review"})  # records something: explicit confirmation required


@dataclass(frozen=True)
class Authorization:
    allowed: bool
    reason: str = "authorised"


def authorize(call: ProposedToolCall, schema: ToolSchema | None, *, confirmed: bool = False,
              already_done: bool = False) -> Authorization:
    if call.name not in APPROVED_TOOLS:
        return Authorization(False, "tool is not on the approved list")
    if schema is None or schema.name != call.name:
        return Authorization(False, "tool is not registered")
    if call.problem is not None:
        return Authorization(False, "call failed validation or grounding")
    if call.arguments is None or set(call.arguments) - set(schema.arguments.model_fields):
        return Authorization(False, "unexpected arguments")
    if call.name in SIDE_EFFECT_TOOLS:
        if not confirmed:
            return Authorization(False, "needs the user's explicit confirmation")
        if already_done:
            return Authorization(False, "already done in this conversation")
    return Authorization(True)
