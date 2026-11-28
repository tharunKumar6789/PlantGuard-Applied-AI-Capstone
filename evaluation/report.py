"""Render an evaluation report as JSON and Markdown. Pure functions: same report, same text.

The JSON holds everything. The Markdown is the human-readable view: headline tables for all
records and without the tuning records, then the false positives and false negatives (listed for
all records; the second subset only removes rows).
"""

from __future__ import annotations

import json
from typing import Any

MAX_ERROR_ROWS = 200


def render_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_markdown(report: dict[str, Any]) -> str:
    prov, checks, results = report["provenance"], report["checks"], report["results"]
    out: list[str] = [f"# {report['title']}", "", f"> **{report['warning']}**", ""]

    out += ["## Run and provenance", ""]
    out += _table(
        ["Item", "Value"],
        [
            ["Evaluation id", report["eval_id"]],
            ["Run id", prov["run_id"]],
            ["Run status", prov["run_status"]],
            ["Model", prov["model"]],
            ["Prompt SHA-256", prov["prompt_sha256"]],
            ["Records", prov["records_path"]],
            ["Records SHA-256", prov["inputs"]["records_sha256"]],
            ["Results SHA-256", prov["inputs"]["results_sha256"]],
            ["Run git commit", _git(prov["run_git"])],
            ["Evaluator git commit", _git(prov["evaluator_git"])],
            ["Text-reading tolerance", f"±{report['options']['tolerance']}"],
            ["Pressure machine types (from run manifest)", ", ".join(report["options"]["pressure_classes"])],
        ]
        + [
            [f"Reference: {name}", "not present" if info is None else f"{info['path']} ({info['confirmed']}/{info['entries']} confirmed)"]
            for name, info in prov["references"].items()
        ],
    )
    out += ["## Disclosures", ""] + [f"- {d}" for d in report["disclosures"]] + [""]

    leak = checks["leakage"]
    out += ["## Integrity checks", ""]
    out += _table(
        ["Check", "Result"],
        [
            ["Records", checks["records"]],
            ["Results ok", checks["results_ok"]],
            ["Results failed", _ids(checks["results_failed"])],
            ["Unreadable result lines", checks["unreadable_result_lines"]],
            ["Results for unknown records", _ids(checks["results_for_unknown_records"])],
            ["Stored vs recomputed missing_fields", _ids([m["record_id"] for m in checks["stored_vs_recomputed_missing_fields"]])],
            ["Answer-key keys in results", _ids(leak["label_keys_found"])],
            ["Records with a label phrase in output", _ids(leak["records_with_label_phrase_in_output"])],
            ["Leakage scan clean", leak["clean"]],
            ["References complete", checks["references_complete"]],
        ],
    )

    subsets = [("All records", results["all_records"]), ("Excluding tuning records", results["excluding_tuning_records"])]

    out += ["## Missing fields (answer key, produced by code)", ""]
    for title, sec in subsets:
        mf = sec["missing_fields"]
        out += [f"### {title} ({mf['coverage']['scored']} scored of {mf['coverage']['records']})", ""]
        for view in ("as_labelled", "normalised", "adjudicated"):
            if mf.get(view) is None:
                continue
            label = {"as_labelled": "As labelled (headline)", "normalised": "Normalised", "adjudicated": "Adjudicated"}[view]
            exact = mf[view]["exact_set"]
            out += [f"**{label}**: exact-set accuracy {_num(exact['accuracy'])} ({exact['matched']}/{exact['total']})", ""]
            out += _metrics_table(mf[view])
    out += ["### Errors, as labelled (all records)", ""]
    out += _error_table(
        results["all_records"]["missing_fields"]["as_labelled"]["errors"],
        ["record_id", "source", "field", "error", "expected", "predicted", "raw_text_excerpt"],
    )

    out += ["## Text readings (LLM, vs human-reviewed reference)", ""]
    for title, sec in subsets:
        tr = sec["text_readings"]
        out += [f"### {title}", ""]
        if not tr["available"]:
            out += [f"Not scored: {tr['reason']}.", ""]
            continue
        cov = tr["coverage"]
        out += [
            f"{cov['scored']} scored; {cov['confirmed_references']} confirmed, {cov['proposed_references']} proposed, "
            f"{len(cov['without_reference'])} without a reference. Wrong values: {tr['wrong_values']}.",
            "",
        ]
        out += _metrics_table(tr)
    if results["all_records"]["text_readings"]["available"]:
        out += ["### Errors (all records)", ""]
        out += _error_table(
            results["all_records"]["text_readings"]["errors"],
            ["record_id", "source", "field", "error", "expected", "predicted", "raw_text_excerpt"],
        )

    out += ["## Contradictions (vs confirmed human-reviewed labels)", ""]
    for title, sec in subsets:
        co = sec["contradictions"]
        out += [f"### {title}", ""]
        if not co["available"]:
            out += [f"Not scored: {co['reason']}.", ""]
            continue
        cov = co["coverage"]
        out += [
            f"{cov['scored']} scored ({cov['labels']['genuine']} genuine, {cov['labels']['none']} none, "
            f"{cov['labels']['ambiguous']} ambiguous, excluded from the headline); {cov['proposed_references']} "
            f"proposed and {len(cov['without_reference'])} without a reference are not scored.",
            "",
        ]
        rows = []
        for detector in ("llm_only", "system"):
            d = co[detector]
            rows.append([f"{detector}: per record", *_metric_cells(d["record_level"])])
            rows.append([f"{detector}: per field", *_metric_cells(d["field_level"])])
            for case in ("as_genuine", "as_none"):
                rows.append([f"{detector}: ambiguous {case.replace('_', ' ')}", *_metric_cells(d["ambiguous_sensitivity"][case])])
        out += _table(["Detector / level", "TP", "FP", "FN", "TN", "Precision", "Recall", "F1", "Accuracy"], rows)
    if results["all_records"]["contradictions"]["available"]:
        for detector in ("llm_only", "system"):
            d = results["all_records"]["contradictions"][detector]
            out += [f"### {detector}: errors (all records)", ""]
            out += _error_table(
                d["errors"],
                ["record_id", "source", "error", "expected_fields", "predicted_fields", "flag_details", "rationale"],
            )
            if d["field_mismatches"]:
                out += [f"### {detector}: detected, but wrong field", ""]
                out += _error_table(d["field_mismatches"], ["record_id", "expected_fields", "predicted_fields", "flag_details"])
    return "\n".join(out).rstrip("\n") + "\n"


# --- formatting ---------------------------------------------------------------------------


def _metrics_table(section: dict[str, Any]) -> list[str]:
    rows = [[name, *_metric_cells(m)] for name, m in section["per_field"].items()]
    rows.append(["**micro**", *_metric_cells(section["micro"])])
    macro = section["macro"]
    rows.append(["**macro**", "", "", "", "", *(_num(macro.get(k)) for k in ("precision", "recall", "f1", "accuracy"))])
    return _table(["Field", "TP", "FP", "FN", "TN", "Precision", "Recall", "F1", "Accuracy"], rows)


def _metric_cells(m: dict[str, Any]) -> list[str]:
    return [
        str(m["tp"]),
        str(m["fp"]),
        str(m["fn"]),
        str(m["tn"]) if "tn" in m else "-",
        *(_num(m.get(k)) if k in m else "-" for k in ("precision", "recall", "f1", "accuracy")),
    ]


def _error_table(errors: list[dict[str, Any]], columns: list[str]) -> list[str]:
    if not errors:
        return ["None.", ""]
    rows = [[e.get(c) for c in columns] for e in errors[:MAX_ERROR_ROWS]]
    lines = _table(columns, rows)
    if len(errors) > MAX_ERROR_ROWS:
        lines += [f"... {len(errors) - MAX_ERROR_ROWS} more in evaluation.json", ""]
    return lines


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows]
    return lines + [""]


def _cell(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return _num(value)
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value) or "-"
    return " ".join(str(value).split()).replace("|", "\\|")


def _num(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.4f}"


def _ids(values: list[str]) -> str:
    return ", ".join(values) if values else "none"


def _git(info: dict[str, Any] | None) -> str:
    if not info or not info.get("commit"):
        return "unknown"
    return f"{info['commit'][:12]}{' (uncommitted changes)' if info.get('dirty') else ''}"
