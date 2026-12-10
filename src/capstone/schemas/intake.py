"""PlantGuard M1 intake schemas and deterministic intake checks.

Layers, kept separate on purpose:
- IntakeInput: a validated raw record without answer keys. parse_intake() splits them off,
  including the ground_truth block nested inside readings (PLANTGUARD-00087).
- DeterministicChecks: reading status, missing fields and quality flags, computed by code.
- TextExtraction: what the LLM reads out of raw_text. Validated here, produced elsewhere.
- MaintenanceEvent: identity + checks + extraction (+ optional assessment), from build_event().
- IntakeResult: the explicit success-or-failure value the intake agent returns.

Thresholds come from configs/app.yaml through IntakeRules; none are defined here. The asset
classes that have a pressure system are passed in by the caller (from asset_classes.csv).
This module does no I/O and never calls an LLM.
"""

from __future__ import annotations

import copy
import logging
import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    model_validator,
)

from capstone.settings import IntakeConfig

logger = logging.getLogger(__name__)

RECORD_ID_PATTERN = r"^PLANTGUARD-\d{5}$"
EVENT_ID_PATTERN = r"^VPW-E-\d{6}$"
ASSET_TAG_PATTERN = r"^VPW-[A-Z]+(?:-[A-Z]+)*-\d{2}$"

ReadingName = Literal["vibration_mm_s", "temp_c", "pressure_bar", "current_a"]
MissingField = Literal["vibration_mm_s", "temp_c", "pressure_bar", "current_a", "readings"]
READING_FIELDS: tuple[ReadingName, ...] = ("vibration_mm_s", "temp_c", "pressure_bar", "current_a")

NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Source(StrEnum):
    SENSOR_ALARM = "sensor_alarm"
    OPERATOR_REPORT = "operator_report"
    SHIFT_LOG = "shift_log"
    INSPECTION = "inspection"


class AssetCode(StrEnum):
    CNC_MILL = "CNC-MILL"
    HYD_PRESS = "HYD-PRESS"
    CONV_BELT = "CONV-BELT"
    AIR_COMP = "AIR-COMP"
    IND_OVEN = "IND-OVEN"
    PUMP_CENT = "PUMP-CENT"
    ROBOT_WELD = "ROBOT-WELD"
    CHILLER = "CHILLER"


class Priority(StrEnum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class ReadingStatus(StrEnum):
    OK = "ok"
    NOT_REPORTED = "not_reported"
    NOT_APPLICABLE = "not_applicable"
    SENSOR_FAULT = "sensor_fault"
    IMPLAUSIBLE = "implausible"


class QualityFlagCode(StrEnum):
    READINGS_ABSENT = "READINGS_ABSENT"
    READING_NOT_REPORTED = "READING_NOT_REPORTED"
    SENSOR_FAULT_VALUE = "SENSOR_FAULT_VALUE"
    PHYSICALLY_IMPOSSIBLE = "PHYSICALLY_IMPOSSIBLE"
    PRESSURE_NOT_APPLICABLE = "PRESSURE_NOT_APPLICABLE"
    ASSET_CODE_TAG_MISMATCH = "ASSET_CODE_TAG_MISMATCH"
    TEXT_READING_MISMATCH = "TEXT_READING_MISMATCH"
    TEXT_ASSET_MISMATCH = "TEXT_ASSET_MISMATCH"
    CONTRADICTION = "CONTRADICTION"


class FlagOrigin(StrEnum):
    RULE = "rule"
    LLM = "llm"


class ResultStatus(StrEnum):
    OK = "ok"
    FAILED = "failed"


_LLM_FLAG_CODES = frozenset({QualityFlagCode.CONTRADICTION})


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class IntakeDataError(ValueError):
    """A raw record cannot be split into input and labels safely."""


# --- configuration-derived rules ---------------------------------------------------------


class IntakeRules(_Frozen):
    """Intake thresholds from configs/app.yaml plus the asset classes with a pressure system."""

    config: IntakeConfig
    pressure_classes: frozenset[AssetCode]

    @classmethod
    def from_config(cls, config: IntakeConfig, pressure_classes: Iterable[str]) -> IntakeRules:
        return cls(config=config, pressure_classes=frozenset(AssetCode(c) for c in pressure_classes))


# --- input -------------------------------------------------------------------------------


class Readings(_Frozen):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    vibration_mm_s: float | None = None
    temp_c: float | None = None
    pressure_bar: float | None = None
    current_a: float | None = None


class IntakeInput(_Frozen):
    """A raw intake record as received, without any answer key.

    Validate through parse_intake() so the reference-date and length rules are applied.
    """

    record_id: str = Field(pattern=RECORD_ID_PATTERN)
    event_id: str = Field(pattern=EVENT_ID_PATTERN)  # not unique across records
    source: Source
    received_at: AwareDatetime
    raw_text: NonEmptyText
    asset_code: AssetCode
    asset_tag: str = Field(pattern=ASSET_TAG_PATTERN)
    readings: Readings | None

    @model_validator(mode="after")
    def _apply_rules(self, info: ValidationInfo) -> IntakeInput:
        rules: IntakeRules | None = (info.context or {}).get("rules")
        if rules is None:
            return self
        received = self.received_at.astimezone(UTC).date()
        if received > rules.config.reference_date:
            raise ValueError(
                f"received_at {received} is after the reference date {rules.config.reference_date}"
            )
        if len(self.raw_text) > rules.config.max_raw_text_chars:
            raise ValueError(f"raw_text exceeds {rules.config.max_raw_text_chars} characters")
        return self

    def model_input(self) -> dict[str, Any]:
        """The only fields an LLM may see. Built from an explicit allow-list."""
        return {
            "source": self.source.value,
            "received_at": self.received_at.isoformat(),
            "asset_code": self.asset_code.value,
            "asset_tag": self.asset_tag,
            "raw_text": self.raw_text,
            "readings": None if self.readings is None else self.readings.model_dump(),
        }


class GroundTruthLabels(_Frozen):
    """Answer key for evaluation only. Never part of model input."""

    priority: Priority
    probable_fault: str
    safety_critical: bool
    requires_permit: bool
    missing_fields: list[MissingField]


def parse_intake(
    raw: Mapping[str, Any], rules: IntakeRules
) -> tuple[IntakeInput, GroundTruthLabels | None]:
    """Split a raw record into model-safe input and its labels, then validate the input.

    Removes ground_truth from the top level and from inside readings. The caller's mapping is
    not modified. Raises IntakeDataError for conflicting labels and ValidationError for invalid
    input.
    """
    record = copy.deepcopy(dict(raw))
    labels_raw = record.pop("ground_truth", None)
    readings = record.get("readings")
    if isinstance(readings, dict) and "ground_truth" in readings:
        nested = readings.pop("ground_truth")
        if labels_raw is not None:
            raise IntakeDataError(
                f"{record.get('record_id')}: ground_truth found both at top level and in readings"
            )
        logger.warning("%s: ground_truth was nested inside readings; moved to labels", record.get("record_id"))
        labels_raw = nested
    labels = None if labels_raw is None else GroundTruthLabels.model_validate(labels_raw)
    intake = IntakeInput.model_validate(record, context={"rules": rules})
    return intake, labels


# --- deterministic checks ------------------------------------------------------------------


class QualityFlag(_Frozen):
    code: QualityFlagCode
    field: ReadingName | Literal["asset", "other"] | None = None
    origin: FlagOrigin
    detail: NonEmptyText

    @model_validator(mode="after")
    def _origin_matches_code(self) -> QualityFlag:
        expected = FlagOrigin.LLM if self.code in _LLM_FLAG_CODES else FlagOrigin.RULE
        if self.origin is not expected:
            raise ValueError(f"{self.code} must have origin {expected}")
        return self


class ReadingStatuses(_Frozen):
    vibration_mm_s: ReadingStatus
    temp_c: ReadingStatus
    pressure_bar: ReadingStatus
    current_a: ReadingStatus


class DeterministicChecks(_Frozen):
    """Results of code-only checks on an IntakeInput. No LLM involvement."""

    reading_status: ReadingStatuses
    missing_fields: list[MissingField]
    quality_flags: tuple[QualityFlag, ...]

    @model_validator(mode="after")
    def _rule_flags_only(self) -> DeterministicChecks:
        if any(f.origin is not FlagOrigin.RULE for f in self.quality_flags):
            raise ValueError("deterministic checks may only contain rule flags")
        return self


def _rule_flag(code: QualityFlagCode, field: str | None, detail: str) -> QualityFlag:
    return QualityFlag(code=code, field=field, origin=FlagOrigin.RULE, detail=detail)


def _physics_problem(name: ReadingName, value: float, rules: IntakeRules) -> str | None:
    p = rules.config.plausibility
    if name == "temp_c" and value <= p.temp_c_must_exceed:
        return f"temp_c {value} is at or below absolute zero ({p.temp_c_must_exceed})"
    if name == "vibration_mm_s" and not p.vibration_mm_s_min <= value <= p.vibration_mm_s_max:
        return f"vibration_mm_s {value} is outside {p.vibration_mm_s_min}..{p.vibration_mm_s_max}"
    if name == "current_a" and value < p.current_a_min:
        return f"current_a {value} is below {p.current_a_min}"
    if name == "pressure_bar" and value < p.pressure_bar_min:
        return f"pressure_bar {value} is below {p.pressure_bar_min}"
    return None


def check_readings(intake: IntakeInput, rules: IntakeRules) -> DeterministicChecks:
    """Classify each reading, list missing fields and raise rule-based quality flags."""
    statuses: dict[str, ReadingStatus] = {}
    missing: list[MissingField] = []
    flags: list[QualityFlag] = []
    has_pressure = intake.asset_code in rules.pressure_classes

    if intake.asset_code.value not in intake.asset_tag:
        flags.append(
            _rule_flag(
                QualityFlagCode.ASSET_CODE_TAG_MISMATCH,
                "asset",
                f"asset_tag {intake.asset_tag} does not belong to asset_code {intake.asset_code.value}",
            )
        )
    if intake.readings is None:
        missing.append("readings")
        flags.append(_rule_flag(QualityFlagCode.READINGS_ABSENT, None, "no readings were reported"))

    for name in READING_FIELDS:
        value = None if intake.readings is None else getattr(intake.readings, name)
        applicable = name != "pressure_bar" or has_pressure
        if value is None:
            if not applicable:
                statuses[name] = ReadingStatus.NOT_APPLICABLE
            else:
                statuses[name] = ReadingStatus.NOT_REPORTED
                if intake.readings is not None:
                    missing.append(name)
                    flags.append(
                        _rule_flag(QualityFlagCode.READING_NOT_REPORTED, name, f"{name} was not reported")
                    )
        elif not applicable:
            statuses[name] = ReadingStatus.IMPLAUSIBLE
            flags.append(
                _rule_flag(
                    QualityFlagCode.PRESSURE_NOT_APPLICABLE,
                    name,
                    f"{intake.asset_code.value} has no pressure system but reported {value} bar",
                )
            )
        elif any(math.isclose(value, code, abs_tol=1e-9) for code in rules.config.sensor_error_codes):
            statuses[name] = ReadingStatus.SENSOR_FAULT
            flags.append(
                _rule_flag(QualityFlagCode.SENSOR_FAULT_VALUE, name, f"{name} {value} is a sensor error code")
            )
        elif (problem := _physics_problem(name, value, rules)) is not None:
            statuses[name] = ReadingStatus.IMPLAUSIBLE
            flags.append(_rule_flag(QualityFlagCode.PHYSICALLY_IMPOSSIBLE, name, problem))
        else:
            statuses[name] = ReadingStatus.OK

    return DeterministicChecks(
        reading_status=ReadingStatuses(**statuses), missing_fields=missing, quality_flags=tuple(flags)
    )


# --- LLM extraction ----------------------------------------------------------------------


class Contradiction(_Frozen):
    field: ReadingName | Literal["asset", "other"]
    description: NonEmptyText


class TextExtraction(_Frozen):
    """What the LLM reads from raw_text. Values exactly as stated; null when not stated."""

    text_readings: Readings = Field(default_factory=Readings)
    text_asset_reference: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    contradictions: list[Contradiction] = Field(default_factory=list)


class ProvisionalAssessment(_Frozen):
    """Ungrounded LLM triage. Not an explicit M1 requirement; never used for decisions."""

    priority: Priority
    safety_critical: bool
    requires_permit: bool
    probable_fault: NonEmptyText


class AssessedExtraction(TextExtraction):
    """TextExtraction plus a provisional assessment, requested only when enabled in config."""

    assessment: ProvisionalAssessment


def extraction_model(rules: IntakeRules) -> type[TextExtraction]:
    """The structured-output model the LLM must return under the current configuration."""
    return AssessedExtraction if rules.config.assessment_enabled else TextExtraction


_TEXT_ASSET = re.compile(r"^(?:VPW[-_ ]?)?([A-Z]+(?:[-_ ][A-Z]+)*)[-_ ]?0*(\d{1,2})$")


def resolve_text_asset(reference: str) -> str | None:
    """Map a reference such as 'chiller 3' or 'CNC_MILL_01' to a tag; None when unclear."""
    match = _TEXT_ASSET.match(reference.strip().upper())
    if match is None:
        return None
    code = re.sub(r"[_ ]", "-", match.group(1))
    if code not in {c.value for c in AssetCode}:
        return None
    return f"VPW-{code}-{int(match.group(2)):02d}"


def reconcile(intake: IntakeInput, extraction: TextExtraction, rules: IntakeRules) -> tuple[QualityFlag, ...]:
    """Compare the LLM extraction with the structured input. Rule flags plus LLM contradictions."""
    flags: list[QualityFlag] = []
    tolerance = rules.config.text_reading_tolerance
    for name in READING_FIELDS:
        stated = getattr(extraction.text_readings, name)
        if stated is None:
            continue
        recorded = None if intake.readings is None else getattr(intake.readings, name)
        if recorded is None:
            flags.append(
                _rule_flag(
                    QualityFlagCode.TEXT_READING_MISMATCH,
                    name,
                    f"text states {name} {stated} but no structured value was reported",
                )
            )
        elif abs(stated - recorded) > tolerance * max(abs(stated), abs(recorded)):
            flags.append(
                _rule_flag(
                    QualityFlagCode.TEXT_READING_MISMATCH,
                    name,
                    f"text states {name} {stated} but the reading is {recorded}",
                )
            )
    if extraction.text_asset_reference:
        resolved = resolve_text_asset(extraction.text_asset_reference)
        if resolved is not None and resolved != intake.asset_tag:
            flags.append(
                _rule_flag(
                    QualityFlagCode.TEXT_ASSET_MISMATCH,
                    "asset",
                    f"text names {resolved} but the record is for {intake.asset_tag}",
                )
            )
    for item in extraction.contradictions:
        flags.append(
            QualityFlag(
                code=QualityFlagCode.CONTRADICTION,
                field=item.field,
                origin=FlagOrigin.LLM,
                detail=item.description,
            )
        )
    return tuple(flags)


# --- output ------------------------------------------------------------------------------


class MaintenanceEvent(_Frozen):
    """A reconciled maintenance event. Identity and readings are copied from the input."""

    record_id: str = Field(pattern=RECORD_ID_PATTERN)
    event_id: str = Field(pattern=EVENT_ID_PATTERN)
    source: Source
    received_at: AwareDatetime
    asset_code: AssetCode
    asset_tag: str = Field(pattern=ASSET_TAG_PATTERN)
    readings: Readings
    readings_reported: bool
    checks: DeterministicChecks
    extraction: TextExtraction
    reconciliation_flags: tuple[QualityFlag, ...] = ()
    assessment: ProvisionalAssessment | None = None

    @property
    def quality_flags(self) -> tuple[QualityFlag, ...]:
        return self.checks.quality_flags + self.reconciliation_flags


def build_event(intake: IntakeInput, extraction: TextExtraction, rules: IntakeRules) -> MaintenanceEvent:
    """Assemble a MaintenanceEvent. The assessment is kept only when enabled in config."""
    assessment = None
    if rules.config.assessment_enabled and isinstance(extraction, AssessedExtraction):
        assessment = extraction.assessment
    base = TextExtraction.model_validate(extraction.model_dump(include=set(TextExtraction.model_fields)))
    return MaintenanceEvent(
        record_id=intake.record_id,
        event_id=intake.event_id,
        source=intake.source,
        received_at=intake.received_at,
        asset_code=intake.asset_code,
        asset_tag=intake.asset_tag,
        readings=intake.readings or Readings(),
        readings_reported=intake.readings is not None,
        checks=check_readings(intake, rules),
        extraction=base,
        reconciliation_flags=reconcile(intake, base, rules),
        assessment=assessment,
    )


class Usage(_Frozen):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    latency_seconds: float | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)
    # The provider's own model identifier and fingerprint per received reply, in attempt order, as the
    # gateway saw them (LiteLLM response.model / response.system_fingerprint). Empty when not reported
    # and in every result written before 2026-12-10; such lines still validate.
    served_models: tuple[str, ...] = ()
    system_fingerprints: tuple[str, ...] = ()


class IntakeResult(_Frozen):
    """Explicit outcome of processing one record: a validated event or a failure with reasons."""

    record_id: str = Field(min_length=1)
    status: ResultStatus
    event: MaintenanceEvent | None = None
    errors: tuple[str, ...] = ()
    attempts: int = Field(default=0, ge=0)
    model: str | None = None
    usage: Usage | None = None

    @model_validator(mode="after")
    def _consistent(self) -> IntakeResult:
        if self.status is ResultStatus.OK:
            if self.event is None:
                raise ValueError("an ok result needs an event")
            if self.event.record_id != self.record_id:
                raise ValueError("event.record_id does not match record_id")
        elif self.event is not None or not self.errors:
            raise ValueError("a failed result needs errors and no event")
        return self

    @classmethod
    def succeeded(
        cls, event: MaintenanceEvent, *, attempts: int, model: str | None = None, usage: Usage | None = None
    ) -> IntakeResult:
        return cls(
            record_id=event.record_id,
            status=ResultStatus.OK,
            event=event,
            attempts=attempts,
            model=model,
            usage=usage,
        )

    @classmethod
    def failed(
        cls,
        record_id: str,
        errors: Iterable[str],
        *,
        attempts: int = 0,
        model: str | None = None,
        usage: Usage | None = None,
    ) -> IntakeResult:
        return cls(
            record_id=record_id,
            status=ResultStatus.FAILED,
            errors=tuple(errors),
            attempts=attempts,
            model=model,
            usage=usage,
        )
