"""M6 P6: the team graph and its runner (src/capstone/workflows/team_graph.py, team_runner.py).

Offline. The first three roles run on the real M1-M5 components (scripted intake completion, real register, sensor
tool and plant history read-only, the M5 nodes); the M4 answer is a stand-in that cites a real chunk; the lookups are
stand-ins for the parts that chunk names. Action database, checkpoints and locks are under pytest's temporary
directory; sockets are blocked and the project's runtime folder is asserted unchanged at module end.

What is proven: every transition and both bounds; the overlay only ever turns auto_log into human_approval and runs
before the first write; an M5 auto-log is impossible for a run with something to buy; an approval must name the exact
draft hash; one approved run gives at most one mock purchase record, also after repeated approval and resume; a
refusal after a valid approval is reported as ``approved_but_not_created`` and leaves the M5 approval untouched; a
checkpoint is never accepted as proof. Real processes and crashes: test_team_graph_recovery.py."""

import ast
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import team_run_helpers as h  # noqa: E402
import team_helpers as th  # noqa: E402
import test_workflow_nodes as tn  # noqa: E402
from test_workflow_nodes import nothing_is_written_and_no_network  # noqa: E402,F401 (shared module fixture)

from capstone.schemas import state as st  # noqa: E402
from capstone.schemas import team as tm  # noqa: E402
from capstone.tools import procurement_actions as pa  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.workflows import approvals as ap  # noqa: E402
from capstone.workflows import checkpoints as cp  # noqa: E402
from capstone.workflows import graph as m5graph  # noqa: E402
from capstone.workflows import team_graph as tg  # noqa: E402
from capstone.workflows import team_runner as trn  # noqa: E402

pytestmark = tn.pytestmark
ROOT = Path(__file__).resolve().parents[2]
LI, RAG, REC, PROC, REV = (role.value for role in tm.TeamRole)
FIRST_PASS = [(LI, RAG), (RAG, REC), (REC, PROC), (PROC, REV)]
AUTO = object()


class Team:
    """One temporary state folder with its team dependencies."""

    def __init__(self, folder, lookups=None):
        self.folder, self.erp = folder, lookups if lookups is not None else h.erp()
        self.deps = h.team_deps(folder, self.erp)
        self.checkpoints = folder / "checkpoints"

    def start(self, raw):
        return trn.start_team_run(raw, self.deps, self.checkpoints)

    def resume(self, run_id):
        return trn.resume_team_run(run_id, self.deps, self.checkpoints)

    def decide(self, result, decision="approve", approver=h.ASHA, draft_hash=AUTO, **overrides):
        state = result.state
        if draft_hash is AUTO:
            request = result.request or {}
            needed = decision == "approve" and request.get("draft_hash_required")
            draft_hash = request["procurement"]["draft_hash"] if needed else None
        values = dict(decision=decision, record_id=state["record_id"],
                      recommendation_hash_value=state["workflow"]["recommendation_hash"], approver=approver,
                      note="" if decision == "approve" else "Not now.", draft_hash=draft_hash)
        values.update(overrides)
        return trn.decide_team_run(state["run_id"], self.deps, self.checkpoints, **values)

    def rows(self, table):
        return h.rows(self.folder, table)

    def actions(self):
        return h.action_types(self.folder)


@pytest.fixture
def team(tmp_path, monkeypatch):
    tn.patch_answer(monkeypatch, h.cite())
    return Team(tmp_path)


@pytest.fixture
def trace(monkeypatch):
    """Node names in execution order, with every write to the action database marked as ``write:<method>``."""
    seen: list[str] = []
    guarded = tg._guarded

    def recording(name, function):
        node = guarded(name, function)

        def wrapped(state):
            seen.append(name)
            return node(state)

        return wrapped

    monkeypatch.setattr(tg, "_guarded", recording)
    for cls, names in ((wa.ActionStore, ("log_minor_issue", "request_review", "record_decision",
                                         "record_approved_recommendation")),
                       (pa.ProcurementStore, ("store_draft", "confirm_draft", "ensure_purchase_record"))):
        for name in names:
            original = getattr(cls, name)

            def spy(self, *args, _original=original, _name=name, **kwargs):
                seen.append(f"write:{_name}")
                return _original(self, *args, **kwargs)

            monkeypatch.setattr(cls, name, spy)
    return seen


def hops(state):
    return [(hand["from_role"], hand["to_role"]) for hand in state["handoffs"]]


def team_errors(result):
    return [(e["step"], e["kind"], e["detail"]) for e in result.state["team_errors"]]


# ---------------------------------------------------------------- 1. nothing to buy: the M5 auto-log, after the review


def test_a_minor_event_with_every_part_in_stock_is_reviewed_and_then_auto_logged(tmp_path, monkeypatch, trace):
    tn.patch_answer(monkeypatch, h.cite())
    team = Team(tmp_path, h.erp(low=()))
    result = team.start(h.record())
    state, out = result.state, result.output
    assert trace == [LI, RAG, REC, PROC, REV, tg.OVERLAY, tg.STORE_DRAFT, tg.AUTO_LOG, "write:log_minor_issue"]
    assert hops(state) == FIRST_PASS and (state["attempt"], state["revision_count"]) == (1, 0)
    assert (out.team_status.value, out.route.value, out.outcome.value) == ("completed", "auto_log", "logged")
    assert out.final_verdict is tm.Verdict.PASS and out.overlay_rules == () and out.draft_line_count == 0
    assert state["draft_stored"] is None and state["purchase_record"] is None and not result.waiting
    assert team.actions() == ["log_minor_issue"] and team.rows("decisions") == []
    assert team.rows("m6_drafts") == [] == team.rows("m6_events")
    assert [p["part_number"] for p in state["procurement_draft"]["in_stock"]] == list(h.PARTS)
    again = team.resume(state["run_id"])
    assert again.invocations == 0 and again.state == state and team.actions() == ["log_minor_issue"]


# ---------------------------------------------------------------- 2. something to buy: overlay, approval, one record


def test_a_minor_event_with_a_part_to_buy_is_never_auto_logged_and_waits_for_a_human(team, trace, monkeypatch):
    def forbidden(self, state):
        raise AssertionError("an M5 auto-log was attempted for a run with a purchase line")

    result = team.start(h.record())
    state, out, request = result.state, result.output, result.request
    assert trace == [LI, RAG, REC, PROC, REV, tg.OVERLAY, tg.STORE_DRAFT, "write:store_draft", tg.REQUEST_REVIEW,
                     "write:request_review", tg.AWAIT_APPROVAL]
    assert trace.index(tg.OVERLAY) < min(i for i, name in enumerate(trace) if name.startswith("write:"))
    assert result.waiting and out.team_status.value == "awaiting_approval" and out.route.value == "human_approval"
    assert out.overlay_rules == (tm.OverlayRule.PROCUREMENT_REQUIRES_APPROVAL,) and out.final_verdict is tm.Verdict.PASS
    assert state["overlay"] == {"rules": ["m6_procurement_requires_approval"], "original_route": "auto_log"}
    assert state["workflow"]["risk_reasons"][-1] == "m6_procurement_requires_approval"
    assert (out.draft_line_count, out.draft_total_inr, out.record_kind.value, out.required_authorisation.value) == (
        1, 38000, "purchase_order", "automatic")
    assert state["draft_stored"] == {"run_id": state["run_id"], "draft_hash": state["draft_hash"], "verdict": "pass",
                                     "status": "created"}
    assert team.actions() == ["request_human_review"] and team.rows("decisions") == []  # no log_minor_issue, ever
    assert len(team.rows("m6_drafts")) == 1 and team.rows("m6_purchase_records") == []
    # what the approver is shown: M5's request and, from the database, the complete draft and its hash
    assert request["can_approve"] and request["draft_hash_required"] and request["recommendation_hash"]
    shown = request["procurement"]
    assert (shown["draft_hash"], shown["verdict"], shown["can_confirm"], shown["total_inr"]) == (
        state["draft_hash"], "pass", True, 38000)
    assert state["draft_hash"] in shown["text"] and h.LOW in shown["text"] and "Human approval: REQUIRED" in shown["text"]


def test_approving_the_exact_draft_creates_one_mock_purchase_order(team, trace):
    waiting = team.start(h.record())
    del trace[:]
    result = team.decide(waiting)
    state, out = result.state, result.output
    assert trace == ["write:confirm_draft", "write:record_decision", tg.AWAIT_APPROVAL, tg.EXECUTE_APPROVED,
                     "write:record_approved_recommendation", tg.PURCHASE, "write:ensure_purchase_record"]
    assert (out.team_status.value, out.outcome.value, out.approval_status.value) == ("completed", "approved_recorded",
                                                                                    "approved")
    assert out.errors == () and not result.waiting and result.request is None
    record = out.purchase_record
    assert (record.kind.value, record.total_inr, record.required_authorisation.value, record.status.value) == (
        "purchase_order", 38000, "automatic", "created")
    assert record.draft_hash == state["draft_hash"] and record.run_id == state["run_id"]
    assert team.actions() == ["request_human_review", "approved"]
    ((_, _, _, _, _, approver, kind, total, *_),) = team.rows("m6_purchase_records")
    assert (approver, kind, total) == (h.ASHA, "purchase_order", 38000)
    assert team.rows("m6_purchase_lines") == [(record.purchase_key, h.LOW, 4)]
    assert team.rows("m6_confirmations")[0][4] == h.ASHA and len(team.rows("m6_rechecks")) == 1
    assert [e[2] for e in team.rows("m6_events")] == ["draft_stored", "draft_confirmed", "purchase_created"]
    assert team.deps.procurement.integrity_violations() == () and team.deps.actions.integrity_violations() == ()


def test_repeated_approval_and_resume_never_create_a_second_record(team, trace):
    waiting = team.start(h.record())
    done = team.decide(waiting)
    snapshot = [team.rows(t) for t in ("decisions", "actions", "m6_confirmations", "m6_rechecks", "m6_purchase_records",
                                       "m6_purchase_lines", "m6_events")]
    del trace[:]
    for _ in range(3):
        again = team.decide(waiting, draft_hash=done.state["draft_hash"])
        assert again.invocations == 0 and again.state == done.state
        assert team.resume(done.state["run_id"]).state == done.state
    assert trace == []  # no node ran and nothing was written
    assert [team.rows(t) for t in ("decisions", "actions", "m6_confirmations", "m6_rechecks", "m6_purchase_records",
                                   "m6_purchase_lines", "m6_events")] == snapshot
    with pytest.raises(wa.DecisionConflict):
        team.decide(waiting, "reject")  # the first valid decision stands
    with pytest.raises(cp.RunAlreadyExists):
        team.start(h.record())


def test_a_rejection_creates_nothing_and_needs_no_draft_hash(team):
    waiting = team.start(h.record())
    result = team.decide(waiting, "reject")
    out = result.output
    assert (out.team_status.value, out.outcome.value, out.approval_status.value) == ("completed", "rejected", "rejected")
    assert out.purchase_record is None and out.errors == ()
    assert team.rows("m6_confirmations") == [] == team.rows("m6_purchase_records") and team.rows("m6_rechecks") == []
    assert team.actions() == ["request_human_review"]


# ---------------------------------------------------------------- 3. the approval is bound to the exact draft


@pytest.mark.parametrize("draft_hash, error", [(None, wa.DecisionRejected), ("d" * 64, wa.DecisionRejected),
                                               ("", wa.DecisionRejected), ("not-a-hash", wa.DecisionRejected)])
def test_an_approval_without_the_exact_draft_hash_is_refused_and_writes_nothing(team, draft_hash, error):
    waiting = team.start(h.record())
    before = [team.rows(t) for t in ("decisions", "actions", "m6_confirmations", "m6_events")]
    with pytest.raises(error):
        team.decide(waiting, draft_hash=draft_hash)
    assert [team.rows(t) for t in ("decisions", "actions", "m6_confirmations", "m6_events")] == before
    assert team.resume(waiting.state["run_id"]).waiting  # still waiting; nothing ran
    assert team.decide(waiting).output.purchase_record is not None  # the right hash is accepted afterwards


@pytest.mark.parametrize("overrides", [{"record_id": "PLANTGUARD-00099"}, {"recommendation_hash_value": "e" * 64},
                                       {"approver": "  "}, {"decision": "maybe"}])
def test_a_decision_that_does_not_name_this_run_and_recommendation_is_refused(team, overrides):
    waiting = team.start(h.record())
    with pytest.raises(wa.DecisionRejected):
        team.decide(waiting, **overrides)
    assert team.rows("decisions") == [] == team.rows("m6_confirmations")


def test_a_rejection_with_a_draft_hash_and_an_unknown_run_are_refused(team):
    waiting = team.start(h.record())
    with pytest.raises(wa.DecisionRejected):
        team.decide(waiting, "reject", draft_hash=waiting.state["draft_hash"])
    with pytest.raises(cp.RunNotFound):
        team.resume("RUN-000000000000")
    with pytest.raises(cp.RunNotFound):
        trn.load_team_run("RUN-000000000000", team.deps, team.checkpoints)
    assert team.rows("decisions") == []


def test_a_second_approver_cannot_take_over_a_confirmed_draft(team, monkeypatch):
    waiting = team.start(h.record())
    real = wa.ActionStore.record_decision
    monkeypatch.setattr(wa.ActionStore, "record_decision",
                        lambda self, *a, **k: (_ for _ in ()).throw(wa.StoreUnavailable("the process stopped here")))
    with pytest.raises(wa.StoreUnavailable):
        team.decide(waiting, approver=h.ASHA)  # confirmation recorded, decision not
    monkeypatch.setattr(wa.ActionStore, "record_decision", real)
    assert len(team.rows("m6_confirmations")) == 1 and team.rows("decisions") == []
    assert team.resume(waiting.state["run_id"]).waiting  # a confirmation alone decides nothing
    with pytest.raises(pa.DraftConflict):
        team.decide(waiting, approver=h.VIKRAM)
    assert team.rows("decisions") == []
    result = team.decide(waiting, approver=h.ASHA)  # the same approver completes it
    assert result.output.purchase_record is not None and len(team.rows("m6_confirmations")) == 1


# ---------------------------------------------------------------- 4. criticality A: M5's own human approval, same binding


def test_a_criticality_a_event_keeps_m5s_route_and_gets_its_record_only_through_the_draft_hash(tmp_path, monkeypatch):
    tn.patch_answer(monkeypatch, h.cite())
    team = Team(tmp_path)
    waiting = team.start(h.record(7, h.A_TAG))
    out = waiting.output
    assert out.route.value == "human_approval" and out.overlay_rules == () and waiting.state["overlay"] is None
    assert "criticality_a" in out.risk_reasons and not any(r.startswith("m6_") for r in out.risk_reasons)
    assert waiting.request["draft_hash_required"] and out.draft_line_count == 1
    assert team.decide(waiting).output.purchase_record.total_inr == 38000


# ---------------------------------------------------------------- 5. revisions and the two bounds


def test_the_reviewer_sends_a_draft_back_once_and_passes_the_corrected_one(team, monkeypatch, trace):
    real = tg.ProcurementRole.run

    def forgetful(self, request):
        result = real(self, request)
        if request.attempt != 1:
            return result
        draft = th.changed(result.draft, in_stock=[])  # the first draft does not account for two named parts
        return tm.ProcurementResult(run_id=request.run_id, record_id=request.record_id, attempt=1, draft=draft,
                                    draft_hash=tm.draft_hash(draft))

    monkeypatch.setattr(tg.ProcurementRole, "run", forgetful)
    result = team.start(h.record())
    state = result.state
    assert trace[:7] == [LI, RAG, REC, PROC, REV, PROC, REV]
    assert hops(state) == FIRST_PASS + [(REV, PROC), (PROC, REV)]
    assert state["handoffs"][4]["purpose"] == "revision" and state["handoffs"][4]["reason_codes"] == ["part_not_assessed"]
    assert [(r["verdict"], r["attempt"]) for r in state["reviews"]] == [("revise", 1), ("pass", 2)]
    assert (state["attempt"], state["revision_count"], state["procurement_draft"]["attempt"]) == (2, 1, 2)
    assert result.waiting and state["draft_stored"]["verdict"] == "pass"
    assert team.decide(result).output.purchase_record is not None  # the corrected draft is the one that is bought


def test_a_second_objection_escalates_at_exactly_eight_handoffs(tmp_path, monkeypatch, trace):
    text = f"Follow the manual [{h.CHUNK}] and the appendix [manual-conv-belt#s9-99]."  # a mark that is not a citation
    tn.patch_answer(monkeypatch, h.cite(text=text))
    team = Team(tmp_path, h.erp(low=()))
    result = team.start(h.record())
    state = result.state
    assert trace[:9] == [LI, RAG, REC, PROC, REV, REC, PROC, REV, tg.OVERLAY]
    assert hops(state) == FIRST_PASS + [(REV, REC), (REC, PROC), (PROC, REV), (REV, "human")]
    assert len(state["handoffs"]) == tm.MAX_HANDOFFS and state["revision_count"] == tm.MAX_REVISIONS
    assert [r["verdict"] for r in state["reviews"]] == ["revise", "escalate"]
    assert state["reviews"][1]["reason_codes"] == ["citation_mark_not_listed", "revision_limit_reached"]
    assert state["overlay"]["rules"] == ["m6_reviewer_escalation"] and result.waiting  # a human decides; never passed
    assert team.actions() == ["request_human_review"] and team.rows("m6_drafts") == []
    assert not result.request["draft_hash_required"] and result.request["procurement"] is None
    done = team.decide(result)  # the recommendation can be approved; there is nothing to buy
    assert done.output.outcome.value == "approved_recorded" and done.output.purchase_record is None
    assert done.output.errors == ()


def verdict(kind="revise", role=REC, attempt=1):
    return tm.ReviewVerdict(verdict=kind, reason_codes=("citation_unverified",), revise_role=role, attempt=attempt)


def test_the_edge_enforces_both_bounds_whatever_a_role_says():
    assert tg._within_bounds(verdict(), {"revision_count": 0, "attempt": 1}, 4).verdict is tm.Verdict.REVISE
    assert tg._within_bounds(verdict(role=PROC), {"revision_count": 0, "attempt": 1}, 5).verdict is tm.Verdict.REVISE
    used = tg._within_bounds(verdict(), {"revision_count": 1, "attempt": 1}, 4)
    assert (used.verdict, used.reason_codes[-1], used.revise_role) == (tm.Verdict.ESCALATE, "revision_limit_reached", None)
    for role, handoffs in ((REC, 5), (PROC, 6)):
        late = tg._within_bounds(verdict(role=role), {"revision_count": 0, "attempt": 1}, handoffs)
        assert (late.verdict, late.reason_codes[-1]) == (tm.Verdict.ESCALATE, "handoff_limit_reached")
    for kind in ("pass", "escalate"):
        unchanged = tm.ReviewVerdict(verdict=kind, reason_codes=() if kind == "pass" else ("safety_wording",), attempt=1)
        assert tg._within_bounds(unchanged, {"revision_count": 1, "attempt": 2}, 8) is unchanged
    assert tg.after_review({"reviews": [{"verdict": "revise", "revise_role": REC}]}) == REC
    assert tg.after_review({"reviews": [{"verdict": "revise", "revise_role": PROC}]}) == PROC
    assert tg.after_review({"reviews": [{"verdict": "revise", "revise_role": "human"}]}) == "__end__"
    assert tg.after_review({"reviews": [{"verdict": "pass"}]}) == tg.OVERLAY == tg.after_review(
        {"reviews": [{"verdict": "escalate"}]})


def test_a_reviewer_that_asks_for_a_second_revision_is_overruled_by_the_edge(team, monkeypatch):
    monkeypatch.setattr(tg.SafetyReviewer, "run", lambda self, request: tm.ReviewVerdict(
        verdict="revise", reason_codes=("part_not_assessed",), revise_role=PROC, attempt=1,
        recommendation_hash=request.workflow["recommendation_hash"], draft_hash=request.draft_hash))
    result = team.start(h.record())
    state = result.state
    assert state["team_status"] == "failed" or [r["verdict"] for r in state["reviews"]] == ["revise", "escalate"]
    assert state["revision_count"] <= tm.MAX_REVISIONS and len(state["handoffs"]) <= tm.MAX_HANDOFFS
    assert team.rows("m6_purchase_records") == [] and "log_minor_issue" not in team.actions()


# ---------------------------------------------------------------- 6. the overlay


@pytest.mark.parametrize("route", ["human_approval", "clarify", "refuse", None])
def test_the_overlay_never_changes_any_route_but_auto_log(route):
    lines = {"lines": [{"part_number": h.LOW}]}
    for reviews in ([{"verdict": "pass"}], [{"verdict": "escalate"}]):
        for draft in (None, {"lines": []}, lines):
            assert tg.overlay_rules({"workflow": {"route": route}, "reviews": reviews, "procurement_draft": draft}) == ()


def test_the_overlay_only_ever_adds_caution_to_auto_log():
    rules = lambda reviews, draft: tg.overlay_rules(  # noqa: E731
        {"workflow": {"route": "auto_log"}, "reviews": reviews, "procurement_draft": draft})
    lines = {"lines": [{"part_number": h.LOW}]}
    assert rules([{"verdict": "pass"}], {"lines": []}) == ()
    assert rules([{"verdict": "pass"}], lines) == (tm.OverlayRule.PROCUREMENT_REQUIRES_APPROVAL,)
    assert rules([{"verdict": "escalate"}], {"lines": []}) == (tm.OverlayRule.REVIEWER_ESCALATION,)
    assert rules([{"verdict": "escalate"}], lines) == (tm.OverlayRule.REVIEWER_ESCALATION,
                                                       tm.OverlayRule.PROCUREMENT_REQUIRES_APPROVAL)
    source = Path(tg.__file__).read_text(encoding="utf-8")
    assert source.count("Route.HUMAN_APPROVAL.value, approval_status") == 1  # the one place a route is changed
    assert "Route.AUTO_LOG.value, approval_status" not in source and "NOT_REQUIRED" not in source


def test_an_escalation_with_a_purchase_line_stores_the_draft_as_escalated_and_it_is_never_bought(tmp_path, monkeypatch):
    tn.patch_answer(monkeypatch, h.cite())
    team = Team(tmp_path, h.erp(low=(h.LOW, h.STOCKED_A), orders={h.STOCKED_A: [th.order(h.STOCKED_A)]}))
    waiting = team.start(h.record())
    state, out = waiting.state, waiting.output
    assert out.final_verdict is tm.Verdict.ESCALATE and "possible_duplicate_procurement" in out.review_reason_codes
    assert set(out.overlay_rules) == set(tm.OverlayRule) and out.draft_line_count == 1  # the other part got no line
    assert state["draft_stored"]["verdict"] == "escalated" and hops(state)[-1] == (REV, "human")
    shown = waiting.request["procurement"]
    assert shown["can_confirm"] is False and not waiting.request["draft_hash_required"]
    assert "cannot be confirmed" in shown["text"] and "VPW-PO-00900" in shown["text"]  # the existing order is shown
    with pytest.raises(pa.ProcurementRejected):
        team.deps.procurement.confirm_draft(state["run_id"], state["record_id"], state["workflow"]["recommendation_hash"],
                                            state["draft_hash"], h.ASHA)
    done = team.decide(waiting)  # the human approves the recommendation
    assert done.output.outcome.value == "approved_recorded" and done.output.purchase_record is None
    assert team_errors(done) == [(tg.PURCHASE, "approved_but_not_created", "draft_not_passed")]
    assert team.rows("m6_purchase_records") == [] and team.actions() == ["request_human_review", "approved"]


# ---------------------------------------------------------------- 7. clarify, refuse, no recommendation, failed lookups


def test_an_unknown_asset_is_clarified_after_two_handoffs_and_nothing_else_runs(team, trace):
    result = team.start(h.record(5, "VPW-CONV-BELT-99"))
    out = result.output
    assert trace == [LI, RAG, REC, tg.CLARIFY] and hops(result.state) == FIRST_PASS[:2]
    assert (out.team_status.value, out.route.value, out.outcome.value) == ("completed", "clarify", "clarification_requested")
    assert result.state["procurement_draft"] is None and result.state["reviews"] == [] and team.erp.calls == []
    assert team.rows("actions") == [] and team.rows("m6_drafts") == []


def test_an_m4_refusal_is_passed_on_and_procurement_and_review_are_skipped(tmp_path, monkeypatch, trace):
    tn.patch_answer(monkeypatch, tn.answered(status="refused", text="This cannot be advised.", reason="unsafe_request"))
    team = Team(tmp_path)
    result = team.start(h.record())
    assert trace[-1] == tg.REFUSE and tg.PROCUREMENT not in trace and tg.SAFETY_REVIEWER not in trace
    assert (result.output.route.value, result.output.outcome.value) == ("refuse", "refused")
    assert team.erp.calls == [] and team.rows("actions") == []


def test_a_run_without_a_recommendation_is_escalated_by_the_reviewer_and_can_only_be_rejected(tmp_path, monkeypatch, trace):
    tn.patch_answer(monkeypatch, RuntimeError("the retrieval setup is broken"))
    team = Team(tmp_path)
    waiting = team.start(h.record())
    state = waiting.state
    assert trace[:6] == [LI, RAG, REC, PROC, REV, tg.OVERLAY] and team.erp.calls == []  # nothing to look up
    workflow = state["workflow"]
    assert workflow["recommendation"] == ap.no_recommendation_record()  # M5's own abstention record, set before the review
    assert state["reviews"][-1]["recommendation_hash"] == workflow["recommendation_hash"]
    assert state["procurement_draft"]["lines"] == [] and state["draft_stored"] is None
    assert workflow["route"] == "human_approval" and "uncertain_no_recommendation" in workflow["risk_reasons"]
    assert waiting.waiting and waiting.request["allowed_decisions"] == ["reject"] and waiting.request["procurement"] is None
    with pytest.raises(wa.DecisionRejected):
        team.decide(waiting)
    assert team.decide(waiting, "reject").output.outcome.value == "rejected"


@pytest.mark.parametrize("reply", [th.failure("find_spare_parts"), None, RuntimeError("the MCP server died")])
def test_a_failed_lookup_buys_nothing_and_the_run_goes_to_a_human(tmp_path, monkeypatch, reply):
    tn.patch_answer(monkeypatch, h.cite())
    team = Team(tmp_path, h.erp(**{h.LOW: reply}))
    waiting = team.start(h.record())
    out = waiting.output
    assert out.final_verdict is tm.Verdict.ESCALATE and "procurement_data_unusable" in out.review_reason_codes
    assert out.draft_line_count == 0 and out.overlay_rules == (tm.OverlayRule.REVIEWER_ESCALATION,)
    assert waiting.waiting and team.rows("m6_drafts") == [] and "log_minor_issue" not in team.actions()
    done = team.decide(waiting)
    assert done.output.purchase_record is None and team.rows("m6_purchase_records") == []


# ---------------------------------------------------------------- 8. approved, but not created


def test_a_valid_approval_whose_recheck_fails_is_reported_and_the_m5_approval_stands(team):
    waiting = team.start(h.record())
    team.erp.parts[h.LOW] = th.part(h.LOW, unit_cost_inr=9900)  # the price changed while the run was waiting
    done = team.decide(waiting)
    out = done.output
    assert (out.team_status.value, out.outcome.value, out.approval_status.value) == ("completed", "approved_recorded",
                                                                                    "approved")
    assert out.purchase_record is None and team_errors(done) == [(tg.PURCHASE, "approved_but_not_created",
                                                                 "recheck_not_verified")]
    assert team.rows("m6_purchase_records") == [] and len(team.rows("decisions")) == 1
    assert team.actions() == ["request_human_review", "approved"] and team.deps.actions.integrity_violations() == ()
    (event,) = [e for e in team.rows("m6_events") if e[2] == "purchase_refused"]
    assert event[3] == "recheck_not_verified"
    assert team.rows("m6_rechecks")[0][4:6] == ("not_verified", '["price_mismatch"]')
    assert team.deps.procurement.reconcile().approved_but_not_created == (done.state["run_id"],)
    again = team.resume(done.state["run_id"])  # a finished run is reported as stored; nothing is retried
    assert again.invocations == 0 and again.state == done.state and team.rows("m6_purchase_records") == []


def test_a_part_bought_by_an_earlier_run_is_never_drafted_again(team):
    first = team.decide(team.start(h.record(1)))
    assert first.output.purchase_record is not None
    second = team.start(h.record(2))  # another record, the same part
    out = second.output
    assert out.draft_line_count == 0 and "possible_duplicate_procurement" in out.review_reason_codes
    notes = second.state["procurement_draft"]["notes"]
    assert [(n["kind"], n["part_number"]) for n in notes] == [("possible_duplicate", h.LOW)]
    assert second.waiting and second.state["draft_stored"] is None
    assert team.decide(second).output.purchase_record is None and len(team.rows("m6_purchase_records")) == 1


def test_two_runs_drafted_before_either_purchase_end_with_one_record(team):
    first, second = team.start(h.record(1)), team.start(h.record(2))
    assert first.output.draft_line_count == second.output.draft_line_count == 1  # both drafted the same part
    assert team.decide(first).output.purchase_record is not None
    done = team.decide(second)  # validly approved as well, but the part is already in an M6 record
    assert done.output.purchase_record is None
    assert team_errors(done) == [(tg.PURCHASE, "approved_but_not_created", "duplicate_part")]
    assert len(team.rows("m6_purchase_records")) == 1 == len(team.rows("m6_purchase_lines"))
    assert len(team.rows("decisions")) == 2


# ---------------------------------------------------------------- 9. a checkpoint is not proof


def test_a_checkpoint_claiming_an_approval_or_a_purchase_the_database_does_not_hold_is_refused(team, tmp_path):
    waiting = team.start(h.record())
    done = team.decide(waiting)
    forged = Team(tmp_path / "forged")
    shutil.copytree(team.checkpoints / trn.TEAM_CHECKPOINT_DIR, forged.checkpoints / trn.TEAM_CHECKPOINT_DIR)
    for call in (lambda: forged.resume(done.state["run_id"]),
                 lambda: trn.load_team_run(done.state["run_id"], forged.deps, forged.checkpoints),
                 lambda: forged.decide(waiting, draft_hash=done.state["draft_hash"])):
        with pytest.raises(cp.CheckpointInconsistent):
            call()
    assert forged.rows("decisions") == [] and forged.rows("m6_purchase_records") == []


def test_a_checkpoint_claiming_a_stored_draft_the_database_does_not_hold_is_refused(team, tmp_path):
    waiting = team.start(h.record())
    forged = Team(tmp_path / "forged")
    shutil.copytree(team.checkpoints / trn.TEAM_CHECKPOINT_DIR, forged.checkpoints / trn.TEAM_CHECKPOINT_DIR)
    forged.deps.procurement.initialize()
    with pytest.raises(cp.CheckpointInconsistent, match="stored draft"):
        forged.resume(waiting.state["run_id"])
    with pytest.raises(cp.CheckpointInconsistent):
        forged.decide(waiting, draft_hash=waiting.state["draft_hash"])
    assert forged.rows("decisions") == [] == forged.rows("m6_confirmations")


def test_a_damaged_or_foreign_checkpoint_file_is_refused_not_replaced(team):
    waiting = team.start(h.record())
    path = team.checkpoints / trn.TEAM_CHECKPOINT_DIR / cp.CHECKPOINT_DB_FILE
    assert path.is_file() and not (team.checkpoints / cp.CHECKPOINT_DB_FILE).exists()  # its own folder, not M5's file
    original = path.read_bytes()
    path.write_bytes(b"this is not a database")
    with pytest.raises(cp.CheckpointUnavailable):
        team.resume(waiting.state["run_id"])
    assert path.read_bytes() == b"this is not a database"
    path.write_bytes(original)
    assert team.resume(waiting.state["run_id"]).waiting


# ---------------------------------------------------------------- 10. M5 and M6 on one record


def test_a_run_approved_through_m5_alone_completes_without_a_purchase_record(team):
    waiting = team.start(h.record(7, h.A_TAG))
    state = waiting.state
    m5_deps = m5graph.GraphDeps(nodes=team.deps.nodes, actions=team.deps.actions, lock_dir=team.deps.lock_dir)
    m5_run = cp.start_run(h.record(7, h.A_TAG), m5_deps, team.checkpoints)  # the same record through the M5 workflow
    assert m5_run.waiting and team.actions() == ["request_human_review"]  # one review request, not two
    cp.decide_run(state["run_id"], m5_deps, team.checkpoints, decision="approve", record_id=state["record_id"],
                  recommendation_hash=state["workflow"]["recommendation_hash"], approver=h.ASHA)
    with pytest.raises(pa.ProcurementRejected):  # the draft can no longer be confirmed: the decision exists
        team.deps.procurement.confirm_draft(state["run_id"], state["record_id"],
                                            state["workflow"]["recommendation_hash"], state["draft_hash"], h.ASHA)
    done = team.resume(state["run_id"])  # the M6 run applies the stored decision; M5's approval covers the recommendation
    assert done.output.outcome.value == "approved_recorded" and done.output.purchase_record is None
    assert team_errors(done) == [(tg.PURCHASE, "approved_but_not_created", "confirmation_missing")]
    assert team.rows("m6_purchase_records") == [] and team.actions() == ["request_human_review", "approved"]
    assert len(team.rows("decisions")) == 1


# ---------------------------------------------------------------- 11. failures are reported, never hidden


def test_a_role_that_raises_ends_the_run_as_failed_with_the_error_recorded(team, monkeypatch):
    monkeypatch.setattr(tg.ProcurementRole, "run", lambda self, request: (_ for _ in ()).throw(ValueError("boom")))
    result = team.start(h.record())
    assert result.output.team_status.value == "failed" and not result.waiting
    assert team_errors(result) == [(PROC, "node_exception", "ValueError")]
    assert team.rows("actions") == [] and team.rows("m6_drafts") == []


def test_a_draft_that_cannot_be_stored_fails_the_run_before_any_review_request(team, monkeypatch):
    monkeypatch.setattr(pa.ProcurementStore, "store_draft",
                        lambda self, state: (_ for _ in ()).throw(wa.StoreUnavailable("disk full")))
    result = team.start(h.record())
    assert result.output.team_status.value == "failed" and team_errors(result)[0][:2] == (tg.STORE_DRAFT, "store_unavailable")
    assert team.rows("actions") == []  # no review request without the stored draft


def test_a_store_failure_at_purchase_time_is_reported_as_approved_but_not_created(team, monkeypatch):
    waiting = team.start(h.record())
    monkeypatch.setattr(pa.ProcurementStore, "ensure_purchase_record",
                        lambda self, run_id: (_ for _ in ()).throw(wa.StoreUnavailable("disk full")))
    done = team.decide(waiting)
    assert done.output.team_status.value == "completed" and done.output.purchase_record is None
    assert team_errors(done) == [(tg.PURCHASE, "approved_but_not_created", "store_unavailable")]
    assert len(team.rows("decisions")) == 1


def test_an_unusable_record_starts_nothing(team):
    with pytest.raises(tm.TeamStateError):
        team.start({"raw_text": "no record id"})
    assert not (team.checkpoints / trn.TEAM_CHECKPOINT_DIR).exists() or team.rows("actions") == []


# ---------------------------------------------------------------- 12. boundaries of the two modules (source)


def imports_of(module):
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
    return names


def test_the_team_graph_does_not_use_the_compiled_m5_graph_or_any_database_itself():
    graph_source = Path(tg.__file__).read_text(encoding="utf-8")
    runner_source = Path(trn.__file__).read_text(encoding="utf-8")
    for word in ("build_graph(", "run_record(", "start_run(", "decide_run(", "resume_run("):
        assert word not in graph_source and word not in runner_source, word
    for source in (graph_source, runner_source):
        for word in ("INSERT", "UPDATE ", "DELETE", "sqlite3.connect", "subprocess", "socket", "capstone.mcp", "os.environ",
                     ".env"):
            assert word not in source, word
    assert "record_decision(" not in graph_source and runner_source.count("record_decision(") == 1
    assert "confirm_draft(" not in graph_source and runner_source.count(".confirm_draft(") == 1
    assert graph_source.count(".ensure_purchase_record(") == 1 and "ensure_purchase_record(" not in runner_source
    assert graph_source.count("m5.auto_log_node(") == 1 and graph_source.count(".log_minor_issue(") == 0
    assert not any(name.startswith("capstone.mcp") for name in imports_of(tg) | imports_of(trn))


def test_building_the_graph_does_nothing_and_its_nodes_are_the_designed_ones(tmp_path):
    lookups = h.erp()
    deps = h.team_deps(tmp_path, lookups)
    graph = tg.build_team_graph(deps)
    assert set(graph.get_graph().nodes) - {"__start__", "__end__"} == set(tg.NODE_NAMES) and len(tg.NODE_NAMES) == 15
    assert lookups.calls == [] and not (tmp_path / "outputs").exists() and not (tmp_path / "checkpoints").exists()
    with pytest.raises(TypeError):
        tg.build_team_graph(object())
    with pytest.raises(TypeError):
        tg.TeamDeps(nodes=deps.nodes, actions=deps.actions, procurement=h.team_deps(tmp_path / "x", lookups).procurement,
                    corpus=deps.corpus, lookups=lookups, lock_dir=tmp_path)


def test_a_ninth_handoff_and_a_second_revision_cannot_be_recorded(tmp_path, monkeypatch):
    from capstone.agents import team_roles as tr

    text = f"Follow the manual [{h.CHUNK}] and the appendix [manual-conv-belt#s9-99]."
    tn.patch_answer(monkeypatch, h.cite(text=text))
    state = Team(tmp_path, h.erp(low=())).start(h.record()).state
    assert len(state["handoffs"]) == tm.MAX_HANDOFFS == 8 and state["revision_count"] == 1
    for target in ("human", REC, PROC):
        with pytest.raises(tm.TeamStateError):
            tr.record_handoff(state, REV, target, ["citation_unverified"])
    ninth = {**state["handoffs"][-1], "seq": 9}
    with pytest.raises(tm.TeamStateError):
        tm.validate_team_state({**state, "handoffs": [*state["handoffs"], ninth]})
    with pytest.raises(tm.TeamStateError):  # a checkpoint edited to grant another round is not a valid team state
        tm.validate_team_state({**state, "revision_count": 2})


def test_the_decision_is_never_dated_before_the_confirmation_however_slow_the_command_is(tmp_path, monkeypatch):
    """Found by the P7 full regression: the decision time was read before the confirmation was written, so a second
    boundary between the two dated the confirmation after the decision and the store refused the purchase. Here every
    reading of the clock is one second later than the one before."""
    from datetime import UTC, datetime, timedelta

    class Ticking:
        def __init__(self):
            self.now = datetime(2026, 11, 25, 8, 0, tzinfo=UTC)

        def __call__(self):
            self.now += timedelta(seconds=1)
            return self.now

    tn.patch_answer(monkeypatch, h.cite())
    team = Team(tmp_path)
    team.deps = h.team_deps(tmp_path, team.erp, clock=Ticking())
    done = team.decide(team.start(h.record()))
    assert done.output.errors == () and done.output.purchase_record is not None
    ((*_, confirmed_at),), ((*_, decided_at),) = team.rows("m6_confirmations"), team.rows("decisions")
    assert confirmed_at < decided_at  # confirmation first, then the decision
