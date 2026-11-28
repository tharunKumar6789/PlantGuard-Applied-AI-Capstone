"""M5 P7: the offline workflow dependencies (src/capstone/workflows/offline.py), the scenario fixtures
(tests/fixtures/workflow/) and the read-only run listing (``checkpoints.list_runs``).

Offline; temporary folders. The shared module fixture of test_workflow_nodes blocks the network and checks that the
real vector index, the memory database and the production output folder are untouched.

What is proven: the scenarios produce their intended routes through the REAL, unmodified M4 answer pipeline; a
scripted answer is never used when its excerpt was not retrieved, and is withheld by M4 when the excerpt does not
support it (no fallback); without a scenario the model-backed steps are disabled and nothing is logged or approved;
``list_runs`` reads, never writes, and reports unreadable runs instead of failing."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import nothing_is_written_and_no_network  # noqa: E402,F401 (shared fixture)

from capstone.rag import answer as an  # noqa: E402
from capstone.rag.index import load_index_config  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.workflows import approvals as ap  # noqa: E402
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import graph as wg  # noqa: E402
from capstone.workflows import offline as off  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "workflow"
pytestmark = tn.pytestmark
EXPECTED = {
    # scenario: (status, route, reasons, outcome, recommendation status)
    "minor_belt_auto_log": ("completed", "auto_log", ["minor_c_asset"], "logged", "answered"),
    "critical_compressor_approve": ("awaiting_approval", "human_approval", ["criticality_a"], None, "answered"),
    "critical_compressor_reject": ("awaiting_approval", "human_approval", ["criticality_a"], None, "answered"),
    "abstained_reject_only": ("awaiting_approval", "human_approval", ["uncertain_no_recommendation"], None, "abstained"),
    "queue_failure_retry": ("awaiting_approval", "human_approval", ["criticality_a"], None, "answered"),
}


def fixture(name: str) -> off.OfflineScenario:
    return off.load_scenario(FIXTURES / f"{name}.json")


_variants = iter(range(1, 1000))


def variant(name: str, **answer) -> off.OfflineScenario:
    """A fixture scenario with another stand-in answer, as its OWN record (a different recommendation for a record
    that already has a stored action would rightly end in an action conflict)."""
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    number = next(_variants)
    data["record"].update(record_id=f"PLANTGUARD-8{number:04d}", event_id=f"VPW-E-8{number:05d}")
    data["answer"] = answer
    return off.parse_scenario(data)


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    """One state folder for the module, so the temporary index is built once."""
    return tmp_path_factory.mktemp("offline_state")


def run(state_dir, scenario):
    with off.offline_deps(state_dir, scenario, with_pipeline=True) as deps:
        return wg.run_record(scenario.record, deps), deps


# ---------------------------------------------------------------- scenario fixtures


def test_the_fixture_folder_holds_exactly_the_demo_scenarios_and_they_are_valid():
    files = sorted(p.stem for p in FIXTURES.glob("*.json"))
    assert files == sorted(EXPECTED)
    scenarios = [fixture(name) for name in files]
    assert [s.name for s in scenarios] == files  # the name in the file is the file name
    assert len({s.run_id for s in scenarios}) == len(scenarios) and len({s.record["record_id"] for s in scenarios}) == len(scenarios)
    for scenario in scenarios:
        assert st.initial_state(scenario.record)["run_id"] == scenario.run_id and scenario.description
        assert off.parse_scenario(scenario.as_json()) == scenario  # round trip
        assert "ground_truth" not in json.dumps(scenario.record)  # no answer key in a demo record


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_every_scenario_reaches_its_route_through_the_real_m4_pipeline(shared, name, monkeypatch):
    real, calls = an.answer_question, []
    monkeypatch.setattr(an, "answer_question", lambda *a, **k: (calls.append(1), real(*a, **k))[1])  # observed, not replaced
    scenario = fixture(name)
    state, deps = run(shared, scenario)
    status, route, reasons, outcome, recommendation = EXPECTED[name]
    assert (state["status"], state["route"], state["risk_reasons"], state["outcome"]) == (status, route, reasons, outcome)
    assert state["recommendation"]["status"] == recommendation and state["intake_status"] == "ok" and calls == [1]
    assert state["errors"] == [] and state["quality_flags"] == []
    if recommendation == "answered":
        (citation,) = state["recommendation"]["citations"]
        expected_cite = scenario.answer_cite
        assert citation["chunk_id"] == expected_cite and f"[{expected_cite}]" in state["recommendation"]["text"]
        assert scenario.answer_text.rstrip(".") in state["recommendation"]["text"]
        assert citation["doc_slug"] == ("manual-conv-belt" if "belt" in name else "manual-air-comp")  # the asset's own manual
        assert ap.can_approve(state) == (route == "human_approval") or route == "auto_log"
    else:
        assert state["recommendation"]["citations"] == [] and not ap.can_approve(state)


def test_the_scripted_sentences_are_taken_from_the_cited_excerpts():
    from capstone.rag.index import load_corpus_chunks

    chunks = {c.chunk_id: c.text.lower() for c in load_corpus_chunks(load_index_config())[0]}
    for name in EXPECTED:
        scenario = fixture(name)
        if scenario.answer_mode == "cited":
            words = [w.strip(".,()").lower() for w in scenario.answer_text.split() if len(w.strip(".,()")) > 4]
            found = [w for w in words if w in chunks[scenario.answer_cite]]
            assert len(found) >= 0.6 * len(words), (name, words, found)  # grounded wording, not invented advice


# ---------------------------------------------------------------- no fallback, no bypass of M4


def test_a_scripted_answer_is_not_given_when_its_excerpt_was_not_retrieved(shared):
    scenario = variant("minor_belt_auto_log", mode="cited", cite="manual-robot-weld#s9-99",
                       text="Measure belt tracking deviation relative to idler centerlines.")
    state, deps = run(shared, scenario)
    rec = state["recommendation"]
    assert (rec["status"], rec["reason"], rec["citations"]) == ("abstained", "model_insufficient_evidence", [])
    assert "Measure belt tracking" not in rec["text"]  # the scripted sentence was never presented as an answer
    assert (state["route"], state["status"]) == ("human_approval", "awaiting_approval") and not ap.can_approve(state)
    assert not any(a["action_type"] == "log_minor_issue" for a in state["actions"])


def test_an_invented_sentence_is_withheld_by_the_unmodified_m4_validator(shared):
    scenario = variant("minor_belt_auto_log", mode="cited", text="Replace the gearbox oil and repaint the frame in blue.")
    state, deps = run(shared, scenario)
    rec = state["recommendation"]
    assert (rec["status"], rec["reason"]) == ("abstained", "validation_failed") and "repaint" not in rec["text"]
    assert state["route"] == "human_approval" and "uncertain_no_recommendation" in state["risk_reasons"]
    assert not ap.can_approve(state) and not any(a["action_type"] == "log_minor_issue" for a in state["actions"])


def test_the_default_citation_is_the_first_excerpt_the_retriever_returned(shared, monkeypatch):
    seen = {}
    real = an.answer_question

    def spy(question, **kwargs):
        result = real(question, **kwargs)
        seen["first"] = result.evidence[0].chunk_id if result.evidence else None
        return result

    monkeypatch.setattr(an, "answer_question", spy)
    scenario = variant("minor_belt_auto_log", mode="cited", text="Measure belt tracking deviation relative to idler centerlines.")
    assert scenario.answer_cite == ""
    state, _ = run(shared, scenario)
    assert seen["first"] and state["recommendation"]["citations"][0]["chunk_id"] == seen["first"]


def test_the_extractive_stand_in_also_runs_through_m4(shared):
    state, _ = run(shared, variant("minor_belt_auto_log", mode="extractive"))
    assert state["recommendation"]["status"] in ("answered", "abstained") and state["status"] in ("completed", "awaiting_approval")
    assert st.validate_state(state) and state["errors"] == []


def test_a_different_recommendation_for_a_record_with_a_stored_action_is_a_conflict_not_an_overwrite(tmp_path):
    first = fixture("critical_compressor_approve")
    data = first.as_json()
    data["answer"] = {"mode": "insufficient", "reason": "another reply for the same record"}
    second = off.parse_scenario(data)
    one, deps = run(tmp_path, first)
    two, deps = run(tmp_path, second)
    assert one["status"] == "awaiting_approval" and two["status"] == "failed"
    assert [(e["node"], e["kind"]) for e in two["errors"]] == [("request_review", "action_conflict")]
    (stored,) = deps.actions.actions()
    assert stored.recommendation_hash == one["recommendation_hash"] != two["recommendation_hash"]


def test_offline_module_does_not_patch_or_replace_m4():
    source = (ROOT / "src/capstone/workflows/offline.py").read_text(encoding="utf-8")
    code = source.split('"""', 2)[2]
    for forbidden in ("answer_question", "monkeypatch", "setattr(", "litellm", "genai", "requests", "httpx", "api_key",
                      "use_env_file=True", "runtime/qdrant"):
        assert forbidden not in code, forbidden
    assert "use_env_file=False" in code and "FakeEmbedder" in code and "ScriptedModel" in code


# ---------------------------------------------------------------- live providers stay disabled


def test_without_a_scenario_the_model_backed_steps_are_disabled_and_nothing_is_logged_or_approved(shared):
    record = fixture("minor_belt_auto_log").record
    with off.offline_deps(shared, None, with_pipeline=True) as deps:
        state = wg.run_record(record, deps)
        with pytest.raises(off.ProvidersDisabled):
            deps.nodes.answer_model.generate([])
        with pytest.raises(off.ProvidersDisabled):
            deps.nodes.intake_agent._completion()
    assert state["outcome"] != "logged" and state["approval"] is None
    assert not any(a["action_type"] in ("log_minor_issue", "approved") for a in state["actions"])
    assert state["recommendation"] is None or state["recommendation"]["status"] != "answered"


def test_the_temporary_index_is_under_the_state_folder_and_never_the_real_one(shared, tmp_path, monkeypatch):
    paths = off.StatePaths(shared)
    real = load_index_config().path.resolve()
    assert paths.fake_index.is_dir() and shared.resolve() in paths.fake_index.resolve().parents
    assert paths.fake_index.resolve() != real and real not in paths.fake_index.resolve().parents
    from capstone.rag import index as rag_index

    monkeypatch.setattr(off.StatePaths, "fake_index", property(lambda self: real))
    with pytest.raises(off.OfflineError, match="must not be the real index folder"):
        with off.offline_pipeline(off.StatePaths(tmp_path)):
            pass
    assert rag_index.load_index_config().path.resolve() == real


def test_state_paths_keep_everything_under_the_state_folder(tmp_path):
    paths = off.StatePaths(tmp_path)
    for path in (paths.outputs, paths.checkpoints, paths.locks, paths.fake_index, paths.scenarios):
        assert tmp_path in path.parents
    store = off.action_store(paths)
    assert store.database_path.parent == paths.outputs == store.mirror_dir and store.review_store_path.parent == paths.outputs
    with off.offline_deps(tmp_path, None, with_pipeline=False) as deps:
        assert deps.lock_dir == paths.locks and deps.actions.database_path == store.database_path
        assert deps.nodes.tools is not None and deps.nodes.retriever is None
    assert list(tmp_path.iterdir()) == []  # building the dependencies creates nothing


# ---------------------------------------------------------------- scenario parsing and storage


@pytest.mark.parametrize("change, match", [
    (lambda d: d.update(extra=1), "unknown scenario keys"),
    (lambda d: d.update(scenario_version=2), "unsupported scenario_version"),
    (lambda d: d.pop("scenario_version"), "unsupported scenario_version"),
    (lambda d: d.update(name="Bad Name"), "scenario name"),
    (lambda d: d.update(name="../x"), "scenario name"),
    (lambda d: d.update(record="not a record"), "needs a record"),
    (lambda d: d["record"].pop("record_id"), "needs a record"),
    (lambda d: d["record"].update(record_id="bad id"), "unusable record_id"),
    (lambda d: d.update(intake_reply="x"), "intake_reply"),
    (lambda d: d.update(answer={"mode": "canned"}), "answer.mode"),
    (lambda d: d.update(answer={"mode": "cited"}), "needs 'text'"),
    (lambda d: d.update(answer={"mode": "cited", "text": "Do it [manual-x#s1-01]."}), "needs 'text'"),
    (lambda d: d.update(answer={"mode": "cited", "text": "x", "status": "answered"}), "unknown answer keys"),
    (lambda d: d.update(answer={"mode": "cited", "text": "x", "cite": "Bad Cite!"}), "answer.cite"),
    (lambda d: d.update(answer={"mode": "insufficient"}), "needs a short 'reason'"),
    (lambda d: d.update(answer={"mode": "insufficient", "reason": "x", "text": "y"}), "unknown answer keys"),
    (lambda d: d.update(answer={"mode": "extractive", "text": "y"}), "unknown answer keys"),
])
def test_scenario_files_are_parsed_strictly(change, match):
    data = json.loads((FIXTURES / "minor_belt_auto_log.json").read_text(encoding="utf-8"))
    change(data)
    with pytest.raises(off.OfflineError, match=match):
        off.parse_scenario(data)


def test_unreadable_scenario_files_are_refused(tmp_path):
    with pytest.raises(off.OfflineError, match="cannot read"):
        off.load_scenario(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(off.OfflineError, match="not valid JSON"):
        off.load_scenario(bad)
    bad.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(off.OfflineError, match="must be a JSON object"):
        off.load_scenario(bad)
    bad.write_text(" " * 300_000, encoding="utf-8")
    with pytest.raises(off.OfflineError, match="too large"):
        off.load_scenario(bad)


def test_the_scenario_of_a_run_is_stored_and_found_by_run_id(tmp_path):
    paths = off.StatePaths(tmp_path)
    scenario = fixture("critical_compressor_approve")
    assert off.saved_scenario(paths, scenario.run_id) is None and not paths.scenarios.exists()
    target = off.save_scenario(paths, scenario)
    assert target == paths.scenarios / f"{scenario.run_id}.json" and off.saved_scenario(paths, scenario.run_id) == scenario
    assert [p.name for p in paths.scenarios.iterdir()] == [f"{scenario.run_id}.json"]
    for bad in ("../../x", "RUN-xyz", "", "RUN-0123456789ab"):
        with pytest.raises(off.OfflineError, match="run_id must look like"):
            off.saved_scenario(paths, bad)


# ---------------------------------------------------------------- list_runs (read-only)


def test_list_runs_is_empty_and_creates_nothing_when_there_is_no_checkpoint_database(tmp_path):
    with off.offline_deps(tmp_path, None, with_pipeline=False) as deps:
        assert cp.list_runs(deps, off.StatePaths(tmp_path).checkpoints) == ()
    assert list(tmp_path.iterdir()) == []


def test_list_runs_reports_every_run_and_changes_nothing(tmp_path):
    paths = off.StatePaths(tmp_path)
    started = {}
    for name in ("minor_belt_auto_log", "critical_compressor_approve", "abstained_reject_only"):
        scenario = fixture(name)
        with off.offline_deps(tmp_path, scenario, with_pipeline=True) as deps:
            started[name] = cp.start_run(scenario.record, deps, paths.checkpoints)
    with off.offline_deps(tmp_path, None, with_pipeline=False) as deps:
        ids_before = {r: [c for a in cp.run_history(r, deps, paths.checkpoints) for c in a.checkpoint_ids]
                      for r in (s.state["run_id"] for s in started.values())}
        database = deps.actions.database_path.read_bytes()
        runs = cp.list_runs(deps, paths.checkpoints)
        again = cp.list_runs(deps, paths.checkpoints)
        ids_after = {r: [c for a in cp.run_history(r, deps, paths.checkpoints) for c in a.checkpoint_ids] for r in ids_before}
        assert deps.actions.database_path.read_bytes() == database and deps.actions.decisions() == ()
    assert runs == again and ids_after == ids_before  # no checkpoint written, no decision created
    assert [r.run_id for r in runs] == sorted(ids_before) and all(r.error is None for r in runs)
    by_id = {r.run_id: r for r in runs}
    logged = by_id[started["minor_belt_auto_log"].state["run_id"]]
    assert (logged.status, logged.outcome, logged.waiting, logged.finished, logged.request) == ("completed", "logged", False, True, None)
    waiting = by_id[started["critical_compressor_approve"].state["run_id"]]
    assert (waiting.status, waiting.approval_status, waiting.waiting, waiting.finished) == ("awaiting_approval", "pending", True, False)
    assert waiting.request == started["critical_compressor_approve"].request and waiting.record_id == "PLANTGUARD-90002"
    reject_only = by_id[started["abstained_reject_only"].state["run_id"]]
    assert reject_only.waiting and reject_only.request["allowed_decisions"] == ["reject"]
    assert not (paths.checkpoints / cp.CHECKPOINT_DB_FILE).with_name("plantguard_retries").exists()
    conn = sqlite3.connect(paths.checkpoints / cp.CHECKPOINT_DB_FILE)
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = ?", (cp.RETRY_TABLE,)).fetchone()[0] == 0
    conn.close()


def test_list_runs_reports_unreadable_runs_instead_of_failing(tmp_path):
    paths = off.StatePaths(tmp_path)
    good, bad = fixture("critical_compressor_approve"), fixture("critical_compressor_reject")
    for scenario in (good, bad):
        with off.offline_deps(tmp_path, scenario, with_pipeline=True) as deps:
            result = cp.start_run(scenario.record, deps, paths.checkpoints)
    with off.offline_deps(tmp_path, None, with_pipeline=False) as deps:
        state = result.state
        forged = ap.make_decision(state["run_id"], state["record_id"], state["recommendation_hash"], "approve", "Mallory")
        with cp.open_checkpointer(paths.checkpoints, must_exist=True) as saver:
            graph = wg.build_graph(deps, saver)
            graph.update_state(cp.thread_config(bad.run_id), {"approval_status": "approved", "approval": forged,
                                                              "status": "running"}, as_node="await_approval")
            graph.update_state({"configurable": {"thread_id": "not-a-run"}}, {"schema_version": 1}, as_node="intake")
        runs = {r.run_id: r for r in cp.list_runs(deps, paths.checkpoints)}
        assert deps.actions.decisions() == ()
    assert set(runs) == {good.run_id, bad.run_id, "not-a-run"}
    assert runs[good.run_id].error is None and runs[good.run_id].waiting
    assert runs[bad.run_id].error.startswith("CheckpointInconsistent") and not runs[bad.run_id].waiting
    assert runs[bad.run_id].request is None and runs["not-a-run"].error == "not a PlantGuard run ID"


def test_list_runs_refuses_a_corrupt_checkpoint_file_without_touching_it(tmp_path):
    paths = off.StatePaths(tmp_path)
    paths.checkpoints.mkdir(parents=True)
    path = paths.checkpoints / cp.CHECKPOINT_DB_FILE
    path.write_bytes(b"garbage" * 300)
    with off.offline_deps(tmp_path, None, with_pipeline=False) as deps:
        with pytest.raises(cp.CheckpointUnavailable):
            cp.list_runs(deps, paths.checkpoints)
    assert path.read_bytes() == b"garbage" * 300
