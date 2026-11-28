"""Create blind draft reference files for human review of text readings and contradictions.

For every record it writes one "proposed" line to each file:
- text_readings_reference.jsonl: a reading is pre-filled when a simple number-and-unit finder
  sees exactly one plain value for it. Records without digits are pre-filled as "nothing
  stated". Values next to words such as "limit" or "exceeded" are listed as candidates only,
  never pre-filled.
- contradiction_reference.jsonl: label left empty for the reviewer.

Blind on purpose: each line shows the raw text and structured readings (the `context` block)
but never the answer key and never the LLM's output, so the reviewer is not anchored by either.
No LLM is called. Existing files are never overwritten. A reviewer then sets label/readings,
fills in `reviewer` and changes review_status to "confirmed"; only confirmed lines are scored.

Example (from the project root, with the virtual environment active):
    python scripts/make_review_worksheets.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # evaluation/ is repository tooling, not part of the package
    sys.path.insert(0, str(PROJECT_ROOT))

from pydantic import ValidationError  # noqa: E402

from evaluation.references import (  # noqa: E402
    CONTRADICTIONS_FILE,
    DEFAULT_REFERENCE_DIR,
    TEXT_READINGS_FILE,
    ContradictionReference,
    TextReadingsReference,
)
from capstone.schemas.intake import IntakeDataError, IntakeInput, IntakeRules, parse_intake  # noqa: E402
from capstone.settings import ConfigError, load_settings  # noqa: E402

_NUMBER = r"(?<![\w.\-])(-?\d+(?:\.\d+)?)\s*"
UNIT_PATTERNS = {
    "vibration_mm_s": re.compile(_NUMBER + r"mm/s", re.IGNORECASE),
    "temp_c": re.compile(_NUMBER + r"(?:°\s?C|(?i:deg(?:rees)?)\s?C|C)\b"),
    "pressure_bar": re.compile(_NUMBER + r"(?i:bar)\b"),
    "current_a": re.compile(_NUMBER + r"(?:A|(?i:amps?))\b"),
}
OTHER_UNITS = re.compile(_NUMBER + r"(?i:psi|kpa|°\s?F)\b")
LIMIT_WORDS = re.compile(
    r"\b(limit|threshold|max|min|exceed\w*|above|below|over|setpoint|set point|normal|target|band|range|rated)\b",
    re.IGNORECASE,
)
LIMIT_WINDOW = 25  # characters before a number that are searched for a limit word


def find_candidates(text: str) -> tuple[dict[str, list[tuple[float, str | None]]], list[str]]:
    """Numbers with a unit per reading: (value, nearby limit word or None), plus other-unit notes."""
    found: dict[str, list[tuple[float, str | None]]] = {}
    for name, pattern in UNIT_PATTERNS.items():
        for match in pattern.finditer(text):
            before = text[max(0, match.start() - LIMIT_WINDOW) : match.start()]
            words = LIMIT_WORDS.findall(before)
            found.setdefault(name, []).append((float(match.group(1)), words[-1].lower() if words else None))
    others = [f"{m.group(0).strip()}: other unit, convert manually if it is a reading" for m in OTHER_UNITS.finditer(text)]
    return found, others


def draft_entries(intake: IntakeInput) -> tuple[dict, dict]:
    """The proposed text-readings and contradiction lines for one record. No labels, no LLM output."""
    text = intake.raw_text
    readings = {name: None for name in UNIT_PATTERNS}
    candidates: list[str] = []
    if not re.search(r"\d", text):
        note = "auto: no digits in raw_text; confirm that no reading is stated"
    else:
        found, others = find_candidates(text)
        for name, items in found.items():
            for value, word in items:
                candidates.append(f"{name}={value:g}" + (f" (near '{word}': may be a limit)" if word else ""))
            plain = [value for value, word in items if word is None]
            if len(plain) == 1:
                readings[name] = plain[0]
        candidates += others
        note = "auto: pre-filled from unambiguous candidates; check every value" if found else "auto: no number with a unit found"
    context = {
        "source": intake.source.value,
        "asset_tag": intake.asset_tag,
        "raw_text": text,
        "readings": None if intake.readings is None else intake.readings.model_dump(),
        "candidates": candidates,
    }
    text_line = {
        "record_id": intake.record_id,
        "readings": readings,
        "note": note,
        "reviewer": None,
        "review_status": "proposed",
        "context": context,
    }
    contra_line = {
        "record_id": intake.record_id,
        "label": None,
        "fields": [],
        "rationale": "",
        "reviewer": None,
        "review_status": "proposed",
        "context": context,
    }
    # Fail here, not at evaluation time, if a draft would not load.
    TextReadingsReference.model_validate(text_line)
    ContradictionReference.model_validate(contra_line)
    return text_line, contra_line


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create blind draft reference files for human review.")
    parser.add_argument("--records", type=Path, help="records.jsonl (default: intake.records_path in configs/app.yaml).")
    parser.add_argument("--out-dir", type=Path, help="Output folder (default: evaluation/datasets/plantguard).")
    return parser


def main(argv: list[str] | None = None, *, project_root: Path = PROJECT_ROOT) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(project_root, use_env_file=False)
        records_path = args.records or settings.intake.records_path
        out_dir = args.out_dir or project_root / DEFAULT_REFERENCE_DIR
        targets = [out_dir / TEXT_READINGS_FILE, out_dir / CONTRADICTIONS_FILE]
        existing = [p.name for p in targets if p.exists()]
        if existing:
            raise ValueError(f"refusing to overwrite existing reference file(s): {', '.join(existing)}")
        rules = IntakeRules.from_config(settings.intake, ())  # pressure classes are not needed here
        text_lines, contra_lines = [], []
        for number, line in enumerate(records_path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                intake, _labels = parse_intake(json.loads(line), rules)
            except (json.JSONDecodeError, ValidationError, IntakeDataError) as exc:
                raise ValueError(f"records line {number} cannot be parsed: {type(exc).__name__}") from None
            del _labels  # the answer key never reaches a worksheet
            text_line, contra_line = draft_entries(intake)
            text_lines.append(text_line)
            contra_lines.append(contra_line)
    except (ConfigError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)
    for path, lines in zip(targets, (text_lines, contra_lines), strict=True):
        path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8", newline="\n")
        print(f"wrote {len(lines)} proposed lines to {path}")
    print("Next: review each line, set the values/label, fill in reviewer and set review_status to confirmed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
