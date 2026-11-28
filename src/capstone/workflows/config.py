"""M5 workflow configuration: ``configs/workflow.yaml`` (a new file; no existing configuration file is touched).

Strict loader in the style of the M4 section loaders: unknown keys and out-of-range values are errors, so a typo can
never silently relax routing. Every list here is escalate-only (it can add human approval, never remove it).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from capstone.schemas.intake import Priority, QualityFlagCode

DEFAULT_WORKFLOW_CONFIG = Path("configs/workflow.yaml")
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TERM = re.compile(r"[A-Za-z][A-Za-z -]{1,39}")


class WorkflowConfigError(ValueError):
    """configs/workflow.yaml is missing, malformed or out of range."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise WorkflowConfigError(message)


def _strings(value: Any, name: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
    _check(isinstance(value, list) and 1 <= len(value) <= 50, f"{name} must be a list of 1 to 50 items")
    _check(all(isinstance(v, str) and pattern.fullmatch(v) for v in value), f"{name} has an invalid entry")
    _check(len({v.lower() for v in value}) == len(value), f"{name} cannot repeat an entry")
    return tuple(value)


def _integer(value: Any, name: str, low: int, high: int) -> int:
    _check(isinstance(value, int) and not isinstance(value, bool) and low <= value <= high,
           f"{name} must be an integer from {low} to {high}")
    return value


@dataclass(frozen=True)
class WorkflowConfig:
    safety_document_slugs: tuple[str, ...] = ("lockout-tagout", "permit-to-work")
    safety_terms: tuple[str, ...] = ("lockout", "tagout", "LOTO", "permit", "isolation", "zero energy",
                                     "safety-critical", "high voltage", "stored energy")
    identity_conflict_flags: tuple[str, ...] = ("ASSET_CODE_TAG_MISMATCH", "TEXT_ASSET_MISMATCH")
    triage_escalation_priorities: tuple[str, ...] = ("P1",)
    sensor_history_hours: int = 168
    history_limit: int = 10
    max_symptom_chars: int = 600

    def __post_init__(self) -> None:
        _strings(list(self.safety_document_slugs), "routing.safety_document_slugs", SLUG)
        _strings(list(self.safety_terms), "routing.safety_terms", TERM)
        flags = _strings(list(self.identity_conflict_flags), "routing.identity_conflict_flags", re.compile(r"[A-Z_]+"))
        _check(all(f in QualityFlagCode.__members__ for f in flags), "routing.identity_conflict_flags has an unknown flag")
        priorities = _strings(list(self.triage_escalation_priorities), "routing.triage_escalation_priorities",
                              re.compile(r"P[1-4]"))
        _check(all(p in Priority.__members__ for p in priorities), "routing.triage_escalation_priorities is invalid")
        _integer(self.sensor_history_hours, "context.sensor_history_hours", 1, 720)
        _integer(self.history_limit, "context.history_limit", 1, 50)
        _integer(self.max_symptom_chars, "recommendation.max_symptom_chars", 50, 1500)


_SECTIONS = {
    "routing": ("safety_document_slugs", "safety_terms", "identity_conflict_flags", "triage_escalation_priorities"),
    "context": ("sensor_history_hours", "history_limit"),
    "recommendation": ("max_symptom_chars",),
}


def load_workflow_config(path: Path | str = DEFAULT_WORKFLOW_CONFIG, root: Path | None = None) -> WorkflowConfig:
    from capstone.settings import PROJECT_ROOT

    file = Path(path)
    if not file.is_absolute():
        file = (Path(root) if root is not None else PROJECT_ROOT) / file
    try:
        raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    except OSError as error:
        raise WorkflowConfigError(f"cannot read {file.name}: {type(error).__name__}") from None
    except yaml.YAMLError:
        raise WorkflowConfigError(f"{file.name} is not valid YAML") from None
    _check(isinstance(raw, dict), f"{file.name} must be a mapping")
    _check(set(raw) == set(_SECTIONS), f"{file.name} must have exactly the sections {sorted(_SECTIONS)}")
    values: dict[str, Any] = {}
    for section, keys in _SECTIONS.items():
        block = raw[section]
        _check(isinstance(block, dict) and set(block) == set(keys), f"{section} must have exactly the keys {sorted(keys)}")
        for key in keys:
            if section == "routing":
                _check(isinstance(block[key], list), f"routing.{key} must be a list")
                values[key] = tuple(block[key])
            else:
                values[key] = block[key]
    try:
        return WorkflowConfig(**values)
    except TypeError:
        raise WorkflowConfigError(f"{file.name} has a value of the wrong type") from None
