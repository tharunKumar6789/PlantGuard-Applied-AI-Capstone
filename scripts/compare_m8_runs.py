"""Compare M8 evaluation runs with the committed final run, ignoring only timings and trace IDs (offline).

    python scripts/compare_m8_runs.py RUN_DIR [RUN_DIR ...] [--reference evaluation/reports/m8_final] [--out DIR]

For each run: is the summary identical, and which per-case fields differ (after removing ``duration_ms`` and
``trace.trace_id``, which change on every run). Writes ``comparison.json`` and ``comparison.md`` when --out is given.
Exit 0 when every run matches the reference on everything else, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REFERENCE = PROJECT_ROOT / "evaluation" / "reports" / "m8_final"
VOLATILE = {".observation.duration_ms", ".observation.trace.trace_id"}


def _flat(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out.update(_flat(item, f"{prefix}.{key}"))
        return out
    if isinstance(value, list):
        out = {}
        for index, item in enumerate(value):
            out.update(_flat(item, f"{prefix}[{index}]"))
        return out
    return {prefix: value}


def compare(reference: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    ref_cases = {c["case_id"]: c for c in reference["cases"]}
    run_cases = {c["case_id"]: c for c in run["cases"]}
    differing: dict[str, list[str]] = {}
    for case_id in sorted(set(ref_cases) | set(run_cases)):
        if case_id not in ref_cases or case_id not in run_cases:
            differing[case_id] = ["(case missing)"]
            continue
        a, b = _flat(ref_cases[case_id]), _flat(run_cases[case_id])
        fields = sorted({re.sub(r"\[\d+\]", "[]", k) for k in set(a) | set(b)
                         if a.get(k) != b.get(k) and re.sub(r"\[\d+\]", "[]", k) not in VOLATILE})
        if fields:
            differing[case_id] = fields
    return {"cases": len(run_cases), "summary_identical": run.get("summary") == reference.get("summary"),
            "cases_differing_beyond_timing_and_trace_id": differing,
            "matches": run.get("summary") == reference.get("summary") and not differing}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    reference = json.loads((args.reference / "results.json").read_text(encoding="utf-8"))
    results = {}
    for run in args.runs:
        results[run.name] = compare(reference, json.loads((run / "results.json").read_text(encoding="utf-8")))
    report = {"reference": "evaluation/reports/m8_final/results.json" if args.reference == DEFAULT_REFERENCE
              else args.reference.name, "ignored_fields": sorted(VOLATILE), "runs": results}
    lines = ["# M8 rerun compared with the committed final run", "",
             f"Reference: `{report['reference']}`. Ignored: {', '.join(f'`{v}`' for v in sorted(VOLATILE))}.", "",
             "| Run | Cases | Summary identical | Cases differing in anything else |", "|---|---|---|---|"]
    for name, item in results.items():
        lines.append(f"| `{name}` | {item['cases']} | {item['summary_identical']} | "
                     f"{len(item['cases_differing_beyond_timing_and_trace_id'])} |")
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        (args.out / "comparison.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
        (args.out / "comparison.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    return 0 if all(item["matches"] for item in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
