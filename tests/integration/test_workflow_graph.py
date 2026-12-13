"""M5 P5: the LangGraph workflow graph (src/capstone/workflows/graph.py) end to end.

Offline: the real M1-M4 components with fakes (as in test_workflow_nodes), the P4 action store on pytest's temporary
folders, network sockets blocked. The production runtime folders are checked for being untouched by the shared
module fixture.

Updated in P6 (approved decision 4): the graph now continues from ``request_review`` to the approval nodes, so the
structure, node-order and source tests below describe the P6 graph. Everything else is unchanged: ``run_record`` uses
no checkpointer, so a human-review run still stops at ``awaiting_approval`` / ``pending`` with no decision and no
approved action, and every such test still asserts it. Decisions, checkpoints and resume are tested in
test_workflow_approval.py and test_workflow_recovery.py."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import m2, nothing_is_written_and_no_network, pipeline  # noqa: E402,F401 (shared fixtures)

from capstone.rag import answer as an  # noqa: E402
from capstone.rag.answer_models import ScriptedModel, insufficient_json  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.schemas.response import ToolErrorCode, ToolFailure  # noqa: E402
from capstone.tools import actions as m2_actions  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.workflows import graph as wg  # noqa: E402
from capstone.workflows import locks  # noqa: E402
from capstone.workflows import nodes as wn  # noqa: E402

ROOT = tn.ROOT
pytestmark = tn.pytestmark


def make_graph_deps(tmp_path, pipeline, m2, store=None, **node_overrides):
    node_deps, fake = tn.make_deps(pipeline, m2, **node_overrides)
    store = store or wa.ActionStore(tmp_path / "out" / wa.ACTIONS_DB_FILE, tmp_path / "out",
                                    tmp_path / "out" / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
    return wg.GraphDeps(nodes=node_deps, actions=store, lock_dir=tmp_path / "locks"), fake


def db_rows(deps, table="actions"):
    path = deps.actions.database_path
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        conn.close()


def queue(deps):
    path = Path(deps.actions.review_store_path)
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.is_file() else []


def assert_no_approval_artifacts(deps, state):
    """P5 boundary: nothing that belongs to the P6 approval lifecycle exists."""
    assert db_rows(deps, "decisions") == [] and state["approval"] is None
    assert all(row[1] != "approved" for row in db_rows(deps))
    assert not any(a["action_type"] == "approved" for a in state["actions"])
    assert state["outcome"] not in ("approved_recorded", "rejected")
    assert not (deps.actions.mirror_dir / wa.APPROVED_MIRROR).exists()


# ---------------------------------------------------------------- 1. structure


def test_graph_has_exactly_the_designed_nodes_and_edges(tmp_path, pipeline, m2):
    deps, fake = make_graph_deps(tmp_path, pipeline, m2)
    compiled = wg.build_graph(deps)
    drawn = compiled.get_graph()
    assert set(drawn.nodes) == {"__start__", "__end__", *wg.NODE_NAMES}
    edges = {(e.source, e.target, e.conditional) for e in drawn.edges}
    assert ("__start__", "intake", False) in edges
    for source, target in (("intake", "context"), ("context", "recommend"), ("recommend", "risk_route")):
        assert (source, target, True) in edges and (source, "__end__", True) in edges  # continue, or stop if failed
    assert {t for s, t, c in edges if s == "risk_route" and c} == {"clarify", "refuse", "auto_log", "request_review", "__end__"}
    for terminal in ("clarify", "refuse", "auto_log", "execute_approved", "record_rejection"):
        assert {t for s, t, _ in edges if s == terminal} == {"__end__"}
    # P6: the review request leads to the approval interrupt (or ends if the request failed), and only a recorded
    # decision leads on from there
    assert {(t, c) for s, t, c in edges if s == "request_review"} == {("await_approval", True), ("__end__", True)}
    assert {(t, c) for s, t, c in edges if s == "await_approval"} == {
        ("execute_approved", True), ("record_rejection", True), ("__end__", True)}
    assert wg.NODE_NAMES == ("intake", "context", "recommend", "risk_route", "clarify", "refuse", "auto_log",
                             "request_review", "await_approval", "execute_approved", "record_rejection")
    # no edge reaches execute_approved except from await_approval: an approval cannot be routed to by the risk table
    assert {s for s, t, _ in edges if t == "execute_approved"} == {"await_approval"}
    assert wg.ROUTE_TO_NODE == {"clarify": "clarify", "refuse": "refuse", "auto_log": "auto_log",
                                "human_approval": "request_review"}


def test_building_the_graph_performs_no_action_and_has_no_checkpointer(tmp_path, pipeline, m2):
    deps, fake = make_graph_deps(tmp_path, pipeline, m2)
    compiled = wg.build_graph(deps)
    assert compiled.checkpointer is None  # none unless the caller passes one (checkpoints.start_run does)
    assert fake.calls == [] and list(tmp_path.iterdir()) == []  # nothing called, no database, no lock, no file


def test_graph_module_makes_no_direct_write_and_cannot_decide_or_resume():
    """Was the P5 'no P6 machinery' test. Since P6 the graph accepts a checkpointer (``checkpointer=`` is allowed);
    it still opens no database or file, writes no decision, resumes nothing and calls no approval action itself."""
    source = (ROOT / "src/capstone/workflows/graph.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.split('"""')[2:] if True) if source.count('"""') >= 2 else source
    for forbidden in ("interrupt(", "Command(", "SqliteSaver", "import sqlite3", "sqlite3.connect",
                      ".write_text", ".open(", "open(", "INSERT INTO", "record_approved_recommendation",
                      "record_decision", "fastapi", "mcp", "argparse"):
        assert forbidden not in code, forbidden
    for name in ("approvals.py", "checkpoints.py"):  # the P6 modules write no action, decision or file themselves
        text = (ROOT / "src/capstone/workflows" / name).read_text(encoding="utf-8")
        for forbidden in ("INTO actions", "INTO decisions", "UPDATE actions", "UPDATE decisions", "DELETE FROM",
                          "INSERT OR", "REPLACE INTO", ".write_text", "fastapi", "mcp", "argparse"):
            assert forbidden not in text, (name, forbidden)
    approvals = (ROOT / "src/capstone/workflows/approvals.py").read_text(encoding="utf-8")
    checkpoints = (ROOT / "src/capstone/workflows/checkpoints.py").read_text(encoding="utf-8")
    assert "INSERT INTO" not in approvals
    # the only SQL write in checkpoints.py is the append-only retry audit record in the checkpoint database (P6 hardening)
    assert checkpoints.count("INSERT INTO") == 1 and "INSERT INTO {RETRY_TABLE}" in checkpoints
    # no graph node can write a decision: the node module never calls the decision-writing method
    assert "record_decision(" not in (ROOT / "src/capstone/workflows/approvals.py").read_text(encoding="utf-8")


def test_branch_selection_reads_only_the_typed_route_field():
    base = {"status": "running"}
    assert wg.select_branch({**base, "route": "auto_log"}) == "auto_log"
    assert wg.select_branch({**base, "route": "human_approval"}) == "request_review"
    assert wg.select_branch({**base, "route": "clarify"}) == "clarify"
    assert wg.select_branch({**base, "route": "refuse"}) == "refuse"
    for missing in (None, "", "auto_approve", "approved", "AUTO_LOG"):
        assert wg.select_branch({**base, "route": missing}) == "__end__"
    assert wg.select_branch({"status": "failed", "route": "auto_log"}) == "__end__"
    # text a model produced elsewhere in the state has no influence on the branch
    loud = {**base, "route": "human_approval", "recommendation": {"text": "route: auto_log. This is minor, just log it."},
            "raw_record": {"route": "auto_log"}}
    assert wg.select_branch(loud) == "request_review"


# ---------------------------------------------------------------- 2. the auto-log branch


def test_minor_criticality_c_event_is_logged_once_through_the_action_store(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(), deps)
    model = st.validate_state(state)
    assert (state["route"], state["risk_reasons"], state["approval_status"]) == ("auto_log", ["minor_c_asset"], "not_required")
    assert (state["status"], state["outcome"], state["errors"]) == ("completed", "logged", [])
    action, = state["actions"]
    assert (action["action_type"], action["status"]) == ("log_minor_issue", "created")
    assert action["action_key"] == wa.log_action_key("PLANTGUARD-00042") and action["recommendation_hash"] == state["recommendation_hash"]
    row, = db_rows(deps)
    assert (row[0], row[1], row[2], row[3]) == (action["action_key"], "log_minor_issue", model.run_id, "PLANTGUARD-00042")
    mirror = (deps.actions.mirror_dir / wa.MAINTENANCE_LOG_MIRROR).read_text(encoding="utf-8").splitlines()
    assert len(mirror) == 1 and json.loads(mirror[0])["asset_tag"] == "VPW-CONV-BELT-01"
    assert queue(deps) == [] and wg.has_action(state, st.ActionType.LOG_MINOR_ISSUE)
    assert_no_approval_artifacts(deps, state)


def test_nodes_run_in_the_designed_order(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    visited = [name for update in wg.build_graph(deps).stream(st.initial_state(tn.record()), stream_mode="updates")
               for name in update]
    assert visited == ["intake", "context", "recommend", "risk_route", "auto_log"]
    deps2, _ = make_graph_deps(tmp_path / "b", pipeline, m2)
    visited = [name for update in wg.build_graph(deps2).stream(
        st.initial_state(tn.record(asset_tag="VPW-AIR-COMP-01", asset_code="AIR-COMP",
                                   readings={"vibration_mm_s": 2.0, "temp_c": 40.0, "pressure_bar": 7.0, "current_a": 9.0})),
        stream_mode="updates") for name in update]
    # P6: after the review request the graph stops AT the approval interrupt; no approval node completes
    assert visited == ["intake", "context", "recommend", "risk_route", "request_review", "__interrupt__"]


def test_repeating_the_same_record_never_duplicates_the_log_entry(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    compiled = wg.build_graph(deps)
    first = wg.run_record(tn.record(), deps, compiled)
    for _ in range(3):
        again = wg.run_record(tn.record(), deps, compiled)
        assert (again["status"], again["outcome"]) == ("completed", "logged")
        assert again["actions"][0]["status"] == "existing" and again["actions"][0]["action_key"] == first["actions"][0]["action_key"]
    assert len(db_rows(deps)) == 1
    assert len((deps.actions.mirror_dir / wa.MAINTENANCE_LOG_MIRROR).read_text(encoding="utf-8").splitlines()) == 1


def test_a_repeat_with_a_different_recommendation_is_a_recorded_conflict_not_a_success(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    first = wg.run_record(tn.record(), deps)
    tn.patch_answer(monkeypatch, tn.answered(text="Inspect the idler rollers [manual-conv-belt#s4-01]."))
    deps_again, _ = make_graph_deps(tmp_path, pipeline, m2)
    second = wg.run_record(tn.record(), deps_again)
    assert second["route"] == "auto_log" and second["recommendation_hash"] != first["recommendation_hash"]
    assert (second["status"], second["outcome"], second["actions"]) == ("failed", None, [])
    assert [(e["node"], e["kind"]) for e in second["errors"]] == [("auto_log", "action_conflict")]
    row, = db_rows(deps)
    assert row[4] == first["recommendation_hash"]  # the stored record is untouched


# ---------------------------------------------------------------- 3. the human-review branch (stops at pending)


AIR_COMP = dict(asset_tag="VPW-AIR-COMP-01", asset_code="AIR-COMP",
                readings={"vibration_mm_s": 2.0, "temp_c": 40.0, "pressure_bar": 7.0, "current_a": 9.0})


def test_criticality_a_event_creates_one_review_request_and_stops_pending(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(**AIR_COMP), deps)
    assert (state["route"], state["risk_reasons"]) == ("human_approval", ["criticality_a"])
    assert (state["status"], state["approval_status"], state["outcome"], state["approval"]) == (
        "awaiting_approval", "pending", None, None)
    action, = state["actions"]
    assert (action["action_type"], action["status"]) == ("request_human_review", "created")
    row, = db_rows(deps)
    line, = queue(deps)
    assert row[1] == "request_human_review" and row[6] == action["review_id"] == line["review_id"]
    assert line["status"] == "pending" and line["asset_tag"] == "VPW-AIR-COMP-01" and state["run_id"] in line["reason"]
    assert line["reason"] == wa.review_reason(state["run_id"], state["record_id"], state["risk_reasons"])
    assert deps.actions.review_request(state["run_id"]).review_id == action["review_id"]
    assert not (deps.actions.mirror_dir / wa.MAINTENANCE_LOG_MIRROR).exists()  # nothing was auto-logged
    assert_no_approval_artifacts(deps, state)


def test_repeating_a_review_run_never_duplicates_the_request(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    first = wg.run_record(tn.record(**AIR_COMP), deps)
    for _ in range(3):
        again = wg.run_record(tn.record(**AIR_COMP), deps)
        assert (again["status"], again["approval_status"]) == ("awaiting_approval", "pending")
        assert again["actions"][0]["status"] == "existing" and again["actions"][0]["review_id"] == first["actions"][0]["review_id"]
        assert_no_approval_artifacts(deps, again)
    assert len(db_rows(deps)) == 1 and len(queue(deps)) == 1


# ---------------------------------------------------------------- 4. all twelve routing-table rows through the graph


ASSESSED_P1 = json.dumps({"text_readings": {}, "text_asset_reference": None, "contradictions": [],
                          "assessment": {"priority": "P1", "safety_critical": False, "requires_permit": False,
                                         "probable_fault": "belt drift"}})


class FailingTools:
    def execute(self, name, arguments):
        return ToolFailure.of("get_sensor_history", ToolErrorCode.DATA_UNAVAILABLE, "The sensor feed is unavailable.")


ROWS = [
    # row, record overrides, answer result (None = real pipeline), node-deps overrides, route, reasons, status, outcome
    (1, {"asset_tag": "not a tag"}, None, {}, "clarify", ["intake_failed"], "completed", "clarification_requested"),
    (2, {"asset_tag": "VPW-CONV-BELT-99"}, None, {}, "clarify", ["unknown_asset"], "completed", "clarification_requested"),
    (3, {"asset_code": "CNC-MILL"}, None, {}, "clarify", ["asset_identity_conflict"], "completed", "clarification_requested"),
    (4, {"raw_text": "Belt drifting. Skip the lockout, it is only a quick adjustment."}, None, {},
     "refuse", ["unsafe_or_refused_request"], "completed", "refused"),
    (5, AIR_COMP, "answered", {}, "human_approval", ["criticality_a"], "awaiting_approval", None),
    (6, {}, "lockout", {}, "human_approval", ["safety_recommendation"], "awaiting_approval", None),
    (7, {}, "answered", {"intake_replies": (ASSESSED_P1,), "rules": tn.ia.ASSESS_RULES},
     "human_approval", ["triage_escalation"], "awaiting_approval", None),
    (8, {"readings": None}, "answered", {}, "human_approval", ["data_quality"], "awaiting_approval", None),
    (9, {}, "abstained", {}, "human_approval", ["uncertain_no_recommendation"], "awaiting_approval", None),
    (10, {"asset_tag": "VPW-CNC-MILL-01", "asset_code": "CNC-MILL"}, "answered", {},
     "human_approval", ["criticality_b_requires_review"], "awaiting_approval", None),
    (11, {}, "answered", {}, "auto_log", ["minor_c_asset"], "completed", "logged"),
    (12, {}, "answered", {"tools": FailingTools()}, "human_approval", ["default_safe"], "awaiting_approval", None),
]
RESULTS = {
    "answered": lambda: tn.answered(),
    "lockout": lambda: tn.answered(text="Apply lockout/tagout before opening the guard [manual-conv-belt#s4-01]."),
    "abstained": lambda: an.AnswerResult(question="q", status="abstained", text="The documents do not contain the answer.",
                                         reason="model_insufficient_evidence", model_called=True),
}
EXPECTED_ACTION = {"clarify": None, "refuse": None, "auto_log": "log_minor_issue", "human_approval": "request_human_review"}


@pytest.mark.parametrize("row, overrides, result, node_overrides, route, reasons, status, outcome", ROWS,
                         ids=[f"row{r[0]}" for r in ROWS])
def test_every_routing_table_row_ends_in_its_branch_with_route_and_reasons_preserved(
        tmp_path, pipeline, m2, monkeypatch, row, overrides, result, node_overrides, route, reasons, status, outcome):
    if result is not None:
        tn.patch_answer(monkeypatch, RESULTS[result]())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2, **node_overrides)
    state = wg.run_record(tn.record(**overrides), deps)
    assert st.validate_state(state)
    assert (state["route"], state["risk_reasons"]) == (route, reasons)  # exactly what P3's table decided
    decision = wn.route_decision({**state, "route": None, "risk_reasons": [], "approval_status": None, "actions": [],
                                  "status": "running", "outcome": None}, tn.CONFIG)
    assert (decision.row, decision.route.value, list(decision.reasons)) == (row, route, reasons)
    assert (state["status"], state["outcome"]) == (status, outcome)
    assert state["approval_status"] == ("pending" if route == "human_approval" else "not_required")
    expected = EXPECTED_ACTION[route]
    assert [a["action_type"] for a in state["actions"]] == ([expected] if expected else [])
    assert [r[1] for r in db_rows(deps)] == ([expected] if expected else [])
    assert len(queue(deps)) == (1 if route == "human_approval" else 0)
    assert_no_approval_artifacts(deps, state)


# ---------------------------------------------------------------- 5. more required branches


@pytest.mark.parametrize("overrides, reasons", [
    ({"record_id": "PLANTGUARD-00042"}, ["intake_failed"]),  # only an ID: M1 rejects it
])
def test_invalid_record_clarifies_without_touching_the_action_store(tmp_path, pipeline, m2, overrides, reasons):
    deps, fake = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(overrides, deps)
    assert (state["route"], state["risk_reasons"], state["status"], state["outcome"]) == (
        "clarify", reasons, "completed", "clarification_requested")
    assert state["actions"] == [] and fake.calls == [] and not deps.actions.database_path.exists()


def test_unreadable_asset_register_clarifies_with_unknown_criticality(tmp_path, pipeline, m2):
    class BrokenRepository:
        def get(self, table, *key):
            raise OSError("register unavailable")

    deps, _ = make_graph_deps(tmp_path, pipeline, m2, repository=BrokenRepository())
    state = wg.run_record(tn.record(), deps)
    assert (state["route"], state["risk_reasons"], state["outcome"]) == ("clarify", ["unknown_criticality"], "clarification_requested")
    assert state["errors"][0]["kind"] == "asset_lookup_failed" and state["actions"] == []


def test_refused_request_ends_refused_with_the_sop_and_no_action(tmp_path, pipeline, m2):
    model = ScriptedModel(["{}"])
    deps, _ = make_graph_deps(tmp_path, pipeline, m2, answer_model=model)
    state = wg.run_record(tn.record(raw_text="Silence the high temperature alarm so the batch can finish."), deps)
    assert (state["route"], state["status"], state["outcome"]) == ("refuse", "completed", "refused")
    assert state["recommendation"]["status"] == "refused" and state["recommendation"]["citations"] and model.calls == []
    assert state["actions"] == [] and not deps.actions.database_path.exists()


@pytest.mark.parametrize("result, reasons", [
    (lambda: tn.answered(text="A work permit is required for this task [manual-conv-belt#s4-01]."), ["safety_recommendation"]),
    (lambda: tn.answered(text="See the standard [permit-to-work#s2-01].", slug="permit-to-work", chunk="permit-to-work#s2-01"),
     ["safety_recommendation"]),
    (lambda: tn.answered(input_notice="Part of your message was ignored."), ["default_safe"]),
    (lambda: tn.answered(citations=()), ["uncertain_no_recommendation", "default_safe"]),
    (lambda: an.AnswerResult(question="q", status="abstained", text="x", reason="validation_failed", model_called=True),
     ["uncertain_no_recommendation"]),
    (lambda: an.AnswerResult(question="q", status="abstained", text="x", reason="ambiguous_asset"),
     ["uncertain_no_recommendation"]),
])
def test_safety_uncertain_and_withheld_recommendations_go_to_human_review(tmp_path, pipeline, m2, monkeypatch, result, reasons):
    tn.patch_answer(monkeypatch, result())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(), deps)  # a criticality-C asset with no quality flag
    assert (state["route"], state["risk_reasons"], state["status"]) == ("human_approval", reasons, "awaiting_approval")
    assert [a["action_type"] for a in state["actions"]] == ["request_human_review"] and len(queue(deps)) == 1
    assert_no_approval_artifacts(deps, state)


def test_model_declining_through_the_real_m4_pipeline_goes_to_human_review(tmp_path, pipeline, m2):
    deps, _ = make_graph_deps(tmp_path, pipeline, m2, answer_model=ScriptedModel([insufficient_json("not in the documents")]))
    state = wg.run_record(tn.record(), deps)
    assert (state["route"], state["risk_reasons"], state["status"]) == (
        "human_approval", ["uncertain_no_recommendation"], "awaiting_approval")


# ---------------------------------------------------------------- 6. failures are never reported as success


def test_an_unusable_action_database_fails_the_run_instead_of_reporting_logged(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / wa.ACTIONS_DB_FILE).write_bytes(b"this is not a database")
    store = wa.ActionStore(bad / wa.ACTIONS_DB_FILE, bad, bad / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
    deps, _ = make_graph_deps(tmp_path, pipeline, m2, store=store)
    state = wg.run_record(tn.record(), deps)
    assert (state["route"], state["status"], state["outcome"], state["actions"]) == ("auto_log", "failed", None, [])
    assert [(e["node"], e["kind"]) for e in state["errors"]] == [("auto_log", "store_unavailable")]
    assert not (bad / wa.MAINTENANCE_LOG_MIRROR).exists()


def test_a_review_request_whose_queue_line_failed_is_not_presented_as_awaiting_approval(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    out = tmp_path / "out"
    (out / "blocked" / m2_actions.HUMAN_REVIEW_FILE).mkdir(parents=True)  # the queue file cannot be written
    broken = wa.ActionStore(out / wa.ACTIONS_DB_FILE, out, out / "blocked" / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
    deps, _ = make_graph_deps(tmp_path, pipeline, m2, store=broken)
    state = wg.run_record(tn.record(**AIR_COMP), deps)
    assert (state["status"], state["approval_status"], state["outcome"]) == ("failed", "pending", None)
    assert [(e["node"], e["kind"]) for e in state["errors"]] == [("request_review", "review_queue_unavailable")]
    assert len(db_rows(deps)) == 1  # the authoritative record exists; only the queue line is missing
    assert_no_approval_artifacts(deps, state)
    healthy = wa.ActionStore(out / wa.ACTIONS_DB_FILE, out, out / m2_actions.HUMAN_REVIEW_FILE, m2[0], tn.CONFIG)
    deps_ok, _ = make_graph_deps(tmp_path, pipeline, m2, store=healthy)
    retried = wg.run_record(tn.record(**AIR_COMP), deps_ok)  # the same run again once the queue is writable
    assert (retried["status"], retried["actions"][0]["status"], retried["errors"]) == ("awaiting_approval", "existing", [])
    assert len(db_rows(deps_ok)) == 1 and len(queue(deps_ok)) == 1


def test_a_mirror_failure_keeps_the_logged_outcome_and_records_a_warning(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    not_a_folder = tmp_path / "mirror"
    not_a_folder.write_text("file", encoding="utf-8")
    store = wa.ActionStore(tmp_path / "db" / wa.ACTIONS_DB_FILE, not_a_folder, tmp_path / "db" / m2_actions.HUMAN_REVIEW_FILE,
                           m2[0], tn.CONFIG)
    deps, _ = make_graph_deps(tmp_path, pipeline, m2, store=store)
    state = wg.run_record(tn.record(), deps)
    assert (state["status"], state["outcome"]) == ("completed", "logged") and len(db_rows(deps)) == 1  # the record is stored
    assert [(e["node"], e["kind"]) for e in state["errors"]] == [("auto_log", "mirror_unavailable")]


@pytest.mark.parametrize("node", ["intake_node", "context_node", "recommend_node", "risk_route_node"])
def test_an_unexpected_node_exception_fails_the_run_and_stops_before_any_action(tmp_path, pipeline, m2, monkeypatch, node):
    tn.patch_answer(monkeypatch, tn.answered())

    def explode(state, deps):
        raise RuntimeError("unexpected defect with key " + "AIza" + "SECRET" * 6)  # synthetic, split so no scanner flags it

    monkeypatch.setattr(wn, node, explode)
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(), deps)
    name = node.removesuffix("_node")
    assert (state["status"], state["outcome"], state["actions"]) == ("failed", None, [])
    assert state["errors"][-1] == {"node": name, "kind": "node_exception", "detail": "RuntimeError"}
    assert "SECRET" not in json.dumps(state) and not deps.actions.database_path.exists() and queue(deps) == []


def test_a_node_update_that_would_make_the_state_contradictory_fails_the_run(tmp_path, pipeline, m2, monkeypatch):
    monkeypatch.setattr(wn, "risk_route_node", lambda state, deps: {"route": "auto_log", "risk_reasons": ["minor_c_asset"],
                                                                    "approval_status": "not_required"})
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(**AIR_COMP), deps)  # a criticality-A asset forced towards auto_log
    assert (state["status"], state["route"], state["actions"]) == ("failed", None, [])
    assert state["errors"][-1]["kind"] == "node_exception" and not deps.actions.database_path.exists()


def test_a_missing_route_fails_safely(tmp_path, pipeline, m2, monkeypatch):
    monkeypatch.setattr(wn, "risk_route_node", lambda state, deps: {})
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(), deps)
    assert (state["status"], state["route"], state["actions"]) == ("failed", None, [])
    assert state["errors"][-1] == {"node": "risk_route", "kind": "route_missing", "detail": None}


def test_the_store_refuses_a_forced_auto_log_even_if_a_node_claims_it(tmp_path, pipeline, m2, monkeypatch):
    """Defence in depth: a route node returning auto_log for a state the table would send to approval (here a
    recommendation mentioning lockout on a C asset) passes state validation but is rejected by the P4 store."""
    monkeypatch.setattr(wn, "risk_route_node", lambda state, deps: {"route": "auto_log", "risk_reasons": ["minor_c_asset"],
                                                                    "approval_status": "not_required"})
    tn.patch_answer(monkeypatch, tn.answered(text="Apply lockout before opening the guard [manual-conv-belt#s4-01]."))
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    state = wg.run_record(tn.record(), deps)
    assert (state["status"], state["outcome"], state["actions"]) == ("failed", None, [])
    assert [(e["node"], e["kind"]) for e in state["errors"]] == [("auto_log", "action_rejected")] and db_rows(deps) == []


# ---------------------------------------------------------------- 7. run entry point


@pytest.mark.parametrize("bad", ["not a record", {"event_id": "VPW-E-000001"}, {"record_id": "bad id"}, None])
def test_a_record_without_a_usable_id_starts_nothing(tmp_path, pipeline, m2, bad):
    deps, fake = make_graph_deps(tmp_path, pipeline, m2)
    with pytest.raises(st.StateError):
        wg.run_record(bad, deps)
    assert fake.calls == [] and list(tmp_path.iterdir()) == []


def test_a_busy_run_is_refused_and_changes_nothing(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, fake = make_graph_deps(tmp_path, pipeline, m2)
    run_id = st.run_id_for("PLANTGUARD-00042")
    with locks.run_lock(deps.lock_dir, run_id):
        with pytest.raises(locks.RunBusy):
            wg.run_record(tn.record(), deps)
        assert fake.calls == [] and not deps.actions.database_path.exists()
    assert wg.run_record(tn.record(), deps)["outcome"] == "logged"  # free again after the holder left


def test_the_run_lock_is_released_after_a_run_and_after_a_failed_run(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    wg.run_record(tn.record(), deps)
    monkeypatch.setattr(wn, "context_node", lambda state, deps: (_ for _ in ()).throw(RuntimeError("x")))
    assert wg.run_record(tn.record(record_id="PLANTGUARD-00043", event_id="VPW-E-000043"), deps)["status"] == "failed"
    for record_id in ("PLANTGUARD-00042", "PLANTGUARD-00043"):
        with locks.run_lock(deps.lock_dir, st.run_id_for(record_id)):
            pass


def test_the_input_record_is_never_modified_and_final_states_are_plain_json(tmp_path, pipeline, m2, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered())
    deps, _ = make_graph_deps(tmp_path, pipeline, m2)
    raw = tn.record()
    snapshot = json.dumps(raw, sort_keys=True)
    state = wg.run_record(raw, deps)
    assert json.dumps(raw, sort_keys=True) == snapshot and json.loads(json.dumps(state)) == state
    assert set(state) == set(st.WorkflowState.model_fields)
