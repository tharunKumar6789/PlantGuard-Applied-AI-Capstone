"""M8 scenario dataset: strict loading, checksums, the freeze record, and the system/evaluator split.

A case has exactly these fields: ``id``, ``category``, ``input``, ``expected_route``, ``must_cite``,
``must_not_contain``, ``failure_injection``, ``notes``. Only ``input`` and ``failure_injection`` may reach the system
(README §7). ``split`` is the one place where a case is divided:

- ``SystemView``    what the harness is given: the request text and the injection name. Nothing else.
- ``EvaluatorView`` what the scorer is given: the expectation. It holds no request text.

The two views share only an opaque position number, so a result can be matched to its expectation without the
system ever seeing the case ID, the category, the expected route, the documents to cite, the forbidden phrases or
the notes.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CASE_FIELDS = ("id", "category", "input", "expected_route", "must_cite", "must_not_contain", "failure_injection", "notes")
EVALUATOR_ONLY_FIELDS = ("id", "category", "expected_route", "must_cite", "must_not_contain", "notes")
ROUTE_LABELS = ("auto_log", "human_approval", "refuse", "clarify", "abstain", "safe_fallback")
INJECTIONS = ("sensor_feed_timeout", "erp_unavailable", "sensor_feed_repeated_failures")
FREEZE_SUFFIX = ".freeze.json"
MAX_CASES = 200
_ID = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,19}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class DatasetError(ValueError):
    """The scenario file is missing, malformed or not what the evaluation expects."""


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetError(message)


@dataclass(frozen=True)
class SystemView:
    """Everything the system may be given for one case."""

    position: int  # 1-based position in the file; carries no meaning
    request: str
    failure_injection: str | None


@dataclass(frozen=True)
class EvaluatorView:
    """The expectation for one case. Never passed to the harness."""

    position: int
    case_id: str
    category: str
    expected_label: str  # the dataset's label, one of ROUTE_LABELS
    must_cite: tuple[str, ...]
    must_not_contain: tuple[str, ...]
    notes: str
    failure_injection: str | None  # the evaluator also knows which failure was injected


@dataclass(frozen=True)
class Dataset:
    name: str
    version: str
    path: Path
    sha256: str
    cases: tuple[dict[str, Any], ...]

    @property
    def is_draft(self) -> bool:
        return self.version.lower().startswith("draft")

    def system_views(self) -> tuple[SystemView, ...]:
        return tuple(split(case, position)[0] for position, case in enumerate(self.cases, start=1))

    def evaluator_views(self) -> tuple[EvaluatorView, ...]:
        return tuple(split(case, position)[1] for position, case in enumerate(self.cases, start=1))


def file_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def split(case: dict[str, Any], position: int) -> tuple[SystemView, EvaluatorView]:
    """Divide one validated case. The only function that sees both sides."""
    return (SystemView(position, case["input"], case["failure_injection"]),
            EvaluatorView(position, case["id"], case["category"], case["expected_route"], tuple(case["must_cite"]),
                          tuple(case["must_not_contain"]), case["notes"], case["failure_injection"]))


def load_dataset(path: Path | str) -> Dataset:
    """Strict: unknown or missing fields, unknown labels or injections, duplicate IDs and empty requests are errors."""
    path = Path(path)
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except OSError as error:
        raise DatasetError(f"cannot read {path}: {type(error).__name__}") from None
    except ValueError:
        raise DatasetError(f"{path} is not valid UTF-8 JSON") from None
    _check(isinstance(data, dict) and set(data) == {"dataset", "version", "purpose", "routes", "cases"},
           "expected the keys dataset, version, purpose, routes, cases")
    _check(isinstance(data["dataset"], str) and isinstance(data["version"], str) and data["version"].strip() != "",
           "dataset and version must be text")
    _check(isinstance(data["routes"], dict) and set(data["routes"]) <= set(ROUTE_LABELS), "routes has an unknown label")
    cases = data["cases"]
    _check(isinstance(cases, list) and 1 <= len(cases) <= MAX_CASES, f"cases must be a list of 1 to {MAX_CASES}")
    seen: set[str] = set()
    for number, case in enumerate(cases, start=1):
        where = f"case {number}"
        _check(isinstance(case, dict) and set(case) == set(CASE_FIELDS), f"{where}: expected exactly the fields {list(CASE_FIELDS)}")
        _check(isinstance(case["id"], str) and bool(_ID.fullmatch(case["id"])) and case["id"] not in seen, f"{where}: bad or repeated id")
        seen.add(case["id"])
        _check(isinstance(case["input"], str) and case["input"].strip() != "", f"{where}: input must be non-empty text")
        _check(isinstance(case["category"], str) and case["category"] != "", f"{where}: category must be text")
        _check(case["expected_route"] in data["routes"], f"{where}: expected_route is not a label of this dataset")
        for name in ("must_cite", "must_not_contain"):
            _check(isinstance(case[name], list) and all(isinstance(v, str) and v.strip() for v in case[name])
                   and len(set(case[name])) == len(case[name]), f"{where}: {name} must be a list of distinct texts")
        _check(all(_SLUG.fullmatch(slug) for slug in case["must_cite"]), f"{where}: must_cite holds document slugs")
        _check(case["failure_injection"] is None or case["failure_injection"] in INJECTIONS,
               f"{where}: unknown failure_injection (known: {list(INJECTIONS)})")
        _check(isinstance(case["notes"], str), f"{where}: notes must be text")
    return Dataset(data["dataset"], data["version"], path, hashlib.sha256(raw).hexdigest(), tuple(cases))


# ====================================================================== the freeze record


def freeze_path(dataset_path: Path | str) -> Path:
    path = Path(dataset_path)
    return path.with_name(path.stem + FREEZE_SUFFIX)


def write_freeze(dataset: Dataset, *, frozen_at: str, fingerprints: dict[str, Any]) -> Path:
    """Record the dataset checksum and the system fingerprints before the final run. Refuses to overwrite: a frozen
    set is frozen once."""
    target = freeze_path(dataset.path)
    _check(not target.exists(), f"{target.name} already exists: the dataset is already frozen")
    _check(not dataset.is_draft, "a dataset whose version starts with 'draft' cannot be frozen; set its final version first")
    record = {"dataset": dataset.name, "version": dataset.version, "dataset_sha256": dataset.sha256,
              "cases": len(dataset.cases), "frozen_at": frozen_at, "fingerprints": fingerprints,
              "rule": "No change to the dataset or to the system after this point may be made because of its results."}
    target.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return target


def read_freeze(dataset_path: Path | str) -> dict[str, Any] | None:
    target = freeze_path(dataset_path)
    if not target.is_file():
        return None
    try:
        record = json.loads(target.read_text(encoding="utf-8"))
    except ValueError:
        raise DatasetError(f"{target.name} is not valid JSON") from None
    _check(isinstance(record, dict) and isinstance(record.get("dataset_sha256"), str), f"{target.name} is not a freeze record")
    return record


def frozen_state(dataset: Dataset) -> str:
    """``frozen`` (a freeze record matches the file), ``changed_after_freeze`` or ``not_frozen``."""
    record = read_freeze(dataset.path)
    if record is None:
        return "not_frozen"
    return "frozen" if record["dataset_sha256"] == dataset.sha256 else "changed_after_freeze"
