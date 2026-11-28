"""Typed records for persistent memory (M3 Phase 4a).

Design: docs/m3_phase4_memory_proposal.md (§2, §3, §10). These models describe what the SQLite store holds and
what recall returns; they never decide anything themselves. Owner identity always comes from a MemoryContext
built by the caller, never from model output.
"""

from __future__ import annotations

import re
import uuid
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator

USER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
SUBJECT_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9 _./-]{0,63}$")


class Namespace(StrEnum):
    USER = "user"  # private to one user
    PLANT = "plant"  # shared, read-only, seeded from plant data


class MemoryKind(StrEnum):
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"


class SubjectKind(StrEnum):
    ASSET_TAG = "asset_tag"  # a registry tag, e.g. VPW-PUMP-CENT-02
    ASSET_CLASS = "asset_class"  # a registry class, e.g. PUMP-CENT
    USER_NAMED = "user_named"  # as the user named it, e.g. P-101 (never mapped to a tag)
    PLANT = "plant"
    NONE = "none"


class Provenance(StrEnum):
    # There is deliberately no "assistant_derived": model wording can never become memory.
    USER_STATED = "user_stated"
    TOOL_RESULT = "tool_result"
    SYSTEM_SEED = "system_seed"
    DOCUMENT = "document"


class Verification(StrEnum):
    VERIFIED = "verified"  # quote and every field grounded in the user's message at write time
    NOT_APPLICABLE = "not_applicable"  # seed, tool result, document


class RecordStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    DELETED = "deleted"


class FactAttribute(StrEnum):
    """Controlled vocabulary for semantic facts."""

    CRITICALITY = "criticality"
    CONDITION = "condition"
    LOCATION = "location"
    PREFERENCE = "preference"
    NOTE = "note"


class EventType(StrEnum):
    PART_REPLACED = "part_replaced"
    MAINTENANCE_PERFORMED = "maintenance_performed"
    INSPECTION = "inspection"
    FAILURE_OBSERVED = "failure_observed"
    WORK_ORDER = "work_order"
    REVIEW_REQUESTED = "review_requested"  # system only: after a confirmed human-review request
    SESSION_DIGEST = "session_digest"  # system only: one per session, updated in place


USER_EVENT_TYPES = frozenset({EventType.PART_REPLACED, EventType.MAINTENANCE_PERFORMED, EventType.INSPECTION,
                              EventType.FAILURE_OBSERVED, EventType.WORK_ORDER})


class TaskType(StrEnum):
    MAINTENANCE = "maintenance"
    INSPECTION = "inspection"
    REPAIR = "repair"
    ISOLATION = "isolation"


class ScopeKind(StrEnum):
    ALL = "all"
    ASSET_CLASS = "asset_class"
    SUBJECT = "subject"


class MemoryContext(BaseModel):
    """Who is acting, bound by the caller (the model never supplies it)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: str
    session_id: str

    @field_validator("user_id")
    @classmethod
    def _user_id(cls, value: str) -> str:
        if not USER_ID_PATTERN.fullmatch(value):
            raise ValueError("user_id must be 2-64 lowercase letters, digits, '-' or '_'")
        return value

    @field_validator("session_id")
    @classmethod
    def _session_id(cls, value: str) -> str:
        return str(uuid.UUID(value))


class ProcedureStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    step_no: int = Field(ge=1, le=50)
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(default="", max_length=1000)


class ProcedureTrigger(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    task_type: TaskType
    scope_kind: ScopeKind
    scope_value: str | None = None


class MemoryRecord(BaseModel):
    """One row of memory_records."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    memory_id: str
    namespace: Namespace
    owner_user_id: str | None
    kind: MemoryKind
    subject_kind: SubjectKind
    subject_id: str
    attribute: str
    content: str
    data_json: str = "{}"
    occurred_at: str | None = None
    session_id: str | None = None
    provenance: Provenance
    source_ref: str | None = None
    user_quote: str | None = None
    verification: Verification
    status: RecordStatus
    version: int = 1
    supersedes_id: str | None = None
    content_sha256: str
    created_at: str
    updated_at: str
    expires_at: str | None = None
    last_recalled_at: str | None = None
    superseded_at: str | None = None


class WriteResult(BaseModel):
    """The outcome of one memory write. A rejection stores nothing."""

    model_config = ConfigDict(frozen=True)

    status: str  # stored | superseded | deleted | updated | duplicate | rejected
    memory_id: str | None = None
    reason: str | None = None  # machine-readable code for rejections, e.g. write_cap, not_grounded, pii
    detail: str | None = None

    @property
    def accepted(self) -> bool:
        """A write that changed memory (counts against the per-turn cap); duplicates and rejections do not."""
        return self.status in {"stored", "superseded", "deleted"}


class RecallItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    memory_id: str
    namespace: Namespace
    kind: MemoryKind
    group: str  # fact | procedure | event | plant_history
    subject_id: str
    attribute: str
    line: str  # exactly the text placed in the recall block
    tokens: int
    steps_condensed: bool = False  # all steps in order, titles only (budget); full text at the source
    steps_omitted: bool = False  # name and source only (budget)
    conflict: bool = False


class RecallResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: tuple[RecallItem, ...] = ()
    text: str = ""  # the labelled block, or "" when nothing is recalled
    tokens: int = 0
    budget_tokens: int = 0
    omitted: int = 0  # candidates left out because of the budget
    candidates: int = 0
