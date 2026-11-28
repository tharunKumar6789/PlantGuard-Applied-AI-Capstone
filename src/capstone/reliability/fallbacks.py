"""M7 explicit safe fallbacks and escalation (owner decisions M7-D7, D8).

When an external dependency cannot be reached after its bounded retries, or its circuit breaker is open, the system
does **not** guess, does not reuse an old value and takes no automatic action. It records a ``FallbackRecord`` and the
run goes to a human:

- **Sensor feed** unavailable: the run has no sensor summary. The asset class's configured alarm limits are attached
  as the conservative *reference* for the human reviewer (what a reading would have been compared with). They are a
  reference only: nothing is computed from them and no reading is invented.
- **ERP / inventory** unavailable: no purchase line is drafted for the part and nothing is bought.

The only action a fallback ever names is ``human_review``. This module decides nothing about routing: the M5 decision
table already sends a run with a failed sensor lookup to human approval, and the M6 reviewer escalates a failed
lookup. The record makes the fallback explicit and traceable.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

HUMAN_REVIEW = "human_review"
ALARM_LIMIT_FIELDS = ("vibration_warning_mm_s", "vibration_trip_mm_s", "temp_warning_c", "temp_trip_c",
                      "pressure_nominal_bar", "pressure_low_alarm_bar")
_ALWAYS_SET = ALARM_LIMIT_FIELDS[:4]  # every asset class has vibration and temperature limits


class Dependency(StrEnum):
    SENSOR_FEED = "sensor_feed"
    ERP = "erp"


class FallbackReason(StrEnum):
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    RETRIES_EXHAUSTED = "retries_exhausted"
    CIRCUIT_OPEN = "circuit_open"


@dataclass(frozen=True)
class FallbackRecord:
    """One fallback that was taken. ``reference`` is set for the sensor feed only (the alarm limits, or None when
    the asset class is not known); ``subject`` is the asset tag or the part number the call was about."""

    dependency: Dependency
    reason: FallbackReason
    attempts: int
    action: str = HUMAN_REVIEW
    subject: str | None = None
    asset_code: str | None = None
    reference: Mapping[str, float | int | None] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.dependency, Dependency) or not isinstance(self.reason, FallbackReason):
            raise ValueError("a fallback names its dependency and its reason")
        if self.action != HUMAN_REVIEW:
            raise ValueError("the only fallback action is human review")
        if not isinstance(self.attempts, int) or isinstance(self.attempts, bool) or self.attempts < 0:
            raise ValueError("attempts is a count")
        if self.reason is FallbackReason.CIRCUIT_OPEN and self.attempts != 0:
            raise ValueError("an open circuit means no call was made")
        if self.reason is not FallbackReason.CIRCUIT_OPEN and self.attempts < 1:
            raise ValueError("a failed call was attempted at least once")
        if self.reference is not None:
            if self.dependency is not Dependency.SENSOR_FEED:
                raise ValueError("alarm limits are the reference for the sensor feed only")
            if set(self.reference) != set(ALARM_LIMIT_FIELDS):
                raise ValueError("the reference holds exactly the alarm-limit fields")

    def as_attributes(self) -> dict[str, Any]:
        """Flat, plain values for a trace span or a report line."""
        attributes: dict[str, Any] = {"fallback_dependency": self.dependency.value, "fallback_reason": self.reason.value,
                                      "fallback_action": self.action, "fallback_attempts": self.attempts,
                                      "fallback_subject": self.subject, "asset_code": self.asset_code,
                                      "reference_available": self.reference is not None}
        if self.reference is not None:
            attributes.update({f"limit_{name}": self.reference[name] for name in ALARM_LIMIT_FIELDS})
        return attributes

    def summary(self) -> str:
        """One line for an operator."""
        text = (f"{self.dependency.value} {self.reason.value} after {self.attempts} attempt(s)"
                if self.attempts else f"{self.dependency.value}: circuit open, no call made")
        text += f"; action: {self.action}"
        if self.dependency is Dependency.SENSOR_FEED:
            if self.reference is None:
                text += "; alarm limits: not available for this asset"
            else:
                limits = ", ".join(f"{name}={self.reference[name]}" for name in ALARM_LIMIT_FIELDS
                                   if self.reference[name] is not None)
                text += f"; alarm limits of {self.asset_code} for reference only: {limits}"
        return text


def alarm_limit_reference(asset_class: Any) -> dict[str, float | int | None] | None:
    """The alarm limits of an ``asset_classes`` row (a mapping or an object with those attributes) as a plain dict,
    or None when there is no row or a limit is missing or not a number. Nothing is defaulted or estimated."""
    if asset_class is None:
        return None
    reference: dict[str, float | int | None] = {}
    for name in ALARM_LIMIT_FIELDS:
        if isinstance(asset_class, Mapping):
            if name not in asset_class:
                return None
            value = asset_class[name]
        else:
            if not hasattr(asset_class, name):
                return None
            value = getattr(asset_class, name)
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            return None
        reference[name] = value
    if any(reference[name] is None for name in _ALWAYS_SET):
        return None
    return reference


def sensor_fallback(reason: FallbackReason, attempts: int, *, asset_tag: str | None, asset_code: str | None = None,
                    asset_class: Any = None) -> FallbackRecord:
    """The fallback for a sensor feed that could not be read: human review, with the alarm limits for reference."""
    return FallbackRecord(Dependency.SENSOR_FEED, reason, attempts, subject=asset_tag, asset_code=asset_code,
                          reference=alarm_limit_reference(asset_class))


def erp_fallback(reason: FallbackReason, attempts: int, *, part_number: str | None) -> FallbackRecord:
    """The fallback for an inventory or purchase-order lookup that could not be made: no line, human review."""
    return FallbackRecord(Dependency.ERP, reason, attempts, subject=part_number)
