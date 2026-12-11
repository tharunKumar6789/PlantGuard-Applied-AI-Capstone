"""M8 API request and response models. Strict: unknown fields are refused, sizes are bounded.

These models describe what crosses HTTP. They hold no rule: whether a decision binds to a run, whether a hash is
the right one, whether a run may be approved, is decided by the existing runner and stores, not here.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from capstone.api.front_door import MAX_REQUEST_CHARS
from capstone.schemas.state import MAX_DETAIL_CHARS, MAX_NAME_CHARS

RUN_ID_PATTERN = r"^RUN-[0-9A-F]{12}$"
RunIdPath = Annotated[str, StringConstraints(pattern=RUN_ID_PATTERN)]
Sha256Text = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
RecordIdText = Annotated[str, StringConstraints(pattern=r"^PLANTGUARD-\d{5}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RunRequest(_Strict):
    """A maintenance request in plain words. It must name one asset tag, e.g. VPW-CONV-BELT-01."""

    request: Annotated[str, StringConstraints(max_length=MAX_REQUEST_CHARS)] = Field(
        description="The request as the operator wrote it (at most 4000 characters).")
    source: Literal["operator_report", "shift_log", "sensor_alarm", "inspection"] = "operator_report"


class ApproveRequest(_Strict):
    """Approve exactly what the run shows: its record ID, its recommendation hash and - when the run has a procurement
    draft that can be confirmed - its draft hash. Copy them from GET /runs/{run_id}; nothing is filled in."""

    record_id: RecordIdText
    recommendation_hash: Sha256Text
    approver: Annotated[str, StringConstraints(min_length=1, max_length=MAX_NAME_CHARS)] = Field(
        description="Your name. Recorded for audit; it is not authentication.")
    draft_hash: Sha256Text | None = None
    note: Annotated[str, StringConstraints(max_length=MAX_DETAIL_CHARS)] = ""


class RejectRequest(_Strict):
    record_id: RecordIdText
    recommendation_hash: Sha256Text
    approver: Annotated[str, StringConstraints(min_length=1, max_length=MAX_NAME_CHARS)]
    reason: Annotated[str, StringConstraints(min_length=1, max_length=MAX_DETAIL_CHARS)]


class ErrorBody(_Strict):
    ok: Literal[False] = False
    error: str
    reason: str | None = None
    message: str


class RunCreated(BaseModel):
    """What POST /runs returns. ``started`` is True only when a workflow run was started. ``sequence`` is the record
    number of a started run and None when the front door clarified or refused (Phase 1 fix E-01: no number is used)."""

    ok: bool = True
    started: bool
    front_door: dict[str, Any]
    sequence: int | None
    submitted_at: str
    run: dict[str, Any] | None = None
    waiting: bool = False
    request: dict[str, Any] | None = None
    invocations: int = 0
    reliability: dict[str, Any] | None = None
