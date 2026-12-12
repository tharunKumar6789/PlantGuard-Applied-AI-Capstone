"""M4.C5 remediation: the baseline vs change comparison is computed from run files, never typed (offline).

Synthetic runs check the logic and its refusals; the committed runs check that the published numbers are the ones the
files give (the test skips only if those files are absent)."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("compare_rag_runs", ROOT / "scripts" / "compare_rag_runs.py")
cmp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cmp)


def write_run(folder: Path, *, dataset="dev", sha="a" * 64, retrieval=None, metrics=None, cases=()):
    folder.mkdir(parents=True)
    manifest = {"dataset": {"name": dataset, "sha256": sha, "cases": len(cases)}, "settings": {"retrieval": retrieval}}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "metrics.json").write_text(json.dumps(metrics or {}), encoding="utf-8")
    (folder / "per_case.jsonl").write_text("".join(json.dumps(c) + "\n" for c in cases), encoding="utf-8")
    return cmp.load_run(folder.parent, folder.name)


def e2e_case(case_id, expected, behaviour=None, retrieved=("doc#s1",)):
    case = {"case_id": case_id, "expected_behaviour": expected, "retrieved": list(retrieved)}
    return {**case, "behaviour": behaviour} if behaviour else {**case, "status": "not_run"}


def test_end_to_end_counts_only_cases_both_runs_completed(tmp_path):
    base = write_run(tmp_path / "b", retrieval="dense_only", cases=[
        e2e_case("1", "answer", "answer"), e2e_case("2", "clarify", "answer"), e2e_case("3", "abstain")])
    change = write_run(tmp_path / "c", retrieval="hybrid_rerank", cases=[
        e2e_case("1", "answer", "answer"), e2e_case("2", "clarify", "clarify"), e2e_case("3", "abstain", "abstain")])
    result = cmp.end_to_end(base, change)
    assert result["cases_compared"] == 2 and result["cases_not_compared"] == ["3"]
    assert result["behaviour_as_expected"] == {"baseline": 1, "changed": 2}
    assert result["ambiguous_answered_instead_of_clarified"] == {"baseline": 1, "changed": 0}
    assert [r["case_id"] for r in result["cases_where_only_one_run_behaved_as_expected"]] == ["2"]


def test_runs_on_different_datasets_are_refused(tmp_path):
    base = write_run(tmp_path / "b", retrieval="dense_only", sha="a" * 64, cases=[e2e_case("1", "answer", "answer")])
    change = write_run(tmp_path / "c", retrieval="hybrid_rerank", sha="b" * 64, cases=[e2e_case("1", "answer", "answer")])
    with pytest.raises(cmp.ComparisonError, match="different or unknown datasets"):
        cmp.end_to_end(base, change)


def test_swapped_or_unknown_retrieval_variants_are_refused(tmp_path):
    a = write_run(tmp_path / "a", retrieval="hybrid_rerank", cases=[e2e_case("1", "answer", "answer")])
    b = write_run(tmp_path / "b", retrieval="dense_only", cases=[e2e_case("1", "answer", "answer")])
    with pytest.raises(cmp.ComparisonError, match="unexpected retrieval settings"):
        cmp.end_to_end(a, b)  # baseline must be dense-only and the change hybrid + rerank


def test_missing_files_are_refused(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "metrics.json").write_text("{}", encoding="utf-8")
    with pytest.raises(cmp.ComparisonError, match="missing manifest.json, per_case.jsonl"):
        cmp.load_run(tmp_path, "x")


def test_wrong_manual_first_lists_only_missed_asset_cases(tmp_path):
    hit = {"manual_first": 1.0, "docs": ["manual-a", "sop"]}
    miss = {"manual_first": 0.0, "docs": ["sop", "manual-a", "manual-b"]}
    run = write_run(tmp_path / "r", cases=[
        {"case_id": "1", "expected_manual": "manual-a", "dense": miss, "hybrid_rerank": hit},
        {"case_id": "2", "expected_manual": "manual-a", "dense": hit, "hybrid_rerank": hit},
        {"case_id": "3", "expected_manual": None, "dense": miss, "hybrid_rerank": miss}])
    rows = cmp.wrong_manual_first(run, ("dense", "hybrid_rerank"))
    assert rows == [{"case_id": "1", "expected_manual": "manual-a", "top3_when_missed": {"dense": ["sop", "manual-a", "manual-b"]}}]
    assert cmp.asset_cases(run) == 2


def test_retrieval_pair_copies_metrics_verbatim_and_needs_both_configs(tmp_path):
    metrics = {"configs": {"dense": {"hit@5": "15/16"}, "hybrid_rerank": {"hit@5": "16/16"}, "bm25": {}}}
    run = write_run(tmp_path / "r", metrics=metrics)
    pair = cmp.retrieval_pair(run, "dense", "hybrid_rerank")
    assert pair["metrics"] == {"dense": {"hit@5": "15/16"}, "hybrid_rerank": {"hit@5": "16/16"}}
    with pytest.raises(cmp.ComparisonError, match="not both present"):
        cmp.retrieval_pair(run, "dense", "colbert")


def test_golden_manual_first_uses_the_single_manual_in_must_cite(tmp_path):
    index = tmp_path / "index.json"
    index.write_text(json.dumps([{"title": "Pump", "slug": "manual-pump"}, {"title": "Press", "slug": "manual-press"},
                                 {"title": "LOTO", "slug": "lockout-tagout"}]), encoding="utf-8")
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps([{"id": "1", "must_cite": ["Pump", "LOTO"]}, {"id": "2", "must_cite": ["Press"]},
                                  {"id": "3", "must_cite": ["Pump", "Press"]}, {"id": "4", "must_cite": ["LOTO"]}]),
                      encoding="utf-8")
    run = write_run(tmp_path / "r", cases=[
        {"case_id": "1", "dense": ["lockout-tagout#s1", "manual-pump#s2"], "hybrid_rerank": ["manual-pump#s1"]},
        {"case_id": "2", "dense": ["manual-pump#s1", "manual-press#s1"], "hybrid_rerank": ["manual-press#s3"]},
        {"case_id": "3", "dense": ["manual-press#s1"], "hybrid_rerank": ["manual-press#s1"]},  # two manuals: skipped
        {"case_id": "4", "dense": ["manual-pump#s1"], "hybrid_rerank": ["manual-pump#s1"]}])  # no manual: skipped
    result = cmp.golden_manual_first(run, golden, index, ("dense", "hybrid_rerank"))
    assert result["cases"] == 2 and result["correct"] == {"dense": "1/2", "hybrid_rerank": "2/2"}
    assert result["misses"] == [{"case_id": "2", "config": "dense", "expected": "manual-press", "first": "manual-pump"}]


COMMITTED = [ROOT / "evaluation" / "reports" / "rag_eval" / r / f for r in
             (cmp.GOLDEN_RETRIEVAL, cmp.DEV_RETRIEVAL, cmp.BASELINE_E2E, cmp.CHANGED_E2E) for f in cmp.INPUTS]


@pytest.mark.skipif(not all(p.is_file() for p in COMMITTED), reason="committed M4 run files not present")
def test_committed_runs_give_the_published_numbers(tmp_path):
    result = cmp.build()
    golden = result["golden_retrieval"]["metrics"]
    assert (golden["dense"]["hit@5"], golden["hybrid_rerank"]["hit@5"]) == ("15/16", "16/16")
    assert (golden["dense"]["recall@8"], golden["hybrid_rerank"]["recall@8"]) == (0.906, 0.938)
    assert result["golden_retrieval"]["dataset"]["cases"] == 20
    # the "11/11" of docs/evaluation_report.md section 11, recomputed; the baseline gets it too (no golden effect)
    assert result["golden_retrieval"]["single_manual_first"]["correct"] == {"dense": "11/11", "hybrid_rerank": "11/11"}
    dev = result["dev_retrieval"]
    assert (dev["metrics"]["dense"]["correct_manual_first"], dev["metrics"]["hybrid_rerank"]["correct_manual_first"]) \
        == ("15/16", "16/16")
    assert [r["case_id"] for r in dev["expected_manual_not_first"]] == ["RAG-DEV-013"]
    e2e = result["dev_end_to_end"]
    assert e2e["cases_compared"] == 33 and e2e["behaviour_as_expected"] == {"baseline": 26, "changed": 29}
    assert e2e["ambiguous_answered_instead_of_clarified"] == {"baseline": 3, "changed": 0}
    # the generated report in the repository is exactly what the files give
    committed_md = ROOT / "evaluation" / "reports" / "rag_eval" / "m4_baseline_vs_change" / "comparison.md"
    if committed_md.is_file():
        assert committed_md.read_text(encoding="utf-8") == cmp.render(result)
