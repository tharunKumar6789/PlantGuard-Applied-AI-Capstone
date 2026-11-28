"""Descriptive realism analysis: AI4I 2020 next to the toolkit telemetry (read-only, standard library only).

What is compared: dataset size and structure, per-variable distributions **in each dataset's own units**, failure-label
prevalence, and data quality. What is not done: no unit conversion, no claim that a variable in one dataset measures
the same thing as a variable in the other, no model training or prediction, no change to any application threshold.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Sequence

from evaluation.ai4i.loader import COLUMNS, LABEL_COLUMNS, NUMERIC_COLUMNS, Ai4iDataset

SOURCE = {"name": "AI4I 2020 Predictive Maintenance Dataset", "repository": "UCI Machine Learning Repository, id 601",
          "doi": "10.24432/C5HS5C", "licence": "CC BY 4.0",
          "citation": "AI4I 2020 Predictive Maintenance Dataset [Dataset]. (2020). UCI Machine Learning Repository. "
                      "https://doi.org/10.24432/C5HS5C"}
QUANTILES = (1, 5, 25, 50, 75, 95, 99)
TOOLKIT_TELEMETRY = {"vibration_mm_s": "mm/s RMS", "temp_c": "°C", "current_a": "A"}
TOOLKIT_PRESSURE = {"pressure_bar": "bar"}
FAILURE_MODES = ("TWF", "HDF", "PWF", "OSF", "RNF")


def _r(value: float) -> float:
    return round(value, 4)


def describe(values: Sequence[float]) -> dict[str, Any]:
    """Count, range, mean, population standard deviation and nearest-rank quantiles (deterministic)."""
    data = sorted(values)
    n = len(data)
    if n == 0:
        return {"count": 0}
    mean = math.fsum(data) / n
    var = math.fsum((x - mean) ** 2 for x in data) / n
    quantiles = {f"p{q:02d}": _r(data[max(0, math.ceil(q / 100 * n) - 1)]) for q in QUANTILES}
    return {"count": n, "min": _r(data[0]), "max": _r(data[-1]), "mean": _r(mean), "std": _r(math.sqrt(var)), **quantiles}


def ai4i_profile(ds: Ai4iDataset) -> dict[str, Any]:
    rows = ds.rows
    n = len(rows)
    variables = {c: {"unit": COLUMNS[c][1], "meaning": COLUMNS[c][2], **describe([r[c] for r in rows])}
                 for c in NUMERIC_COLUMNS}
    types = Counter(r["Type"] for r in rows)
    failures = sum(r["Machine failure"] for r in rows)
    modes = {m: sum(r[m] for r in rows) for m in FAILURE_MODES}
    by_type = {t: {"rows": types[t], "machine_failures": sum(r["Machine failure"] for r in rows if r["Type"] == t),
                   "failure_rate": _r(sum(r["Machine failure"] for r in rows if r["Type"] == t) / types[t]) if types[t] else None}
               for t in ("L", "M", "H")}
    consistency = {
        "failure_without_mode": sum(1 for r in rows if r["Machine failure"] == 1 and not any(r[m] for m in FAILURE_MODES)),
        "mode_without_failure": sum(1 for r in rows if r["Machine failure"] == 0 and any(r[m] for m in FAILURE_MODES)),
        "rows_with_several_modes": sum(1 for r in rows if sum(r[m] for m in FAILURE_MODES) > 1),
        "mode_flags_total": sum(modes.values()),
    }
    return {"rows_in_file": ds.total_rows, "rows_valid": n, "rows_rejected": ds.rejected_rows,
            "missing_cells": ds.missing, "invalid_cells": ds.invalid, "invalid_examples": ds.invalid_examples,
            "type_counts": {t: types[t] for t in ("L", "M", "H")}, "variables": variables,
            "labels": {"machine_failure": failures, "machine_failure_rate": _r(failures / n) if n else None,
                       "modes": modes, "by_type": by_type, "consistency": consistency},
            "time_axis": "none — each row is an independent record (UDI is a row number, not a timestamp per machine)"}


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:  # read-only
        return list(csv.DictReader(handle))


def _numeric(rows: Iterable[dict[str, str]], column: str, error_codes: set[float]) -> tuple[list[float], dict[str, int]]:
    values, quality = [], {"missing": 0, "non_numeric": 0, "sensor_error_code": 0}
    for row in rows:
        text = (row.get(column) or "").strip()
        if text == "":
            quality["missing"] += 1
            continue
        try:
            value = float(text)
        except ValueError:
            quality["non_numeric"] += 1
            continue
        if value in error_codes:
            quality["sensor_error_code"] += 1
            continue
        values.append(value)
    return values, quality


def toolkit_profile(toolkit_dir: Path | str, error_codes: Iterable[float] = ()) -> dict[str, Any]:
    """The toolkit's seed tables (``data/plantguard/mock_api``), read-only. ``error_codes`` are the configured sensor
    error values (``configs/app.yaml`` intake.sensor_error_codes); they are counted, not used as measurements."""
    toolkit_dir = Path(toolkit_dir)
    codes = {float(c) for c in error_codes}
    telemetry = _read_csv(toolkit_dir / "telemetry.csv")
    pressure = _read_csv(toolkit_dir / "telemetry_pressure.csv")
    classes = _read_csv(toolkit_dir / "asset_classes.csv")
    variables, quality = {}, {}
    for table, columns in ((telemetry, TOOLKIT_TELEMETRY), (pressure, TOOLKIT_PRESSURE)):
        for column, unit in columns.items():
            values, q = _numeric(table, column, codes)
            variables[column] = {"unit": unit, **describe(values)}
            quality[column] = q
    assets = Counter(r["asset_tag"] for r in telemetry)
    fault_hours = sum(1 for r in telemetry if r.get("seeded_fault", "").strip().lower() == "true")
    fault_assets = sorted({r["asset_tag"] for r in telemetry if r.get("seeded_fault", "").strip().lower() == "true"})

    def limits(name: str) -> dict[str, Any]:
        vals = [float(c[name]) for c in classes if (c.get(name) or "").strip()]
        return {"classes": len(vals), "min": _r(min(vals)), "max": _r(max(vals))} if vals else {"classes": 0}

    return {"telemetry_rows": len(telemetry), "pressure_rows": len(pressure), "assets": len(assets),
            "rows_per_asset": sorted(set(assets.values())), "variables": variables, "data_quality": quality,
            "seeded_fault": {"fault_hours": fault_hours, "fault_hour_share": _r(fault_hours / len(telemetry)) if telemetry else None,
                             "assets_with_fault": len(fault_assets), "asset_share": _r(len(fault_assets) / len(assets)) if assets else None},
            "alarm_limits": {k: limits(k) for k in ("vibration_warning_mm_s", "vibration_trip_mm_s", "temp_warning_c",
                                                    "temp_trip_c", "pressure_low_alarm_bar")},
            "time_axis": "hourly series, one per asset (hour_index)"}


def comparison(ai4i: dict[str, Any], toolkit: dict[str, Any]) -> list[dict[str, str]]:
    """Which aspects can be compared, and how. Values are never mixed across datasets."""
    a, t = ai4i, toolkit
    return [
        {"aspect": "volume", "comparable": "yes (counts only)",
         "ai4i": f"{a['rows_valid']} records", "toolkit": f"{t['telemetry_rows']} telemetry + {t['pressure_rows']} pressure rows",
         "note": "AI4I adds a second, independent body of real sensor records; the sizes are of the same order"},
        {"aspect": "structure", "comparable": "no",
         "ai4i": a["time_axis"], "toolkit": t["time_axis"],
         "note": "AI4I has no per-machine time axis, so trends, rates of change or degradation curves cannot be compared"},
        {"aspect": "temperature", "comparable": "no (different quantities)",
         "ai4i": "air and process temperature of a milling process, in K", "toolkit": "asset temperature, in °C",
         "note": "different measured quantities on different equipment; no conversion or value comparison is made"},
        {"aspect": "rotational speed, torque, tool wear", "comparable": "no (AI4I only)",
         "ai4i": "rpm, Nm, min", "toolkit": "not recorded", "note": "reported for AI4I alone"},
        {"aspect": "vibration, current, pressure", "comparable": "no (toolkit only)",
         "ai4i": "not recorded", "toolkit": "mm/s RMS, A, bar", "note": "reported for the toolkit alone"},
        {"aspect": "failure prevalence", "comparable": "descriptive only (different label definitions)",
         "ai4i": f"machine failure in {a['labels']['machine_failure_rate']:.4f} of records",
         "toolkit": f"seeded fault in {t['seeded_fault']['fault_hour_share']:.4f} of hours ({t['seeded_fault']['assets_with_fault']} of {t['assets']} assets)",
         "note": "an AI4I label marks a failure event in a record; the toolkit flag marks hours of a simulated slowly developing fault"},
        {"aspect": "data quality", "comparable": "yes (counts of missing and invalid values)",
         "ai4i": f"{sum(a['missing_cells'].values())} missing, {sum(a['invalid_cells'].values())} invalid cells",
         "toolkit": f"{sum(q['missing'] + q['non_numeric'] for q in t['data_quality'].values())} missing or non-numeric, "
                    f"{sum(q['sensor_error_code'] for q in t['data_quality'].values())} sensor error codes",
         "note": ("neither table contains missing or invalid values or sensor error codes; the toolkit's sensor error "
                  "codes occur in the M1 intake records, which are not part of this comparison")
                 if not sum(a["missing_cells"].values()) + sum(a["invalid_cells"].values())
                 + sum(sum(q.values()) for q in t["data_quality"].values())
                 else "counts are per dataset; invalid values are reported, never repaired"},
    ]


def _relative(path: Path) -> str:
    """The path relative to the working directory (the project root), or the file name: no absolute local paths."""
    try:
        return Path(path).resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return Path(path).name


def build_report(ds: Ai4iDataset, toolkit: dict[str, Any]) -> dict[str, Any]:
    ai4i = ai4i_profile(ds)
    report = {"report": "plantguard-ai4i-realism-analysis", "level": "B (descriptive analysis; not integrated)",
              "source": SOURCE, "dataset": {"path": _relative(ds.path), "sha256": ds.sha256,
                                            "checksum_matches_documentation": ds.checksum_matches_documentation},
              "ai4i": ai4i, "toolkit": toolkit, "comparison": comparison(ai4i, toolkit),
              "not_done": ["no unit conversion", "no model training or prediction", "no change to the sensor-history tool",
                           "no change to routing, thresholds or the frozen M8 evaluation set"]}
    report["results_digest"] = hashlib.sha256(json.dumps(report, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return report


def markdown(report: dict[str, Any]) -> str:
    a, t = report["ai4i"], report["toolkit"]
    lines = ["# AI4I 2020 realism analysis (level B)", "",
             f"Source: {report['source']['citation']} Licence: {report['source']['licence']}.", "",
             f"Dataset SHA-256 `{report['dataset']['sha256']}` (matches the documented checksum: "
             f"{report['dataset']['checksum_matches_documentation']}). Results digest `{report['results_digest']}`.", "",
             "## AI4I variables (own units)", "",
             "| Variable | Unit | Count | Min | p05 | p50 | p95 | Max | Mean | Std |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, v in a["variables"].items():
        lines.append(f"| {name} | {v['unit']} | {v['count']} | {v['min']} | {v['p05']} | {v['p50']} | {v['p95']} | {v['max']} | {v['mean']} | {v['std']} |")
    lab = a["labels"]
    lines += ["", f"Records: {a['rows_in_file']} in file, {a['rows_valid']} valid, {a['rows_rejected']} rejected. "
                  f"Types: {a['type_counts']}. Machine failure: {lab['machine_failure']} ({lab['machine_failure_rate']}). "
                  f"Modes: {lab['modes']}. Consistency: {lab['consistency']}.", "",
              "## Toolkit telemetry variables (own units)", "",
              "| Variable | Unit | Count | Min | p05 | p50 | p95 | Max | Mean | Std |", "|---|---|---|---|---|---|---|---|---|---|"]
    for name, v in t["variables"].items():
        lines.append(f"| {name} | {v['unit']} | {v['count']} | {v['min']} | {v['p05']} | {v['p50']} | {v['p95']} | {v['max']} | {v['mean']} | {v['std']} |")
    lines += ["", f"Rows: {t['telemetry_rows']} telemetry, {t['pressure_rows']} pressure; {t['assets']} assets × {t['rows_per_asset']} hours. "
                  f"Seeded fault: {t['seeded_fault']}. Data quality: {t['data_quality']}.", "",
              "## What can be compared", "", "| Aspect | Comparable | AI4I | Toolkit | Note |", "|---|---|---|---|---|"]
    for row in report["comparison"]:
        lines.append(f"| {row['aspect']} | {row['comparable']} | {row['ai4i']} | {row['toolkit']} | {row['note']} |")
    lines += ["", "Not done: " + "; ".join(report["not_done"]) + "."]
    return "\n".join(lines) + "\n"
