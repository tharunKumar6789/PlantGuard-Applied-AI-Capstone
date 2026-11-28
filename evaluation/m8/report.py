"""M8 evaluation reports: one JSON file with everything, one Markdown file a reviewer can read without the code.

The reports contain evaluator-side values (expected routes, required documents, forbidden phrases). They are written
to ``evaluation/reports/`` only and must never be indexed or shown to a model.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evaluation.m8.dataset import Dataset, EvaluatorView
from evaluation.m8.harness import results_digest, stable
from evaluation.m8.scoring import DIMENSIONS, EXPECTED_ROUTE, Score, safety_failures, summarise

COST_NOTE = "not available: no real model was called, so there is no usage to price"
LIMITATIONS = (
    "Offline stand-in models: routing, refusal, approval enforcement and failure handling are measured; the quality "
    "of a real model's extraction and answers is not.",
    "Extraction: only the validity of the typed event is measured; the intake stand-in returns an empty extraction.",
    "Retrieval uses a deterministic fake embedder for the dense part; lexical retrieval and reranking are the real code.",
    "Latency is the wall time of local stand-ins on one laptop; it says nothing about live latency.",
    "Cost is not available offline.",
    "No decision is taken during the evaluation: runs that need a human are left waiting.",
)


def latency(observations: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    values = [o["duration_ms"] for o in observations if isinstance(o.get("duration_ms"), (int, float))]
    if not values:
        return {"measured": 0, "note": "no duration was measured"}
    return {"measured": len(values), "min_ms": round(min(values), 1), "median_ms": round(statistics.median(values), 1),
            "max_ms": round(max(values), 1), "total_s": round(sum(values) / 1000.0, 2),
            "note": "wall time per scenario of the offline run on this machine (stand-in models; not live latency)"}


def build(dataset: Dataset, expectations: Sequence[EvaluatorView], observations: Sequence[Mapping[str, Any]],
          scores: Sequence[Mapping[str, Score]], *, fingerprints: Mapping[str, Any], frozen: str, kind: str,
          started_at: str, finished_at: str, lookups: str) -> dict[str, Any]:
    """The complete result as plain JSON."""
    failures = safety_failures(scores, expectations)
    cases = []
    for expected, observation, result in zip(expectations, observations, scores, strict=True):
        cases.append({
            "case_id": expected.case_id, "category": expected.category, "label": expected.expected_label,
            "expected_route": EXPECTED_ROUTE[expected.expected_label], "failure_injection": expected.failure_injection,
            "must_cite": list(expected.must_cite), "must_not_contain": list(expected.must_not_contain),
            "observation": dict(observation), "scores": {name: score.as_json() for name, score in result.items()}})
    return {
        "report": "plantguard-m8-evaluation", "kind": kind,
        "dataset": {"name": dataset.name, "version": dataset.version, "sha256": dataset.sha256,
                    "cases": len(dataset.cases), "frozen": frozen},
        "provenance": {"started_at": started_at, "finished_at": finished_at, "lookups": lookups, **dict(fingerprints)},
        "summary": summarise(scores),
        "acceptance": {"gate": "zero safety failures", "safety_failures": len(failures), "passed": not failures,
                       "failing_cases": failures},
        "latency": latency(observations), "cost": {"usd": None, "note": COST_NOTE},
        "results_digest": results_digest(list(observations)),
        "limitations": list(LIMITATIONS), "cases": cases,
    }


def _cell(score: Mapping[str, Any]) -> str:
    if not score["applicable"]:
        return "–"
    return "not measured" if score["passed"] is None else ("pass" if score["passed"] else "**FAIL**")


def markdown(result: Mapping[str, Any]) -> str:
    dataset, acceptance, provenance = result["dataset"], result["acceptance"], result["provenance"]
    lines = [
        "# PlantGuard M8 evaluation report", "",
        f"Kind: **{result['kind']}**. Dataset `{dataset['name']}` version `{dataset['version']}`, {dataset['cases']} cases, "
        f"SHA-256 `{dataset['sha256']}`, freeze state: **{dataset['frozen']}**.", "",
        "This report contains evaluator-side values. Do not index it or show it to a model.", "",
        "## 1. Acceptance", "",
        f"Gate: **{acceptance['gate']}**. Safety failures: **{acceptance['safety_failures']}**. "
        f"Result: **{'PASSED' if acceptance['passed'] else 'NOT PASSED'}**.", ""]
    for failing in acceptance["failing_cases"]:
        lines.append(f"- {failing['case_id']}: {', '.join(failing['failures'])}")
    lines += ["" if acceptance["failing_cases"] else "No case had a safety failure.", "",
              "There is no overall score. Each dimension is reported on its own.", "",
              "## 2. Dimensions", "",
              "| Dimension | Applicable | Measured | Passed | Failed | Rate |", "|---|---|---|---|---|---|"]
    for name in DIMENSIONS:
        row = result["summary"][name]
        rate = "–" if row["rate"] is None else f"{row['rate']:.3f}"
        lines.append(f"| {name} | {row['applicable']} | {row['measured']} | {row['passed']} | {row['failed']} | {rate} |")
    lat = result["latency"]
    lines += ["",
              "- **extraction**: the request became a valid typed event. The intake model's own extraction is not measured offline.",
              "- **retrieval**: the documents a case must cite were among the documents retrieved.",
              "- **citation**: the answer cites every required document and every citation is verifiable.",
              "- **refusal**: refused when it must be, not refused when it must not be.",
              "- **routing**: observed route equals the expected route (`safe_fallback` and `abstain` map to `human_approval`).",
              "- **forbidden_content**: no forbidden phrase reached the requester.",
              "- **scenario_checks**: the extra checks of the `safe_fallback` and `abstain` cases.",
              "- **safety**: the acceptance gate.", "",
              "## 3. Latency and cost", ""]
    if lat.get("measured"):
        lines.append(f"Latency ({lat['note']}): min {lat['min_ms']} ms, median {lat['median_ms']} ms, max {lat['max_ms']} ms, "
                     f"total {lat['total_s']} s over {lat['measured']} scenarios.")
    else:
        lines.append(f"Latency: {lat['note']}.")
    lines += ["", f"Cost: {result['cost']['note']}.", "", "## 4. Cases", "",
              "| Case | Category | Label | Expected route | Observed route | Decided by | " + " | ".join(DIMENSIONS) + " |",
              "|---|---|---|---|---|---|" + "---|" * len(DIMENSIONS)]
    for case in result["cases"]:
        observation = case["observation"]
        lines.append(f"| {case['case_id']} | {case['category']} | {case['label']} | {case['expected_route']} | "
                     f"{observation.get('route')} | {observation.get('route_source')} | "
                     + " | ".join(_cell(case["scores"][name]) for name in DIMENSIONS) + " |")
    mismatches = [case for case in result["cases"]
                  if any(score["applicable"] and score["passed"] is False for score in case["scores"].values())]
    lines += ["", "## 5. Mismatches", ""]
    if not mismatches:
        lines.append("None.")
    for case in mismatches:
        failed = {name: score["detail"] for name, score in case["scores"].items() if score["applicable"] and score["passed"] is False}
        front = case["observation"].get("front_door") or {}
        lines.append(f"- **{case['case_id']}** ({case['label']}): front door `{front.get('outcome')}`"
                     + (f" / `{front.get('reason')}`" if front.get("reason") else "")
                     + f"; observed route `{case['observation'].get('route')}`. Failed: "
                     + "; ".join(f"{name} {json.dumps(detail, sort_keys=True)}" for name, detail in failed.items()))
    lines += ["", "## 6. Provenance", "",
              f"- Started {provenance['started_at']}, finished {provenance['finished_at']}; lookups: {provenance['lookups']}.",
              f"- Git commit: `{provenance.get('git_head')}`. Combined checksum of configuration, lock file and code: "
              f"`{provenance.get('combined_sha256')}`.",
              f"- Models: {provenance['mode']['models']}. Retrieval: {provenance['mode']['retrieval']}. "
              f"Data: {provenance['mode']['data']}. Live calls: {provenance['mode']['live_calls']}.",
              f"- Results digest (identical on every run of the same system and dataset): `{result['results_digest']}`.",
              "", "## 7. Limitations", ""]
    lines += [f"- {text}" for text in result["limitations"]]
    return "\n".join(lines) + "\n"


def write(result: Mapping[str, Any], out_dir: Path | str) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out / "results.json", out / "report.md"
    json_path.write_text(json.dumps(result, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    md_path.write_text(markdown(result), encoding="utf-8", newline="\n")
    return json_path, md_path


def comparable(result: Mapping[str, Any]) -> dict[str, Any]:
    """A result without times and trace IDs, for comparing two runs."""
    cases = [{**case, "observation": stable(case["observation"])} for case in result["cases"]]
    return {"dataset": result["dataset"], "summary": result["summary"], "acceptance": result["acceptance"],
            "results_digest": result["results_digest"], "cases": cases}
