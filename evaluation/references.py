"""Human-reviewed reference files for the parts of M1 the dataset has no answer key for.

Files live in evaluation/datasets/plantguard/, one JSON object per line:
- text_readings_reference.jsonl      the readings each raw_text actually states (null if none)
- contradiction_reference.jsonl      whether raw_text genuinely conflicts with the structured fields
- missing_fields_adjudications.jsonl optional corrections to the missing_fields answer key, each
                                      with a written reason; the original dataset is never edited

Only lines with review_status "confirmed" are scored. Drafts from scripts/make_review_worksheets.py
start as "proposed". The optional `context` block (raw text and readings) is there for the
reviewer; when present it must still match the record, so a reference cannot silently describe
other text. These files are evaluator-only: nothing in src/capstone or prompts/ reads them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from capstone.schemas.intake import RECORD_ID_PATTERN, MissingField, ReadingName, Readings

DEFAULT_REFERENCE_DIR = Path("evaluation") / "datasets" / "plantguard"
TEXT_READINGS_FILE = "text_readings_reference.jsonl"
CONTRADICTIONS_FILE = "contradiction_reference.jsonl"
ADJUDICATIONS_FILE = "missing_fields_adjudications.jsonl"

ReviewStatus = Literal["proposed", "confirmed"]
ContradictionLabel = Literal["genuine", "none", "ambiguous"]
ContradictionField = ReadingName | Literal["asset", "other"]


class ReferenceFileError(ValueError):
    """A reference file is malformed or does not match the dataset."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ReferenceContext(_Strict):
    """Reviewer convenience: what the reviewer saw. Never answer-key labels or model output."""

    source: str | None = None
    asset_tag: str | None = None
    raw_text: str
    readings: Readings | None = None
    candidates: list[str] = Field(default_factory=list)


class _Reviewed(_Strict):
    record_id: str = Field(pattern=RECORD_ID_PATTERN)
    reviewer: str | None = None
    review_status: ReviewStatus = "proposed"
    context: ReferenceContext | None = None

    @property
    def confirmed(self) -> bool:
        return self.review_status == "confirmed"

    @model_validator(mode="after")
    def _confirmed_needs_reviewer(self):
        if self.confirmed and not (self.reviewer or "").strip():
            raise ValueError("a confirmed reference needs a reviewer")
        return self


class TextReadingsReference(_Reviewed):
    readings: Readings = Field(default_factory=Readings)
    note: str = ""


class ContradictionReference(_Reviewed):
    label: ContradictionLabel | None = None
    fields: list[ContradictionField] = Field(default_factory=list)
    rationale: str = ""

    @model_validator(mode="after")
    def _label_rules(self):
        if self.confirmed and self.label is None:
            raise ValueError("a confirmed contradiction reference needs a label")
        if self.label == "genuine" and not self.fields:
            raise ValueError("a genuine contradiction needs at least one field")
        if self.label == "none" and self.fields:
            raise ValueError('label "none" cannot list fields')
        if self.confirmed and self.label in ("genuine", "ambiguous") and not self.rationale.strip():
            raise ValueError(f'a confirmed "{self.label}" label needs a rationale')
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("fields must not repeat")
        return self


class MissingFieldsAdjudication(_Reviewed):
    missing_fields: list[MissingField]
    rationale: str = Field(min_length=1)


Entry = TypeVar("Entry", bound=_Reviewed)


@dataclass(frozen=True)
class ReferenceFile(Generic[Entry]):
    path: Path
    sha256: str
    entries: dict[str, Entry] = field(default_factory=dict)

    @property
    def confirmed(self) -> dict[str, Entry]:
        return {rid: e for rid, e in self.entries.items() if e.confirmed}

    @property
    def proposed_ids(self) -> list[str]:
        return sorted(rid for rid, e in self.entries.items() if not e.confirmed)


def load_reference(
    path: Path, model: type[Entry], raw_texts: Mapping[str, str]
) -> ReferenceFile[Entry] | None:
    """Load and check one reference file. None when the file does not exist.

    raw_texts maps every dataset record_id to its raw_text; unknown ids, duplicates and context
    blocks that describe different text are errors.
    """
    if not path.exists():
        return None
    data = path.read_bytes()
    entries: dict[str, Entry] = {}
    for number, line in enumerate(data.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        where = f"{path.name} line {number}"
        try:
            entry = model.model_validate(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ReferenceFileError(f"{where}: not valid JSON ({exc.msg})") from None
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or 'line'}: {err['msg']}"
                for err in exc.errors(include_input=False, include_url=False)
            )
            raise ReferenceFileError(f"{where}: {problems}") from None
        if entry.record_id in entries:
            raise ReferenceFileError(f"{where}: duplicate record_id {entry.record_id}")
        if entry.record_id not in raw_texts:
            raise ReferenceFileError(f"{where}: {entry.record_id} is not in the dataset")
        if entry.context is not None and entry.context.raw_text != raw_texts[entry.record_id]:
            raise ReferenceFileError(f"{where}: context.raw_text does not match {entry.record_id} in the dataset")
        entries[entry.record_id] = entry
    return ReferenceFile(path=path, sha256=hashlib.sha256(data).hexdigest().upper(), entries=entries)
