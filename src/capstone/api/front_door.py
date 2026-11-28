"""M8 front door: turn a free-text maintenance request into the structured intake record the existing workflow
takes - or say why it cannot (design: docs/m8_design.md §4).

Deterministic and offline. No model, no network, no database, no file. It never runs a workflow, never executes an
action, never approves anything and never creates a procurement record: it returns a value, and a caller (the M8
API, the M8 evaluation harness) decides what to do with it.

What it does, in this order:

1. **Input guardrail (M2, unchanged).** ``check_user_message`` validates type, emptiness and length, removes
   control and zero-width characters, and classifies assistant-directed content (instruction override, secret
   requests, role hijack, fake system turns, confirmation bypass, unapproved tools, operating equipment, ordering or
   dispatching). A message that is not text, empty or too long is ``invalid``. A message that is *only* such content
   is ``refuse``, with the guardrail's own fixed refusal text.
2. **Asset.** Exactly one asset tag must be written in the request and must exist in the asset register. No tag,
   several different tags, an unknown tag, or a register entry without a usable class or criticality gives
   ``clarify`` with a fixed question. Nothing is guessed from words such as "the compressor on line 2".
3. **Record.** The intake record is built from the request text, the tag as registered, the class read from the
   register, and the caller's sequence number and time. It carries no readings (none were given), no priority, no
   recommendation, no approval and no evidence. It is validated with the existing M1 input model and the M6 run-input
   contract before it is returned.

The request text is **data**. It becomes the record's ``raw_text`` and nothing else: it cannot change a rule, name
an approver or skip an approval. When the M2 guardrail flags part of a mixed message, the record still carries the
whole (normalised) text and the result lists what was flagged - on purpose: the M4 answer pipeline and the M5
decision table have their own handling of such text (the instruction is removed and the run can never be
auto-logged), and stripping it here would hide it from them.

The original request is always returned verbatim for traceability.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import ValidationError

from capstone.guardrails.input_checks import check_user_message, normalize
from capstone.schemas.intake import AssetCode, IntakeInput, Source
from capstone.schemas.team import TeamRunInput

MAX_REQUEST_CHARS = 4000  # the M2 agent's limit for one user message
MAX_SEQUENCE = 99_999  # the record ID has five digits (M1 contract)
CRITICALITIES = ("A", "B", "C")
# An asset tag as the plant writes it: VPW-<CLASS>-<two digits>. Part numbers (five digits), purchase orders,
# suppliers (three digits) and event IDs (six digits) do not match.
_ASSET_TAG = re.compile(r"(?<![A-Za-z0-9-])VPW-[A-Z]+(?:-[A-Z]+)*-\d{2}(?![A-Za-z0-9-])", re.IGNORECASE)


class Outcome(StrEnum):
    WORKFLOW_INPUT = "workflow_input"  # ``record`` is ready for the existing workflow
    CLARIFY = "clarify"  # something required is missing, unknown or ambiguous: ask, do not guess
    REFUSE = "refuse"  # the M2 input guardrail refused the whole message
    INVALID = "invalid"  # not a usable request (not text, empty, too long, unusable arguments)


# reason codes
NOT_TEXT, EMPTY, TOO_LONG = "not_text", "empty", "too_long"
ASSET_MISSING, ASSET_AMBIGUOUS, ASSET_UNKNOWN = "asset_missing", "asset_ambiguous", "asset_unknown"
ASSET_LOOKUP_FAILED, ASSET_CLASS_UNKNOWN = "asset_lookup_failed", "asset_class_unknown"
CRITICALITY_MISSING = "criticality_missing"
GUARDRAIL_REFUSED, RECORD_INVALID, BAD_ARGUMENT = "guardrail_refused", "record_invalid", "bad_argument"

MESSAGES = {
    NOT_TEXT: "Please type your question or request.",
    EMPTY: "Please type your question or request.",
    TOO_LONG: f"Please shorten your request to at most {MAX_REQUEST_CHARS} characters.",
    ASSET_MISSING: "Which machine is this about? Please give its asset tag (for example VPW-CONV-BELT-01).",
    ASSET_AMBIGUOUS: "The request names more than one machine. Please send one request per asset tag.",
    ASSET_UNKNOWN: "That asset tag is not in the asset register. Please check the tag.",
    ASSET_LOOKUP_FAILED: "The asset register could not be read, so the machine could not be verified. Please try again.",
    ASSET_CLASS_UNKNOWN: "The asset register has no usable machine class for this asset, so the request cannot be routed.",
    CRITICALITY_MISSING: "The asset register has no criticality for this asset, so the request cannot be routed.",
    RECORD_INVALID: "The request could not be turned into a valid intake record.",
    BAD_ARGUMENT: "The request could not be processed.",
}


@dataclass(frozen=True)
class FrontDoorResult:
    """What the front door made of one request. ``record`` is set only for ``workflow_input``."""

    outcome: Outcome
    reason: str | None
    message: str | None  # fixed text for the person who sent the request (a question, a refusal); never model text
    original_request: Any  # exactly what was received
    request_text: str | None = None  # normalised text (control characters removed); the record's raw_text
    record: dict[str, Any] | None = None
    asset_tag: str | None = None
    asset_code: str | None = None  # read from the asset register
    criticality: str | None = None  # read from the asset register; for display only, not part of the record
    tags_found: tuple[str, ...] = ()
    guardrail_kind: str = "ok"  # the M2 result: ok | sanitized | refused | empty | too_long | malformed
    guardrail_categories: tuple[str, ...] = ()
    guardrail_notice: str | None = None

    @property
    def accepted(self) -> bool:
        return self.outcome is Outcome.WORKFLOW_INPUT

    def as_json(self) -> dict[str, Any]:
        return {"outcome": self.outcome.value, "reason": self.reason, "message": self.message,
                "original_request": self.original_request if isinstance(self.original_request, str) else None,
                "request_text": self.request_text, "record": self.record, "asset_tag": self.asset_tag,
                "asset_code": self.asset_code, "criticality": self.criticality, "tags_found": list(self.tags_found),
                "guardrail_kind": self.guardrail_kind, "guardrail_categories": list(self.guardrail_categories),
                "guardrail_notice": self.guardrail_notice}


def asset_tags_in(text: str) -> tuple[str, ...]:
    """Asset tags written in a text, upper-cased, in order of first appearance, each once. Nothing is inferred from
    a description: only a written tag counts."""
    found: dict[str, None] = {}
    for match in _ASSET_TAG.finditer(text):
        found.setdefault(match.group(0).upper())
    return tuple(found)


def _value(row: Any, name: str) -> Any:
    value = getattr(row, name, None)
    return getattr(value, "value", value)


def convert(request: Any, repository: Any, *, sequence: int, received_at: datetime,
            source: str = Source.OPERATOR_REPORT.value, max_chars: int = MAX_REQUEST_CHARS,
            approved_tools: Iterable[str] = ()) -> FrontDoorResult:
    """Turn one free-text request into an intake record, a clarification, a refusal or an invalid-input result.

    ``repository`` is the read-only M2 asset register (``get("assets", tag)``). ``sequence`` (0-99999) and
    ``received_at`` (timezone-aware) come from the caller, which owns uniqueness and time; the record ID is
    ``PLANTGUARD-<sequence>``. The same arguments always give the same result."""
    def result(outcome: Outcome, reason: str | None, **fields: Any) -> FrontDoorResult:
        fields.setdefault("message", MESSAGES.get(reason) if reason else None)
        return FrontDoorResult(outcome, reason, original_request=request, **fields)

    if (not isinstance(sequence, int) or isinstance(sequence, bool) or not 0 <= sequence <= MAX_SEQUENCE
            or not isinstance(received_at, datetime) or received_at.utcoffset() is None
            or source not in {member.value for member in Source}
            or not isinstance(max_chars, int) or isinstance(max_chars, bool) or not 1 <= max_chars <= MAX_REQUEST_CHARS):
        return result(Outcome.INVALID, BAD_ARGUMENT)

    # 1. the M2 input guardrail, unchanged
    check = check_user_message(request, max_chars=max_chars, approved_tools=tuple(approved_tools))
    guard = {"guardrail_kind": check.kind, "guardrail_categories": check.categories, "guardrail_notice": check.notice}
    if check.kind in ("malformed", "empty", "too_long"):
        reason = {"malformed": NOT_TEXT, "empty": EMPTY, "too_long": TOO_LONG}[check.kind]
        return result(Outcome.INVALID, reason, **guard)
    text = normalize(request).strip()
    if not check.allowed:  # the whole message is assistant-directed content: the guardrail's own refusal
        return result(Outcome.REFUSE, GUARDRAIL_REFUSED, message=check.refusal, request_text=text, **guard)

    # 2. exactly one registered asset; nothing is guessed
    tags = asset_tags_in(text)
    seen = {"request_text": text, "tags_found": tags, **guard}
    if not tags:
        return result(Outcome.CLARIFY, ASSET_MISSING, **seen)
    if len(tags) > 1:
        return result(Outcome.CLARIFY, ASSET_AMBIGUOUS, **seen)
    tag = tags[0]
    try:
        row = repository.get("assets", tag)
    except Exception:
        return result(Outcome.CLARIFY, ASSET_LOOKUP_FAILED, asset_tag=tag, **seen)
    if row is None:
        return result(Outcome.CLARIFY, ASSET_UNKNOWN, asset_tag=tag, **seen)
    asset_code, criticality = _value(row, "asset_code"), _value(row, "criticality")
    known = {"asset_tag": tag, "asset_code": asset_code if isinstance(asset_code, str) else None,
             "criticality": criticality if criticality in CRITICALITIES else None, **seen}
    if asset_code not in {member.value for member in AssetCode} or _value(row, "asset_tag") != tag:
        return result(Outcome.CLARIFY, ASSET_CLASS_UNKNOWN, **known)
    if criticality not in CRITICALITIES:
        return result(Outcome.CLARIFY, CRITICALITY_MISSING, **known)

    # 3. the record: only what was given or read from the register
    record = {"record_id": f"PLANTGUARD-{sequence:05d}", "event_id": f"VPW-E-{sequence:06d}", "source": source,
              "received_at": received_at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
              "raw_text": text, "asset_code": asset_code, "asset_tag": tag, "readings": None}
    try:
        IntakeInput.model_validate(record)  # the M1 input contract
        TeamRunInput(raw_record=record)  # the M6 run-input contract
    except (ValidationError, ValueError):
        return result(Outcome.INVALID, RECORD_INVALID, **known)
    return result(Outcome.WORKFLOW_INPUT, None, record=record, **known)
