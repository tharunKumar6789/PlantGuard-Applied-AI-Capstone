"""Simulated, idempotent actions for the M2 tools.

request_human_review records a request for a person to review something the agent must not
decide alone. It only appends one line to runtime/outputs/human_review_requests.jsonl: nothing
is approved, booked, assigned, dispatched or repaired, and no mock API table is touched.
Approval and rejection belong to the M5 workflow.

Idempotency: the review ID is derived from the request itself, "HR-" + the first 12 hex digits
(uppercase) of the SHA-256 of the canonical JSON {"asset_tag", "reason"} (the evaluator's
canonical-JSON convention). An identical request therefore always gets the same ID, also after a
restart, and is recorded only once.

Store: one JSON object per line, append-only. A final line cut off by a crash (no trailing
newline) is removed; any other unreadable or inconsistent line makes the store unusable
(DATA_UNAVAILABLE) rather than being skipped, so a request is never duplicated silently.

    run_tool(REQUEST_HUMAN_REVIEW,
             partial(request_human_review, repository=repo, store_path=review_store_path(settings)),
             arguments)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from capstone.schemas.response import ToolErrorCode
from capstone.schemas.tools import REVIEW_ID_PATTERN, RequestHumanReviewArgs, RequestHumanReviewResult, ReviewReason
from capstone.settings import Settings
from capstone.tools.repository import AssetTag, MockApiRepository
from capstone.tools.runner import ToolCallError

logger = logging.getLogger(__name__)

HUMAN_REVIEW_FILE = "human_review_requests.jsonl"
OUTPUTS_DIR = "outputs"
REVIEW_ID_HEX_DIGITS = 12


def review_store_path(settings: Settings) -> Path:
    """runtime/outputs/human_review_requests.jsonl, from the configured runtime_root."""
    return settings.runtime_root / OUTPUTS_DIR / HUMAN_REVIEW_FILE


def review_id_for(reason: str, asset_tag: str | None) -> str:
    """The same reason text and asset_tag always give the same ID."""
    canonical = json.dumps({"asset_tag": asset_tag, "reason": reason}, sort_keys=True, separators=(",", ":"))
    return "HR-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:REVIEW_ID_HEX_DIGITS].upper()


class StoredReview(BaseModel):
    """One line of the review store. requested_at is kept for the audit trail, not returned."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    review_id: str = Field(pattern=REVIEW_ID_PATTERN)
    status: Literal["pending"]
    reason: ReviewReason
    asset_tag: AssetTag | None
    requested_at: AwareDatetime


class ReviewStoreError(Exception):
    """The review store cannot be trusted; details are in the message, which is only logged."""


def request_human_review(
    args: RequestHumanReviewArgs,
    repository: MockApiRepository,
    store_path: Path,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RequestHumanReviewResult:
    """Record a pending review request once; a repeated identical request returns the existing one."""
    if args.asset_tag is not None and repository.get("assets", args.asset_tag) is None:
        raise ToolCallError(ToolErrorCode.NOT_FOUND, f"No machine with asset_tag {args.asset_tag} exists.", field="asset_tag")

    review_id = review_id_for(args.reason, args.asset_tag)
    try:
        stored = _read_store(Path(store_path))
    except ReviewStoreError as exc:
        logger.error("human review store %s is unusable: %s", store_path, exc)
        raise ToolCallError(
            ToolErrorCode.DATA_UNAVAILABLE,
            "The review request store is unavailable right now, so nothing was recorded. Tell the user to "
            "contact a supervisor directly.",
        ) from None

    existing = stored.get(review_id)
    if existing is not None:
        if (existing.reason, existing.asset_tag) != (args.reason, args.asset_tag):  # a hash collision: never merge
            logger.error("review id %s already belongs to a different request", review_id)
            raise ToolCallError(
                ToolErrorCode.DATA_UNAVAILABLE,
                "The review request could not be recorded safely. Tell the user to contact a supervisor directly.",
            )
        logger.info("human review %s already requested", review_id)
        return _result(existing, already_requested=True)

    record = StoredReview(
        review_id=review_id, status="pending", reason=args.reason, asset_tag=args.asset_tag, requested_at=now()
    )
    _append(Path(store_path), record)
    logger.info("human review %s requested", review_id)
    return _result(record, already_requested=False)


def _result(record: StoredReview, *, already_requested: bool) -> RequestHumanReviewResult:
    return RequestHumanReviewResult(
        review_id=record.review_id,
        status=record.status,
        already_requested=already_requested,
        reason=record.reason,
        asset_tag=record.asset_tag,
    )


def _read_store(path: Path) -> dict[str, StoredReview]:
    """All recorded requests by ID, after removing a final line cut off by a crash."""
    if not path.exists():
        return {}
    _drop_incomplete_final_line(path)
    stored: dict[str, StoredReview] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = StoredReview.model_validate_json(line)
        except ValidationError:
            raise ReviewStoreError(f"line {number} is not a valid review request") from None
        if record.review_id != review_id_for(record.reason, record.asset_tag):
            raise ReviewStoreError(f"line {number} has a review_id that does not match its content")
        if record.review_id in stored:
            raise ReviewStoreError(f"line {number} repeats review_id {record.review_id}")
        stored[record.review_id] = record
    return stored


def _drop_incomplete_final_line(path: Path) -> None:
    data = path.read_bytes()
    if not data or data.endswith(b"\n"):
        return
    keep = data.rfind(b"\n") + 1  # 0 when the file holds only the cut-off line
    logger.warning("removing an incomplete final line (%d bytes) from %s", len(data) - keep, path)
    with path.open("r+b") as fh:
        fh.truncate(keep)


def _append(path: Path, record: StoredReview) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record.model_dump(mode="json"), ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
