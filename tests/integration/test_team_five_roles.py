"""M6 P4: the five specialist roles together, through their typed requests and results, with the handoff and
revision bounds (src/capstone/agents/).

Offline. The first three roles run on the real M1-M5 components with fakes (fixtures of test_workflow_nodes: sockets
blocked, nothing written - asserted at module end). Procurement and the Safety Reviewer read the real seeded
inventory and purchase-order tables in process; the same through the real MCP server: test_team_roles_over_mcp.py.

``run_team`` below is test code: it calls the roles one after another and records each handoff. It is not the team
graph (a later phase); it exists to show that the five roles fit together within the contract's bounds."""

import ast
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "unit"))
import team_helpers as th  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import m2, nothing_is_written_and_no_network, pipeline  # noqa: E402,F401 (shared fixtures)

from capstone.agents import procurement_agent as pa  # noqa: E402
from capstone.agents import rag_agent as ra  # noqa: E402
from capstone.agents import safety_reviewer as sr  # noqa: E402
from capstone.agents import team_roles as tr  # noqa: E402
from capstone.mcp.client import McpErpClient  # noqa: E402
from capstone.rag import answer as an  # noqa: E402
from capstone.rag.index import load_corpus_chunks  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.schemas import team as tm  # noqa: E402
from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry  # noqa: E402
from capstone.tools.supplier_register import LocalSupplierRegister  # noqa: E402
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = tn.pytestmark
ROOT = Path(__file__).resolve().parents[2]
MOCK = ROOT / "runtime" / "mock_api"
REFERENCE_DATE = tn.SETTINGS.intake.reference_date
pg.skip_module_unless("chunks", "runtime_seed")  # the lines below read the data while the module is imported
CHUNKS, _ = load_corpus_chunks(tn.REAL_INDEX)
BY_ID = {chunk.chunk_id: chunk for chunk in CHUNKS}
INVENTORY = {row["part_number"]: row for row in json.loads((MOCK / "inventory.json").read_text(encoding="utf-8"))}
QUOTES = {row["part_number"]: row for row in json.loads((MOCK / "part_suppliers.json").read_text(encoding="utf-8"))}
LI, RAG, REC, PROC, REV = (role.value for role in tm.TeamRole)
ROLE_MODULES = {"team_roles": tr, "rag_agent": ra, "procurement_agent": pa, "safety_reviewer": sr}


@pytest.fixture(scope="module")
def corpus():
    return ra.CorpusEvidence(CHUNKS)


@pytest.fixture(scope="module")
def erp():
    return LocalErpLookups(erp_registry(erp_dependencies(MOCK, REFERENCE_DATE)))


def cite(chunk_id, text=None) -> an.AnswerResult:
    """A stand-in M4 answer that cites one real chunk (the M4 pipeline itself is covered by test_team_roles)."""
    chunk = BY_ID[chunk_id]
    return tn.answered(text=text or f"Follow the manual section for this fault [{chunk_id}].", slug=chunk.source_id,
                       chunk=chunk_id)


def robot_record(**overrides) -> dict:
    return tn.record(record_id="PLANTGUARD-00077", event_id="VPW-E-000077", asset_code="ROBOT-WELD",
                     asset_tag="VPW-ROBOT-WELD-01", raw_text="Weld torch feed slightly uneven, no alarm.",
                     readings={"vibration_mm_s": 1.0, "temp_c": 35.0, "pressure_bar": None, "current_a": 12.0}, **overrides)


def run_team(deps, corpus, lookups, raw, *, procurement=None, reviewer_lookups=None, earlier=()):
    """The five roles in order, each through its typed request, with every handoff recorded in a validated team state."""
    team = tm.initial_team_state(raw)
    trace: list[str] = []

    def put(**fields):
        nonlocal team
        team = tm.to_team_state_dict(tm.validate_team_state({**team, **fields}))

    def hand(source, target, codes=()):
        nonlocal team
        team = tr.record_handoff(team, source, target, codes)
        trace.append(f"{source}->{target}")

    ids = {"run_id": team["run_id"], "record_id": team["record_id"]}
    first = tr.LogIntakeRole(deps).run(tm.LogIntakeRequest(**ids, raw_record=raw))
    put(workflow=first.workflow)
    hand(LI, RAG)
    second = ra.ManualRagRole(deps, corpus).run(tm.ManualRagRequest(**ids, workflow=first.workflow))
    put(workflow=second.workflow, evidence=second.evidence)
    hand(RAG, REC)
    recommend = tr.MaintenanceRecommendationRole(deps)
    third = recommend.run(tm.RecommendationRequest(**ids, workflow=second.workflow, evidence=second.evidence))
    put(workflow=third.workflow)
    if third.workflow["route"] in ("clarify", "refuse"):
        return tm.validate_team_state(team), trace

    # the supplier register (M6.C6): the MCP client serves its own; in-process lookups read the seeded table
    register = None if callable(getattr(lookups, "supplier_register", None)) else LocalSupplierRegister(MOCK)
    procurement = procurement or pa.ProcurementRole(lookups, register)
    reviewer = sr.SafetyReviewer(deps.config, reviewer_lookups or lookups)
    hand(REC, PROC)
    for _ in range(tm.MAX_REVIEWS + 1):  # the contract, not this loop, is what stops a third review
        state = st.validate_state(team["workflow"])
        attempt = team["attempt"]
        drafted = procurement.run(tm.ProcurementRequest(
            **ids, attempt=attempt, asset_tag=state.asset.asset_tag, asset_code=state.asset.asset_code,
            recommendation=team["workflow"]["recommendation"], recommendation_hash=state.recommendation_hash,
            evidence=team["evidence"], earlier_purchase_part_numbers=list(earlier)))
        put(procurement_draft=drafted.draft.model_dump(mode="json"), draft_hash=drafted.draft_hash)
        hand(PROC, REV)
        verdict = reviewer.run(tm.ReviewRequest(
            **ids, attempt=attempt, workflow=team["workflow"], evidence=team["evidence"], draft=drafted.draft,
            draft_hash=drafted.draft_hash, revision_count=team["revision_count"], handoff_count=len(team["handoffs"])))
        put(reviews=[*team["reviews"], verdict.model_dump(mode="json")])
        if verdict.verdict is tm.Verdict.PASS:
            break
        if verdict.verdict is tm.Verdict.ESCALATE:
            hand(REV, "human", verdict.reason_codes)
            break
        hand(REV, verdict.revise_role.value, verdict.reason_codes)
        if verdict.revise_role is tm.TeamRole.MAINTENANCE_RECOMMENDATION:
            again = recommend.run(tm.RecommendationRequest(**ids, attempt=team["attempt"], workflow=second.workflow,
                                                           evidence=second.evidence))
            assert again.workflow == third.workflow  # deterministic: the same recommendation and route
            hand(REC, PROC)
    return tm.validate_team_state(team), trace


def expected_quantity(part_number) -> int:
    stock, quote = INVENTORY[part_number], QUOTES[part_number]
    return max(quote["min_order_quantity"], stock["reorder_point"] + 1 - stock["on_hand"])


# ---------------------------------------------------------------- 1. the five roles on the real tables


def test_parts_in_stock_pass_review_with_four_handoffs_and_nothing_is_done(pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-02"))
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, tn.record())
    assert trace == [f"{LI}->{RAG}", f"{RAG}->{REC}", f"{REC}->{PROC}", f"{PROC}->{REV}"]
    draft, workflow = team.procurement_draft, team.workflow_state
    assert {p.part_number for p in draft.in_stock} == {"VPW-P-00025", "VPW-P-00029", "VPW-P-00047"}
    assert draft.lines == () and draft.notes == () and draft.total_inr == 0 and draft.record_kind is None
    for entry in draft.in_stock:
        assert (entry.on_hand, entry.reorder_point) == (INVENTORY[entry.part_number]["on_hand"],
                                                        INVENTORY[entry.part_number]["reorder_point"])
    assert [r.verdict.value for r in team.reviews] == ["pass"] and team.final_review.reason_codes == ()
    assert (team.attempt, team.revision_count, len(team.handoffs)) == (1, 0, 4)
    assert workflow.route is st.Route.AUTO_LOG and workflow.actions == () and workflow.approval is None
    assert workflow.status is st.RunStatus.RUNNING and team.purchase_record is None and team.draft_stored is None


def test_parts_below_their_reorder_point_become_lines_from_the_real_tables(pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-robot-weld#s2-01"))
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, robot_record())
    draft = team.procurement_draft
    assert draft.asset_code.value == "ROBOT-WELD" and len(trace) in (4, 5)
    needed = {p for p in ("VPW-P-00000", "VPW-P-00017", "VPW-P-00018", "VPW-P-00060")
              if INVENTORY[p]["on_hand"] <= INVENTORY[p]["reorder_point"]}
    assert {line.part_number for line in draft.lines} == needed == {"VPW-P-00000", "VPW-P-00017"}
    for line in draft.lines:
        stock, quote = INVENTORY[line.part_number], QUOTES[line.part_number]
        assert line.quantity == expected_quantity(line.part_number)
        assert (line.unit_cost_inr, line.on_hand, line.reorder_point, line.description) == (
            stock["unit_cost_inr"], stock["on_hand"], stock["reorder_point"], stock["description"])
        assert (line.supplier_id, line.min_order_quantity) == (quote["supplier_id"], quote["min_order_quantity"])
        assert line.line_total_inr == line.quantity * stock["unit_cost_inr"]
    assert draft.total_inr == sum(line.line_total_inr for line in draft.lines) > 0
    assert draft.record_kind is tm.record_kind_for(draft.total_inr)
    assert {p.part_number for p in draft.in_stock} == {"VPW-P-00018", "VPW-P-00060"}
    codes = set(team.reviews[-1].reason_codes)
    assert not codes & {"quantity_mismatch", "price_mismatch", "line_differs_from_inventory", "part_not_in_evidence",
                        "part_not_assessed", "stock_lookup_unverified", "order_lookup_unverified"}  # the draft is verified
    assert team.workflow_state.actions == () and team.purchase_record is None  # a draft is not a purchase


def test_an_existing_order_in_the_real_table_stops_the_line_and_escalates(pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-01"))
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, tn.record())
    draft = team.procurement_draft
    note = next(n for n in draft.notes if n.part_number == "VPW-P-00040")
    assert note.kind is tm.NoteKind.POSSIBLE_DUPLICATE and note.existing_orders
    assert all(o.part_number == "VPW-P-00040" for o in note.existing_orders)
    assert "VPW-P-00040" not in {line.part_number for line in draft.lines}
    assert INVENTORY["VPW-P-00040"]["on_hand"] <= INVENTORY["VPW-P-00040"]["reorder_point"]  # it would have needed a line
    assert team.reviews[-1].verdict is tm.Verdict.ESCALATE
    assert "possible_duplicate_procurement" in team.reviews[-1].reason_codes
    assert trace[-1] == f"{REV}->human" and len(team.handoffs) == 5 and team.handoffs[-1].to_role == "human"
    assert team.workflow_state.actions == ()


def test_evidence_from_another_machines_manual_is_sent_back_once_then_escalated_in_exactly_eight_handoffs(
        pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-chiller#s6-02"))  # a chiller manual cited for the conveyor
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, tn.record())
    assert trace == [f"{LI}->{RAG}", f"{RAG}->{REC}", f"{REC}->{PROC}", f"{PROC}->{REV}", f"{REV}->{REC}",
                     f"{REC}->{PROC}", f"{PROC}->{REV}", f"{REV}->human"]
    assert len(team.handoffs) == tm.MAX_HANDOFFS and (team.attempt, team.revision_count) == (2, 1)
    first, second = team.reviews
    assert (first.verdict, first.revise_role) == (tm.Verdict.REVISE, tm.TeamRole.MAINTENANCE_RECOMMENDATION)
    assert "other_asset_manual_cited" in first.reason_codes
    assert second.verdict is tm.Verdict.ESCALATE and "revision_limit_reached" in second.reason_codes
    assert [h.attempt for h in team.handoffs] == [1, 1, 1, 1, 1, 2, 2, 2]
    # the chiller part is not drafted for the conveyor: wrong class
    assert team.procurement_draft.lines == ()
    assert [(n.kind.value, n.code) for n in team.procurement_draft.notes] == [("line_dropped", "asset_class_mismatch")]


def test_an_unverifiable_citation_never_reaches_a_pass(pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, tn.answered(text="Replace VPW-P-00025 [manual-conv-belt#s99-01].",
                                             chunk="manual-conv-belt#s99-01"))
    team, _ = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, tn.record())
    assert team.evidence.unresolved_chunk_ids == ("manual-conv-belt#s99-01",)
    assert team.reviews[-1].verdict is tm.Verdict.ESCALATE and "citation_unverified" in team.reviews[-1].reason_codes
    assert tm.Verdict.PASS not in {review.verdict for review in team.reviews}


def test_an_impossible_reading_escalates_whatever_the_draft_says(pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-02"))
    raw = tn.record(readings={"vibration_mm_s": -4.0, "temp_c": 40.0, "pressure_bar": None, "current_a": 9.0})
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, raw)
    assert team.workflow_state.route is st.Route.HUMAN_APPROVAL and "data_quality" in team.workflow_state.risk_reasons
    assert team.reviews[-1].verdict is tm.Verdict.ESCALATE and "data_quality_flag" in team.reviews[-1].reason_codes
    assert trace[-1] == f"{REV}->human"


@pytest.mark.parametrize(("raw", "answer", "route"), [
    ({"record_id": "PLANTGUARD-00042"}, None, "clarify"),
    (tn.record(asset_tag="VPW-CONV-BELT-99"), None, "clarify"),
    (tn.record(), "refused", "refuse"),
])
def test_clarify_and_refuse_skip_procurement_and_review(pipeline, m2, corpus, erp, monkeypatch, raw, answer, route):
    tn.patch_answer(monkeypatch, tn.answered(status="refused", reason="safety_refusal", text="I can't help with that.",
                                             safety_categories=("isolation_bypass",)) if answer else cite("manual-conv-belt#s3-02"))
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, raw)
    assert team.workflow_state.route.value == route and trace == [f"{LI}->{RAG}", f"{RAG}->{REC}"]
    assert team.procurement_draft is None and team.reviews == () and team.workflow_state.actions == ()


# ---------------------------------------------------------------- 2. one revision, then escalation


class SloppyProcurement(pa.ProcurementRole):
    """A stand-in that, on the attempts in ``wrong``, either leaves the in-stock parts out of its draft
    (``fault="incomplete"``: an objection that is sent back) or orders three units too many (``fault="quantity"``:
    a disagreement with the inventory, which escalates)."""

    def __init__(self, lookups, wrong, fault="incomplete"):
        super().__init__(lookups)
        self.wrong, self.fault, self.runs = wrong, fault, 0

    def run(self, request):
        self.runs += 1
        result = super().run(request)
        if request.attempt not in self.wrong or not result.draft.lines:
            return result
        draft = (th.changed(result.draft, in_stock=[]) if self.fault == "incomplete"
                 else th.changed_line(result.draft, quantity=result.draft.lines[0].quantity + 3))
        return tm.ProcurementResult(run_id=request.run_id, record_id=request.record_id, attempt=request.attempt,
                                    draft=draft, draft_hash=tm.draft_hash(draft))


def fake_erp() -> th.FakeErp:
    return th.FakeErp({"VPW-P-00025": th.part("VPW-P-00025"), "VPW-P-00029": th.stocked("VPW-P-00029"),
                       "VPW-P-00047": th.stocked("VPW-P-00047")})


def test_an_incomplete_draft_is_sent_back_once_and_the_corrected_draft_passes(pipeline, m2, corpus, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-02"))
    lookups = fake_erp()
    sloppy = SloppyProcurement(lookups, wrong={1})
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, lookups, tn.record(), procurement=sloppy)
    assert trace == [f"{LI}->{RAG}", f"{RAG}->{REC}", f"{REC}->{PROC}", f"{PROC}->{REV}", f"{REV}->{PROC}", f"{PROC}->{REV}"]
    first, second = team.reviews
    assert (first.verdict, first.revise_role, first.reason_codes) == (tm.Verdict.REVISE, tm.TeamRole.PROCUREMENT,
                                                                      ("part_not_assessed",))
    assert second.verdict is tm.Verdict.PASS and (team.attempt, team.revision_count, sloppy.runs) == (2, 1, 2)
    line = team.procurement_draft.lines[0]
    assert line.quantity == 4 and team.procurement_draft.attempt == 2 and len(team.procurement_draft.in_stock) == 2
    assert second.draft_hash == team.draft_hash != first.draft_hash  # the pass is bound to the corrected draft
    assert team.handoffs[4].purpose is tm.HandoffPurpose.REVISION and team.handoffs[4].reason_codes == ("part_not_assessed",)


def test_a_second_objection_escalates_and_there_is_no_third_review(pipeline, m2, corpus, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-02"))
    lookups = fake_erp()
    sloppy = SloppyProcurement(lookups, wrong={1, 2})
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, lookups, tn.record(), procurement=sloppy)
    assert trace[-3:] == [f"{REV}->{PROC}", f"{PROC}->{REV}", f"{REV}->human"] and len(team.handoffs) == 7
    assert [r.verdict.value for r in team.reviews] == ["revise", "escalate"] and sloppy.runs == 2
    assert set(team.reviews[1].reason_codes) == {"part_not_assessed", "revision_limit_reached"}
    assert team.final_review.verdict is tm.Verdict.ESCALATE and team.revision_count == tm.MAX_REVISIONS
    plain = tm.to_team_state_dict(team)
    for pair in ((REV, PROC), (REV, REC)):  # a second revision cannot even be recorded
        with pytest.raises(tm.TeamStateError):
            tr.record_handoff(plain, *pair, ["again"])
    third = dict(plain, reviews=[*plain["reviews"], plain["reviews"][-1]])
    with pytest.raises(tm.TeamStateError):
        tm.validate_team_state(third)


def test_a_draft_the_reviewer_did_not_pass_is_never_the_final_passed_draft(pipeline, m2, corpus, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-02"))
    lookups = fake_erp()
    team, _ = run_team(tn.make_deps(pipeline, m2)[0], corpus, lookups, tn.record(),
                       procurement=SloppyProcurement(lookups, wrong={1, 2}))
    assert team.procurement_draft.in_stock == ()  # the incomplete draft is kept as it is, for the human
    assert team.final_review.verdict is not tm.Verdict.PASS and team.purchase_record is None and team.draft_stored is None


def test_a_draft_that_disagrees_with_the_inventory_escalates_at_once_and_is_not_regenerated(pipeline, m2, corpus, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-conv-belt#s3-02"))
    lookups = fake_erp()
    sloppy = SloppyProcurement(lookups, wrong={1}, fault="quantity")
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, lookups, tn.record(), procurement=sloppy)
    assert trace == [f"{LI}->{RAG}", f"{RAG}->{REC}", f"{REC}->{PROC}", f"{PROC}->{REV}", f"{REV}->human"]
    assert [r.verdict.value for r in team.reviews] == ["escalate"] and team.reviews[0].reason_codes == ("quantity_mismatch",)
    assert (team.attempt, team.revision_count, sloppy.runs) == (1, 0, 1)  # Procurement was not asked again
    assert team.procurement_draft.lines[0].quantity == 7  # the reviewer did not correct the draft
    assert team.purchase_record is None and team.workflow_state.actions == ()


# ---------------------------------------------------------------- 3. handoff bounds and transitions


def started() -> dict:
    return tm.initial_team_state(tn.record())


def chain(state, *pairs):
    for source, target in pairs:
        state = tr.record_handoff(state, source, target, ["quantity_mismatch"] if source == REV else [])
    return state


FIRST_PASS = [(LI, RAG), (RAG, REC), (REC, PROC), (PROC, REV)]


def routed_team() -> dict:
    """A team state after the first pass, with a revise verdict on record (so that a revision handoff is legitimate)."""
    workflow = th.workflow()
    state = tm.to_team_state_dict(tm.validate_team_state(dict(
        tm.initial_team_state(workflow["raw_record"]), workflow=workflow, evidence=th.evidence(workflow))))
    state = chain(state, *FIRST_PASS)
    verdict = {"verdict": "revise", "reason_codes": ["quantity_mismatch"], "revise_role": PROC, "attempt": 1,
               "recommendation_hash": workflow["recommendation_hash"], "draft_hash": None}
    return tm.to_team_state_dict(tm.validate_team_state(dict(state, reviews=[verdict])))


def test_handoff_fields_are_derived_and_the_input_state_is_not_changed():
    state = started()
    before = json.dumps(state, sort_keys=True)
    one = tr.record_handoff(state, tm.TeamRole.LOG_INTAKE, tm.TeamRole.MANUAL_RAG)
    assert json.dumps(state, sort_keys=True) == before
    assert one["handoffs"] == [{"seq": 1, "from_role": LI, "to_role": RAG, "purpose": "evidence", "reason_codes": [],
                                "attempt": 1}]
    two = tr.record_handoff(one, RAG, REC)
    assert [(h["seq"], h["purpose"]) for h in two["handoffs"]] == [(1, "evidence"), (2, "recommendation")]


ALL = [LI, RAG, REC, PROC, REV, "human"]
PERMITTED = set(tm.PERMITTED_TRANSITIONS)


@pytest.mark.parametrize("pair", [(a, b) for a in ALL for b in ALL if (a, b) not in PERMITTED])
def test_every_transition_outside_the_seven_permitted_ones_is_refused(pair):
    state = started()
    with pytest.raises(tm.TeamStateError, match="not a permitted transition"):
        tr.record_handoff(state, *pair, ["x"])
    assert state["handoffs"] == []


@pytest.mark.parametrize("pair", [("planner", RAG), (LI, "operator"), ("", ""), (None, RAG), (LI, None), (LI, 7)])
def test_unknown_roles_are_refused(pair):
    with pytest.raises(tm.TeamStateError):
        tr.record_handoff(started(), *pair)


def test_a_permitted_transition_out_of_order_is_refused():
    with pytest.raises(tm.TeamStateError, match="starts at log_intake"):
        tr.record_handoff(started(), RAG, REC)
    one = chain(started(), (LI, RAG))
    for pair in ((LI, RAG), (REC, PROC), (PROC, REV)):
        with pytest.raises(tm.TeamStateError, match="start where the previous one ended"):
            tr.record_handoff(one, *pair)


def test_a_revision_moves_the_run_to_attempt_two_and_needs_a_reason_and_a_revise_verdict():
    state = routed_team()
    with pytest.raises(tm.TeamStateError, match="reason code"):
        tr.record_handoff(state, REV, PROC)
    revised = tr.record_handoff(state, REV, PROC, ["quantity_mismatch"])
    assert (revised["attempt"], revised["revision_count"]) == (2, 1)
    assert revised["handoffs"][-1]["purpose"] == "revision" and revised["handoffs"][-1]["attempt"] == 1
    unrequested = dict(state, reviews=[])
    with pytest.raises(tm.TeamStateError, match="revise verdict that requested it"):
        tr.record_handoff(unrequested, REV, PROC, ["quantity_mismatch"])


def test_the_eighth_handoff_is_the_last():
    state = tr.record_handoff(routed_team(), REV, REC, ["other_asset_manual_cited"])
    state = chain(state, (REC, PROC), (PROC, REV))
    assert len(state["handoffs"]) == 7
    eight = tr.record_handoff(state, REV, "human", ["revision_limit_reached"])
    assert len(eight["handoffs"]) == tm.MAX_HANDOFFS == 8 and eight["handoffs"][-1]["attempt"] == 2
    for pair in ((REV, "human"), (REV, PROC), (REV, REC), (LI, RAG), (PROC, REV)):
        with pytest.raises(tm.TeamStateError):
            tr.record_handoff(eight, *pair, ["x"])
    assert len(eight["handoffs"]) == 8


def test_no_sequence_of_permitted_handoffs_can_loop():
    """Exhaustive: from the first pass, follow every permitted transition; no accepted chain exceeds 8 handoffs or
    contains two revisions."""
    targets = {}
    for source, target in tm.PERMITTED_TRANSITIONS:
        targets.setdefault(source, []).append(target)
    frontier, longest, accepted = [routed_team()], 0, 0
    for _ in range(12):
        following = []
        for state in frontier:
            last = state["handoffs"][-1]["to_role"]
            for target in targets.get(last, []):
                try:
                    following.append(tr.record_handoff(state, last, target, ["x"] if last == REV else []))
                except tm.TeamStateError:
                    continue
        for state in following:
            accepted += 1
            longest = max(longest, len(state["handoffs"]))
            assert sum(h["purpose"] == "revision" for h in state["handoffs"]) <= tm.MAX_REVISIONS
        frontier = following
    assert longest == tm.MAX_HANDOFFS and accepted > 0 and frontier == []  # every chain ends


# ---------------------------------------------------------------- 4. an MCP client that cannot answer
# (the comparison with a running MCP server is in test_team_roles_over_mcp.py: this module blocks sockets, and on
# Windows the client's event loop needs its internal loopback socket pair)


def test_an_unavailable_mcp_server_means_no_line_and_an_escalation_never_a_guess(pipeline, m2, corpus, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-robot-weld#s2-01"))
    client = McpErpClient(MOCK, REFERENCE_DATE)  # never started: every lookup is DATA_UNAVAILABLE
    team, trace = run_team(tn.make_deps(pipeline, m2)[0], corpus, client, robot_record())
    draft = team.procurement_draft
    assert draft.lines == () and draft.in_stock == () and draft.total_inr == 0
    assert {(n.kind.value, n.code) for n in draft.notes} == {("cannot_evaluate", "lookup_failed")}
    assert len(draft.notes) == 4  # one per named part: none was assumed to be in stock
    assert team.reviews[-1].verdict is tm.Verdict.ESCALATE and trace[-1] == f"{REV}->human"
    assert "procurement_data_unusable" in team.reviews[-1].reason_codes


def test_a_reviewer_whose_own_lookup_fails_does_not_pass_a_correct_draft(pipeline, m2, corpus, erp, monkeypatch):
    tn.patch_answer(monkeypatch, cite("manual-robot-weld#s2-01"))
    dead = McpErpClient(MOCK, REFERENCE_DATE)  # the reviewer cannot verify anything
    team, _ = run_team(tn.make_deps(pipeline, m2)[0], corpus, erp, robot_record(), reviewer_lookups=dead)
    assert team.procurement_draft.lines and team.reviews[-1].verdict is tm.Verdict.ESCALATE
    assert "stock_lookup_unverified" in team.reviews[-1].reason_codes


# ---------------------------------------------------------------- 5. boundaries of the five role modules


def test_no_role_module_imports_another_role_or_anything_that_writes_decides_or_orchestrates():
    forbidden = ("capstone.tools.workflow_actions", "capstone.workflows.graph", "capstone.workflows.approvals",
                 "capstone.workflows.checkpoints", "capstone.workflows.locks", "capstone.mcp.server",
                 "capstone.mcp.client", "capstone.memory", "capstone.tools.actions", "langgraph", "sqlite3", "mcp")
    roles = {"capstone.agents.rag_agent", "capstone.agents.procurement_agent", "capstone.agents.safety_reviewer"}
    for name, module in ROLE_MODULES.items():
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        assert not {i for i in imported if i.startswith(forbidden)}, name
        assert not (imported & roles) - {f"capstone.agents.{name}"}, name  # a role never calls another role
        calls = {node.func.attr for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        assert not calls & {"write_text", "write_bytes", "unlink", "mkdir", "commit", "executescript", "log_minor_issue",
                            "request_review", "record_decision", "record_approved_recommendation"}, name


def test_there_are_exactly_five_roles_each_with_run_and_its_name():
    classes = [tr.LogIntakeRole, ra.ManualRagRole, tr.MaintenanceRecommendationRole, pa.ProcurementRole, sr.SafetyReviewer]
    assert [cls.name for cls in classes] == list(tm.TeamRole) and len(set(classes)) == 5
    assert all(callable(getattr(cls, "run", None)) for cls in classes)
    from capstone.agents import action_agent, reviewer_agent
    assert reviewer_agent.SafetyReviewer is sr.SafetyReviewer and action_agent.ProcurementRole is pa.ProcurementRole


def test_m1_to_m5_p2_and_p3_modules_are_used_not_redefined():
    from capstone.workflows import nodes as wn
    assert tr.intake_node is wn.intake_node and tr.context_node is wn.context_node
    assert tr.recommend_node is wn.recommend_node and tr.risk_route_node is wn.risk_route_node
    assert ra.recommend_node is wn.recommend_node and tr.merge is wn.merge
    from capstone.schemas import erp as contracts
    assert pa.inventory_finding is contracts.inventory_finding and sr.purchase_order_finding is contracts.purchase_order_finding
    from capstone.workflows import routing
    assert sr.contains_safety_term is routing.contains_safety_term
