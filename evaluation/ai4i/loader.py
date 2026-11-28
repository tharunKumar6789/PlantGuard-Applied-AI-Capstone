"""Read-only loader for the AI4I 2020 Predictive Maintenance Dataset (UCI id 601, CC BY 4.0).

The file is opened for reading only and never written. The header must match the documented 14 columns exactly and
in order; every value is type-checked. Invalid or empty values are reported per column (with up to five example row
numbers) instead of being repaired; analyses use only rows whose every value is valid.
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path("data") / "external" / "ai4i2020" / "ai4i2020.csv"
DOCUMENTED_SHA256 = "dc6630cd9b1f0f853922fad78a1b6436570d3f1ec863f1dd5c4340ac56bc8a8e"

# column -> (kind, unit, meaning)
COLUMNS: dict[str, tuple[str, str, str]] = {
    "UDI": ("int", "-", "unique row identifier, 1..10,000"),
    "Product ID": ("product_id", "-", "variant letter L/M/H followed by a serial number"),
    "Type": ("type", "-", "product quality variant: L (low), M (medium), H (high)"),
    "Air temperature [K]": ("float", "K", "ambient air temperature"),
    "Process temperature [K]": ("float", "K", "process temperature"),
    "Rotational speed [rpm]": ("int", "rpm", "spindle rotational speed"),
    "Torque [Nm]": ("float", "Nm", "torque"),
    "Tool wear [min]": ("int", "min", "accumulated tool wear time"),
    "Machine failure": ("label", "0/1", "machine failure in this record"),
    "TWF": ("label", "0/1", "tool wear failure"),
    "HDF": ("label", "0/1", "heat dissipation failure"),
    "PWF": ("label", "0/1", "power failure"),
    "OSF": ("label", "0/1", "overstrain failure"),
    "RNF": ("label", "0/1", "random failure"),
}
EXPECTED_HEADER = list(COLUMNS)
NUMERIC_COLUMNS = [c for c, (kind, _, _) in COLUMNS.items() if kind in ("float", "int")
                   and c != "UDI"]
LABEL_COLUMNS = [c for c, (kind, _, _) in COLUMNS.items() if kind == "label"]
_PRODUCT_ID = re.compile(r"^[LMH]\d+$")
MAX_EXAMPLES = 5


class Ai4iError(ValueError):
    """The file is missing, unreadable or not the AI4I 2020 table."""


@dataclass(frozen=True)
class Ai4iDataset:
    path: Path
    sha256: str
    rows: tuple[dict[str, Any], ...]          # valid rows only, typed
    total_rows: int                            # data rows in the file
    missing: dict[str, int]                    # empty cells per column
    invalid: dict[str, int]                    # non-empty cells that fail the type check, per column
    invalid_examples: dict[str, list[int]] = field(default_factory=dict)  # 1-based data-row numbers

    @property
    def checksum_matches_documentation(self) -> bool:
        return self.sha256 == DOCUMENTED_SHA256

    @property
    def rejected_rows(self) -> int:
        return self.total_rows - len(self.rows)


def _convert(kind: str, text: str) -> Any:
    if kind == "int":
        return int(text)
    if kind == "float":
        value = float(text)
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("not finite")
        return value
    if kind == "label":
        if text not in ("0", "1"):
            raise ValueError("label must be 0 or 1")
        return int(text)
    if kind == "type":
        if text not in ("L", "M", "H"):
            raise ValueError("type must be L, M or H")
        return text
    if kind == "product_id":
        if not _PRODUCT_ID.fullmatch(text):
            raise ValueError("product id must be L/M/H followed by digits")
        return text
    raise ValueError(f"unknown kind {kind}")


def load_ai4i(path: Path | str = DEFAULT_PATH) -> Ai4iDataset:
    """Load and validate the dataset read-only. Raises Ai4iError for a missing file or a wrong header."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise Ai4iError(f"cannot read {path}: {type(error).__name__}") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Ai4iError(f"{path} is not UTF-8 text") from None
    reader = csv.reader(text.splitlines())
    header = next(reader, None)
    if header is None:
        raise Ai4iError(f"{path} is empty")
    if [h.strip() for h in header] != EXPECTED_HEADER:
        missing_cols = [c for c in EXPECTED_HEADER if c not in header]
        extra_cols = [c for c in header if c not in EXPECTED_HEADER]
        raise Ai4iError(f"unexpected header: missing {missing_cols}, unexpected {extra_cols}"
                        if missing_cols or extra_cols else "columns are not in the documented order")
    missing = {c: 0 for c in EXPECTED_HEADER}
    invalid = {c: 0 for c in EXPECTED_HEADER}
    examples: dict[str, list[int]] = {}
    rows: list[dict[str, Any]] = []
    total = 0
    for number, cells in enumerate(reader, start=1):
        if not cells:
            continue
        total += 1
        if len(cells) != len(EXPECTED_HEADER):
            for c in EXPECTED_HEADER:
                invalid[c] += 1
            examples.setdefault("_row_length", [])
            if len(examples["_row_length"]) < MAX_EXAMPLES:
                examples["_row_length"].append(number)
            continue
        row: dict[str, Any] = {}
        ok = True
        for column, cell in zip(EXPECTED_HEADER, cells):
            value = cell.strip()
            if value == "":
                missing[column] += 1
                ok = False
                continue
            try:
                row[column] = _convert(COLUMNS[column][0], value)
            except ValueError:
                invalid[column] += 1
                ok = False
                if len(examples.setdefault(column, [])) < MAX_EXAMPLES:
                    examples[column].append(number)
        if ok:
            rows.append(row)
    if total == 0:
        raise Ai4iError(f"{path} has a header but no data rows")
    return Ai4iDataset(path=path, sha256=hashlib.sha256(raw).hexdigest(), rows=tuple(rows), total_rows=total,
                       missing=missing, invalid=invalid, invalid_examples=examples)
