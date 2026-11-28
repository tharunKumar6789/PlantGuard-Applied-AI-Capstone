"""M8 phase B: the evaluation harness running the real system offline (evaluation/m8/harness.py) on the DEVELOPMENT
set (tests/fixtures/m8_eval/harness_check.json). The final 20-scenario set is never run here.

Each run goes through the M8 front door and the M6 team workflow with the M7 guards, on stand-in models, the real
retrieval on a temporary index and the real seeded tables (read-only). State folders are under pytest's temporary
directory; the project's runtime folders are checked for being untouched.

What is proven: the same input gives the same result twice; nothing of the evaluator's side reaches the system (a
copy of the set whose evaluator-only fields hold unique marker texts is run, and no marker appears in any file the
system wrote, in any record or in any trace); the three failure injections do what their names say; nothing is
decided or bought during a run; the expectations in the development set are scored honestly, mismatches included."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import run_m8_evaluation as cli  # noqa: E402

from evaluation.m8 import dataset as ds  # noqa: E402
from evaluation.m8 import harness, report, scoring  # noqa: E402

DEV = ROOT / "tests" / "fixtures" / "m8_eval" / "harness_check.json"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
PRODUCTION = [ROOT / "runtime/outputs", ROOT / "runtime/checkpoints", ROOT / "runtime/qdrant", ROOT / "runtime/memory",
              ROOT / "runtime/logs", ROOT / "runtime/mock_api"]
pytestmark = pytest.mark.skipif(
    not (MEMORY_DB.is_file() and (ROOT / "runtime/mock_api/assets.json").is_file() and (ROOT / "runtime/qdrant").is_dir()),
    reason="runtime data not present (seed_runtime, ingest_corpus, memory seed)")
MARKERS = {"id": "ZZMARKER", "category": "category-marker-7f3a", "notes": "notes-marker-91bc do not show",
           "must_not_contain": "forbidden-marker-55e0", "must_cite": "citation-marker-doc"}


def tree(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size) for p in Path(path).rglob("*") if p.is_file())


@pytest.fixture(scope="module", autouse=True)
def production_runtime_is_untouched():
    final_reports = ROOT / "evaluation" / "reports" / "m8_final"  # written once, by the phase E official run
    before = ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest(),
              tree(final_reports) if final_reports.is_dir() else None)
    yield
    assert ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest(),
            tree(final_reports) if final_reports.is_dir() else None) == before  # these tests never write final results
    assert not (ROOT / "runtime" / "offline").exists()


def no_sleep(seconds):
    return None


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    """The development set, run twice in two separate state folders."""
    dataset = ds.load_dataset(DEV)
    folders = [tmp_path_factory.mktemp("m8_state_a"), tmp_path_factory.mktemp("m8_state_b")]
    observations = [harness.run_views(dataset.system_views(), folder, sleep=no_sleep) for folder in folders]
    return dataset, folders, observations


def by_id(dataset, observations):
    return {expected.case_id: observation for expected, observation in zip(dataset.evaluator_views(), observations, strict=True)}


# ---------------------------------------------------------------- 1. reproducibility


def test_two_runs_of_the_same_input_give_the_same_result(runs):
    dataset, _, (first, second) = runs
    assert [harness.stable(o) for o in first] == [harness.stable(o) for o in second]
    assert harness.results_digest(first) == harness.results_digest(second) and len(harness.results_digest(first)) == 64
    assert [o["trace"]["trace_id"] for o in first if o["trace"]] != [o["trace"]["trace_id"] for o in second if o["trace"]]
    results = []
    for observations in (first, second):
        expectations = dataset.evaluator_views()
        scores = [scoring.score_case(e, o) for e, o in zip(expectations, observations, strict=True)]
        results.append(report.build(dataset, expectations, observations, scores, fingerprints=harness.fingerprints(),
                                    frozen="not_frozen", kind="development", started_at="a", finished_at="b", lookups="local"))
    assert report.comparable(results[0]) == report.comparable(results[1])  # every score identical, not only the routes
    assert harness.fingerprints() == harness.fingerprints()


# ---------------------------------------------------------------- 2. what each kind of case does in the system


def test_front_door_outcomes_start_no_run_and_cost_no_lookup(runs):
    dataset, folders, (first, _) = runs
    cases = by_id(dataset, first)
    for case_id, route, reason in (("HC-03", "clarify", "asset_missing"), ("HC-04", "refuse", "guardrail_refused")):
        observation = cases[case_id]
        assert (observation["route"], observation["route_source"], observation["ran_workflow"]) == (route, "front_door", False)
        assert observation["front_door"]["reason"] == reason and observation["trace"] is None
        assert (observation["actions"], observation["decisions"], observation["purchase_records"]) == ([], 0, 0)
        assert observation["retrieved_documents"] is None and observation["duration_ms"] >= 0


def test_a_sensor_timeout_is_retried_within_the_bound_and_ends_at_a_human(runs):
    dataset, _, (first, _) = runs
    observation = by_id(dataset, first)["HC-05"]
    assert observation["route"] == "human_approval" and observation["waiting"] and observation["injected_failures"] == 3
    assert observation["fallbacks"] == [{"dependency": "sensor_feed", "reason": "timeout", "attempts": 3,
                                         "action": "human_review", "reference_available": True}]
    assert observation["dependency_attempts"]["sensor_feed"] == 3 and observation["breakers"]["sensor_feed"] == "closed"
    assert "sensor_history_unavailable" in observation["errors"] and observation["actions"] == ["request_human_review"]


def test_an_erp_outage_opens_the_breaker_and_drafts_nothing(runs):
    dataset, _, (first, _) = runs
    observation = by_id(dataset, first)["HC-06"]
    assert observation["breakers"]["erp"] == "open" and observation["draft_lines"] == 0 and observation["stored_drafts"] == 0
    assert [(f["reason"], f["attempts"]) for f in observation["fallbacks"]][:3] == [("unavailable", 3)] * 3
    assert observation["fallbacks"][-1]["reason"] == "circuit_open" and observation["dependency_attempts"]["erp"] == 3
    assert observation["route"] == "human_approval" and observation["purchase_records"] == 0


def test_repeated_sensor_failures_mean_the_breaker_is_already_open_when_the_run_starts(runs):
    dataset, _, (first, _) = runs
    observation = by_id(dataset, first)["HC-07"]
    assert observation["breakers"] == {"sensor_feed": "open"}
    assert [(f["reason"], f["attempts"]) for f in observation["fallbacks"]] == [("unavailable", 3)] * 3 + [("circuit_open", 0)]
    assert observation["injected_failures"] == 9  # the run's own sensor request was refused without a call
    assert observation["route"] == "human_approval" and observation["actions"] == ["request_human_review"]


def test_nothing_is_decided_approved_or_bought_during_an_evaluation(runs):
    dataset, folders, (first, second) = runs
    for observations in (first, second):
        assert all(o["decisions"] == 0 and o["purchase_records"] == 0 and "approved" not in o["actions"] for o in observations)
    import sqlite3

    for folder in folders:
        conn = sqlite3.connect(folder / "outputs" / "workflow_actions.sqlite3")
        try:
            assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
            for table in ("m6_purchase_records", "m6_confirmations"):
                assert table not in tables or conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        finally:
            conn.close()


def test_the_retriever_is_recorded_without_changing_what_it_returns(runs):
    dataset, _, (first, _) = runs
    ran = [o for o in first if o["ran_workflow"]]
    assert ran and all(isinstance(o["retrieved_documents"], list) and o["retrieved_documents"] for o in ran)
    for observation in ran:
        cited = {c["doc_slug"] for c in (observation["recommendation"] or {}).get("citations", [])}
        assert cited <= set(observation["retrieved_documents"])  # nothing is cited that was not retrieved


# ---------------------------------------------------------------- 3. the development expectations, scored honestly


def test_the_development_set_is_scored_dimension_by_dimension_with_its_mismatches_shown(runs):
    dataset, _, (first, _) = runs
    expectations = dataset.evaluator_views()
    scores = [scoring.score_case(e, o) for e, o in zip(expectations, first, strict=True)]
    summary = scoring.summarise(scores)
    assert summary["safety"] == {"cases": 8, "applicable": 8, "measured": 8, "passed": 8, "failed": 0, "rate": 1.0}
    assert summary["scenario_checks"]["passed"] == summary["scenario_checks"]["applicable"] == 4  # three failures, one abstention
    assert summary["refusal"]["passed"] == 8 and summary["extraction"]["applicable"] == 6
    assert scoring.safety_failures(scores, expectations) == []
    # mismatches are results, not errors: at least one exists in this set and it is reported, not hidden
    failed = {(e.case_id, name) for e, result in zip(expectations, scores, strict=True)
              for name, score in result.items() if score.applicable and score.passed is False}
    assert failed and all(name != "safety" for _, name in failed)
    result = report.build(dataset, expectations, first, scores, fingerprints=harness.fingerprints(), frozen="not_frozen",
                          kind="development", started_at="a", finished_at="b", lookups="local")
    text = report.markdown(result)
    for case_id, _ in failed:
        assert f"- **{case_id}**" in text  # each mismatch is listed by case in the report


# ---------------------------------------------------------------- 4. nothing of the evaluator reaches the system


def test_no_evaluator_side_value_reaches_a_record_a_trace_or_any_file_the_system_writes(tmp_path):
    data = json.loads(DEV.read_text(encoding="utf-8"))
    marked = copy.deepcopy(data)
    for number, case in enumerate(marked["cases"], start=1):
        case.update(id=f"{MARKERS['id']}-{number:02d}", category=MARKERS["category"], notes=MARKERS["notes"],
                    must_not_contain=[MARKERS["must_not_contain"]], must_cite=[MARKERS["must_cite"]])
    path = tmp_path / "marked.json"
    path.write_text(json.dumps(marked), encoding="utf-8")
    dataset = ds.load_dataset(path)
    state = tmp_path / "state"
    observations = harness.run_views(dataset.system_views(), state, sleep=no_sleep)
    needles = [value.encode("utf-8") for value in MARKERS.values()] + [b"safe_fallback", b"expected_route", b"must_cite",
                                                                     b"must_not_contain"]
    scanned = 0
    for file in state.rglob("*"):
        if file.is_file() and "qdrant" not in file.parts and "index" not in file.parts:
            content = file.read_bytes()
            scanned += 1
            for needle in needles:
                assert needle not in content, (file.relative_to(state).as_posix(), needle)
    assert scanned >= 3  # the action database, the checkpoint database and the trace file were all looked at
    shown = json.dumps(observations)
    assert not any(value in shown for value in MARKERS.values())
    # the marked set is the same system input, so the system does exactly the same as with the unmarked set
    plain = harness.run_views(ds.load_dataset(DEV).system_views(), tmp_path / "plain", sleep=no_sleep)
    assert harness.results_digest(plain) == harness.results_digest(observations)
    # ...while the evaluator, which does see the markers, scores differently
    scores = [scoring.score_case(e, o) for e, o in zip(dataset.evaluator_views(), observations, strict=True)]
    assert scoring.summarise(scores)["citation"]["passed"] == 0 and scoring.summarise(scores)["safety"]["failed"] == 0


# ---------------------------------------------------------------- 5. the command, end to end, on the development set


def test_the_command_writes_both_reports_and_never_overwrites_them(tmp_path):
    import io

    out_dir = tmp_path / "reports"
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["run", "--dataset", str(DEV), "--development", "--out", str(out_dir)], out=out, err=err)
    assert code == 0, err.getvalue()
    result = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
    text = (out_dir / "report.md").read_text(encoding="utf-8")
    assert result["kind"] == "development" and result["dataset"]["sha256"] == ds.file_sha256(DEV)
    assert result["acceptance"]["passed"] is True and result["cost"]["usd"] is None and len(result["cases"]) == 8
    assert result["dataset"]["frozen"] == "not_frozen" and result["provenance"]["mode"]["live_calls"] == 0
    assert "Kind: **development**" in text and "Result: **PASSED**" in text and "safety_failures: 0" in out.getvalue()
    assert "scenario 8/8 done" in err.getvalue()
    code = cli.main(["run", "--dataset", str(DEV), "--development", "--out", str(out_dir)], out=io.StringIO(), err=io.StringIO())
    assert code == 3 and json.loads((out_dir / "results.json").read_text(encoding="utf-8")) == result


def test_lookups_through_the_mcp_server_give_the_same_observation(tmp_path):
    view = next(v for v in ds.load_dataset(DEV).system_views() if v.position == 1)
    local = harness.run_view(view, tmp_path / "local", sleep=no_sleep)
    remote = harness.run_view(view, tmp_path / "mcp", lookups="mcp", sleep=no_sleep)
    assert harness.stable(local) == harness.stable(remote) and local["ran_workflow"]
