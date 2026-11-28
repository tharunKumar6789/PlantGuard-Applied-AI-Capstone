"""M6 P2: typed team contracts (src/capstone/schemas/team.py). Offline; no model, no I/O, no role is run.

Covers: vocabulary and bounds, policy thresholds, the handoff record and every transition, evidence, the procurement
draft and its hash, the reviewer's verdict, each role's request and result, the valid team state at every stage of a
run, every cross-field rule, the embedded unmodified M5 state (including the overlay shape), JSON round trips and the
run input and output."""

import ast
import copy
import hashlib
import itertools
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import test_workflow_state as m5
from capstone.schemas import state as st
from capstone.schemas import team as tm

TAG, CLASS = "VPW-CONV-BELT-01", "CONV-BELT"
PART, OTHER_PART = "VPW-P-00008", "VPW-P-00009"
LI, RAG, REC, PROC, REV = "log_intake", "manual_rag", "maintenance_recommendation", "procurement", "safety_reviewer"
FIRST_PASS = [(LI, RAG), (RAG, REC), (REC, PROC), (PROC, REV)]
PURPOSE = {(LI, RAG): "evidence", (RAG, REC): "recommendation", (REC, PROC): "procurement_check",
           (PROC, REV): "review", (REV, REC): "revision", (REV, PROC): "revision", (REV, "human"): "escalation"}


# ---------------------------------------------------------------- builders


def auto_routed() -> dict:
    return m5.routed("auto_log", ["minor_c_asset"], "not_required")


def human_routed(*extra) -> dict:
    return m5.routed("human_approval", ["minor_c_asset", *extra], "pending")


def chain(*pairs) -> list[dict]:
    """Handoff records for (from, to) pairs: seq, purpose and attempt filled in as the design defines them."""
    records, attempt = [], 1
    for seq, pair in enumerate(pairs, start=1):
        purpose = PURPOSE[pair]
        records.append({"seq": seq, "from_role": pair[0], "to_role": pair[1], "purpose": purpose,
                        "reason_codes": ["quantity_mismatch"] if purpose in ("revision", "escalation") else [],
                        "attempt": attempt})
        if purpose == "revision":
            attempt = 2
    return records


def evidence(workflow, unresolved=()) -> dict:
    cited = (workflow.get("recommendation") or {}).get("citations", [])
    return {"items": [{"chunk_id": c["chunk_id"], "doc_slug": c["doc_slug"], "asset_code": CLASS,
                       "text": f"Replace the drive bearing {PART} when tracking drifts."}
                      for c in cited if c["chunk_id"] not in unresolved],
            "unresolved_chunk_ids": list(unresolved)}


def line(**overrides) -> dict:
    record = {"part_number": PART, "description": "Drive bearing", "quantity": 4, "unit_cost_inr": 9500,
              "line_total_inr": 38000, "supplier_id": "VPW-SUP-003", "supplier_tier": "T1", "lead_time_days": 10,
              "on_hand": 2, "reorder_point": 5, "min_order_quantity": 2}
    record.update(overrides)
    return record


def priced(total, part_number=PART) -> dict:
    return line(part_number=part_number, quantity=1, unit_cost_inr=total, line_total_inr=total)


def order(**overrides) -> dict:
    row = {"po_id": "VPW-PO-00000", "part_number": PART, "supplier_id": "VPW-SUP-003", "quantity": 10,
           "unit_cost_inr": 9500, "total_inr": 95000, "raised_on": "2026-07-20", "expected_delivery_on": "2026-07-25",
           "received_on": None, "status": "in_transit", "raised_by": "auto_reorder", "approval_tier": "auto",
           "approved_by": "system"}
    row.update(overrides)
    return row


def note(kind="possible_duplicate", **overrides) -> dict:
    record = {"kind": kind, "code": "open_order_exists", "part_number": PART, "detail": None,
              "existing_orders": [order()] if kind == "possible_duplicate" else []}
    record.update(overrides)
    return record


def draft(workflow, lines=(), **overrides) -> dict:
    total = sum(item["line_total_inr"] for item in lines)
    record = {"run_id": workflow["run_id"], "record_id": workflow["record_id"], "asset_tag": TAG, "asset_code": CLASS,
              "recommendation_hash": workflow["recommendation_hash"], "lines": list(lines), "in_stock": [], "notes": [],
              "total_inr": total, "attempt": 1,
              "record_kind": tm.record_kind_for(total).value if lines else None,
              "required_authorisation": tm.required_authorisation_for(total).value if lines else None}
    record.update(overrides)
    return record


def verdict(kind="pass", workflow=None, draft_record=None, **overrides) -> dict:
    record = {"verdict": kind, "reason_codes": [] if kind == "pass" else ["quantity_mismatch"],
              "revise_role": PROC if kind == "revise" else None, "attempt": 1,
              "recommendation_hash": workflow["recommendation_hash"] if workflow else None,
              "draft_hash": tm.draft_hash(draft_record) if draft_record else None}
    record.update(overrides)
    return record


def team(workflow, **fields) -> dict:
    state = {"team_schema_version": 1, "run_id": workflow["run_id"], "record_id": workflow["record_id"],
             "workflow": workflow, "handoffs": [], "attempt": 1, "revision_count": 0, "evidence": None,
             "procurement_draft": None, "draft_hash": None, "reviews": [], "overlay": None, "draft_stored": None,
             "purchase_record": None, "team_status": "running", "team_errors": []}
    state.update(fields)
    return state


def reviewed(workflow=None, lines=(), kind="pass", **draft_overrides) -> dict:
    """First pass finished: four handoffs, evidence, a draft and the reviewer's verdict on it."""
    workflow = workflow or auto_routed()
    record = draft(workflow, lines, **draft_overrides)
    return team(workflow, handoffs=chain(*FIRST_PASS), evidence=evidence(workflow), procurement_draft=record,
                draft_hash=tm.draft_hash(record), reviews=[verdict(kind, workflow, record)])


def auto_logged() -> dict:
    state = reviewed()
    workflow = state["workflow"]
    workflow.update(status="completed", outcome="logged", actions=[m5.action(workflow, "log_minor_issue")])
    state["team_status"] = "completed"
    return state


def overlaid(lines=None, rules=("m6_procurement_requires_approval",), kind="pass") -> dict:
    state = reviewed(human_routed(*rules), [line()] if lines is None else lines, kind)
    state["overlay"] = {"rules": list(rules), "original_route": "auto_log"}
    return state


def awaiting() -> dict:
    state = overlaid()
    workflow = state["workflow"]
    workflow.update(status="awaiting_approval", actions=[m5.action(workflow, "request_human_review")])
    state.update(team_status="awaiting_approval",
                 draft_stored={"run_id": state["run_id"], "draft_hash": state["draft_hash"], "verdict": "pass",
                               "status": "created"})
    return state


def approved() -> dict:
    state = awaiting()
    workflow = state["workflow"]
    workflow.update(approval_status="approved", approval=m5.decision(workflow), status="completed",
                    outcome="approved_recorded", actions=workflow["actions"] + [m5.action(workflow, "approved")])
    state["team_status"] = "completed"
    return state


def purchase_ref(state, **overrides) -> dict:
    record = state["procurement_draft"]
    ref = {"purchase_key": tm.purchase_key_for(state["run_id"], state["draft_hash"]), "run_id": state["run_id"],
           "record_id": state["record_id"], "recommendation_hash": state["workflow"]["recommendation_hash"],
           "draft_hash": state["draft_hash"], "kind": record["record_kind"], "total_inr": record["total_inr"],
           "required_authorisation": record["required_authorisation"], "status": "created"}
    ref.update(overrides)
    return ref


def purchased() -> dict:
    state = approved()
    state["purchase_record"] = purchase_ref(state)
    return state


def revised_and_escalated() -> dict:
    """The worst case inside the bound: eight handoffs, one revision, then escalation to a human."""
    workflow = human_routed("m6_reviewer_escalation")
    first, second = draft(workflow, [line(quantity=9, line_total_inr=85500)]), draft(workflow, [line()], attempt=2)
    return team(workflow, handoffs=chain(*FIRST_PASS, (REV, REC), (REC, PROC), (PROC, REV), (REV, "human")),
                attempt=2, revision_count=1, evidence=evidence(workflow), procurement_draft=second,
                draft_hash=tm.draft_hash(second),
                reviews=[verdict("revise", workflow, first, revise_role=REC),
                         verdict("escalate", workflow, second, attempt=2)],
                overlay={"rules": ["m6_reviewer_escalation"], "original_route": "auto_log"})


def clarified() -> dict:
    workflow = st.initial_state({"record_id": "PLANTGUARD-99999"})
    workflow.update(intake_status="failed", intake_errors=["input: missing fields"], route="clarify",
                    risk_reasons=["intake_failed"], approval_status="not_required", status="completed",
                    outcome="clarification_requested")
    return team(workflow, team_status="completed")


def refused() -> dict:
    rec = m5.recommendation("refused", reason="safety_refusal", text="I can't help with bypassing lockout.",
                            citations=[{"chunk_id": "lockout-tagout#s3-01", "doc_slug": "lockout-tagout"}],
                            safety_categories=["isolation_bypass"])
    workflow = m5.routed("refuse", ["unsafe_or_refused_request"], "not_required", rec=rec)
    workflow.update(status="completed", outcome="refused")
    return team(workflow, handoffs=chain((LI, RAG), (RAG, REC)), evidence=evidence(workflow), team_status="completed")


STAGES = {
    "initial": lambda: tm.initial_team_state(m5.raw_record()),
    "intake": lambda: team(m5.with_context()),
    "evidence": lambda: (lambda w: team(w, handoffs=chain((LI, RAG)), evidence=evidence(w)))(m5.with_recommendation()),
    "routed": lambda: (lambda w: team(w, handoffs=chain(*FIRST_PASS[:2]), evidence=evidence(w)))(auto_routed()),
    "reviewed": reviewed, "auto_logged": auto_logged, "overlaid": overlaid, "awaiting": awaiting,
    "approved": approved, "purchased": purchased, "revised_and_escalated": revised_and_escalated,
    "clarified": clarified, "refused": refused,
}


def invalid(state, match):
    with pytest.raises(tm.TeamStateError, match=match):
        tm.validate_team_state(state)


def rejects(model, record, match=None):
    with pytest.raises(ValidationError, match=match):
        model.model_validate(record)


def message(source, **fields) -> dict:
    return {"run_id": source["run_id"], "record_id": source["record_id"], "attempt": 1, **fields}


# ---------------------------------------------------------------- 1. vocabulary, bounds, thresholds


def test_vocabulary_is_the_designed_one_and_has_no_approve():
    assert [r.value for r in tm.TeamRole] == [LI, RAG, REC, PROC, REV]
    assert [v.value for v in tm.Verdict] == ["pass", "revise", "escalate"]
    assert [p.value for p in tm.HandoffPurpose] == ["evidence", "recommendation", "procurement_check", "review",
                                                    "revision", "escalation"]
    assert [k.value for k in tm.RecordKind] == ["purchase_order", "purchase_requisition"]
    assert [a.value for a in tm.RequiredAuthorisation] == ["automatic", "maintenance_manager", "plant_head"]
    assert [o.value for o in tm.OverlayRule] == ["m6_reviewer_escalation", "m6_procurement_requires_approval"]
    every = {member.value for enum in (tm.Verdict, tm.StoredVerdict, tm.HandoffPurpose, tm.NoteKind) for member in enum}
    assert not {value for value in every if "approv" in value}


def test_bounds_and_schema_version_are_the_approved_constants():
    assert (tm.TEAM_SCHEMA_VERSION, tm.MAX_REVISIONS, tm.MAX_HANDOFFS, tm.MAX_REVIEWS) == (1, 1, 8, 2)
    assert (tm.PURCHASE_ORDER_LIMIT_INR, tm.MAINTENANCE_MANAGER_LIMIT_INR) == (200_000, 1_000_000)


def test_permitted_transitions_are_exactly_the_seven_of_the_design():
    assert {pair: purpose.value for pair, purpose in tm.PERMITTED_TRANSITIONS.items()} == PURPOSE
    with pytest.raises(TypeError):
        tm.PERMITTED_TRANSITIONS[(LI, REV)] = tm.HandoffPurpose.REVIEW


@pytest.mark.parametrize(("total", "kind", "authorisation"), [
    (1, "purchase_order", "automatic"), (199_999, "purchase_order", "automatic"),
    (200_000, "purchase_order", "automatic"), (200_001, "purchase_requisition", "maintenance_manager"),
    (999_999, "purchase_requisition", "maintenance_manager"), (1_000_000, "purchase_requisition", "maintenance_manager"),
    (1_000_001, "purchase_requisition", "plant_head"), (5_250_000, "purchase_requisition", "plant_head")])
def test_policy_boundaries(total, kind, authorisation):
    assert tm.record_kind_for(total).value == kind
    assert tm.required_authorisation_for(total).value == authorisation


@pytest.mark.parametrize("total", [0, -1, 1.5, 200000.0, "200000", None, True])
def test_no_kind_or_authorisation_for_a_total_that_is_not_a_positive_whole_number(total):
    with pytest.raises(ValueError):
        tm.record_kind_for(total)
    with pytest.raises(ValueError):
        tm.required_authorisation_for(total)


def test_purchase_key_is_deterministic_and_bound_to_run_and_draft():
    key = tm.purchase_key_for("RUN-0123456789AB", "a" * 64)
    assert key == hashlib.sha256(("m6-purchase|RUN-0123456789AB|" + "a" * 64).encode()).hexdigest()
    assert key == tm.purchase_key_for("RUN-0123456789AB", "a" * 64)
    assert len({key, tm.purchase_key_for("RUN-0123456789AC", "a" * 64), tm.purchase_key_for("RUN-0123456789AB", "b" * 64)}) == 3


# ---------------------------------------------------------------- 2. the handoff record


@pytest.mark.parametrize("pair", sorted(PURPOSE))
def test_every_permitted_transition_is_valid_with_its_purpose(pair):
    record = chain(pair)[0]
    handoff = tm.Handoff.model_validate(record)
    assert handoff.purpose.value == PURPOSE[pair] and handoff.model_dump(mode="json") == record


ALL_PAIRS = [(a, b) for a in (LI, RAG, REC, PROC, REV, "human") for b in (LI, RAG, REC, PROC, REV, "human")]


@pytest.mark.parametrize("pair", [p for p in ALL_PAIRS if p not in PURPOSE])
def test_no_other_transition_is_representable(pair):
    for purpose in tm.HandoffPurpose:
        rejects(tm.Handoff, {"seq": 1, "from_role": pair[0], "to_role": pair[1], "purpose": purpose.value,
                             "reason_codes": ["x"], "attempt": 1})


@pytest.mark.parametrize("pair", sorted(PURPOSE))
def test_a_transition_cannot_carry_another_purpose(pair):
    for purpose in tm.HandoffPurpose:
        if purpose.value != PURPOSE[pair]:
            rejects(tm.Handoff, dict(chain(pair)[0], purpose=purpose.value, reason_codes=["x"]), "has purpose")


@pytest.mark.parametrize(("overrides", "match"), [
    ({"seq": 0}, "seq"), ({"seq": 9}, "seq"), ({"seq": "1"}, None), ({"seq": None}, "seq"),
    ({"attempt": 0}, "attempt"), ({"attempt": 3}, "attempt"), ({"attempt": None}, "attempt"),
    ({"from_role": "planner"}, "from_role"), ({"to_role": "operator"}, "to_role"), ({"to_role": None}, "to_role"),
    ({"purpose": "approval"}, "purpose"), ({"reason_codes": ["Bad Code"]}, "reason_codes"),
    ({"reason_codes": ["a", "a"]}, "cannot repeat"), ({"note": "x"}, "note")])
def test_handoff_field_rules(overrides, match):
    record = dict(chain((REV, "human"))[0], **overrides)
    if overrides == {"seq": "1"}:
        assert tm.Handoff.model_validate(record).seq == 1  # JSON checkpoints: lax number parsing, as in M5
        return
    rejects(tm.Handoff, record, match)


@pytest.mark.parametrize("field", ["seq", "from_role", "to_role", "purpose", "attempt"])
def test_handoff_required_fields(field):
    record = chain((LI, RAG))[0]
    del record[field]
    rejects(tm.Handoff, record, field)


def test_revision_and_escalation_need_a_reason_and_revision_only_on_attempt_one():
    rejects(tm.Handoff, dict(chain((REV, PROC))[0], reason_codes=[]), "needs at least one reason code")
    rejects(tm.Handoff, dict(chain((REV, "human"))[0], reason_codes=[]), "needs at least one reason code")
    rejects(tm.Handoff, dict(chain((REV, REC))[0], attempt=2), "only be requested on attempt 1")
    assert tm.Handoff.model_validate(dict(chain((REV, "human"))[0], attempt=2)).to_role == "human"
    assert tm.Handoff.model_validate(dict(chain((LI, RAG))[0], reason_codes=[])).reason_codes == ()


# ---------------------------------------------------------------- 3. handoff chains and bounds (in the team state)


def with_chain(*pairs, **fields) -> dict:
    state = revised_and_escalated()
    state.update(handoffs=chain(*pairs), **fields)
    return state


def test_worst_case_is_exactly_eight_handoffs_with_one_revision():
    model = tm.validate_team_state(revised_and_escalated())
    assert len(model.handoffs) == tm.MAX_HANDOFFS and model.revision_count == 1 and model.attempt == 2
    assert [h.attempt for h in model.handoffs] == [1, 1, 1, 1, 1, 2, 2, 2]
    assert model.handoffs[-1].to_role == "human"


def test_revision_back_to_procurement_is_a_valid_shorter_chain():
    state = with_chain(*FIRST_PASS, (REV, PROC), (PROC, REV), (REV, "human"))
    assert len(tm.validate_team_state(state).handoffs) == 7


def test_a_ninth_handoff_is_impossible():
    state = revised_and_escalated()
    state["handoffs"].append({"seq": 9, "from_role": REV, "to_role": "human", "purpose": "escalation",
                              "reason_codes": ["x"], "attempt": 2})
    invalid(state, "handoffs")
    state["handoffs"][-1]["seq"] = 8
    invalid(state, "handoffs")


def test_a_second_revision_is_impossible():
    state = with_chain(*FIRST_PASS, (REV, PROC), (PROC, REV))
    state["handoffs"].append({"seq": 7, "from_role": REV, "to_role": PROC, "purpose": "revision",
                              "reason_codes": ["again"], "attempt": 1})
    invalid(state, "attempt 1 up to the revision|at most 1 revision")
    state["handoffs"][-1]["attempt"] = 2
    invalid(state, "only be requested on attempt 1")
    invalid(dict(revised_and_escalated(), revision_count=2), "revision_count")


def test_handoff_order_chain_and_attempts_are_checked():
    def broken(mutate, match):
        state = revised_and_escalated()
        mutate(state["handoffs"])
        invalid(state, match)

    broken(lambda h: h[2].update(seq=5), "without gaps")
    broken(lambda h: h.pop(0), "without gaps")
    broken(lambda h: h.reverse(), "without gaps")
    broken(lambda h: h[5].update(attempt=1), "attempt 1 up to the revision")
    broken(lambda h: h[1].update(attempt=2), "attempt 1 up to the revision")
    invalid(with_chain((RAG, REC), revision_count=0, attempt=1), "starts at log_intake")
    state = with_chain(*FIRST_PASS, revision_count=0, attempt=1)
    state["handoffs"][2].update(from_role=PROC, to_role=REV, purpose="review")
    invalid(state, "start where the previous one ended")


def test_nothing_follows_a_handoff_to_a_human():
    state = revised_and_escalated()
    state["handoffs"] = state["handoffs"][:7]
    state["handoffs"][4:] = [dict(h, seq=i) for i, h in enumerate(
        [chain((REV, "human"))[0], dict(chain((REV, "human"))[0])], start=5)]
    invalid(state, "start where the previous one ended")


def test_counters_must_agree_with_the_handoffs():
    invalid(dict(revised_and_escalated(), revision_count=0), "revision_count must equal")
    invalid(dict(revised_and_escalated(), attempt=1), "attempt is 1 before the revision")
    invalid(dict(reviewed(), attempt=2), "attempt is 1 before the revision")
    invalid(dict(reviewed(), revision_count=1), "revision_count must equal")
    for field, value in (("attempt", 0), ("attempt", 3), ("revision_count", -1), ("revision_count", 2)):
        invalid(dict(reviewed(), **{field: value}), field)


# ---------------------------------------------------------------- 4. evidence


def test_evidence_item_and_pack_rules():
    workflow = auto_routed()
    pack = tm.EvidencePack.model_validate(evidence(workflow))
    assert pack.chunk_ids == {"manual-conv-belt#s4-01"} and pack.items[0].asset_code.value == CLASS
    item = evidence(workflow)["items"][0]
    assert tm.EvidenceItem.model_validate(dict(item, asset_code=None)).asset_code is None  # a general procedure
    for overrides in ({"text": ""}, {"text": "x" * (tm.MAX_EVIDENCE_TEXT_CHARS + 1)}, {"chunk_id": ""},
                      {"doc_slug": "Manual Conv"}, {"asset_code": "TURBINE"}, {"score": 0.9}, {"text": None}):
        rejects(tm.EvidenceItem, dict(item, **overrides))
    assert tm.EvidenceItem.model_validate(dict(item, text="x" * tm.MAX_EVIDENCE_TEXT_CHARS))
    rejects(tm.EvidencePack, {"items": [item, item]}, "cannot repeat")
    rejects(tm.EvidencePack, {"items": [], "unresolved_chunk_ids": ["a#s1-01", "a#s1-01"]}, "cannot repeat")
    rejects(tm.EvidencePack, {"items": [item], "unresolved_chunk_ids": [item["chunk_id"]]}, "both resolved and unresolved")
    assert tm.EvidencePack().chunk_ids == frozenset()


def test_evidence_must_cover_exactly_the_cited_chunks():
    state = reviewed()
    assert tm.validate_team_state(state).evidence.items[0].chunk_id == "manual-conv-belt#s4-01"
    extra = copy.deepcopy(state)
    extra["evidence"]["items"].append(dict(extra["evidence"]["items"][0], chunk_id="manual-conv-belt#s9-01"))
    invalid(extra, "exactly the chunks the recommendation cites")
    invalid(dict(state, evidence={"items": [], "unresolved_chunk_ids": []}), "exactly the chunks")
    other = copy.deepcopy(state)
    other["evidence"]["items"][0]["doc_slug"] = "manual-chiller"
    invalid(other, "another document than its citation")
    invalid(team(m5.with_context(), evidence={"items": [], "unresolved_chunk_ids": []}), "needs the recommendation")


def test_an_unresolved_citation_is_listed_not_dropped():
    workflow = auto_routed()
    pack = evidence(workflow, unresolved=["manual-conv-belt#s4-01"])
    model = tm.validate_team_state(team(workflow, handoffs=chain((LI, RAG)), evidence=pack))
    assert model.evidence.items == () and model.evidence.unresolved_chunk_ids == ("manual-conv-belt#s4-01",)


# ---------------------------------------------------------------- 5. procurement line, in-stock part, note


def test_valid_line_and_its_boundaries():
    assert tm.ProcurementLine.model_validate(line()).line_total_inr == 38000
    assert tm.ProcurementLine.model_validate(line(on_hand=5)).on_hand == 5  # at the reorder point: a line
    assert tm.ProcurementLine.model_validate(line(on_hand=0, reorder_point=0)).reorder_point == 0
    assert tm.ProcurementLine.model_validate(line(quantity=1, line_total_inr=9500, lead_time_days=0)).quantity == 1
    assert tm.ProcurementLine.model_validate(priced(1)).unit_cost_inr == 1
    rejects(tm.ProcurementLine, line(on_hand=6), "at or below its reorder point")


@pytest.mark.parametrize("field", sorted(line()))
def test_every_line_field_is_required(field):
    record = line()
    del record[field]
    rejects(tm.ProcurementLine, record, field)


@pytest.mark.parametrize("overrides", [
    {"part_number": "VPW-P-8"}, {"part_number": "P-00008"}, {"part_number": None}, {"description": ""},
    {"quantity": 0}, {"quantity": -4}, {"quantity": 4.5}, {"quantity": None}, {"quantity": "four"},
    {"unit_cost_inr": 0}, {"unit_cost_inr": -1}, {"unit_cost_inr": 9500.5}, {"unit_cost_inr": None},
    {"line_total_inr": 0}, {"line_total_inr": 38001}, {"line_total_inr": None},
    {"supplier_id": "SUP-3"}, {"supplier_id": None}, {"supplier_tier": "T4"}, {"lead_time_days": -1},
    {"on_hand": -1}, {"on_hand": None}, {"reorder_point": -1}, {"reorder_point": None},
    {"min_order_quantity": 0}, {"min_order_quantity": None}, {"asset_tag": TAG}, {"currency": "USD"}])
def test_line_rejects_invalid_missing_and_unknown_values(overrides):
    rejects(tm.ProcurementLine, line(**overrides))


def test_in_stock_part_rules():
    part = {"part_number": PART, "description": "Drive bearing", "on_hand": 6, "reorder_point": 5}
    assert tm.InStockPart.model_validate(part).on_hand == 6
    rejects(tm.InStockPart, dict(part, on_hand=5), "more on hand than its reorder point")
    for overrides in ({"on_hand": -1}, {"part_number": "x"}, {"description": ""}, {"quantity": 1}):
        rejects(tm.InStockPart, dict(part, **overrides))


def test_note_rules():
    model = tm.DraftNote.model_validate(note())
    assert model.existing_orders[0].po_id == "VPW-PO-00000" and model.existing_orders[0].is_open
    assert tm.DraftNote.model_validate(note("cannot_evaluate", code="lookup_failed", part_number=None)).part_number is None
    assert tm.DraftNote.model_validate(note("line_dropped", code="asset_class_mismatch")).kind is tm.NoteKind.LINE_DROPPED
    rejects(tm.DraftNote, note("possible_duplicate", part_number=None, existing_orders=[]), "names its part")
    rejects(tm.DraftNote, note("line_dropped", part_number=None), "names its part")
    rejects(tm.DraftNote, note("cannot_evaluate", existing_orders=[order()]), "belong to a possible_duplicate note")
    rejects(tm.DraftNote, note(existing_orders=[order(part_number=OTHER_PART)]), "must be for the note's part")
    rejects(tm.DraftNote, note(existing_orders=[order(), order()]), "cannot repeat")
    rejects(tm.DraftNote, note(existing_orders=[order(total_inr=1)]), "total_inr must equal")
    rejects(tm.DraftNote, note(existing_orders=[dict(order(), asset_tag=TAG)]), "asset_tag")
    for overrides in ({"kind": "approved"}, {"code": "Open Order"}, {"detail": ""}, {"severity": "high"}):
        rejects(tm.DraftNote, note(**overrides))


# ---------------------------------------------------------------- 6. the procurement draft and its hash


def test_empty_draft_has_no_kind_total_or_authorisation():
    model = tm.ProcurementDraft.model_validate(draft(auto_routed()))
    assert (model.total_inr, model.record_kind, model.required_authorisation, model.has_lines) == (0, None, None, False)
    rejects(tm.ProcurementDraft, draft(auto_routed(), record_kind="purchase_order"), "empty draft has no record kind")
    rejects(tm.ProcurementDraft, draft(auto_routed(), required_authorisation="automatic"), "empty draft")
    rejects(tm.ProcurementDraft, draft(auto_routed(), total_inr=100), "sum of the line totals")


def test_draft_with_lines_carries_one_total_and_the_matching_kind():
    workflow = auto_routed()
    model = tm.ProcurementDraft.model_validate(draft(workflow, [line(), priced(1000, OTHER_PART)]))
    assert model.total_inr == 39000 and model.record_kind is tm.RecordKind.PURCHASE_ORDER
    assert model.required_authorisation is tm.RequiredAuthorisation.AUTOMATIC and model.has_lines
    rejects(tm.ProcurementDraft, draft(workflow, [line()], total_inr=38001), "sum of the line totals")
    rejects(tm.ProcurementDraft, draft(workflow, [line()], total_inr=0), "sum of the line totals")
    rejects(tm.ProcurementDraft, draft(workflow, [line()], record_kind=None), "record_kind does not match")
    rejects(tm.ProcurementDraft, draft(workflow, [line()], required_authorisation=None), "required_authorisation")


@pytest.mark.parametrize(("total", "kind", "authorisation"), [
    (199_999, "purchase_order", "automatic"), (200_000, "purchase_order", "automatic"),
    (200_001, "purchase_requisition", "maintenance_manager"), (1_000_000, "purchase_requisition", "maintenance_manager"),
    (1_000_001, "purchase_requisition", "plant_head")])
def test_draft_kind_and_authorisation_follow_the_total_at_every_boundary(total, kind, authorisation):
    workflow = auto_routed()
    model = tm.ProcurementDraft.model_validate(draft(workflow, [priced(total)]))
    assert (model.record_kind.value, model.required_authorisation.value) == (kind, authorisation)
    wrong_kind = "purchase_requisition" if kind == "purchase_order" else "purchase_order"
    rejects(tm.ProcurementDraft, draft(workflow, [priced(total)], record_kind=wrong_kind), "record_kind does not match")
    for wrong in {"automatic", "maintenance_manager", "plant_head"} - {authorisation}:
        rejects(tm.ProcurementDraft, draft(workflow, [priced(total)], required_authorisation=wrong),
                "required_authorisation does not match")


def test_a_total_cannot_be_split_across_lines_to_stay_under_the_threshold():
    model = tm.ProcurementDraft.model_validate(draft(auto_routed(), [priced(150_000), priced(150_000, OTHER_PART)]))
    assert model.total_inr == 300_000 and model.record_kind is tm.RecordKind.PURCHASE_REQUISITION


def test_draft_part_rules():
    workflow = auto_routed()
    stock = {"part_number": PART, "description": "Drive bearing", "on_hand": 9, "reorder_point": 5}
    rejects(tm.ProcurementDraft, draft(workflow, [line(), line()]), "cannot repeat")
    rejects(tm.ProcurementDraft, draft(workflow, in_stock=[stock, stock]), "cannot repeat")
    rejects(tm.ProcurementDraft, draft(workflow, [line()], in_stock=[stock]), "both a purchase line and in stock")
    rejects(tm.ProcurementDraft, draft(workflow, [line()], notes=[note()]), "a part with a note gets no purchase line")
    blocked = tm.ProcurementDraft.model_validate(draft(workflow, [priced(500, OTHER_PART)], notes=[
        note(), note("line_dropped", code="asset_class_mismatch", part_number="VPW-P-00010")]))
    assert [n.kind.value for n in blocked.blocking_notes] == ["possible_duplicate"]


@pytest.mark.parametrize("overrides", [
    {"run_id": "RUN-000000000000"}, {"run_id": "run-1"}, {"record_id": "PLANTGUARD-00002"}, {"record_id": ""},
    {"asset_tag": "CONV-BELT-01"}, {"asset_tag": None}, {"asset_code": "TURBINE"}, {"asset_code": None},
    {"recommendation_hash": "abc"}, {"recommendation_hash": None}, {"attempt": 0}, {"attempt": 3},
    {"total_inr": -1}, {"total_inr": None}, {"record_kind": "invoice"}, {"approved": True}, {"notes": None}, {"in_stock": "none"}])
def test_draft_identity_and_field_rules(overrides):
    rejects(tm.ProcurementDraft, draft(auto_routed(), **overrides))


@pytest.mark.parametrize("field", ["run_id", "record_id", "asset_tag", "asset_code", "recommendation_hash",
                                   "total_inr", "attempt"])
def test_draft_required_fields(field):
    record = draft(auto_routed())
    del record[field]
    rejects(tm.ProcurementDraft, record, field)


def test_draft_hash_is_the_sha256_of_the_canonical_draft():
    record = draft(auto_routed(), [line()], notes=[note(part_number=OTHER_PART,
                                                       existing_orders=[order(part_number=OTHER_PART)])])
    model = tm.ProcurementDraft.model_validate(record)
    expected = hashlib.sha256(st.canonical_json(model.model_dump(mode="json")).encode("utf-8")).hexdigest()
    assert tm.draft_hash(record) == tm.draft_hash(model) == expected and len(expected) == 64
    shuffled = dict(reversed(list(record.items())))
    shuffled["lines"] = [dict(reversed(list(line().items())))]
    assert tm.draft_hash(shuffled) == expected
    assert tm.draft_hash(json.loads(json.dumps(record))) == expected
    with pytest.raises(ValidationError):
        tm.draft_hash(dict(record, total_inr=1))


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(attempt=2),
    lambda d: d.update(recommendation_hash="f" * 64),
    lambda d: d["lines"][0].update(quantity=5, line_total_inr=47500) or d.update(total_inr=47500),
    lambda d: d["lines"][0].update(description="Drive bearing (sealed)"),
    lambda d: d["lines"][0].update(supplier_id="VPW-SUP-004"),
    lambda d: d["lines"][0].update(supplier_tier="T2"),
    lambda d: d["lines"][0].update(lead_time_days=11),
    lambda d: d["lines"][0].update(on_hand=1),
    lambda d: d["lines"][0].update(reorder_point=6),
    lambda d: d["lines"][0].update(min_order_quantity=1),
    lambda d: d["lines"][0].update(part_number=OTHER_PART),
    lambda d: d.update(in_stock=[{"part_number": OTHER_PART, "description": "Belt", "on_hand": 9, "reorder_point": 2}]),
    lambda d: d.update(notes=[note(part_number=OTHER_PART, existing_orders=[])]),
    lambda d: d.update(asset_tag="VPW-CONV-BELT-02"),
])
def test_draft_hash_changes_with_every_field(mutate):
    record = draft(auto_routed(), [line()])
    before = tm.draft_hash(record)
    mutate(record)
    assert tm.draft_hash(record) != before


# ---------------------------------------------------------------- 7. the reviewer's verdict


def test_the_three_verdicts_and_nothing_else():
    assert tm.ReviewVerdict.model_validate(verdict()).verdict is tm.Verdict.PASS
    assert tm.ReviewVerdict.model_validate(verdict("revise")).revise_role is tm.TeamRole.PROCUREMENT
    assert tm.ReviewVerdict.model_validate(verdict("revise", revise_role=REC)).revise_role.value == REC
    assert tm.ReviewVerdict.model_validate(verdict("escalate", attempt=2)).attempt == 2
    for word in ("approve", "approved", "reject", "PASS", "", None):
        rejects(tm.ReviewVerdict, verdict(verdict=word), "verdict")


@pytest.mark.parametrize(("record", "match"), [
    (verdict(reason_codes=["looks_fine"]), "a pass has no reason code"),
    (verdict(revise_role=PROC), "a pass has no reason code"),
    (verdict("revise", reason_codes=[]), "needs at least one reason code"),
    (verdict("escalate", reason_codes=[]), "needs at least one reason code"),
    (verdict("revise", revise_role=None), "names maintenance_recommendation or procurement"),
    (verdict("revise", revise_role=LI), "names maintenance_recommendation or procurement"),
    (verdict("revise", revise_role=RAG), "names maintenance_recommendation or procurement"),
    (verdict("revise", revise_role=REV), "names maintenance_recommendation or procurement"),
    (verdict("revise", attempt=2), "a second objection must escalate"),
    (verdict("escalate", revise_role=PROC), "names no role to revise"),
    (verdict("escalate", reason_codes=["a", "a"]), "cannot repeat"),
    (verdict(attempt=3), "attempt"), (verdict(draft_hash="zz"), "draft_hash"),
    (dict(verdict(), approved=True), "approved"), (dict(verdict(), approver="Asha Rao"), "approver")])
def test_verdict_rules(record, match):
    rejects(tm.ReviewVerdict, record, match)


# ---------------------------------------------------------------- 8. role requests and results


def test_log_intake_request_and_result():
    raw = m5.raw_record()
    run_id = st.run_id_for(raw["record_id"])
    request = tm.LogIntakeRequest(run_id=run_id, record_id=raw["record_id"], raw_record=raw)
    assert request.attempt == 1 and request.model_dump(mode="json")["raw_record"] == raw
    rejects(tm.LogIntakeRequest, {"run_id": run_id, "record_id": raw["record_id"], "raw_record": raw, "attempt": 2})
    rejects(tm.LogIntakeRequest, {"run_id": "RUN-000000000000", "record_id": raw["record_id"], "raw_record": raw},
            "run_id does not belong")
    rejects(tm.LogIntakeRequest, {"run_id": run_id, "record_id": raw["record_id"],
                                  "raw_record": dict(raw, record_id="OTHER-1")}, "does not match record_id")
    rejects(tm.LogIntakeRequest, {"run_id": run_id, "record_id": raw["record_id"],
                                  "raw_record": dict(raw, when=object())}, "plain JSON")
    rejects(tm.LogIntakeRequest, {"run_id": run_id, "record_id": raw["record_id"]}, "raw_record")

    done = m5.with_context()
    assert tm.LogIntakeResult.model_validate(message(done, workflow=done)).workflow == st.to_graph_state(
        st.validate_state(done))
    rejects(tm.LogIntakeResult, message(done, workflow=st.initial_state(raw)), "needs an intake status")
    rejects(tm.LogIntakeResult, message(done, workflow=m5.with_recommendation()), "no recommendation, route or action")
    rejects(tm.LogIntakeResult, message(done, workflow=dict(done, intake_status="bogus")), "invalid workflow state")
    rejects(tm.LogIntakeResult, dict(message(done, workflow=done), run_id="RUN-000000000000"), "run_id does not belong")


def test_a_failed_intake_is_a_valid_intake_result():
    failed = st.initial_state({"record_id": "PLANTGUARD-99999"})
    failed.update(intake_status="failed", intake_errors=["input: missing fields"])
    result = tm.LogIntakeResult.model_validate(message(failed, workflow=failed))
    assert result.workflow["intake_status"] == "failed" and result.workflow["event"] is None


def test_manual_rag_request_and_result():
    before, after = m5.with_context(), m5.with_recommendation()
    assert tm.ManualRagRequest.model_validate(message(before, workflow=before))
    rejects(tm.ManualRagRequest, message(before, workflow=auto_routed()), "no route and no action")
    rejects(tm.ManualRagRequest, message(before, workflow=st.initial_state(m5.raw_record())), "starts from an intake result")
    result = tm.ManualRagResult.model_validate(message(after, workflow=after, evidence=evidence(after)))
    assert result.evidence.chunk_ids == {"manual-conv-belt#s4-01"}
    assert tm.ManualRagResult.model_validate(message(before, workflow=before)).evidence is None  # nothing answered
    rejects(tm.ManualRagResult, message(after, workflow=after), "exactly when there is a recommendation")
    rejects(tm.ManualRagResult, message(before, workflow=before, evidence=evidence(before)),
            "exactly when there is a recommendation")
    rejects(tm.ManualRagResult, message(after, workflow=after, evidence={"items": []}), "exactly the chunks")
    rejects(tm.ManualRagResult, message(after, workflow=auto_routed(), evidence=evidence(after)), "no route and no action")
    assert tm.RecommendationRequest.model_validate(message(after, workflow=after, evidence=evidence(after)))


def test_an_abstained_answer_has_an_empty_evidence_pack():
    abstained = m5.with_recommendation(rec=m5.recommendation("abstained"))
    result = tm.ManualRagResult.model_validate(message(abstained, workflow=abstained, evidence=evidence(abstained)))
    assert result.evidence.items == () and result.evidence.chunk_ids == frozenset()


def test_recommendation_result_needs_a_route_and_takes_no_action():
    routed = auto_routed()
    assert tm.RecommendationResult.model_validate(message(routed, workflow=routed)).workflow["route"] == "auto_log"
    rejects(tm.RecommendationResult, message(routed, workflow=m5.with_recommendation()), "returns a route")
    rejects(tm.RecommendationResult, message(routed, workflow=auto_logged()["workflow"]), "no action and no decision")
    rejects(tm.RecommendationResult, message(routed, workflow=m5.awaiting("C")), "no action and no decision")
    other = m5.routed("auto_log", ["minor_c_asset"], "not_required")
    other.update(run_id="RUN-000000000000")
    rejects(tm.RecommendationResult, message(routed, workflow=other), "invalid workflow state")


def procurement_request(workflow, **overrides) -> dict:
    record = message(workflow, asset_tag=TAG, asset_code=CLASS, recommendation=workflow["recommendation"],
                     recommendation_hash=workflow["recommendation_hash"], evidence=evidence(workflow),
                     earlier_purchase_part_numbers=[])
    record.update(overrides)
    return record


def test_procurement_request_is_bound_to_the_recommendation_and_its_evidence():
    workflow = auto_routed()
    request = tm.ProcurementRequest.model_validate(procurement_request(workflow))
    assert request.asset_code.value == CLASS and request.earlier_purchase_part_numbers == ()
    assert tm.ProcurementRequest.model_validate(procurement_request(workflow, earlier_purchase_part_numbers=[PART]))
    for overrides, match in (
            ({"recommendation_hash": "f" * 64}, "recommendation_hash does not match"),
            ({"evidence": {"items": []}}, "exactly the chunks"),
            ({"earlier_purchase_part_numbers": [PART, PART]}, "cannot repeat"),
            ({"earlier_purchase_part_numbers": ["P-8"]}, "earlier_purchase_part_numbers"),
            ({"asset_code": "TURBINE"}, "asset_code"), ({"asset_tag": "pump"}, "asset_tag"),
            ({"recommendation": dict(workflow["recommendation"], text="")}, "recommendation"),
            ({"attempt": 3}, "attempt"), ({"budget_inr": 1}, "budget_inr")):
        rejects(tm.ProcurementRequest, procurement_request(workflow, **overrides), match)
    for field in ("asset_tag", "asset_code", "recommendation", "recommendation_hash", "evidence"):
        record = procurement_request(workflow)
        del record[field]
        rejects(tm.ProcurementRequest, record, field)


def test_procurement_result_is_bound_to_its_draft_run_and_attempt():
    workflow = auto_routed()
    record = draft(workflow, [line()])
    result = tm.ProcurementResult.model_validate(message(workflow, draft=record, draft_hash=tm.draft_hash(record)))
    assert result.draft.has_lines
    rejects(tm.ProcurementResult, message(workflow, draft=record, draft_hash="0" * 64), "draft_hash does not match")
    rejects(tm.ProcurementResult, message(workflow, draft=record), "draft_hash")
    second = draft(workflow, [line()], attempt=2)
    rejects(tm.ProcurementResult, message(workflow, draft=second, draft_hash=tm.draft_hash(second)), "another run, record or attempt")
    assert tm.ProcurementResult.model_validate(dict(message(workflow, draft=second, draft_hash=tm.draft_hash(second)), attempt=2))


def review_request(source, record=None, **overrides) -> dict:
    request = message(source, workflow=source, evidence=evidence(source), draft=record,
                      draft_hash=tm.draft_hash(record) if record else None, revision_count=0, handoff_count=4)
    request.update(overrides)
    return request


def test_review_request_binds_state_evidence_draft_and_counters():
    workflow = auto_routed()
    record = draft(workflow, [line()])
    request = tm.ReviewRequest.model_validate(review_request(workflow, record))
    assert request.draft.total_inr == 38000 and request.handoff_count == 4
    assert tm.ReviewRequest.model_validate(review_request(workflow)).draft is None
    assert tm.ReviewRequest.model_validate(review_request(workflow, record, attempt=2, revision_count=1, handoff_count=8))
    for overrides, match in (
            ({"attempt": 2}, "attempt is 1 before a revision"), ({"revision_count": 1}, "attempt is 1 before a revision"),
            ({"revision_count": 2}, "revision_count"), ({"handoff_count": 9}, "handoff_count"),
            ({"handoff_count": -1}, "handoff_count"), ({"draft_hash": "0" * 64}, "draft_hash does not match"),
            ({"draft_hash": None}, "come together"), ({"draft": None}, "come together"),
            ({"draft": draft(workflow, [line()], asset_tag="VPW-CONV-BELT-02")}, "draft_hash does not match"),
            ({"evidence": {"items": []}}, "exactly the chunks"),
            ({"workflow": m5.with_recommendation()}, "needs a routed state"),
            ({"workflow": auto_logged()["workflow"]}, "no action has been taken")):
        rejects(tm.ReviewRequest, review_request(workflow, record, **overrides), match)
    for field in ("workflow", "revision_count", "handoff_count"):
        incomplete = review_request(workflow, record)
        del incomplete[field]
        rejects(tm.ReviewRequest, incomplete, field)


@pytest.mark.parametrize(("change", "match"), [
    ({"asset_tag": "VPW-CONV-BELT-02"}, "another asset or asset class"),
    ({"asset_code": "CHILLER"}, "another asset or asset class"),
    ({"recommendation_hash": "f" * 64}, "not bound to this recommendation"),
    ({"run_id": st.run_id_for("PLANTGUARD-77777"), "record_id": "PLANTGUARD-77777"}, "another run or record")])
def test_a_draft_for_another_run_asset_or_recommendation_is_refused(change, match):
    workflow = auto_routed()
    record = draft(workflow, [line()], **change)
    rejects(tm.ReviewRequest, review_request(workflow, record), match)
    invalid(team(workflow, handoffs=chain(*FIRST_PASS[:3]), evidence=evidence(workflow), procurement_draft=record,
                 draft_hash=tm.draft_hash(record)), match)


def test_role_messages_are_frozen_and_refuse_unknown_fields():
    done = m5.with_context()
    result = tm.LogIntakeResult.model_validate(message(done, workflow=done))
    with pytest.raises(ValidationError):
        result.attempt = 2
    rejects(tm.LogIntakeResult, dict(message(done, workflow=done), correlation_id="abc"), "correlation_id")


# ---------------------------------------------------------------- 9. the team state at every stage


@pytest.mark.parametrize("stage", sorted(STAGES))
def test_every_stage_of_a_team_run_is_valid_and_round_trips(stage):
    state = STAGES[stage]()
    model = tm.validate_team_state(state)
    plain = tm.to_team_state_dict(model)
    assert json.loads(json.dumps(plain)) == plain and set(plain) == set(tm.TeamStateDict.__annotations__)
    assert tm.validate_team_state(plain) == model and tm.validate_team_state(model) == model
    assert tm.TeamState.model_validate_json(model.model_dump_json()) == model
    assert st.validate_state(plain["workflow"]) == model.workflow_state  # the embedded state is valid on its own


@pytest.mark.parametrize("stage", sorted(STAGES))
def test_team_state_round_trips_through_the_langgraph_checkpoint_serializer(stage):
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    state = tm.to_team_state_dict(tm.validate_team_state(STAGES[stage]()))
    serializer = JsonPlusSerializer()
    restored = serializer.loads_typed(serializer.dumps_typed(state))
    assert restored == state and tm.validate_team_state(restored) == tm.validate_team_state(state)


def test_initial_team_state_is_an_initial_m5_state_and_nothing_else():
    raw = m5.raw_record()
    state = tm.initial_team_state(raw)
    assert state["workflow"] == st.initial_state(raw) and state["team_schema_version"] == 1
    assert (state["handoffs"], state["attempt"], state["revision_count"], state["reviews"]) == ([], 1, 0, [])
    assert all(state[key] is None for key in ("evidence", "procurement_draft", "draft_hash", "overlay",
                                              "draft_stored", "purchase_record"))
    raw["readings"]["temp_c"] = 999
    assert state["workflow"]["raw_record"]["readings"]["temp_c"] == 40.0  # the record was copied


@pytest.mark.parametrize("record", [None, [], "record", {}, {"record_id": 7}, {"record_id": ""},
                                    {"record_id": "bad id"}, {"record_id": "x" * 101},
                                    {"record_id": "A-1", "when": object()}])
def test_initial_team_state_and_run_input_reject_unusable_records(record):
    with pytest.raises(tm.TeamStateError):
        tm.initial_team_state(record)
    with pytest.raises(ValidationError):
        tm.TeamRunInput.model_validate({"raw_record": record})


def test_run_input_carries_the_record_and_derives_the_identity():
    raw = m5.raw_record()
    run_input = tm.TeamRunInput(raw_record=raw)
    assert run_input.record_id == raw["record_id"] and run_input.run_id == st.run_id_for(raw["record_id"])
    assert tm.TeamRunInput.model_validate_json(run_input.model_dump_json()) == run_input
    rejects(tm.TeamRunInput, {"raw_record": raw, "approver": "Asha Rao"}, "approver")
    rejects(tm.TeamRunInput, {}, "raw_record")


# ---------------------------------------------------------------- 10. schema version, shape, embedded M5 state


@pytest.mark.parametrize("version", [None, 0, 2, "1", 1.5, True])
def test_schema_version_is_checked_first(version):
    state = dict(reviewed(), team_schema_version=version, workflow={"not": "a state"})
    invalid(state, "unsupported team state team_schema_version")
    del state["team_schema_version"]
    invalid(state, "unsupported team state team_schema_version")


def test_non_mappings_unknown_fields_and_missing_identity_are_rejected():
    for bad in (None, [], "state", 3):
        invalid(bad, "must be a mapping")
    invalid(dict(reviewed(), correlation_id="abc"), "correlation_id")
    invalid(dict(reviewed(), approved=True), "approved")
    for field in ("run_id", "record_id", "workflow"):
        state = reviewed()
        del state[field]
        invalid(state, field)


@pytest.mark.parametrize(("field", "value"), [("team_status", "approved"), ("team_status", None),
                                              ("handoffs", None), ("reviews", "pass"), ("overlay", "yes"),
                                              ("team_errors", [{"step": "Procurement", "kind": "x"}]),
                                              ("team_errors", [{"step": "procurement"}]), ("draft_hash", "abc")])
def test_invalid_field_values_are_rejected(field, value):
    invalid(dict(reviewed(), **{field: value}), field)


def test_ids_must_agree_everywhere():
    state = reviewed()
    other = st.run_id_for("PLANTGUARD-77777")
    invalid(dict(state, run_id=other), "run_id does not belong to record_id")
    invalid(dict(state, run_id=other, record_id="PLANTGUARD-77777"), "belongs to another run or record")
    invalid(dict(state, record_id="PLANTGUARD-77777"), "run_id does not belong to record_id")


def test_the_embedded_state_is_validated_by_m5_and_cannot_be_extended():
    state = reviewed()
    for mutate, match in ((lambda w: w.update(schema_version=2), "schema_version"),
                          (lambda w: w.update(team_note="extra"), "team_note"),
                          (lambda w: w.update(procurement_draft={}), "procurement_draft"),
                          (lambda w: w.update(recommendation_hash="0" * 64), "recommendation_hash does not match"),
                          (lambda w: w.update(route="auto_log", approval_status="pending"), "takes no approval"),
                          (lambda w: w["asset"].update(criticality="A"), "auto_log needs a known criticality-C asset"),
                          (lambda w: w.update(risk_reasons=[]), "needs at least one reason code")):
        broken = copy.deepcopy(state)
        mutate(broken["workflow"])
        invalid(broken, match)
        with pytest.raises(st.StateError):
            st.validate_state(broken["workflow"])
    invalid(dict(state, workflow=None), "workflow")
    invalid(dict(state, workflow=[]), "workflow")


def test_m5_state_module_is_embedded_not_redefined():
    assert tm.Route is st.Route and tm.RunStatus is st.RunStatus and tm.Recommendation is st.Recommendation
    assert tm.validate_state is st.validate_state and tm.recommendation_hash is st.recommendation_hash
    assert tm.canonical_json is st.canonical_json and tm.run_id_for is st.run_id_for
    assert set(tm.TeamStateDict.__annotations__) == set(tm.TeamState.model_fields)
    assert not set(tm.TeamState.model_fields) & (set(st.WorkflowState.model_fields) - {"run_id", "record_id"})


# ---------------------------------------------------------------- 11. overlay and auto-log interception


def test_overlay_shape_is_accepted_by_the_unmodified_m5_validator():
    for rules in (("m6_procurement_requires_approval",), ("m6_reviewer_escalation",),
                  ("m6_reviewer_escalation", "m6_procurement_requires_approval")):
        kind = "escalate" if "m6_reviewer_escalation" in rules else "pass"
        lines = [line()] if "m6_procurement_requires_approval" in rules else []
        state = overlaid(lines, rules, kind)
        workflow = st.validate_state(state["workflow"])
        assert workflow.route is st.Route.HUMAN_APPROVAL and workflow.approval_status is st.ApprovalStatus.PENDING
        assert workflow.asset.criticality == "C" and set(rules) <= set(workflow.risk_reasons)
        assert tm.validate_team_state(state).overlay.rules == tuple(tm.OverlayRule(rule) for rule in rules)


def test_overlay_only_ever_turns_auto_log_into_human_approval():
    assert tm.Overlay.model_fields["original_route"].annotation.__args__ == ("auto_log",)
    for route in ("human_approval", "clarify", "refuse"):
        rejects(tm.Overlay, {"rules": ["m6_reviewer_escalation"], "original_route": route}, "original_route")
    rejects(tm.Overlay, {"rules": []}, "rules")
    rejects(tm.Overlay, {"rules": ["m6_reviewer_escalation", "m6_reviewer_escalation"]}, "cannot repeat")
    rejects(tm.Overlay, {"rules": ["m6_downgrade"]}, "rules")
    overlay = {"rules": ["m6_procurement_requires_approval"], "original_route": "auto_log"}
    invalid(dict(reviewed(lines=[line()]), overlay=overlay), "only ever turns auto_log into human_approval")
    for build in (clarified, refused):
        invalid(dict(build(), overlay=overlay), "skips procurement and review|only ever turns")


def test_overlay_record_and_m6_reason_codes_must_agree():
    invalid(dict(overlaid(), overlay=None), "needs the overlay record")
    state = overlaid()
    state["overlay"]["rules"] = ["m6_reviewer_escalation"]
    invalid(state, "must equal the M6 reason codes")
    state = reviewed(human_routed(), [line()])
    state["overlay"] = {"rules": ["m6_procurement_requires_approval"], "original_route": "auto_log"}
    invalid(state, "must equal the M6 reason codes")


def test_each_overlay_rule_needs_its_cause():
    invalid(overlaid(rules=("m6_reviewer_escalation",), kind="pass"), "needs an escalate verdict")
    invalid(overlaid(lines=[], rules=("m6_procurement_requires_approval",)), "needs a draft with purchase lines")
    state = overlaid()
    state.update(reviews=[], handoffs=chain(*FIRST_PASS[:3]))
    invalid(state, "after the reviewer's final verdict")


def test_no_auto_log_with_purchase_lines_or_without_a_pass():
    def logged(state):
        workflow = state["workflow"]
        workflow.update(status="completed", outcome="logged", actions=[m5.action(workflow, "log_minor_issue")])
        state["team_status"] = "completed"
        return state

    assert tm.validate_team_state(auto_logged()).workflow_state.outcome is st.Outcome.LOGGED
    invalid(logged(reviewed(lines=[line()])), "auto-log needs a pass verdict and a draft without purchase lines")
    invalid(logged(reviewed(kind="escalate")), "auto-log needs a pass verdict")
    unreviewed = logged(reviewed())
    unreviewed["reviews"] = []
    invalid(unreviewed, "needs the reviewer's final verdict first")
    pending_revision = logged(reviewed())
    pending_revision["reviews"] = [verdict("revise", pending_revision["workflow"], pending_revision["procurement_draft"])]
    invalid(pending_revision, "needs the reviewer's final verdict first")


def test_a_draft_with_lines_is_stored_before_the_review_request():
    state = awaiting()
    state["draft_stored"] = None
    invalid(state, "stored before the review request")
    no_review = awaiting()
    no_review.update(reviews=[], overlay=None)
    no_review["workflow"]["risk_reasons"] = ["minor_c_asset"]
    invalid(no_review, "needs the reviewer's final verdict first|after the reviewer's final verdict")


def test_human_approval_without_purchase_lines_needs_no_stored_draft():
    workflow = m5.awaiting()
    record = draft(workflow)
    state = team(workflow, handoffs=chain(*FIRST_PASS), evidence=evidence(workflow), procurement_draft=record,
                 draft_hash=tm.draft_hash(record), reviews=[verdict("pass", workflow, record)],
                 team_status="awaiting_approval")
    model = tm.validate_team_state(state)
    assert model.overlay is None and model.draft_stored is None and model.workflow_state.asset.criticality == "A"


# ---------------------------------------------------------------- 12. reviews in the state


def test_review_order_and_count():
    state = revised_and_escalated()
    third = dict(state, reviews=state["reviews"] + [verdict("escalate", state["workflow"], state["procurement_draft"], attempt=2)])
    invalid(third, "reviews")
    invalid(dict(state, reviews=list(reversed(state["reviews"]))), "attempt 1, then attempt 2")
    twice = reviewed()
    twice["reviews"] = [verdict("pass", twice["workflow"], twice["procurement_draft"]),
                        verdict("escalate", twice["workflow"], twice["procurement_draft"], attempt=2)]
    invalid(twice, "only follows a revise verdict")
    early = reviewed()
    early["reviews"] = [verdict("revise", early["workflow"], early["procurement_draft"]),
                        verdict("escalate", early["workflow"], early["procurement_draft"], attempt=2)]
    invalid(early, "needs the revision handoff")
    invalid(dict(state, reviews=[state["reviews"][1]]), "attempt 1, then attempt 2|needs the revise verdict")
    late = reviewed(kind="escalate")
    late["reviews"][0]["attempt"] = 2
    invalid(late, "attempt 1, then attempt 2")
    unrequested = dict(reviewed(), handoffs=chain(*FIRST_PASS, (REV, PROC)), revision_count=1, attempt=2, reviews=[])
    invalid(unrequested, "needs the revise verdict that requested it")
    invalid(team(m5.with_recommendation(), reviews=[verdict()]), "needs a routed workflow state")


def test_a_revise_verdict_leaves_the_review_open():
    state = reviewed(lines=[line()], kind="revise")
    model = tm.validate_team_state(state)
    assert model.final_review is None and model.reviews[0].revise_role is tm.TeamRole.PROCUREMENT
    assert tm.team_output(state).final_verdict is None


def test_the_final_review_is_bound_to_the_recommendation_and_the_draft():
    state = reviewed(lines=[line()])
    for overrides in ({"draft_hash": "0" * 64}, {"draft_hash": None}, {"recommendation_hash": "0" * 64},
                      {"recommendation_hash": None}):
        broken = copy.deepcopy(state)
        broken["reviews"][0].update(overrides)
        invalid(broken, "not bound to this recommendation and draft")
    swapped = copy.deepcopy(state)
    other = draft(swapped["workflow"], [line(quantity=5, line_total_inr=47500)])
    swapped.update(procurement_draft=other, draft_hash=tm.draft_hash(other))
    invalid(swapped, "not bound to this recommendation and draft")


def test_a_draft_with_a_blocking_note_cannot_be_passed():
    workflow = auto_routed()
    blocked = {"notes": [note()]}
    invalid(reviewed(workflow, kind="pass", **blocked), "cannot be passed")
    invalid(reviewed(auto_routed(), notes=[note("cannot_evaluate", code="lookup_failed")]), "cannot be passed")
    escalated = tm.validate_team_state(reviewed(auto_routed(), kind="escalate", **blocked))
    assert escalated.final_review.verdict is tm.Verdict.ESCALATE and escalated.procurement_draft.blocking_notes
    dropped = reviewed(auto_routed(), notes=[note("line_dropped", code="asset_class_mismatch")])
    assert tm.validate_team_state(dropped).final_review.verdict is tm.Verdict.PASS


# ---------------------------------------------------------------- 13. clarify and refuse skip the later roles


@pytest.mark.parametrize("build", [clarified, refused])
def test_clarify_and_refuse_have_no_draft_review_or_later_handoff(build):
    state = build()
    assert tm.validate_team_state(state).procurement_draft is None
    workflow = state["workflow"]
    invalid(dict(state, reviews=[verdict("escalate", workflow)]), "skips procurement and review")
    if workflow["recommendation_hash"]:
        record = draft(workflow)
        invalid(dict(state, procurement_draft=record, draft_hash=tm.draft_hash(record)), "skips procurement and review")
        invalid(dict(state, handoffs=chain(*FIRST_PASS[:3])), "skips procurement and review")
        invalid(dict(state, handoffs=chain(*FIRST_PASS)), "skips procurement and review")


# ---------------------------------------------------------------- 14. stored draft and purchase record


def test_stored_draft_reference_rules():
    state = awaiting()
    assert tm.validate_team_state(state).draft_stored.verdict is tm.StoredVerdict.PASS
    for overrides, match in (({"verdict": "escalated"}, "must be the reviewer's final verdict"),
                             ({"draft_hash": "0" * 64}, "not this run's draft"),
                             ({"run_id": st.run_id_for("PLANTGUARD-77777")}, "not this run's draft"),
                             ({"verdict": "approved"}, "verdict"), ({"status": "updated"}, "status")):
        broken = copy.deepcopy(state)
        broken["draft_stored"].update(overrides)
        invalid(broken, match)
    stored = {"run_id": state["run_id"], "draft_hash": tm.draft_hash(draft(state["workflow"])), "verdict": "pass",
              "status": "created"}
    empty = reviewed(human_routed())
    invalid(dict(empty, draft_stored=dict(stored, draft_hash=empty["draft_hash"])), "only a draft with purchase lines")


def test_an_escalated_draft_is_stored_as_not_passed_and_can_never_become_a_record():
    state = overlaid(rules=("m6_reviewer_escalation", "m6_procurement_requires_approval"), kind="escalate")
    workflow = state["workflow"]
    workflow.update(status="awaiting_approval", actions=[m5.action(workflow, "request_human_review")])
    state.update(team_status="awaiting_approval",
                 draft_stored={"run_id": state["run_id"], "draft_hash": state["draft_hash"], "verdict": "escalated",
                               "status": "created"})
    assert tm.validate_team_state(state).draft_stored.verdict is tm.StoredVerdict.ESCALATED
    invalid(dict(state, draft_stored=dict(state["draft_stored"], verdict="pass")), "must be the reviewer's final verdict")
    workflow.update(approval_status="approved", approval=m5.decision(workflow), status="completed",
                    outcome="approved_recorded", actions=workflow["actions"] + [m5.action(workflow, "approved")])
    state["team_status"] = "completed"
    assert tm.validate_team_state(state).purchase_record is None  # the approval covers the recommendation only
    invalid(dict(state, purchase_record=purchase_ref(state)), "needs the stored draft that the reviewer passed")


def test_purchase_record_needs_approval_a_passed_stored_draft_and_matching_hashes():
    model = tm.validate_team_state(purchased())
    assert model.purchase_record.kind is tm.RecordKind.PURCHASE_ORDER and model.purchase_record.total_inr == 38000
    invalid(dict(awaiting(), purchase_record=purchase_ref(awaiting())), "needs an approved M5 state")
    rejected = awaiting()
    workflow = rejected["workflow"]
    workflow.update(approval_status="rejected", approval=m5.decision(workflow, "reject"), status="completed",
                    outcome="rejected")
    rejected["team_status"] = "completed"
    assert tm.validate_team_state(rejected).purchase_record is None
    invalid(dict(rejected, purchase_record=purchase_ref(rejected)), "needs an approved M5 state")
    unstored = approved()
    invalid(dict(unstored, draft_stored=None, purchase_record=purchase_ref(unstored)),
            "stored before the review request|needs the stored draft")


@pytest.mark.parametrize(("overrides", "match"), [
    ({"draft_hash": "0" * 64}, "purchase_key does not belong"),
    ({"purchase_key": "0" * 64}, "purchase_key does not belong"),
    ({"recommendation_hash": "0" * 64}, "not bound to this run, record, recommendation and draft"),
    ({"total_inr": 38001}, "does not match the draft"),
    ({"kind": "purchase_requisition"}, "kind does not match the total"),
    ({"required_authorisation": "plant_head"}, "required_authorisation does not match the total"),
    ({"total_inr": 0}, "total_inr"), ({"status": "pending"}, "status"), ({"approved_by": "Asha Rao"}, "approved_by")])
def test_purchase_record_reference_rules(overrides, match):
    state = approved()
    invalid(dict(state, purchase_record=purchase_ref(state, **overrides)), match)


def test_a_purchase_record_for_another_draft_of_the_run_is_refused():
    state = approved()
    other = draft(state["workflow"], [line(quantity=5, line_total_inr=47500)])
    ref = purchase_ref(state, draft_hash=tm.draft_hash(other), total_inr=47500,
                       purchase_key=tm.purchase_key_for(state["run_id"], tm.draft_hash(other)))
    invalid(dict(state, purchase_record=ref), "not bound to this run, record, recommendation and draft")


def test_a_requisition_above_the_threshold_is_referenced_as_a_requisition():
    state = overlaid(lines=[priced(200_001)])
    workflow = state["workflow"]
    workflow.update(status="awaiting_approval", actions=[m5.action(workflow, "request_human_review")])
    workflow.update(approval_status="approved", approval=m5.decision(workflow), status="completed",
                    outcome="approved_recorded", actions=workflow["actions"] + [m5.action(workflow, "approved")])
    state.update(team_status="completed", draft_stored={"run_id": state["run_id"], "draft_hash": state["draft_hash"],
                                                        "verdict": "pass", "status": "existing"})
    state["purchase_record"] = purchase_ref(state, status="existing")
    record = tm.validate_team_state(state).purchase_record
    assert record.kind is tm.RecordKind.PURCHASE_REQUISITION
    assert record.required_authorisation is tm.RequiredAuthorisation.MAINTENANCE_MANAGER
    assert record.status is st.ActionStatus.EXISTING


# ---------------------------------------------------------------- 15. status and errors


def test_team_status_must_agree_with_the_embedded_state():
    invalid(dict(reviewed(), team_status="completed"), "needs a completed workflow state")
    invalid(dict(reviewed(), team_status="awaiting_approval"), "awaits approval exactly when")
    invalid(dict(awaiting(), team_status="running"), "awaits approval exactly when")
    invalid(dict(reviewed(), team_status="failed"), "a failed team run needs at least one error")
    failed = dict(reviewed(), team_status="failed",
                  team_errors=[{"step": "procurement", "kind": "lookup_unavailable", "detail": "MCP server did not start"}])
    assert tm.validate_team_state(failed).team_errors[0].kind == "lookup_unavailable"
    m5_failed = m5.with_intake()
    m5_failed.update(status="failed", errors=[{"node": "context", "kind": "lookup_error", "detail": "repository unavailable"}])
    invalid(team(m5_failed), "makes the team run failed")
    assert tm.validate_team_state(team(m5_failed, team_status="failed")).team_status is st.RunStatus.FAILED


def test_team_error_rules():
    assert tm.TeamError(step="procurement", kind="lookup_failed").detail is None
    for record in ({"step": "procurement"}, {"kind": "x"}, {"step": "Procurement", "kind": "x"},
                   {"step": "procurement", "kind": "x", "detail": ""},
                   {"step": "procurement", "kind": "x", "detail": "d" * 301},
                   {"step": "procurement", "kind": "x", "traceback": "..."}):
        rejects(tm.TeamError, record)
    too_many = dict(reviewed(), team_status="failed", team_errors=[{"step": "procurement", "kind": "x"}] * 51)
    invalid(too_many, "team_errors")


def test_models_are_frozen():
    model = tm.validate_team_state(purchased())
    for target, field in ((model, "attempt"), (model.procurement_draft, "total_inr"), (model.reviews[0], "verdict"),
                          (model.handoffs[0], "seq"), (model.purchase_record, "status"), (model.overlay, "rules")):
        with pytest.raises(ValidationError):
            setattr(target, field, None)


def test_validation_does_not_change_its_input():
    state = purchased()
    before = copy.deepcopy(state)
    tm.validate_team_state(state)
    tm.team_output(state)
    assert state == before


# ---------------------------------------------------------------- 16. run output


def test_run_output_summarises_a_purchased_run_without_adding_facts():
    state = purchased()
    output = tm.team_output(state)
    assert (output.team_status, output.route, output.approval_status, output.outcome) == (
        st.RunStatus.COMPLETED, st.Route.HUMAN_APPROVAL, st.ApprovalStatus.APPROVED, st.Outcome.APPROVED_RECORDED)
    assert output.final_verdict is tm.Verdict.PASS and output.review_reason_codes == ()
    assert output.overlay_rules == (tm.OverlayRule.PROCUREMENT_REQUIRES_APPROVAL,)
    assert (output.handoff_count, output.revision_count, output.draft_line_count, output.draft_total_inr) == (4, 0, 1, 38000)
    assert output.draft_hash == state["draft_hash"] and output.purchase_record.purchase_key == state["purchase_record"]["purchase_key"]
    assert output.recommendation_hash == state["workflow"]["recommendation_hash"]
    assert tm.TeamRunOutput.model_validate_json(output.model_dump_json()) == output
    assert "approver" not in output.model_dump(mode="json") and "raw_record" not in output.model_dump(mode="json")


def test_run_output_for_other_outcomes():
    initial = tm.team_output(tm.initial_team_state(m5.raw_record()))
    assert (initial.route, initial.final_verdict, initial.draft_hash, initial.draft_total_inr) == (None, None, None, None)
    assert tm.team_output(auto_logged()).outcome is st.Outcome.LOGGED
    assert tm.team_output(clarified()).route is st.Route.CLARIFY and tm.team_output(refused()).route is st.Route.REFUSE
    escalated = tm.team_output(revised_and_escalated())
    assert escalated.final_verdict is tm.Verdict.ESCALATE and escalated.review_reason_codes == ("quantity_mismatch",)
    assert (escalated.handoff_count, escalated.revision_count) == (8, 1)
    assert escalated.overlay_rules == (tm.OverlayRule.REVIEWER_ESCALATION,) and escalated.purchase_record is None


def test_run_output_lists_team_and_workflow_errors():
    m5_failed = m5.with_intake()
    m5_failed.update(status="failed", errors=[{"node": "context", "kind": "lookup_error", "detail": "repository unavailable"}])
    state = team(m5_failed, team_status="failed", team_errors=[{"step": "log_intake", "kind": "role_failed"}])
    output = tm.team_output(state)
    assert [(e.step, e.kind) for e in output.errors] == [("log_intake", "role_failed"), ("context", "lookup_error")]
    with pytest.raises(tm.TeamStateError):
        tm.team_output(dict(state, team_status="running"))


# ---------------------------------------------------------------- 17. the module is a contract and nothing else


def test_module_imports_only_schemas_and_does_no_io():
    tree = ast.parse(Path(tm.__file__).read_text(encoding="utf-8"))
    imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    imported |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert imported == {"__future__", "hashlib", "json", "collections.abc", "enum", "types", "typing", "pydantic",
                        "capstone.schemas.erp", "capstone.schemas.intake", "capstone.schemas.state",
                        "capstone.tools.repository"}
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    names |= {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
              for alias in node.names}
    assert not names & {"open", "Path", "MockApiRepository", "ActionStore", "sqlite3", "exec", "eval",
                        "answer_question", "recommend_node"}


def test_m5_state_module_exports_used_here_are_public():
    tree = ast.parse(Path(tm.__file__).read_text(encoding="utf-8"))
    used = [alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
            and node.module and node.module.startswith("capstone.") for alias in node.names]
    assert used and not [name for name in used if name.startswith("_")]


def test_handoff_combinations_are_closed_under_the_transition_table():
    """Every chain of permitted handoffs the validator accepts stays within the bounds (exhaustive to length 9)."""
    targets = {}
    for source, target in tm.PERMITTED_TRANSITIONS:
        targets.setdefault(source, []).append(target)
    accepted, frontier = [], [[(LI, RAG)]]
    for _ in range(9):
        following = []
        for pairs in frontier:
            state = revised_and_escalated()
            revisions = sum(PURPOSE[pair] == "revision" for pair in pairs)
            state.update(handoffs=chain(*pairs), revision_count=revisions, attempt=min(revisions + 1, 2))
            workflow = auto_routed()
            requested = [verdict("revise", workflow)] if revisions else []
            try:
                tm.TeamState.model_validate(dict(state, reviews=requested, overlay=None, procurement_draft=None,
                                                 draft_hash=None, workflow=workflow))
            except ValidationError:
                continue
            accepted.append(pairs)
            following += [pairs + [(pairs[-1][1], target)] for target in targets.get(pairs[-1][1], [])]
        frontier = following
    assert accepted and max(len(pairs) for pairs in accepted) == tm.MAX_HANDOFFS
    assert all(sum(PURPOSE[pair] == "revision" for pair in pairs) <= tm.MAX_REVISIONS for pairs in accepted)
    assert len(list(itertools.chain.from_iterable(accepted))) > 0
