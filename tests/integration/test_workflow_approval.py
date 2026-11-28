"""M5 P6: persistent checkpoints, start versus resume, human approval and rejection
(src/capstone/workflows/checkpoints.py, approvals.py and the approval part of graph.py), in one process.

Offline: the real M1-M4 components with fakes (as in test_workflow_nodes), the P4 action store and the SQLite
checkpoint file on pytest's temporary folders, network sockets blocked. The shared module fixture checks that the
production runtime folders (memory database, vector index, outputs) are untouched.

Restarts in separate operating-system processes, crashes and races are in test_workflow_recovery.py."""

import json
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import test_workflow_graph as tg  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import m2, nothing_is_written_and_no_network, pipeline  # noqa: E402,F401 (shared fixtures)

from capstone.rag import answer as an  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.tools import actions as m2_actions  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.workflows import approvals as ap  # noqa: E402
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import graph as wg  # noqa: E402
from capstone.workflows import locks  # noqa: E402
from capstone.workflows import nodes as wn  # noqa: E402

pytestmark = tn.pytestmark
AIR_COMP = tg.AIR_COMP
WHEN = datetime(2026, 11, 22, 11, 0, tzinfo=UTC)
P3_NODES = ("intake", "context", "recommend", "risk_route")


@pytest.fixture
def trace(monkeypatch):
    """Records every node function that actually executes (the graph resolves them at call time)."""
    seen: list[str] = []

    def wrap(module, attribute, name):
        real = getattr(module, attribute)

        def traced(*args, **kwargs):
            seen.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(module, attribute, traced)

    for name in P3_NODES:
        wrap(wn, f"{name}_node", name)
    for name in ("auto_log", "request_review", "clarify", "refuse"):
        wrap(wg, f"{name}_node", name)
    for name in ("await_approval", "execute_approved", "record_rejection"):
        wrap(ap, f"{name}_node", name)
    return seen


@pytest.fixture
def env(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, fake = tg.make_graph_deps(tmp_path, pipeline, m2)
    return deps, tmp_path / "checkpoints", fake


def start(env, **overrides):
    deps, folder, _ = env
    return cp.start_run(tn.record(**{**AIR_COMP, **overrides}), deps, folder)


def decide(env, result_or_state, decision="approve", **overrides):
    deps, folder, _ = env
    state = getattr(result_or_state, "state", result_or_state)
    values = dict(decision=decision, record_id=state["record_id"], recommendation_hash=state["recommendation_hash"],
                  approver="Asha Rao", note="" if decision == "approve" else "Wait for the planned stop.",
                  clock=lambda: WHEN)
    values.update(overrides)
    return cp.decide_run(overrides.pop("run_id", state["run_id"]), deps, folder,
                         **{k: v for k, v in values.items() if k != "run_id"})


def decisions(deps):
    return tg.db_rows(deps, "decisions")


def approved(deps):
    return [r for r in tg.db_rows(deps) if r[1] == "approved"]


def everything(env):
    """All persistent evidence of a test: database rows, queue lines and the stored run states."""
    deps, folder, _ = env
    return (tg.db_rows(deps), decisions(deps), tg.queue(deps))


def forge(env, run_id, values, as_node):
    """Write a state update straight into the checkpoint file, as someone editing it by hand would."""
    deps, folder, _ = env
    with cp.open_checkpointer(folder, must_exist=True) as saver:
        wg.build_graph(deps, saver).update_state(cp.thread_config(run_id), values, as_node=as_node)


# ---------------------------------------------------------------- 1. start: persistence and the approval interrupt


def test_start_persists_the_run_and_stops_at_the_approval_interrupt(env, trace):
    deps, folder, fake = env
    result = start(env)
    state = result.state
    assert trace == [*P3_NODES, "request_review", "await_approval"]
    assert result.waiting and result.invocations == 1
    assert (state["status"], state["approval_status"], state["approval"], state["outcome"]) == (
        "awaiting_approval", "pending", None, None)
    assert [a["action_type"] for a in state["actions"]] == ["request_human_review"]
    assert decisions(deps) == [] and approved(deps) == [] and len(tg.queue(deps)) == 1
    request = result.request
    assert (request["run_id"], request["record_id"], request["recommendation_hash"]) == (
        state["run_id"], state["record_id"], state["recommendation_hash"])
    assert request["can_approve"] and request["allowed_decisions"] == ["approve", "reject"]
    assert request["recommendation"] == state["recommendation"]["text"] and request["citations"]
    assert (request["asset_tag"], request["criticality"], request["risk_reasons"]) == ("VPW-AIR-COMP-01", "A", ["criticality_a"])
    assert request["review_id"] == state["actions"][0]["review_id"] and json.loads(json.dumps(request)) == request
    assert cp.checkpoint_path(folder).is_file() and cp.checkpoint_path(folder).name == "plantguard_workflow.sqlite3"


def test_the_checkpoint_has_its_own_file_separate_from_actions_and_memory(env):
    deps, folder, _ = env
    start(env)
    names = {p.name for p in folder.iterdir()}
    assert "plantguard_workflow.sqlite3" in names
    assert names <= {"plantguard_workflow.sqlite3", "plantguard_workflow.sqlite3-wal", "plantguard_workflow.sqlite3-shm"}
    assert folder.resolve() not in (deps.actions.database_path.parent.resolve(), tn.MEMORY_DB.parent.resolve())
    conn = sqlite3.connect(cp.checkpoint_path(folder))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert tables == {"checkpoints", "writes"}  # LangGraph's tables only: no action, decision or memory table
    conn = sqlite3.connect(deps.actions.database_path)
    assert {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {"actions", "decisions"}
    conn.close()


@pytest.mark.parametrize("overrides, outcome, last", [
    ({"asset_tag": "VPW-CONV-BELT-01", "asset_code": "CONV-BELT", "readings": tn.record()["readings"]}, "logged", "auto_log"),
    ({"asset_tag": "VPW-CONV-BELT-99"}, "clarification_requested", "clarify"),
])
def test_runs_that_need_no_approval_complete_and_a_later_resume_runs_nothing(env, trace, overrides, outcome, last):
    deps, folder, fake = env
    result = start(env, **overrides)
    assert (result.state["status"], result.state["outcome"], result.waiting, result.request) == ("completed", outcome, False, None)
    assert trace[-1] == last
    before, calls, evidence = list(trace), len(fake.calls), everything(env)
    again = cp.resume_run(result.state["run_id"], deps, folder)
    assert again.state == result.state and again.invocations == 0 and not again.waiting
    assert trace == before and len(fake.calls) == calls and everything(env) == evidence


def test_load_run_reads_the_stored_run_without_running_anything(env, trace):
    deps, folder, _ = env
    result = start(env)
    before = list(trace)
    snapshot = cp.load_run(result.state["run_id"], deps, folder)
    assert snapshot.state == result.state and snapshot.waiting and not snapshot.finished
    assert snapshot.next_nodes == ("await_approval",) and snapshot.request == result.request and trace == before


# ---------------------------------------------------------------- 2. start is never a resume, resume is never a start


def test_a_pending_run_is_not_overwritten_by_a_new_start(env, trace):
    deps, folder, fake = env
    first = start(env)
    before, calls, evidence = list(trace), len(fake.calls), everything(env)
    for overrides in ({}, {"raw_text": "A completely different report for the same record."}):
        with pytest.raises(cp.RunAlreadyExists, match="was not overwritten"):
            start(env, **overrides)
    with pytest.raises(cp.RunAlreadyExists):
        cp.start_run(tn.record(**AIR_COMP), deps, folder, retry_failed=True)  # a pending run is not a failed run
    assert trace == before and len(fake.calls) == calls and everything(env) == evidence
    assert cp.load_run(first.state["run_id"], deps, folder).state == first.state
    assert decide(env, first).state["outcome"] == "approved_recorded"  # and it can still be decided


def test_a_completed_run_is_not_overwritten_by_a_new_start(env, trace):
    deps, folder, fake = env
    done = decide(env, start(env))
    before, evidence = list(trace), everything(env)
    for retry in (False, True):
        with pytest.raises(cp.RunAlreadyExists):
            cp.start_run(tn.record(**AIR_COMP), deps, folder, retry_failed=retry)
    assert trace == before and everything(env) == evidence
    assert cp.load_run(done.state["run_id"], deps, folder).state == done.state


def test_resume_refuses_a_missing_checkpoint_and_never_starts_a_workflow(env, trace):
    deps, folder, fake = env
    run_id = st.run_id_for("PLANTGUARD-00042")
    for call in (lambda: cp.resume_run(run_id, deps, folder), lambda: cp.load_run(run_id, deps, folder),
                 lambda: cp.decide_run(run_id, deps, folder, decision="approve", record_id="PLANTGUARD-00042",
                                       recommendation_hash="a" * 64, approver="Asha Rao")):
        with pytest.raises(cp.RunNotFound, match="no checkpoint"):
            call()
    assert not folder.exists()  # the checkpoint database was not even created
    assert trace == [] and fake.calls == [] and not deps.actions.database_path.exists()
    start(env, record_id="PLANTGUARD-00077", event_id="VPW-E-000077")  # the file exists now, the run still does not
    before, evidence = list(trace), everything(env)
    for call in (lambda: cp.resume_run(run_id, deps, folder), lambda: cp.load_run(run_id, deps, folder),
                 lambda: cp.decide_run(run_id, deps, folder, decision="approve", record_id="PLANTGUARD-00042",
                                       recommendation_hash="a" * 64, approver="Asha Rao")):
        with pytest.raises(cp.RunNotFound, match=f"no checkpoint exists for {run_id}"):
            call()
    assert trace == before and everything(env) == evidence
    with cp.open_checkpointer(folder, must_exist=True) as saver:
        assert saver.get_tuple(cp.thread_config(run_id)) is None  # nothing was created for the unknown run


@pytest.mark.parametrize("bad", ["", "RUN-xyz", "PLANTGUARD-00042", "../x", "RUN-0123456789ab", None])
def test_a_malformed_run_id_is_refused_before_anything_is_opened(env, bad):
    deps, folder, _ = env
    with pytest.raises(cp.RunNotFound):
        cp.resume_run(bad, deps, folder)
    assert not folder.exists() and not deps.lock_dir.exists()


def test_resuming_a_pending_run_without_a_decision_keeps_it_pending_and_runs_nothing(env, trace):
    deps, folder, fake = env
    first = start(env)
    before, evidence = list(trace), everything(env)
    for _ in range(3):
        again = cp.resume_run(first.state["run_id"], deps, folder)
        assert again.waiting and again.invocations == 0 and again.state == first.state and again.request == first.request
    assert trace == before and everything(env) == evidence and decisions(deps) == []


def test_a_record_without_a_usable_id_starts_nothing(env):
    deps, folder, _ = env
    for bad in ({"event_id": "VPW-E-000001"}, {"record_id": "bad id"}, "not a record"):
        with pytest.raises(st.StateError):
            cp.start_run(bad, deps, folder)
    assert not folder.exists()


# ---------------------------------------------------------------- 3. approval


def test_an_approval_records_the_decision_and_the_action_once_and_completes_the_run(env, trace):
    deps, folder, _ = env
    first = start(env)
    before = list(trace)
    done = decide(env, first)
    state = done.state
    assert trace[len(before):] == ["await_approval", "execute_approved"]  # no earlier node ran again
    assert (state["status"], state["outcome"], state["approval_status"]) == ("completed", "approved_recorded", "approved")
    assert not done.waiting and done.request is None and done.invocations == 1
    (d,), (a,) = decisions(deps), approved(deps)
    assert (d[1], d[2], d[3], d[4], d[5]) == (state["run_id"], state["record_id"], state["recommendation_hash"], "approve", "Asha Rao")
    assert a[5] == d[0] and a[4] == state["recommendation_hash"]
    assert st.ApprovalDecision.model_validate(state["approval"]).decided_at == WHEN
    assert [(x["action_type"], x["status"]) for x in state["actions"]] == [
        ("request_human_review", "created"), ("approved", "existing")]  # written with the decision, found by the node
    assert state["actions"][1]["action_key"] == a[0] == wa.approved_action_key(state["record_id"])
    mirror = (deps.actions.mirror_dir / wa.APPROVED_MIRROR).read_text(encoding="utf-8").splitlines()
    assert len(mirror) == 1 and state["recommendation"]["text"] in mirror[0] and state["run_id"] in mirror[0]
    assert deps.actions.integrity_violations() == () and len(tg.queue(deps)) == 1
    assert state["recommendation"] == first.state["recommendation"] and state["route"] == "human_approval"


def test_the_decision_is_committed_before_the_graph_is_resumed(env, monkeypatch):
    deps, folder, _ = env
    first = start(env)
    seen = {}
    real = cp._advance

    def spy(graph, run_id, graph_deps):
        seen["decisions"], seen["approved"] = len(decisions(deps)), len(approved(deps))
        seen["checkpoint_status"] = cp._snapshot(graph, run_id).state["status"]
        return real(graph, run_id, graph_deps)

    monkeypatch.setattr(cp, "_advance", spy)
    decide(env, first)
    assert seen == {"decisions": 1, "approved": 1, "checkpoint_status": "awaiting_approval"}


# ---------------------------------------------------------------- 4. rejection


def test_a_rejection_records_the_reason_releases_nothing_and_closes_the_run(env, trace):
    deps, folder, _ = env
    first = start(env)
    before = list(trace)
    done = decide(env, first, "reject")
    state = done.state
    assert trace[len(before):] == ["await_approval", "record_rejection"]
    assert (state["status"], state["outcome"], state["approval_status"]) == ("completed", "rejected", "rejected")
    assert state["approval"]["note"] == "Wait for the planned stop." and state["approval"]["decision"] == "reject"
    assert [x["action_type"] for x in state["actions"]] == ["request_human_review"]
    assert len(decisions(deps)) == 1 and approved(deps) == []
    assert not (deps.actions.mirror_dir / wa.APPROVED_MIRROR).exists()


@pytest.mark.parametrize("overrides", [
    {"decision": "reject", "note": ""}, {"decision": "reject", "note": "   "},
    {"approver": ""}, {"approver": "  "}, {"approver": "Asha\x00"}, {"decision": "maybe"}, {"decision": "approved"},
    {"decision": "reject", "note": "n" * 301},
])
def test_invalid_decisions_are_refused_and_the_run_stays_pending(env, trace, overrides):
    deps, folder, _ = env
    first = start(env)
    before, evidence = list(trace), everything(env)
    with pytest.raises(wa.DecisionRejected, match="invalid decision"):
        decide(env, first, **overrides)
    assert trace == before and everything(env) == evidence and decisions(deps) == []
    assert cp.load_run(first.state["run_id"], deps, folder).state == first.state


# ---------------------------------------------------------------- 5. binding to run, record and recommendation


def test_a_decision_for_another_record_or_recommendation_is_refused(env, trace):
    deps, folder, _ = env
    first = start(env)
    other = start(env, record_id="PLANTGUARD-00077", event_id="VPW-E-000077",
                  raw_text="Compressor discharge temperature slowly rising.")
    assert other.state["run_id"] != first.state["run_id"]
    before, evidence = list(trace), everything(env)
    wrong = [
        ({"record_id": other.state["record_id"]}, "does not belong to this run and record"),
        ({"record_id": "PLANTGUARD-99999"}, "does not belong to this run and record"),
        ({"recommendation_hash": "9" * 64}, "not for the recommendation on file"),
        ({"recommendation_hash": "not a hash"}, "invalid decision"),
        ({"recommendation_hash": st.recommendation_hash({**first.state["recommendation"], "text": "Other text."})},
         "not for the recommendation on file"),
    ]
    for choice in ("approve", "reject"):
        for overrides, match in wrong:
            with pytest.raises(wa.DecisionRejected, match=match):
                decide(env, first, choice, **overrides)
    with pytest.raises(wa.DecisionRejected, match="does not belong"):  # run B's ID with run A's record and hash
        cp.decide_run(other.state["run_id"], deps, folder, decision="approve", record_id=first.state["record_id"],
                      recommendation_hash=first.state["recommendation_hash"], approver="Asha Rao")
    assert trace == before and everything(env) == evidence and decisions(deps) == [] and approved(deps) == []
    assert decide(env, first).state["outcome"] == "approved_recorded"  # the right binding is accepted afterwards
    assert cp.load_run(other.state["run_id"], deps, folder).waiting  # and the other run is untouched


def test_the_stored_hash_is_recomputed_from_the_stored_recommendation(env):
    """The checkpoint is edited: the recommendation text changes but the hash field keeps the approved-looking value."""
    deps, folder, _ = env
    first = start(env)
    forge(env, first.state["run_id"],
          {"recommendation": {**first.state["recommendation"], "text": "Bypass the guard [manual-conv-belt#s4-01]."}},
          "request_review")
    with pytest.raises(cp.CheckpointIncompatible, match="recommendation_hash does not match"):
        decide(env, first)
    assert decisions(deps) == [] and approved(deps) == []


# ---------------------------------------------------------------- 6. first decision wins; repeats do nothing


@pytest.mark.parametrize("choice, outcome", [("approve", "approved_recorded"), ("reject", "rejected")])
def test_repeating_resume_or_the_same_decision_after_completion_runs_no_node(env, trace, choice, outcome):
    deps, folder, fake = env
    done = decide(env, start(env), choice)
    before, calls, evidence = list(trace), len(fake.calls), everything(env)
    for _ in range(3):
        again = cp.resume_run(done.state["run_id"], deps, folder)
        assert again.state == done.state and again.invocations == 0 and not again.waiting
        same = decide(env, done, choice, approver="Another Person")
        assert same.state == done.state and same.invocations == 0  # the stored outcome, with the FIRST approver
    assert trace == before and len(fake.calls) == calls and everything(env) == evidence
    assert done.state["outcome"] == outcome and done.state["approval"]["approver"] == "Asha Rao"
    assert len(decisions(deps)) == 1 and len(approved(deps)) == (1 if choice == "approve" else 0)


@pytest.mark.parametrize("first, second", [("approve", "reject"), ("reject", "approve")])
def test_a_conflicting_decision_after_completion_is_refused(env, trace, first, second):
    deps, folder, _ = env
    done = decide(env, start(env), first)
    before, evidence = list(trace), everything(env)
    with pytest.raises(wa.DecisionConflict, match="first valid decision stands") as caught:
        decide(env, done, second)
    assert caught.value.existing.decision.value == first
    assert trace == before and everything(env) == evidence
    assert cp.load_run(done.state["run_id"], deps, folder).state == done.state


def test_two_runs_are_decided_independently(env):
    deps, folder, _ = env
    a = start(env)
    b = start(env, record_id="PLANTGUARD-00077", event_id="VPW-E-000077")
    decide(env, a, "reject")
    assert cp.load_run(b.state["run_id"], deps, folder).waiting and len(decisions(deps)) == 1
    assert decide(env, b).state["outcome"] == "approved_recorded"
    assert {(d[1], d[4]) for d in decisions(deps)} == {(a.state["run_id"], "reject"), (b.state["run_id"], "approve")}
    assert [r[2] for r in approved(deps)] == [b.state["run_id"]]


# ---------------------------------------------------------------- 7. eligibility; abstained, withheld, no recommendation


@pytest.mark.parametrize("result", [
    lambda: an.AnswerResult(question="q", status="abstained", text="The documents do not contain the answer.",
                            reason="model_insufficient_evidence", model_called=True),
    lambda: an.AnswerResult(question="q", status="abstained", text="x", reason="validation_failed", model_called=True),
    lambda: an.AnswerResult(question="q", status="abstained", text="x", reason="ambiguous_asset"),
], ids=["abstained", "withheld", "clarification"])
def test_an_abstained_or_withheld_recommendation_can_only_be_rejected(tmp_path, pipeline, m2, monkeypatch, trace, result):
    tn.patch_answer(monkeypatch, result())
    deps, _ = tg.make_graph_deps(tmp_path, pipeline, m2)
    env = (deps, tmp_path / "checkpoints", None)
    first = start(env)
    assert first.waiting and first.request["can_approve"] is False and first.request["allowed_decisions"] == ["reject"]
    assert first.request["recommendation_generated"] is True and first.state["recommendation"]["status"] == "abstained"
    before = list(trace)
    with pytest.raises(wa.DecisionRejected, match="only an answered recommendation can be approved"):
        decide(env, first)
    assert trace == before and decisions(deps) == [] and approved(deps) == []
    assert cp.load_run(first.state["run_id"], deps, env[1]).waiting
    done = decide(env, first, "reject", note="No usable recommendation; inspect on site.")
    assert (done.state["status"], done.state["outcome"]) == ("completed", "rejected") and approved(deps) == []


def test_a_run_without_any_recommendation_gets_an_explicit_abstention_record_and_can_only_be_rejected(
        tmp_path, pipeline, m2, monkeypatch, trace):
    tn.patch_answer(monkeypatch, RuntimeError("the answer pipeline is down"))
    deps, _ = tg.make_graph_deps(tmp_path, pipeline, m2)
    env = (deps, tmp_path / "checkpoints", None)
    recommended = wn.merge(st.initial_state(tn.record(**AIR_COMP)), {})  # what P3 itself produces is unchanged:
    for step in (wn.intake_node, wn.context_node, wn.recommend_node, wn.risk_route_node):
        recommended = wn.merge(recommended, step(recommended, deps.nodes))
    assert recommended["recommendation"] is None and recommended["recommendation_hash"] is None
    assert recommended["route"] == "human_approval" and "default_safe" in recommended["risk_reasons"]
    trace.clear()

    first = start(env)
    state = first.state
    assert first.waiting and state["status"] == "awaiting_approval"
    assert state["recommendation"] == ap.no_recommendation_record()
    assert state["recommendation_hash"] == st.recommendation_hash(ap.no_recommendation_record())
    assert (state["route"], state["risk_reasons"]) == (recommended["route"], recommended["risk_reasons"])  # routing as P3 decided
    assert any(e["kind"] == "recommendation_failed" for e in state["errors"])  # the failure stays on record
    request = first.request
    assert request["recommendation_generated"] is False and request["recommendation"] == "" and request["citations"] == []
    assert request["can_approve"] is False and request["allowed_decisions"] == ["reject"]
    assert request["recommendation_status"] == "abstained"
    with pytest.raises(wa.DecisionRejected, match="only an answered recommendation can be approved"):
        decide(env, first)
    assert decisions(deps) == [] and approved(deps) == []
    with pytest.raises(wa.DecisionRejected, match="invalid decision"):
        decide(env, first, "reject", note="")
    done = decide(env, first, "reject", note="No recommendation was produced; closed for manual follow-up.")
    assert (done.state["status"], done.state["outcome"], done.state["approval_status"]) == ("completed", "rejected", "rejected")
    assert approved(deps) == [] and not (deps.actions.mirror_dir / wa.APPROVED_MIRROR).exists()
    assert decisions(deps)[0][3] == st.recommendation_hash(ap.no_recommendation_record())
    with pytest.raises(wa.DecisionConflict):  # decided: it stays rejected
        decide(env, done, "approve")
    assert approved(deps) == [] and len(decisions(deps)) == 1


def test_runs_that_are_not_waiting_for_a_decision_cannot_be_decided(env, trace):
    deps, folder, _ = env
    logged = start(env, asset_tag="VPW-CONV-BELT-01", asset_code="CONV-BELT", readings=tn.record()["readings"])
    assert logged.state["outcome"] == "logged"
    clarified = start(env, record_id="PLANTGUARD-00077", event_id="VPW-E-000077", asset_tag="VPW-CONV-BELT-99")
    before, evidence = list(trace), everything(env)
    for choice in ("approve", "reject"):
        with pytest.raises(wa.DecisionRejected, match="not waiting for a decision"):
            decide(env, logged, choice)
        with pytest.raises(wa.DecisionRejected, match="not for the recommendation on file"):
            cp.decide_run(clarified.state["run_id"], deps, folder, decision=choice, record_id=clarified.state["record_id"],
                          recommendation_hash="a" * 64, approver="Asha Rao", note="x")
    assert trace == before and everything(env) == evidence and decisions(deps) == [] and approved(deps) == []


# ---------------------------------------------------------------- 8. a checkpoint is never proof of an approval


def test_the_value_passed_to_resume_is_ignored_and_no_evidence_means_no_approval(tmp_path, pipeline, m2, monkeypatch):
    """Direct misuse of the graph (bypassing decide_run): resuming with an 'approve' value approves nothing."""
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = tg.make_graph_deps(tmp_path, pipeline, m2)
    graph = wg.build_graph(deps, InMemorySaver())
    state = st.initial_state(tn.record(**AIR_COMP))
    config = cp.thread_config(state["run_id"])
    graph.invoke(state, config)
    forged = {"decision": "approve", "approver": "Mallory", "approval_status": "approved"}
    final = graph.invoke(Command(resume=forged), config)
    assert final["status"] == "failed" and final["approval_status"] == "pending" and final["approval"] is None
    assert [(e["node"], e["kind"]) for e in final["errors"]] == [("await_approval", "approval_evidence_missing")]
    assert decisions(deps) == [] and approved(deps) == [] and final["outcome"] is None
    assert not any(a["action_type"] == "approved" for a in final["actions"])


def test_the_stored_decision_decides_not_the_resume_value(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = tg.make_graph_deps(tmp_path, pipeline, m2)
    graph = wg.build_graph(deps, InMemorySaver())
    state = st.initial_state(tn.record(**AIR_COMP))
    config = cp.thread_config(state["run_id"])
    waiting = dict(graph.invoke(state, config))
    waiting.pop("__interrupt__")
    deps.actions.record_decision(waiting, ap.make_decision(waiting["run_id"], waiting["record_id"],
                                                           waiting["recommendation_hash"], "reject", "Asha Rao", "No."))
    final = graph.invoke(Command(resume={"decision": "approve"}), config)  # the caller claims an approval
    assert (final["status"], final["outcome"], final["approval"]["decision"]) == ("completed", "rejected", "reject")
    assert approved(deps) == []


@pytest.mark.parametrize("claim", ["approval_only", "completed_approved", "completed_rejected"])
def test_a_checkpoint_claiming_a_decision_without_database_evidence_is_refused(env, trace, claim):
    deps, folder, _ = env
    first = start(env)
    state = first.state
    approval = ap.make_decision(state["run_id"], state["record_id"], state["recommendation_hash"],
                                "reject" if claim == "completed_rejected" else "approve", "Mallory",
                                "x" if claim == "completed_rejected" else "", lambda: WHEN)
    if claim == "approval_only":  # "the human approved; go on to execute_approved"
        forge(env, state["run_id"], {"approval_status": "approved", "approval": approval, "status": "running"}, "await_approval")
    elif claim == "completed_approved":
        fake_action = {"action_type": "approved", "action_key": wa.approved_action_key(state["record_id"]),
                       "status": "created", "record_id": state["record_id"],
                       "recommendation_hash": state["recommendation_hash"], "review_id": None}
        forge(env, state["run_id"], {"approval_status": "approved", "approval": approval, "status": "completed",
                                     "outcome": "approved_recorded", "actions": [*state["actions"], fake_action]},
              "execute_approved")
    else:
        forge(env, state["run_id"], {"approval_status": "rejected", "approval": approval, "status": "completed",
                                     "outcome": "rejected"}, "record_rejection")
    before = list(trace)
    for call in (lambda: cp.resume_run(state["run_id"], deps, folder), lambda: cp.load_run(state["run_id"], deps, folder),
                 lambda: decide(env, first), lambda: decide(env, first, "reject")):
        with pytest.raises(cp.CheckpointInconsistent, match="not recorded in the action database"):
            call()
    assert trace == before and decisions(deps) == [] and approved(deps) == []  # no node ran, nothing was written
    assert not (deps.actions.mirror_dir / wa.APPROVED_MIRROR).exists()


def test_the_approval_nodes_themselves_refuse_a_state_without_matching_evidence(env):
    deps, folder, _ = env
    first = start(env)
    state = first.state
    claimed = {**state, "status": "running", "approval_status": "approved",
               "approval": ap.make_decision(state["run_id"], state["record_id"], state["recommendation_hash"],
                                            "approve", "Mallory", "", lambda: WHEN)}
    update = ap.execute_approved_node(claimed, deps.actions)
    assert update["status"] == "failed" and update["errors"][-1]["kind"] == "approval_evidence_missing"
    assert "actions" not in update and approved(deps) == []
    rejected = {**claimed, "approval_status": "rejected", "approval": {**claimed["approval"], "decision": "reject", "note": "x"}}
    assert ap.record_rejection_node(rejected, deps.actions)["errors"][-1]["kind"] == "approval_evidence_missing"
    # with a real REJECTION on file, a state that claims approval is still refused, by the node and by the database
    deps.actions.record_decision(state, ap.make_decision(state["run_id"], state["record_id"],
                                                         state["recommendation_hash"], "reject", "Asha Rao", "No."))
    assert ap.execute_approved_node(claimed, deps.actions)["errors"][-1]["kind"] == "approval_evidence_missing"
    with pytest.raises(wa.ApprovalEvidenceMissing):
        deps.actions.record_approved_recommendation(claimed)
    assert approved(deps) == []
    for node, wrong in ((ap.execute_approved_node, state), (ap.record_rejection_node, state),
                        (ap.await_approval_node, {**state, "status": "running"})):
        assert node(wrong, deps.actions)["status"] == "failed"  # wrong state for the node: fails, does nothing
    assert ap.after_decision({**state, "status": "failed", "approval_status": "approved"}) == "__end__"
    assert ap.after_decision({**state, "approval_status": "pending"}) == "__end__"
    assert ap.after_decision({**state, "approval_status": "approved"}) == "execute_approved"
    assert ap.after_decision({**state, "approval_status": "rejected"}) == "record_rejection"


def test_evidence_removed_from_the_action_database_is_detected_not_repaired(env, trace):
    deps, folder, _ = env
    done = decide(env, start(env))
    conn = sqlite3.connect(deps.actions.database_path)  # tampering: triggers dropped, evidence deleted
    for trigger in ("decisions_no_delete", "actions_no_delete"):
        conn.execute(f"DROP TRIGGER {trigger}")
    conn.execute("DELETE FROM actions WHERE action_type = 'approved'")
    conn.execute("DELETE FROM decisions")
    conn.execute("CREATE TRIGGER decisions_no_delete BEFORE DELETE ON decisions BEGIN SELECT RAISE(ABORT, 'append_only'); END")
    conn.execute("CREATE TRIGGER actions_no_delete BEFORE DELETE ON actions BEGIN SELECT RAISE(ABORT, 'append_only'); END")
    conn.commit()
    conn.close()
    before = list(trace)
    with pytest.raises(cp.CheckpointInconsistent):
        cp.resume_run(done.state["run_id"], deps, folder)
    assert trace == before and decisions(deps) == [] and approved(deps) == []  # reported; nothing invented


# ---------------------------------------------------------------- 9. damaged, foreign and incompatible checkpoints


def test_a_corrupt_checkpoint_file_fails_safely_and_is_not_replaced(env, trace):
    deps, folder, fake = env
    first = start(env)
    path = cp.checkpoint_path(folder)
    for extra in folder.glob("*-wal"):
        extra.unlink()
    for extra in folder.glob("*-shm"):
        extra.unlink()
    garbage = b"this is not a sqlite database, just bytes" * 50
    path.write_bytes(garbage)
    before, evidence = list(trace), everything(env)
    for call in (lambda: cp.resume_run(first.state["run_id"], deps, folder), lambda: decide(env, first),
                 lambda: cp.load_run(first.state["run_id"], deps, folder), lambda: start(env),
                 lambda: start(env, record_id="PLANTGUARD-00077", event_id="VPW-E-000077")):
        with pytest.raises(cp.CheckpointUnavailable):
            call()
    assert path.read_bytes() == garbage and trace == before and everything(env) == evidence
    assert decisions(deps) == [] and approved(deps) == []


def test_a_damaged_sqlite_checkpoint_and_a_foreign_database_are_refused(env, trace):
    deps, folder, _ = env
    first = start(env)
    path = cp.checkpoint_path(folder)
    with cp.open_checkpointer(folder, must_exist=True) as saver:
        saver.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    data = bytearray(path.read_bytes())
    data[4096:4096 + 2048] = b"\xff" * 2048  # keep the SQLite header, destroy pages behind it
    path.write_bytes(bytes(data))
    before = list(trace)
    with pytest.raises((cp.CheckpointUnavailable, cp.CheckpointIncompatible, cp.RunNotFound)):
        decide(env, first)
    assert trace == before and decisions(deps) == [] and approved(deps) == []
    path.unlink()
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE something_else (x)")
    conn.commit()
    conn.close()
    for call in (lambda: cp.resume_run(first.state["run_id"], deps, folder), lambda: start(env)):
        with pytest.raises(cp.CheckpointUnavailable, match="not a PlantGuard checkpoint database"):
            call()
    assert trace == before


def test_an_incompatible_or_invalid_stored_state_is_refused(env, trace):
    deps, folder, _ = env
    first = start(env)
    forge(env, first.state["run_id"], {"schema_version": 2}, "request_review")
    before = list(trace)
    for call in (lambda: cp.resume_run(first.state["run_id"], deps, folder), lambda: decide(env, first),
                 lambda: cp.load_run(first.state["run_id"], deps, folder)):
        with pytest.raises(cp.CheckpointIncompatible, match="schema_version 2"):
            call()
    with pytest.raises(cp.CheckpointIncompatible):
        start(env)  # not treated as "no run": the stored run is not overwritten either
    assert trace == before and decisions(deps) == []

    other = start(env, record_id="PLANTGUARD-00077", event_id="VPW-E-000077")
    forge(env, other.state["run_id"], {"route": "auto_log"}, "request_review")  # contradicts the rest of the state
    with pytest.raises(cp.CheckpointIncompatible, match="not a valid workflow state"):
        decide(env, other)
    assert decisions(deps) == [] and approved(deps) == []


def test_a_checkpoint_stored_under_another_runs_id_is_refused(env):
    deps, folder, _ = env
    first = start(env)
    other_id = st.run_id_for("PLANTGUARD-00077")
    with cp.open_checkpointer(folder, must_exist=True) as saver:  # the same state copied under a different thread
        wg.build_graph(deps, saver).update_state(cp.thread_config(other_id), first.state, as_node="request_review")
    with pytest.raises(cp.CheckpointIncompatible, match="belongs to another run"):
        cp.resume_run(other_id, deps, folder)
    with pytest.raises(cp.CheckpointIncompatible, match="belongs to another run"):
        cp.decide_run(other_id, deps, folder, decision="approve", record_id=first.state["record_id"],
                      recommendation_hash=first.state["recommendation_hash"], approver="Asha Rao")
    assert decisions(deps) == []


# ---------------------------------------------------------------- 10. interrupted runs continue; nothing is repeated


def test_a_run_stopped_between_two_nodes_continues_without_repeating_completed_nodes(env, trace, monkeypatch):
    deps, folder, fake = env
    real = wg.request_review_node
    monkeypatch.setattr(wg, "request_review_node",
                        lambda state, store: (_ for _ in ()).throw(KeyboardInterrupt()))  # the process "dies" here
    with pytest.raises(KeyboardInterrupt):
        start(env)
    assert trace == list(P3_NODES) and tg.db_rows(deps) == []
    monkeypatch.setattr(wg, "request_review_node", real)
    run_id = st.run_id_for("PLANTGUARD-00042")
    calls = len(fake.calls)
    with pytest.raises(cp.RunAlreadyExists):
        start(env)  # the half-done run is not overwritten by a new start
    resumed = cp.resume_run(run_id, deps, folder)
    assert resumed.waiting and resumed.state["status"] == "awaiting_approval" and resumed.invocations == 1
    assert trace == [*P3_NODES, "request_review", "await_approval"]  # only the unfinished node and its successor ran
    assert len(fake.calls) == calls and len(tg.db_rows(deps)) == 1 and len(tg.queue(deps)) == 1


def test_an_action_written_before_a_lost_checkpoint_is_adopted_not_duplicated(env, trace, monkeypatch):
    deps, folder, fake = env
    real = wg.request_review_node

    def write_then_die(state, store):
        real(state, store)  # the review request is committed and queued ...
        raise KeyboardInterrupt()  # ... and the process stops before the checkpoint of this node is saved

    monkeypatch.setattr(wg, "request_review_node", write_then_die)
    with pytest.raises(KeyboardInterrupt):
        start(env)
    assert len(tg.db_rows(deps)) == 1 and len(tg.queue(deps)) == 1
    monkeypatch.setattr(wg, "request_review_node", real)
    resumed = cp.resume_run(st.run_id_for("PLANTGUARD-00042"), deps, folder)
    assert resumed.waiting and resumed.state["actions"][0]["status"] == "existing"
    assert len(tg.db_rows(deps)) == 1 and len(tg.queue(deps)) == 1
    assert decide(env, resumed).state["outcome"] == "approved_recorded"


def test_a_decision_stored_before_a_lost_resume_is_applied_once_by_resume(env, trace, monkeypatch):
    deps, folder, _ = env
    first = start(env)
    real = cp._advance
    monkeypatch.setattr(cp, "_advance", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        decide(env, first)  # decision and action are committed; the graph was never resumed
    assert len(decisions(deps)) == 1 and len(approved(deps)) == 1
    monkeypatch.setattr(cp, "_advance", real)
    assert cp.load_run(first.state["run_id"], deps, folder).state["status"] == "awaiting_approval"
    with pytest.raises(wa.DecisionConflict):
        decide(env, first, "reject")  # a different decision cannot replace the stored one
    before = list(trace)
    done = cp.resume_run(first.state["run_id"], deps, folder)
    assert trace[len(before):] == ["await_approval", "execute_approved"]
    assert (done.state["outcome"], done.state["approval"]["approver"]) == ("approved_recorded", "Asha Rao")
    assert len(decisions(deps)) == 1 and len(approved(deps)) == 1


def test_a_failed_review_request_can_be_retried_only_on_request(tmp_path, pipeline, m2, monkeypatch, trace):
    tn.patch_answer(monkeypatch, tn.answered())
    out, folder = tmp_path / "out", tmp_path / "checkpoints"
    (out / "blocked" / m2_actions.HUMAN_REVIEW_FILE).mkdir(parents=True)  # the queue file cannot be written
    broken = wa.ActionStore(out / wa.ACTIONS_DB_FILE, out, out / "blocked" / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
    deps, _ = tg.make_graph_deps(tmp_path, pipeline, m2, store=broken)
    failed = cp.start_run(tn.record(**AIR_COMP), deps, folder)
    assert failed.state["status"] == "failed" and not failed.waiting and trace[-1] == "request_review"
    assert failed.state["errors"][-1]["kind"] == "review_queue_unavailable"
    with pytest.raises(wa.DecisionRejected, match="not waiting for a decision"):  # a failed run cannot be approved
        decide((deps, folder, None), failed)
    healthy = wa.ActionStore(out / wa.ACTIONS_DB_FILE, out, out / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
    deps_ok, _ = tg.make_graph_deps(tmp_path, pipeline, m2, store=healthy)
    assert cp.resume_run(failed.state["run_id"], deps_ok, folder).state["status"] == "failed"  # resume never restarts
    with pytest.raises(cp.RunAlreadyExists):
        cp.start_run(tn.record(**AIR_COMP), deps_ok, folder)
    retried = cp.start_run(tn.record(**AIR_COMP), deps_ok, folder, retry_failed=True)
    assert retried.waiting and retried.state["actions"][0]["status"] == "existing" and retried.state["errors"] == []
    assert len(tg.db_rows(deps_ok)) == 1 and len(tg.queue(deps_ok)) == 1
    assert decide((deps_ok, folder, None), retried).state["outcome"] == "approved_recorded"


# ---------------------------------------------------------------- 11. the run lock


def test_a_busy_run_is_refused_and_nothing_changes(env, trace):
    deps, folder, _ = env
    first = start(env)
    before, evidence = list(trace), everything(env)
    with locks.run_lock(deps.lock_dir, first.state["run_id"]):
        for call in (lambda: cp.resume_run(first.state["run_id"], deps, folder), lambda: decide(env, first),
                     lambda: decide(env, first, "reject"), lambda: start(env)):
            with pytest.raises(locks.RunBusy):
                call()
    assert trace == before and everything(env) == evidence
    assert decide(env, first).state["outcome"] == "approved_recorded"  # the lock was released
    with locks.run_lock(deps.lock_dir, first.state["run_id"]):
        pass


def test_the_lock_is_released_after_every_refusal(env):
    deps, folder, _ = env
    first = start(env)
    for call, error in ((lambda: start(env), cp.RunAlreadyExists),
                        (lambda: decide(env, first, recommendation_hash="9" * 64), wa.DecisionRejected),
                        (lambda: decide(env, first, "reject", note=""), wa.DecisionRejected)):
        with pytest.raises(error):
            call()
        with locks.run_lock(deps.lock_dir, first.state["run_id"]):
            pass


# ---------------------------------------------------------------- 12. the non-persistent entry point is unchanged


def test_run_record_without_a_checkpointer_cannot_be_decided_or_resumed(env):
    deps, folder, _ = env
    state = wg.run_record(tn.record(**AIR_COMP), deps)
    assert (state["status"], state["approval_status"]) == ("awaiting_approval", "pending") and "__interrupt__" not in state
    assert not folder.exists()  # nothing was persisted
    with pytest.raises(cp.RunNotFound):
        decide(env, state)
    with pytest.raises(cp.RunNotFound):
        cp.resume_run(state["run_id"], deps, folder)
    assert decisions(deps) == [] and approved(deps) == []


def test_stored_states_are_plain_json_and_valid_at_every_stage(env):
    deps, folder, _ = env
    first = start(env)
    done = decide(env, first)
    for state in (first.state, done.state):
        assert json.loads(json.dumps(state)) == state and set(state) == set(st.WorkflowState.model_fields)
        assert st.validate_state(state)
    assert isinstance(SqliteSaver, type)  # the saver in use is LangGraph's SQLite saver
    with cp.open_checkpointer(folder, must_exist=True) as saver:
        assert isinstance(saver, SqliteSaver)
        history = list(wg.build_graph(deps, saver).get_state_history(cp.thread_config(done.state["run_id"])))
    assert len(history) >= 8  # one checkpoint per node step
