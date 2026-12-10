"""PlantGuard Log Intake agent (M1): one raw intake record in, one IntakeResult out.

Workflow per record:
1. parse_intake() validates the record and splits off any answer key. Labels are discarded here;
   only evaluation code reads them.
2. The prompt is rendered from IntakeInput.model_input(), an allow-list without labels or IDs.
3. llm.client.complete_structured() returns a validated TextExtraction (or AssessedExtraction
   when the assessment is enabled), repairing invalid replies a bounded number of times.
4. build_event() adds the deterministic reading checks and the reconciliation flags.

Invalid input and LLM failures become IntakeResult.failed(...) with safe error messages; this
module does not raise for them. No diagnosis, document retrieval or routing happens here.
"""

from __future__ import annotations

import csv
import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from capstone.llm.client import CompletionFn, CostFn, LLMUsage, Message, complete_structured
from capstone.schemas.intake import (
    IntakeDataError,
    IntakeInput,
    IntakeResult,
    IntakeRules,
    Usage,
    build_event,
    extraction_model,
    parse_intake,
)
from capstone.settings import ConfigError, Settings, get_settings

logger = logging.getLogger(__name__)

INTAKE_PLACEHOLDER = "{{INTAKE_JSON}}"
_ASSESSMENT_BLOCK = re.compile(r"<!-- ASSESSMENT:START -->(.*?)<!-- ASSESSMENT:END -->", re.DOTALL)
_SECTION = re.compile(r"^## (System|User)\s*$", re.MULTILINE)
UNKNOWN_RECORD_ID = "<unknown>"


@dataclass(frozen=True)
class IntakePrompt:
    """The System and User sections of prompts/intake.md."""

    system: str
    user: str

    @classmethod
    def load(cls, path: Path) -> IntakePrompt:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise ConfigError(f"Intake prompt not found: {path}") from None
        parts = _SECTION.split(text)
        names = parts[1::2]
        sections = dict(zip(names, (p.strip() for p in parts[2::2]), strict=True))
        if sorted(names) != ["System", "User"]:
            raise ConfigError(f"Intake prompt needs exactly one '## System' and one '## User' section: {path}")
        if sections["User"].count(INTAKE_PLACEHOLDER) != 1:
            raise ConfigError(f"Intake prompt User section must contain {INTAKE_PLACEHOLDER} once: {path}")
        if INTAKE_PLACEHOLDER in sections["System"]:
            raise ConfigError(f"{INTAKE_PLACEHOLDER} belongs in the User section only: {path}")
        return cls(system=sections["System"], user=sections["User"])

    def render(self, intake: IntakeInput, *, assessment_enabled: bool) -> list[Message]:
        replacement = r"\1" if assessment_enabled else ""
        system = _ASSESSMENT_BLOCK.sub(replacement, self.system).strip()
        system = re.sub(r"\n{3,}", "\n\n", system)
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": self.user.replace(INTAKE_PLACEHOLDER, _record_json(intake))},
        ]


def load_pressure_classes(path: Path) -> frozenset[str]:
    """Asset classes with a monitored pressure system: pressure_nominal_bar is filled in."""
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except FileNotFoundError:
        raise ConfigError(f"Asset classes file not found: {path}") from None
    if not rows or "asset_code" not in rows[0] or "pressure_nominal_bar" not in rows[0]:
        raise ConfigError(f"Asset classes file lacks asset_code/pressure_nominal_bar columns: {path}")
    return frozenset(row["asset_code"] for row in rows if (row["pressure_nominal_bar"] or "").strip())


class IntakeAgent:
    """Processes raw intake records into IntakeResult objects.

    `completion` and `cost` replace the LiteLLM backend (tests). Settings, rules and the prompt
    are loaded once, at construction.
    """

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        rules: IntakeRules | None = None,
        prompt: IntakePrompt | None = None,
        completion: CompletionFn | None = None,
        cost: CostFn | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.rules = rules or IntakeRules.from_config(
            self.settings.intake, load_pressure_classes(self.settings.intake.asset_classes_path)
        )
        self.prompt = prompt or IntakePrompt.load(self.settings.intake.prompt_path)
        self._completion = completion
        self._cost = cost

    def process(self, raw: Mapping[str, Any]) -> IntakeResult:
        record_id = _record_id(raw)
        if not isinstance(raw, Mapping):
            return self._fail(record_id, ["input: record must be a JSON object"])
        try:
            intake, _labels = parse_intake(raw, self.rules)
        except ValidationError as exc:
            return self._fail(record_id, _validation_messages(exc, prefix="input"))
        except IntakeDataError as exc:
            return self._fail(record_id, [f"input: {exc}"])
        del _labels  # answer keys never go further than this line

        messages = self.prompt.render(intake, assessment_enabled=self.rules.config.assessment_enabled)
        result = complete_structured(
            messages,
            extraction_model(self.rules),
            settings=self.settings,
            completion=self._completion,
            cost=self._cost,
        )
        usage = _usage(result.usage)
        if not result.ok:
            logger.info("intake failed: record=%s model=%s attempts=%d", record_id, result.model, result.attempts)
            return IntakeResult.failed(
                record_id, result.errors, attempts=result.attempts, model=result.model, usage=usage
            )
        try:
            event = build_event(intake, result.value, self.rules)
        except ValidationError as exc:
            return IntakeResult.failed(
                record_id,
                _validation_messages(exc, prefix="event"),
                attempts=result.attempts,
                model=result.model,
                usage=usage,
            )
        logger.info(
            "intake ok: record=%s model=%s attempts=%d flags=%d",
            record_id,
            result.model,
            result.attempts,
            len(event.quality_flags),
        )
        return IntakeResult.succeeded(event, attempts=result.attempts, model=result.model, usage=usage)

    def _fail(self, record_id: str, errors: list[str]) -> IntakeResult:
        logger.info("intake rejected before LLM call: record=%s errors=%d", record_id, len(errors))
        return IntakeResult.failed(record_id, errors)


def _record_json(intake: IntakeInput) -> str:
    """Allow-listed fields as JSON. '<' and '>' are escaped so raw_text cannot close the tags."""
    text = json.dumps(intake.model_input(), ensure_ascii=False, indent=2)
    return text.replace("<", "\\u003c").replace(">", "\\u003e")


def _record_id(raw: Any) -> str:
    value = raw.get("record_id") if isinstance(raw, Mapping) else None
    return value.strip() if isinstance(value, str) and value.strip() else UNKNOWN_RECORD_ID


def _validation_messages(exc: ValidationError, *, prefix: str) -> list[str]:
    return [
        f"{prefix}: {'.'.join(str(p) for p in err['loc']) or '(record)'}: {err['msg']}"
        for err in exc.errors(include_input=False, include_url=False)
    ]


def _usage(usage: LLMUsage) -> Usage:
    return Usage(
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        latency_seconds=usage.latency_seconds,
        cost_usd=usage.cost_usd,
        served_models=usage.served_models,
        system_fingerprints=usage.system_fingerprints,
    )
