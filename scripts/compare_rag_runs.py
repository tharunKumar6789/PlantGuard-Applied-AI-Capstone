"""M4 baseline vs change: build the side-by-side comparison from committed run files, never from typed numbers.

The official M4 feedback (gap M4.C5) found that only run A2 was committed, so the dense-only vs hybrid + rerank numbers
in ``docs/evaluation_report.md`` could not be checked. This script reads the committed ``metrics.json``,
``per_case.jsonl`` and ``manifest.json`` of each run and writes ``comparison.json`` and ``comparison.md``:

1. ``golden_retrieval``: run R-golden, golden set (20 cases), baseline ``dense`` vs change ``hybrid_rerank``; one run,
   so the same cases and the same cached real query vectors.
2. ``dev_retrieval``: run R-dev-CP3, development set (36 cases), ``dense`` vs ``hybrid_rerank``, plus every case
   whose expected asset manual was not ranked first.
3. ``dev_end_to_end``: A1-cmp (dense-only retrieval, baseline) vs A1-main (hybrid + rerank, change), real Gemini
   answers on the development set, compared on the cases BOTH runs completed (A1-cmp stopped after 33 of 36).

The metrics blocks are copied verbatim from ``metrics.json``; per-case counts are recomputed from ``per_case.jsonl``.
The script refuses a pair whose two runs used different datasets (dataset SHA-256 in ``manifest.json``). It reads
files only: no index, no network, no model call. Usage::

    python scripts/compare_rag_runs.py [--runs evaluation/reports/rag_eval] [--out <dir>]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "evaluation" / "reports" / "rag_eval"
OUT = RUNS / "m4_baseline_vs_change"
GOLDEN_RETRIEVAL = "20261122T060936Z_R-golden"
DEV_RETRIEVAL = "20261118T091103Z_R-dev-CP3"
BASELINE_E2E = "20261120T070149Z_A1-cmp"  # dense-only retrieval
CHANGED_E2E = "20261120T062712Z_A1-main"  # hybrid + rerank (selected and frozen)
INPUTS = ("manifest.json", "metrics.json", "per_case.jsonl")
GOLDEN_SET = "data/plantguard/eval/golden_set.json"  # tracked with its original bytes (.gitattributes -text)
CORPUS_INDEX = "data/plantguard/corpus/index.json"


class ComparisonError(ValueError):
    """The runs cannot be compared (missing file, different dataset, wrong variant)."""


def sha256(path: Path) -> str:
    """SHA-256 of the file with CRLF read as LF: the repository stores these files with LF (``.gitattributes``
    ``eol=lf``), so the value is the same in a clean clone on any platform and in a CRLF working copy."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_run(runs: Path, run_id: str) -> dict[str, Any]:
    folder = runs / run_id
    missing = [name for name in INPUTS if not (folder / name).is_file()]
    if missing:
        raise ComparisonError(f"run {run_id}: missing {', '.join(missing)}")
    cases = [json.loads(line) for line in (folder / "per_case.jsonl").read_text(encoding="utf-8").splitlines()
             if line.strip()]
    return {"run_id": run_id, "manifest": json.loads((folder / "manifest.json").read_text(encoding="utf-8")),
            "metrics": json.loads((folder / "metrics.json").read_text(encoding="utf-8")), "cases": cases,
            "files": {f"{run_id}/{name}": sha256(folder / name) for name in INPUTS}}


def dataset(run: dict[str, Any]) -> dict[str, Any]:
    data = run["manifest"].get("dataset") or {}
    return {"name": data.get("name"), "sha256": data.get("sha256"), "cases": data.get("cases")}


def same_dataset(*runs: dict[str, Any]) -> dict[str, Any]:
    found = {(dataset(r)["name"], dataset(r)["sha256"]) for r in runs}
    if len(found) != 1 or None in next(iter(found)):
        raise ComparisonError(f"runs {[r['run_id'] for r in runs]} use different or unknown datasets: {sorted(found)}")
    return dataset(runs[0])


def retrieval_pair(run: dict[str, Any], baseline: str, changed: str) -> dict[str, Any]:
    """Two retrieval configurations of ONE run: same cases, same query vectors, same index copy."""
    metrics = run["metrics"].get("configs", run["metrics"])
    if baseline not in metrics or changed not in metrics:
        raise ComparisonError(f"run {run['run_id']}: configurations {baseline!r} and {changed!r} not both present")
    return {"run": run["run_id"], "dataset": dataset(run), "baseline": baseline, "changed": changed,
            "metrics": {baseline: metrics[baseline], changed: metrics[changed]}}


def wrong_manual_first(run: dict[str, Any], configs: tuple[str, ...]) -> list[dict[str, Any]]:
    """Asset-specific cases (``expected_manual`` set) where a configuration did not rank that manual first."""
    rows = []
    for case in run["cases"]:
        manual = case.get("expected_manual")
        if not manual:
            continue
        missed = {c: case[c]["docs"][:3] for c in configs if c in case and case[c].get("manual_first") != 1.0}
        if missed:
            rows.append({"case_id": case["case_id"], "expected_manual": manual, "top3_when_missed": missed})
    return rows


def asset_cases(run: dict[str, Any]) -> int:
    return sum(1 for case in run["cases"] if case.get("expected_manual"))


def golden_first_document(run: dict[str, Any], baseline: str, changed: str) -> list[dict[str, Any]]:
    """Golden cases whose FIRST-ranked document differs between the two configurations, with each one's top 3
    chunks (the golden per-case file lists chunk IDs only)."""
    rows = []
    for case in run["cases"]:
        first = {c: (case.get(c) or [""])[0].split("#", 1)[0] for c in (baseline, changed)}
        if first[baseline] != first[changed]:
            rows.append({"case_id": case["case_id"], "baseline_top3": case.get(baseline, [])[:3],
                         "changed_top3": case.get(changed, [])[:3]})
    return rows


def golden_manual_first(run: dict[str, Any], golden: Path, corpus_index: Path,
                        configs: tuple[str, ...]) -> dict[str, Any]:
    """Golden cases whose ``must_cite`` names exactly one asset manual: is that the FIRST manual each configuration
    ranks? (The definition behind the "11/11" in ``docs/evaluation_report.md`` section 11, which no metrics file
    held.) Other documents, such as SOPs, may rank above it."""
    slug = {d["title"]: d["slug"] for d in json.loads(corpus_index.read_text(encoding="utf-8"))}
    cases = {c["id"]: c for c in json.loads(golden.read_text(encoding="utf-8"))}
    counts = dict.fromkeys(configs, 0)
    misses: list[dict[str, Any]] = []
    total = 0
    for case in run["cases"]:
        manuals = [slug[t] for t in cases[case["case_id"]]["must_cite"] if slug[t].startswith("manual-")]
        if len(manuals) != 1:
            continue
        total += 1
        for config in configs:
            docs = [chunk.split("#", 1)[0] for chunk in case.get(config, [])]
            first = next((d for d in docs if d.startswith("manual-")), None)
            if first == manuals[0]:
                counts[config] += 1
            else:
                misses.append({"case_id": case["case_id"], "config": config, "expected": manuals[0], "first": first})
    return {"definition": "first asset manual in the ranking is the one manual named by must_cite",
            "cases": total, "correct": {c: f"{n}/{total}" for c, n in counts.items()}, "misses": misses}


def end_to_end(baseline: dict[str, Any], changed: dict[str, Any]) -> dict[str, Any]:
    """Behaviour on the cases both runs completed, recomputed from per_case.jsonl."""
    settings = {r["run_id"]: (r["manifest"].get("settings") or {}).get("retrieval") for r in (baseline, changed)}
    if settings[baseline["run_id"]] != "dense_only" or settings[changed["run_id"]] != "hybrid_rerank":
        raise ComparisonError(f"unexpected retrieval settings {settings}")
    data = same_dataset(baseline, changed)
    done = {r["run_id"]: {c["case_id"]: c for c in r["cases"] if "behaviour" in c} for r in (baseline, changed)}
    common = sorted(set(done[baseline["run_id"]]) & set(done[changed["run_id"]]))
    not_compared = sorted({c["case_id"] for r in (baseline, changed) for c in r["cases"]} - set(common))

    def expected(case: dict[str, Any]) -> bool:
        return case["behaviour"] == case["expected_behaviour"]

    def ambiguous_answered(cases: dict[str, Any]) -> int:
        return sum(1 for i in common if cases[i]["expected_behaviour"] == "clarify" and cases[i]["behaviour"] == "answer")

    b, c = done[baseline["run_id"]], done[changed["run_id"]]
    differing = [{"case_id": i, "expected": c[i]["expected_behaviour"], "baseline": b[i]["behaviour"],
                  "changed": c[i]["behaviour"], "baseline_top_evidence": b[i].get("retrieved", [])[:2],
                  "changed_top_evidence": c[i].get("retrieved", [])[:2]}
                 for i in common if expected(b[i]) != expected(c[i])]
    return {"dataset": data, "baseline": {"run": baseline["run_id"], "retrieval": "dense_only"},
            "changed": {"run": changed["run_id"], "retrieval": "hybrid_rerank"},
            "cases_compared": len(common), "cases_not_compared": not_compared,
            "behaviour_as_expected": {"baseline": sum(expected(b[i]) for i in common),
                                      "changed": sum(expected(c[i]) for i in common)},
            "ambiguous_answered_instead_of_clarified": {"baseline": ambiguous_answered(b),
                                                        "changed": ambiguous_answered(c)},
            "cases_where_only_one_run_behaved_as_expected": differing,
            "metrics_full_run": {"baseline": baseline["metrics"], "changed": changed["metrics"]},
            "note": "metrics_full_run are each run's own metrics.json (A1-cmp over its 33 completed cases); "
                    "the counts above are recomputed on the cases both runs completed"}


def build(runs: Path = RUNS) -> dict[str, Any]:
    golden = load_run(runs, GOLDEN_RETRIEVAL)
    dev = load_run(runs, DEV_RETRIEVAL)
    base, change = load_run(runs, BASELINE_E2E), load_run(runs, CHANGED_E2E)
    configs = ("dense", "hybrid_rerank")
    golden_file, index_file = ROOT / GOLDEN_SET, ROOT / CORPUS_INDEX
    if hashlib.sha256(golden_file.read_bytes()).hexdigest() != dataset(golden)["sha256"]:  # raw bytes, kept by git
        raise ComparisonError("the golden set is not the one the R-golden run used (dataset SHA-256 differs)")
    return {
        "purpose": "M4.C5: baseline (dense-only) vs change (hybrid + rerank) from committed run files",
        "golden_retrieval": {**retrieval_pair(golden, *configs),
                             "cases_with_different_first_document": golden_first_document(golden, *configs),
                             "asset_specific_cases": asset_cases(golden),
                             "single_manual_first": golden_manual_first(golden, golden_file, index_file, configs)},
        "dev_retrieval": {**retrieval_pair(dev, *configs), "asset_specific_cases": asset_cases(dev),
                          "expected_manual_not_first": wrong_manual_first(dev, configs)},
        "dev_end_to_end": end_to_end(base, change),
        "inputs_sha256_lf": {**golden["files"], **dev["files"], **base["files"], **change["files"],
                             GOLDEN_SET: sha256(golden_file), CORPUS_INDEX: sha256(index_file)},
    }


def _metric_rows(pair: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    b, c = pair["metrics"][pair["baseline"]], pair["metrics"][pair["changed"]]
    return [f"| {k} | {b.get(k)} | {c.get(k)} |" for k in keys if k in b or k in c]


def render(result: dict[str, Any]) -> str:
    g, d, e = result["golden_retrieval"], result["dev_retrieval"], result["dev_end_to_end"]
    lines = ["# M4 baseline vs change (generated by scripts/compare_rag_runs.py; do not edit)", "",
             "Every number below is read from committed run files under `evaluation/reports/rag_eval/`; "
             "SHA-256 of each input (LF line endings) is in `comparison.json`.", "",
             f"## 1. Golden set retrieval ({g['dataset']['name']}, {g['dataset']['cases']} cases, run `{g['run']}`)", "",
             f"| Metric | Baseline `{g['baseline']}` | Change `{g['changed']}` |", "|---|---|---|",
             *_metric_rows(g, ("hit@1", "hit@5", "recall@8", "mrr", "multi_hop_full")), "",
             f"Golden cases with an `expected_asset_code`: {g['asset_specific_cases']}, so the run's own "
             "`correct_manual_first` is 0/0. Recomputed here from `must_cite` (definition: "
             f"{g['single_manual_first']['definition']}), on {g['single_manual_first']['cases']} cases:", "",
             "| Configuration | Correct manual first |", "|---|---|",
             *[f"| `{c}` | {n} |" for c, n in g["single_manual_first"]["correct"].items()], "",
             "Cases whose first-ranked document differs between baseline and change:", ""]
    lines += [f"- {r['case_id']}: baseline top 3 {r['baseline_top3']}; change top 3 {r['changed_top3']}"
              for r in g["cases_with_different_first_document"]] or ["- none"]
    lines += ["", f"## 2. Development set retrieval ({d['dataset']['cases']} cases, run `{d['run']}`)", "",
              f"| Metric | Baseline `{d['baseline']}` | Change `{d['changed']}` |", "|---|---|---|",
              *_metric_rows(d, ("correct_manual_first", "hit@1", "hit@5", "recall@5", "recall@8", "mrr")), "",
              f"Asset-specific cases: {d['asset_specific_cases']}. Cases where a configuration did not rank the "
              "expected manual first:", ""]
    lines += [f"- {r['case_id']} (expected `{r['expected_manual']}`): " + "; ".join(
        f"{cfg} top 3 {docs}" for cfg, docs in r["top3_when_missed"].items()) for r in d["expected_manual_not_first"]] \
        or ["- none"]
    lines += ["", f"## 3. Development set, end to end with real Gemini answers ({e['cases_compared']} cases both runs "
              "completed)", "", f"Baseline `{e['baseline']['run']}` (dense only) vs change `{e['changed']['run']}` "
              f"(hybrid + rerank). Not compared: {', '.join(e['cases_not_compared']) or 'none'}.", "",
              "| Measure | Baseline | Change |", "|---|---|---|",
              f"| Behaviour as expected | {e['behaviour_as_expected']['baseline']}/{e['cases_compared']} | "
              f"{e['behaviour_as_expected']['changed']}/{e['cases_compared']} |",
              f"| Ambiguous question answered instead of clarified | "
              f"{e['ambiguous_answered_instead_of_clarified']['baseline']} | "
              f"{e['ambiguous_answered_instead_of_clarified']['changed']} |"]
    for key, label in (("citations", "Citation precision / recall"), ("abstention", "Abstention precision / recall")):
        b, c = e["metrics_full_run"]["baseline"].get(key, {}), e["metrics_full_run"]["changed"].get(key, {})
        lines.append(f"| {label} (each run's metrics.json) | {b.get('precision')} / {b.get('recall')} | "
                     f"{c.get('precision')} / {c.get('recall')} |")
    lines += ["", "Cases where only one run behaved as expected:", ""]
    lines += [f"- {r['case_id']}: expected {r['expected']}; baseline {r['baseline']} (top evidence "
              f"{r['baseline_top_evidence']}); change {r['changed']} (top evidence {r['changed_top_evidence']})"
              for r in e["cases_where_only_one_run_behaved_as_expected"]] or ["- none"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=RUNS)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    try:
        result = build(args.runs)
    except ComparisonError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    # LF on every platform, as the repository stores them
    (args.out / "comparison.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                              encoding="utf-8", newline="\n")
    (args.out / "comparison.md").write_text(render(result), encoding="utf-8", newline="\n")
    print(render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
