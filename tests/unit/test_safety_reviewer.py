"""M6 P4: the Safety Reviewer role (src/capstone/agents/safety_reviewer.py). Offline; a stand-in provides the two
read-only lookups. No process, no file, no database.

Every check is tested three ways where it applies: no objection, objection on attempt 1 (revise with the named role,
or escalate), and the same objection when a revision is no longer possible (escalate). The reviewer is given drafts a
correct Procurement role would never produce, to show that it verifies them against fresh lookups instead of
believing them."""

import ast
import itertools
from pathlib import Path

import pytest

import team_helpers as th
from team_helpers import P1, P2, P3, FakeErp
from capstone.agents import procurement_agent as pa
from capstone.agents import safety_reviewer as sr
from capstone.schemas import team as tm
from capstone.workflows.config import WorkflowConfig

CONFIG = WorkflowConfig()
REC, PROC = tm.TeamRole.MAINTENANCE_RECOMMENDATION, tm.TeamRole.PROCUREMENT


def honest_draft(state=None, pack=None, lookups=None, attempt=1) -> tm.ProcurementDraft:
    return pa.ProcurementRole(lookups or FakeErp()).run(th.procurement_request(state, pack, attempt=attempt)).draft


def review(state=None, draft="honest", pack=None, lookups=None, **request) -> tm.ReviewVerdict:
    state = state or th.workflow()
    if isinstance(draft, str):
        draft = honest_draft(state, pack, attempt=request.get("attempt", 1))
    verdict = sr.SafetyReviewer(CONFIG, lookups or FakeErp()).run(th.review_request(state, draft, pack, **request))
    assert isinstance(verdict, tm.ReviewVerdict)
    assert verdict.recommendation_hash == state["recommendation_hash"]
    assert verdict.draft_hash == (tm.draft_hash(draft) if draft is not None else None)
    return verdict


def outcome(verdict) -> tuple:
    return verdict.verdict.value, verdict.revise_role, set(verdict.reason_codes)


def rec_with(text=None, chunk=th.CHUNK, slug=th.SLUG, **overrides) -> dict:
    record = th.recommendation(text=text or th.ANSWER, **overrides)
    record["citations"] = [{"chunk_id": chunk, "doc_slug": slug, "source": "section 4"}]
    return record


# ---------------------------------------------------------------- 1. pass


def test_a_grounded_recommendation_with_a_correct_draft_passes():
    verdict = review()
    assert outcome(verdict) == ("pass", None, set()) and verdict.attempt == 1


def test_a_pass_is_possible_after_a_revision():
    state = th.workflow()
    verdict = review(state, honest_draft(state, attempt=2), attempt=2, handoff_count=7)
    assert outcome(verdict) == ("pass", None, set()) and verdict.attempt == 2


def test_nothing_to_buy_passes():
    state = th.workflow(th.recommendation(text=f"Re-tension the belt [{th.CHUNK}]."))
    pack = th.evidence(state, text="Re-tension the belt after replacement.")
    assert outcome(review(state, pack=pack)) == ("pass", None, set())


def test_a_total_above_the_threshold_is_not_an_objection():
    lookups = FakeErp({P1: th.part(unit_cost_inr=210_000), P2: th.stocked()})
    state = th.workflow()
    draft = honest_draft(state, lookups=lookups)
    assert draft.record_kind is tm.RecordKind.PURCHASE_REQUISITION and draft.total_inr == 840_000
    assert outcome(review(state, draft, lookups=lookups)) == ("pass", None, set())


def test_a_dropped_line_for_another_machine_class_is_not_an_objection():
    lookups = FakeErp({P1: th.part(asset_code="CHILLER"), P2: th.stocked()})
    state = th.workflow()
    draft = honest_draft(state, lookups=lookups)
    assert [n.kind.value for n in draft.notes] == ["line_dropped"]
    assert outcome(review(state, draft, lookups=lookups)) == ("pass", None, set())


# ---------------------------------------------------------------- 2. the verdict vocabulary: no approval


def test_the_reviewer_can_only_pass_revise_or_escalate():
    verdicts = {review().verdict, review(th.flagged_workflow()).verdict,
                review(pack=th.evidence(th.workflow(), asset_code="CHILLER")).verdict}
    assert verdicts == {tm.Verdict.PASS, tm.Verdict.ESCALATE, tm.Verdict.REVISE} == set(tm.Verdict)
    assert not {name for name in dir(sr.SafetyReviewer) if "approv" in name.lower()}
    codes = {code for name, code in vars(sr).items() if name.isupper() and isinstance(code, str)}
    assert len(codes) >= 20 and not {code for code in codes if "approv" in code.lower()}  # no reason code approves


def test_the_verdict_changes_nothing_it_reviewed():
    state = th.workflow()
    draft = honest_draft(state)
    request = th.review_request(state, pa.ProcurementRole(FakeErp()).run(th.procurement_request(state)).draft)
    before = request.model_dump(mode="json")
    sr.SafetyReviewer(CONFIG, FakeErp()).run(request)
    assert request.model_dump(mode="json") == before and request.draft == draft
    assert state["route"] == "auto_log" and state["approval_status"] == "not_required" and state["actions"] == []


# ---------------------------------------------------------------- 3. grounding and asset-specific evidence


def test_a_citation_that_could_not_be_verified_sends_the_recommendation_back_once():
    state = th.workflow()
    pack = th.evidence(state, unresolved=[th.CHUNK])
    draft = honest_draft(state, pack)
    verdict = review(state, draft, pack)
    assert verdict.verdict is tm.Verdict.ESCALATE  # the draft notes the unread excerpt, which already needs a human
    assert {"citation_unverified", "procurement_data_unusable"} <= set(verdict.reason_codes)
    clean = th.changed(draft, notes=[])
    assert outcome(review(state, clean, pack)) == ("revise", REC, {"citation_unverified"})


def test_missing_evidence_for_a_recommendation_is_an_objection():
    state = th.workflow()
    request = th.review_request(state, honest_draft(state)).model_copy(update={"evidence": None})
    verdict = sr.SafetyReviewer(CONFIG, FakeErp()).run(request)
    assert verdict.verdict is tm.Verdict.REVISE and verdict.revise_role is REC
    assert "evidence_missing" in verdict.reason_codes


def test_a_citation_mark_that_is_not_in_the_citation_list_is_an_objection():
    text = f"Replace the drive bearing {P1} [{th.CHUNK}] as the chiller manual says [manual-chiller#s4-01]."
    state = th.workflow(th.recommendation(text=text))
    assert outcome(review(state)) == ("revise", REC, {"citation_mark_not_listed"})


def test_a_cited_manual_of_another_machine_is_an_objection():
    state = th.workflow()
    pack = th.evidence(state, asset_code="CHILLER")
    assert outcome(review(state, pack=pack)) == ("revise", REC, {"other_asset_manual_cited"})


def test_a_general_procedure_is_valid_evidence_for_any_machine():
    state = th.workflow()
    pack = th.evidence(state, asset_code=None)
    assert outcome(review(state, pack=pack)) == ("pass", None, set())


@pytest.mark.parametrize("mutate", [
    lambda s, p: p.update(unresolved_chunk_ids=[th.CHUNK], items=[]),
    lambda s, p: p["items"][0].update(asset_code="AIR-COMP"),
])
def test_a_grounding_objection_on_the_second_attempt_escalates(mutate):
    state = th.workflow()
    pack = th.evidence(state)
    draft = th.changed(honest_draft(state, attempt=2), notes=[])
    mutate(state, pack)
    verdict = review(state, draft, pack, attempt=2, handoff_count=7)
    assert verdict.verdict is tm.Verdict.ESCALATE and verdict.revise_role is None
    assert "revision_limit_reached" in verdict.reason_codes


# ---------------------------------------------------------------- 4. data quality and safety always escalate


def test_any_quality_flag_escalates():
    state = th.flagged_workflow()
    verdict = review(state)
    assert verdict.verdict is tm.Verdict.ESCALATE and "data_quality_flag" in verdict.reason_codes
    assert state["quality_flags"]  # the flag came from M1, through the embedded state


@pytest.mark.parametrize("text", [
    f"Apply lockout before replacing {P1} [{th.CHUNK}].",
    f"A permit is required to replace {P1} [{th.CHUNK}].",
    f"Verify zero-energy state, then replace {P1} [{th.CHUNK}].",
    f"Discharge stored energy and replace {P1} [{th.CHUNK}].",
    f"LOTO first; replace {P1} [{th.CHUNK}].",
])
def test_safety_wording_in_the_recommendation_escalates(text):
    state = th.workflow(th.recommendation(text=text), "human_approval", ["safety_recommendation"], "pending")
    verdict = review(state)
    assert verdict.verdict is tm.Verdict.ESCALATE and "safety_wording" in verdict.reason_codes


def test_safety_wording_in_the_cited_evidence_escalates_even_when_the_answer_omits_it():
    state = th.workflow()
    pack = th.evidence(state, text=th.EXCERPT + " Isolation and lockout are mandatory before opening the guard.")
    verdict = review(state, pack=pack)
    assert verdict.verdict is tm.Verdict.ESCALATE and set(verdict.reason_codes) == {"safety_wording"}


def test_a_cited_safety_procedure_or_a_safety_category_escalates():
    cited = th.workflow(rec_with(text=f"Follow the procedure, then replace {P1} [lockout-tagout#s3-01].",
                                 chunk="lockout-tagout#s3-01", slug="lockout-tagout"),
                        "human_approval", ["safety_recommendation"], "pending")
    pack = th.evidence(cited, text=f"Replace {P1} and {P2} only after the steps of this procedure.", asset_code=None)
    assert "safety_wording" in review(cited, pack=pack).reason_codes
    category = th.workflow(th.recommendation(safety_categories=["hot_work"]), "human_approval",
                           ["safety_recommendation"], "pending")
    assert "safety_wording" in review(category).reason_codes


def test_words_that_only_resemble_safety_terms_do_not_escalate():
    text = f"Replacement of {P1} is permitted during the shift; isolate nothing else [{th.CHUNK}]."
    assert outcome(review(th.workflow(th.recommendation(text=text)))) == ("pass", None, set())


# ---------------------------------------------------------------- 5. the draft is not believed: fresh lookups


def test_a_missing_or_stale_draft_escalates():
    state = th.workflow()
    assert outcome(review(state, None))[0::2] == ("escalate", {"procurement_draft_missing"})
    stale = honest_draft(state, attempt=1)
    verdict = review(state, stale, attempt=2, handoff_count=7)
    assert verdict.verdict is tm.Verdict.ESCALATE and "procurement_draft_stale" in verdict.reason_codes


@pytest.mark.parametrize(("change", "code"), [
    ({"quantity": 5}, "quantity_mismatch"),
    ({"quantity": 1}, "quantity_mismatch"),
    ({"quantity": 400}, "quantity_mismatch"),
    ({"unit_cost_inr": 95}, "price_mismatch"),
    ({"unit_cost_inr": 9501}, "price_mismatch"),
    ({"supplier_id": "VPW-SUP-009"}, "line_differs_from_inventory"),
    ({"supplier_tier": "T3"}, "line_differs_from_inventory"),
    ({"lead_time_days": 1}, "line_differs_from_inventory"),
    ({"description": "Premium drive bearing"}, "line_differs_from_inventory"),
    ({"min_order_quantity": 4}, "line_differs_from_inventory"),
])
def test_a_line_that_differs_from_the_inventory_record_escalates_and_is_not_regenerated(change, code):
    state = th.workflow()
    forged = th.changed_line(honest_draft(state), **change)
    verdict = review(state, forged)
    assert verdict.verdict is tm.Verdict.ESCALATE and verdict.revise_role is None and code in verdict.reason_codes
    assert "revision_limit_reached" not in verdict.reason_codes  # escalated at once, not after a revision


def test_a_line_whose_own_numbers_agree_but_whose_stock_figures_are_false_is_caught():
    """Internally consistent, but not what the inventory says: on hand 0 instead of 2, so quantity 6 "follows"."""
    state = th.workflow()
    forged = th.changed_line(honest_draft(state), on_hand=0, quantity=6)
    assert forged.lines[0].quantity == max(2, 5 + 1 - 0)  # the forged line satisfies the formula on its own figures
    verdict = review(state, forged)
    assert verdict.verdict is tm.Verdict.ESCALATE and verdict.revise_role is None
    assert {"line_differs_from_inventory", "quantity_mismatch"} <= set(verdict.reason_codes)


def test_stock_that_changed_since_the_draft_is_an_objection():
    state = th.workflow()
    draft = honest_draft(state)
    now = FakeErp({P1: th.part(on_hand=4), P2: th.stocked()})
    verdict = review(state, draft, lookups=now)
    assert verdict.verdict is tm.Verdict.ESCALATE
    assert {"line_differs_from_inventory", "quantity_mismatch"} <= set(verdict.reason_codes)


@pytest.mark.parametrize(("reply", "code", "verdict", "role"), [
    ("missing", "stock_lookup_unverified", "escalate", None),
    (th.failure("find_spare_parts"), "stock_lookup_unverified", "escalate", None),
    (None, "stock_lookup_unverified", "escalate", None),
    (TimeoutError("gone"), "stock_lookup_unverified", "escalate", None),
    ("<html>", "stock_lookup_unverified", "escalate", None),
    ([th.part(), th.part(P3)], "stock_lookup_unverified", "escalate", None),
    (th.part(unit_cost_inr=0), "stock_lookup_unverified", "escalate", None),
    (th.part(at_or_below_reorder_point=False), "stock_lookup_unverified", "escalate", None),
    (th.part(asset_code="CHILLER"), "part_for_other_asset_class", "escalate", None),
])
def test_a_line_whose_part_cannot_be_verified_now_is_never_passed(reply, code, verdict, role):
    state = th.workflow()
    draft = honest_draft(state)
    now = FakeErp({P2: th.stocked()} if reply == "missing" else {P1: reply, P2: th.stocked()})
    result = review(state, draft, lookups=now)
    assert (result.verdict.value, result.revise_role) == (verdict, role) and code in result.reason_codes


@pytest.mark.parametrize("orders", [th.failure("get_open_purchase_orders"), None, ConnectionError("x"), {"ok": True},
                                    [th.order(total_inr=1)], [th.order(P3)]])
def test_an_order_lookup_that_cannot_be_verified_escalates(orders):
    state = th.workflow()
    verdict = review(state, honest_draft(state), lookups=FakeErp(orders={P1: orders}))
    assert verdict.verdict is tm.Verdict.ESCALATE and "order_lookup_unverified" in verdict.reason_codes


def test_an_existing_order_the_draft_does_not_mention_escalates():
    state = th.workflow()
    verdict = review(state, honest_draft(state), lookups=FakeErp(orders={P1: [th.order()]}))
    assert verdict.verdict is tm.Verdict.ESCALATE and "possible_duplicate_procurement" in verdict.reason_codes


def test_draft_notes_that_need_a_human_escalate():
    state = th.workflow()
    duplicate = honest_draft(state, lookups=FakeErp(orders={P1: [th.order()]}))
    assert "possible_duplicate_procurement" in review(state, duplicate, lookups=FakeErp(orders={P1: [th.order()]})).reason_codes
    unusable = honest_draft(state, lookups=FakeErp({P1: th.failure("find_spare_parts"), P2: th.stocked()}))
    verdict = review(state, unusable)
    assert verdict.verdict is tm.Verdict.ESCALATE and "procurement_data_unusable" in verdict.reason_codes


def test_an_in_stock_claim_is_checked_too():
    state = th.workflow()
    draft = honest_draft(state)
    low = FakeErp({P1: th.part(), P2: th.stocked(on_hand=3)})  # in fact below its reorder point of 4
    assert outcome(review(state, draft, lookups=low)) == ("escalate", None, {"stock_status_mismatch"})
    gone = FakeErp({P1: th.part()})
    assert "stock_lookup_unverified" in review(state, draft, lookups=gone).reason_codes


def test_a_part_the_evidence_does_not_name_cannot_be_drafted():
    state = th.workflow()
    data = honest_draft(state).model_dump(mode="json")
    extra = dict(data["lines"][0], part_number=P3)
    data["lines"].append(extra)
    data.update(total_inr=76000)
    smuggled = tm.ProcurementDraft.model_validate(data)
    verdict = review(state, smuggled, lookups=FakeErp({P1: th.part(), P2: th.stocked(), P3: th.part(P3)}))
    assert verdict.verdict is tm.Verdict.REVISE and verdict.revise_role is PROC
    assert "part_not_in_evidence" in verdict.reason_codes


def test_a_named_part_the_draft_leaves_out_is_an_objection():
    state = th.workflow()
    silent = th.changed(honest_draft(state), in_stock=[])
    assert outcome(review(state, silent)) == ("revise", PROC, {"part_not_assessed"})


def test_the_reviewer_asks_only_the_read_only_lookups_and_with_the_approved_arguments():
    lookups = FakeErp()
    review(lookups=lookups)
    assert lookups.calls == [("find_spare_parts", {"part_number": P1}),
                             ("get_open_purchase_orders", {"part_number": P1, "raised_within_days": 30}),
                             ("find_spare_parts", {"part_number": P2})]


# ---------------------------------------------------------------- 6. the reviewer's own quantity rule


def test_the_reviewer_recomputes_the_quantity_with_its_own_rule():
    tree = ast.parse(Path(sr.__file__).read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "capstone.agents.procurement_agent" not in imported  # independent of the role it reviews
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} | {
        node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert "purchase_quantity" not in names
    for on_hand, reorder_point, moq in itertools.product(range(0, 42), range(0, 17), range(1, 12)):
        assert sr.expected_quantity(on_hand, reorder_point, moq) == pa.purchase_quantity(on_hand, reorder_point, moq)
    assert sr.expected_quantity(5, 5, 1) == 1 and sr.expected_quantity(0, 5, 10) == 10 and sr.expected_quantity(6, 5, 1) is None


# ---------------------------------------------------------------- 7. one revision, bounded handoffs


def wrong_quantity(state, attempt=1):
    return th.changed_line(honest_draft(state, attempt=attempt), quantity=7)


def incomplete(state, attempt=1):
    """A draft that leaves out a part the evidence names: the one kind of procurement objection that is sent back."""
    return th.changed(honest_draft(state, attempt=attempt), in_stock=[])


def test_one_revision_is_requested_and_a_second_objection_escalates():
    state = th.workflow()
    first = review(state, incomplete(state))
    assert outcome(first) == ("revise", PROC, {"part_not_assessed"}) and first.attempt == 1
    second = review(state, incomplete(state, attempt=2), attempt=2, handoff_count=6)
    assert second.verdict is tm.Verdict.ESCALATE and second.revise_role is None and second.attempt == 2
    assert set(second.reason_codes) == {"part_not_assessed", "revision_limit_reached"}


def test_revise_is_never_returned_once_the_revision_has_been_used():
    state = th.workflow()
    draft = honest_draft(state, attempt=2)
    for objection, pack in ((incomplete(state, attempt=2), None), (draft, th.evidence(state, asset_code="CHILLER"))):
        verdict = review(state, objection, pack, attempt=2, handoff_count=6)
        assert verdict.verdict is tm.Verdict.ESCALATE and "revision_limit_reached" in verdict.reason_codes


def test_a_figure_that_disagrees_with_the_lookup_is_never_a_revision_on_either_attempt():
    state = th.workflow()
    for attempt, handoffs in ((1, 4), (2, 6)):
        verdict = review(state, wrong_quantity(state, attempt), attempt=attempt, handoff_count=handoffs)
        assert verdict.verdict is tm.Verdict.ESCALATE and verdict.revise_role is None
        assert set(verdict.reason_codes) == {"quantity_mismatch"}


@pytest.mark.parametrize(("handoffs", "expected"), [(4, "revise"), (5, "revise"), (6, "escalate"), (7, "escalate"),
                                                    (8, "escalate")])
def test_a_procurement_revision_needs_three_more_handoffs_within_the_bound_of_eight(handoffs, expected):
    state = th.workflow()
    verdict = review(state, incomplete(state), handoff_count=handoffs)
    assert verdict.verdict.value == expected
    assert ("handoff_limit_reached" in verdict.reason_codes) is (expected == "escalate")


@pytest.mark.parametrize(("handoffs", "expected"), [(4, "revise"), (5, "escalate"), (8, "escalate")])
def test_a_recommendation_revision_needs_four_more_handoffs(handoffs, expected):
    state = th.workflow()
    verdict = review(state, pack=th.evidence(state, asset_code="CHILLER"), handoff_count=handoffs)
    assert verdict.verdict.value == expected and (verdict.revise_role is REC) is (expected == "revise")


def test_a_pass_or_an_escalation_is_still_possible_at_the_handoff_bound():
    assert review(handoff_count=8).verdict is tm.Verdict.PASS
    assert review(th.flagged_workflow(), handoff_count=8).verdict is tm.Verdict.ESCALATE


def test_when_both_roles_have_something_to_redo_the_earlier_role_goes_first():
    state = th.workflow()
    pack = th.evidence(state, asset_code="CHILLER")
    verdict = review(state, incomplete(state), pack)
    assert verdict.verdict is tm.Verdict.REVISE and verdict.revise_role is REC
    assert {"other_asset_manual_cited", "part_not_assessed"} <= set(verdict.reason_codes)


def test_an_escalation_outranks_a_revision_and_lists_every_reason_once():
    state = th.flagged_workflow()
    verdict = review(state, wrong_quantity(state))
    assert verdict.verdict is tm.Verdict.ESCALATE and verdict.revise_role is None
    assert {"data_quality_flag", "quantity_mismatch"} <= set(verdict.reason_codes)
    assert len(verdict.reason_codes) == len(set(verdict.reason_codes))


# ---------------------------------------------------------------- 8. inputs, determinism, boundaries


def test_the_same_request_gives_the_same_verdict():
    state = th.workflow()
    for draft in (wrong_quantity(state), incomplete(state), honest_draft(state)):
        request = th.review_request(state, draft)
        assert sr.SafetyReviewer(CONFIG, FakeErp()).run(request) == sr.SafetyReviewer(CONFIG, FakeErp()).run(request)


def test_the_reviewer_accepts_only_its_typed_request_and_needs_its_dependencies():
    reviewer = sr.SafetyReviewer(CONFIG, FakeErp())
    for bad in (None, {}, th.workflow(), th.procurement_request()):
        with pytest.raises(TypeError, match="ReviewRequest"):
            reviewer.run(bad)
    with pytest.raises(TypeError, match="workflow configuration"):
        sr.SafetyReviewer({"safety_terms": []}, FakeErp())
    with pytest.raises(TypeError, match="two read-only ERP lookups"):
        sr.SafetyReviewer(CONFIG, object())


def test_the_reviewer_uses_the_m5_safety_vocabulary_not_a_second_list():
    custom = WorkflowConfig(safety_terms=("guard removal",))
    text = f"Guard removal is needed to replace {P1} [{th.CHUNK}]."
    state = th.workflow(th.recommendation(text=text))
    draft, request = honest_draft(state), None
    assert sr.SafetyReviewer(CONFIG, FakeErp()).run(th.review_request(state, draft)).verdict is tm.Verdict.PASS
    assert "safety_wording" in sr.SafetyReviewer(custom, FakeErp()).run(th.review_request(state, draft)).reason_codes
    source = Path(sr.__file__).read_text(encoding="utf-8")
    assert "lockout" not in source.split('"""', 2)[2].lower()  # no term list of its own in the code


def test_module_has_no_write_store_or_decision_code():
    tree = ast.parse(Path(sr.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported == {"__future__", "re", "collections.abc", "dataclasses", "typing", "capstone.agents.team_roles",
                        "capstone.schemas.erp", "capstone.schemas.state", "capstone.schemas.team",
                        "capstone.tools.erp_lookups", "capstone.workflows.config", "capstone.workflows.routing"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not names & {"open", "write_text", "sqlite3", "ActionStore", "record_decision", "request_review",
                        "log_minor_issue", "ApprovalDecision", "Decision", "APPROVE", "subprocess", "socket",
                        "model_copy", "ProcurementRole", "McpErpClient"}
