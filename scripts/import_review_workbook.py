"""Import confirmed human-review decisions from human_review.xlsx into candidate reference files.

Reads both review sheets of the workbook and the current draft reference files, and writes
candidate copies of text_readings_reference.jsonl and contradiction_reference.jsonl to a separate
folder (default: evaluation/datasets/plantguard/candidates/). The original reference files and the
workbook are never modified; promoting a candidate is a deliberate manual copy after review.

- Only rows whose decision is "Confirmed" become confirmed lines. Pending, blank and
  "Needs discussion" rows keep their draft line unchanged (review_status "proposed").
- Every row must still carry its own dataset context (grey columns), each record must appear
  exactly once per sheet, and confirmed rows must be complete: reviewer, values, label, fields
  and rationale, following the same rules as evaluation/references.py.
- Any invalid row stops the import: nothing is written and every problem is listed by record id.
- Reviewer text must not contain answer-key labels or LLM output markers. Nothing here reads the
  batch results, and no LLM is called. Answer keys are used only to check for leaks.

Examples (from the project root, with the virtual environment active):
    python scripts/import_review_workbook.py --dry-run
    python scripts/import_review_workbook.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # evaluation/ is repository tooling, not part of the package
    sys.path.insert(0, str(PROJECT_ROOT))

from pydantic import BaseModel, ValidationError  # noqa: E402

from evaluation.references import (  # noqa: E402
    CONTRADICTIONS_FILE,
    DEFAULT_REFERENCE_DIR,
    TEXT_READINGS_FILE,
    ContradictionReference,
    ReferenceFileError,
    TextReadingsReference,
    load_reference,
)
from capstone.schemas.intake import IntakeDataError, IntakeRules, parse_intake  # noqa: E402
from capstone.settings import ConfigError, load_settings  # noqa: E402

WORKBOOK_FILE = "human_review.xlsx"
CANDIDATE_DIR = "candidates"

READINGS = ("vibration_mm_s", "temp_c", "pressure_bar", "current_a")
CONTEXT_HEADER = ("record_id", "source", "asset_tag", "raw_text", "readings block", *(f"structured {k}" for k in READINGS))
TEXT_SHEET = "Text Reading Review"
TEXT_HEADER = (
    *CONTEXT_HEADER,
    "finder candidates (hints only)",
    "draft note",
    *(f"TEXT STATES {k}" for k in READINGS),
    "rationale",
    "decision",
    "reviewer",
)
CONTRA_SHEET = "Contradiction Review"
CONTRA_HEADER = (*CONTEXT_HEADER, "label", "field 1", "field 2", "rationale", "decision", "reviewer")

PENDING, CONFIRMED, DISCUSSION = "Pending", "Confirmed", "Needs discussion"
DECISIONS = {d.lower(): d for d in (PENDING, CONFIRMED, DISCUSSION)}
LABELS = ("genuine", "none", "ambiguous")
FIELDS = ("asset", *READINGS, "other")
# Answer-key field names and LLM/run markers that must never appear in reviewer-written text.
FORBIDDEN_TEXT = re.compile(
    r"ground_truth|probable_fault|safety_critical|requires_permit|missing_fields|gemini|groq|gpt-oss|intake_runs|results\.jsonl",
    re.IGNORECASE,
)
MIN_FAULT_CHARS = 12  # shorter answer-key phrases are too generic to check


class WorkbookImportError(ValueError):
    """The workbook or the draft files cannot be used at all (wrong sheets, headers, files)."""


@dataclass
class SheetReport:
    sheet: str
    lines: dict[str, dict] = field(default_factory=dict)  # record_id -> output line
    counts: Counter = field(default_factory=Counter)  # ready / pending / needs discussion / invalid
    errors: list[str] = field(default_factory=list)

    def invalid(self, record_id: str, message: str) -> None:
        self.errors.append(f"{record_id} ({self.sheet}): {message}")


# --- cell helpers ---------------------------------------------------------------------------


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _number(value: Any) -> float | None:
    """A reading cell: blank is None; numbers, or text holding a number, are floats."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError(f"expected a number, got {value!r}")
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(str(value).strip())
    except ValueError:
        raise ValueError(f"expected a number, got {str(value)[:40]!r}") from None


def _problems(exc: ValidationError) -> str:
    return "; ".join(err["msg"].removeprefix("Value error, ") for err in exc.errors(include_input=False, include_url=False))


# --- reading the workbook -------------------------------------------------------------------


def read_sheet(workbook: Any, name: str, header: tuple[str, ...]) -> list[tuple[int, dict[str, Any]]]:
    """(worksheet row number, {column name: value}) for every non-empty row below the header."""
    if name not in workbook.sheetnames:
        raise WorkbookImportError(f"sheet {name!r} not found (sheets: {', '.join(workbook.sheetnames)})")
    rows = workbook[name].iter_rows(values_only=True)
    found = tuple(_text(v) for v in next(rows, ()))
    if found[: len(header)] != header or any(found[len(header) :]):
        raise WorkbookImportError(f"sheet {name!r}: columns were renamed, moved or added; expected {list(header)}")
    out = []
    for number, row in enumerate(rows, start=2):
        row = tuple(row) + (None,) * (len(header) - len(row))  # read-only mode may return short rows
        if not any(_text(v) for v in row):
            continue
        if any(_text(v) for v in row[len(header) :]):
            raise WorkbookImportError(f"sheet {name!r} row {number}: data outside the review columns")
        out.append((number, dict(zip(header, row, strict=False))))
    return out


def _check_context(row: dict[str, Any], draft: BaseModel) -> str | None:
    """The grey columns must still describe the record the draft line belongs to."""
    ctx = draft.context
    if ctx is None:
        return None
    for column, expected in (("source", ctx.source), ("asset_tag", ctx.asset_tag), ("raw_text", ctx.raw_text)):
        if _text(row[column]) != (expected or "").strip():
            return f"grey column {column!r} does not match the dataset (edited, or rows were mixed up)"
    if _text(row["readings block"]) != ("ABSENT" if ctx.readings is None else "present"):
        return "grey column 'readings block' does not match the dataset"
    for name in READINGS:
        try:
            value = _number(row[f"structured {name}"])
        except ValueError:
            value = "not a number"
        expected = None if ctx.readings is None else getattr(ctx.readings, name)
        if value != expected:
            return f"grey column 'structured {name}' does not match the dataset"
    return None


def _check_text_leaks(texts: list[str], fault: str | None, raw_text: str) -> str | None:
    for text in texts:
        match = FORBIDDEN_TEXT.search(text)
        if match:
            return f"reviewer text mentions {match.group(0)!r}; answer keys and LLM output must not be copied in"
        if fault and len(fault) >= MIN_FAULT_CHARS and fault.lower() not in raw_text.lower() and fault.lower() in text.lower():
            return "reviewer text repeats the record's answer-key fault label"
    return None


def _decision(row: dict[str, Any]) -> str | None:
    value = _text(row["decision"])
    return PENDING if not value else DECISIONS.get(value.lower())


# --- building lines -------------------------------------------------------------------------


def _text_line(row: dict[str, Any], draft: TextReadingsReference) -> dict:
    readings = {}
    for name in READINGS:
        try:
            readings[name] = _number(row[f"TEXT STATES {name}"])
        except ValueError as exc:
            raise ValueError(f"'TEXT STATES {name}': {exc}") from None
    line = {
        "record_id": draft.record_id,
        "readings": readings,
        "note": _text(row["rationale"]),
        "reviewer": _text(row["reviewer"]) or None,
        "review_status": "confirmed",
        "context": draft.context.model_dump(mode="json") if draft.context else None,
    }
    if not line["reviewer"]:
        raise ValueError("Confirmed rows need a reviewer name")
    try:
        return TextReadingsReference.model_validate(line).model_dump(mode="json")
    except ValidationError as exc:
        raise ValueError(_problems(exc)) from None


def _contradiction_line(row: dict[str, Any], draft: ContradictionReference) -> dict:
    reviewer = _text(row["reviewer"])
    label = _text(row["label"]).lower()
    fields = [_text(row[c]) for c in ("field 1", "field 2")]
    rationale = _text(row["rationale"])
    if not reviewer:
        raise ValueError("Confirmed rows need a reviewer name")
    if not label:
        raise ValueError("Confirmed rows need a label (genuine, none or ambiguous)")
    if label not in LABELS:
        raise ValueError(f"label {label!r} is not one of {', '.join(LABELS)}")
    for column, value in zip(("field 1", "field 2"), fields, strict=True):
        if value and value not in FIELDS:
            raise ValueError(f"{column} {value!r} is not one of {', '.join(FIELDS)}")
    if fields[1] and not fields[0]:
        raise ValueError("field 2 is filled in but field 1 is empty")
    chosen = [f for f in fields if f]
    if label == "genuine" and not chosen:
        raise ValueError("label genuine needs at least field 1")
    if label == "none" and chosen:
        raise ValueError("label none must leave field 1 and field 2 empty")
    if len(set(chosen)) != len(chosen):
        raise ValueError("field 1 and field 2 must be different")
    if label in ("genuine", "ambiguous") and not rationale:
        raise ValueError(f"label {label} needs a rationale")
    line = {
        "record_id": draft.record_id,
        "label": label,
        "fields": chosen,
        "rationale": rationale,
        "reviewer": reviewer,
        "review_status": "confirmed",
        "context": draft.context.model_dump(mode="json") if draft.context else None,
    }
    try:
        return ContradictionReference.model_validate(line).model_dump(mode="json")
    except ValidationError as exc:
        raise ValueError(_problems(exc)) from None


def import_sheet(
    rows: list[tuple[int, dict[str, Any]]],
    sheet: str,
    drafts: dict[str, BaseModel],
    builder,
    texts_of,
    faults: dict[str, str | None],
) -> SheetReport:
    report = SheetReport(sheet)
    seen: Counter = Counter(_text(row["record_id"]) for _, row in rows)
    for record_id, count in sorted(seen.items()):
        if count > 1:
            report.invalid(record_id, f"appears {count} times; each record must appear exactly once")
    for record_id in sorted(set(drafts) - set(seen)):
        report.invalid(record_id, "missing from the sheet")

    for number, row in rows:
        record_id = _text(row["record_id"])
        if seen[record_id] > 1:
            report.counts["invalid"] += 1
            continue
        draft = drafts.get(record_id)
        if draft is None:
            report.invalid(record_id or f"row {number}", "record_id is not in the draft reference file")
            report.counts["invalid"] += 1
            continue
        problem = _check_context(row, draft)
        decision = _decision(row)
        if problem is None and decision is None:
            problem = f"decision {_text(row['decision'])!r} is not one of {PENDING}, {CONFIRMED}, {DISCUSSION}"
        if problem is None and decision == CONFIRMED:
            try:
                line = builder(row, draft)
            except ValueError as exc:
                problem = str(exc)
            else:
                problem = _check_text_leaks(texts_of(line), faults.get(record_id), draft.context.raw_text if draft.context else "")
        if problem is not None:
            report.invalid(record_id, problem)
            report.counts["invalid"] += 1
            continue
        if decision == CONFIRMED:
            report.lines[record_id] = line
            report.counts["ready"] += 1
        else:  # never confirmed automatically: the draft line is kept as it was
            report.lines[record_id] = draft.model_dump(mode="json")
            report.counts["needs discussion" if decision == DISCUSSION else "pending"] += 1
    return report


# --- command line ---------------------------------------------------------------------------


def _load_inputs(records_path: Path, reference_dir: Path, base_config) -> tuple[dict, dict, dict, dict]:
    rules = IntakeRules.from_config(base_config, ())  # pressure classes are not needed here
    raw_texts: dict[str, str] = {}
    faults: dict[str, str | None] = {}
    for number, line in enumerate(records_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            intake, labels = parse_intake(json.loads(line), rules)
        except (json.JSONDecodeError, ValidationError, IntakeDataError) as exc:
            raise WorkbookImportError(f"records line {number} cannot be parsed: {type(exc).__name__}") from None
        raw_texts[intake.record_id] = intake.raw_text
        faults[intake.record_id] = labels.probable_fault if labels is not None else None  # leak check only
    drafts = {}
    for name, model in ((TEXT_READINGS_FILE, TextReadingsReference), (CONTRADICTIONS_FILE, ContradictionReference)):
        loaded = load_reference(reference_dir / name, model, raw_texts)
        if loaded is None:
            raise WorkbookImportError(f"draft reference file not found: {reference_dir / name}")
        if loaded.confirmed:
            raise WorkbookImportError(f"{name} already has confirmed lines; the import starts from the proposed drafts")
        drafts[name] = loaded.entries
    return raw_texts, faults, drafts[TEXT_READINGS_FILE], drafts[CONTRADICTIONS_FILE]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import confirmed human-review decisions into candidate reference files.")
    parser.add_argument("--workbook", type=Path, help=f"Review workbook (default: <reference dir>/{WORKBOOK_FILE}).")
    parser.add_argument("--records", type=Path, help="records.jsonl (default: intake.records_path in configs/app.yaml).")
    parser.add_argument("--reference-dir", type=Path, help="Folder with the draft reference files (default: evaluation/datasets/plantguard).")
    parser.add_argument("--out-dir", type=Path, help=f"Folder for the candidate files (default: <reference dir>/{CANDIDATE_DIR}).")
    parser.add_argument("--dry-run", action="store_true", help="Validate and count only; write nothing.")
    parser.add_argument("--replace-candidates", action="store_true", help="Overwrite existing candidate files (never the originals).")
    return parser


def main(argv: list[str] | None = None, *, project_root: Path = PROJECT_ROOT) -> int:
    args = build_parser().parse_args(argv)
    try:
        try:
            from openpyxl import load_workbook
        except ModuleNotFoundError:
            raise WorkbookImportError("openpyxl is not installed; run: python -m pip install -e .[review]") from None
        settings = load_settings(project_root, use_env_file=False)
        records_path = args.records or settings.intake.records_path
        reference_dir = args.reference_dir or project_root / DEFAULT_REFERENCE_DIR
        workbook_path = args.workbook or reference_dir / WORKBOOK_FILE
        out_dir = args.out_dir or reference_dir / CANDIDATE_DIR
        if out_dir.resolve() == reference_dir.resolve():
            raise WorkbookImportError("--out-dir must not be the reference folder; the original files are never overwritten")
        raw_texts, faults, text_drafts, contra_drafts = _load_inputs(records_path, reference_dir, settings.intake)

        workbook = load_workbook(workbook_path, read_only=True, data_only=True)  # never saved
        try:
            text_rows = read_sheet(workbook, TEXT_SHEET, TEXT_HEADER)
            contra_rows = read_sheet(workbook, CONTRA_SHEET, CONTRA_HEADER)
        finally:
            workbook.close()
        reports = [
            import_sheet(text_rows, TEXT_SHEET, text_drafts, _text_line, lambda l: [l["note"], l["reviewer"]], faults),
            import_sheet(contra_rows, CONTRA_SHEET, contra_drafts, _contradiction_line, lambda l: [l["rationale"], l["reviewer"]], faults),
        ]
    except (WorkbookImportError, ReferenceFileError, ConfigError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # openpyxl raises its own types for files that are not workbooks
        print(f"error: cannot read the workbook: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    for report in reports:
        c = report.counts
        print(f"{report.sheet}: {sum(c.values())} rows - ready {c['ready']}, pending {c['pending']}, "
              f"needs discussion {c['needs discussion']}, invalid {c['invalid']}")
    errors = [e for report in reports for e in report.errors]
    for error in errors:
        print(f"INVALID:   {error}", file=sys.stderr)
    if errors:
        print(f"error: {len(errors)} problem(s); fix them in the workbook and run again. Nothing was written.", file=sys.stderr)
        return 1
    if args.dry_run:
        print("dry run: nothing written.")
        return 0

    targets = [(out_dir / TEXT_READINGS_FILE, reports[0], text_drafts), (out_dir / CONTRADICTIONS_FILE, reports[1], contra_drafts)]
    existing = [p.name for p, _, _ in targets if p.exists()]
    if existing and not args.replace_candidates:
        print(f"error: candidate file(s) already exist in {out_dir}: {', '.join(existing)} (use --replace-candidates)", file=sys.stderr)
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    for (path, report, drafts), model in zip(targets, (TextReadingsReference, ContradictionReference), strict=True):
        ordered = [report.lines[rid] for rid in drafts]  # same order as the drafts
        path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in ordered), encoding="utf-8", newline="\n")
        try:  # the evaluator's own loader must accept what was written
            written = load_reference(path, model, raw_texts)
        except ReferenceFileError as exc:
            path.unlink()
            print(f"error: the candidate file failed the evaluator's checks and was removed: {exc}", file=sys.stderr)
            return 1
        print(f"wrote {len(ordered)} lines ({len(written.confirmed)} confirmed) to {path}")
    print("Review the candidate files, then copy them over the reference files yourself to use them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
