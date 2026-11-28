"""M6 P5: the procurement store (src/capstone/tools/procurement_actions.py).

Offline; every database, mirror and queue file lives under pytest's temporary directory. The M5 store is the
unmodified one; decisions are written only through its ``record_decision``. Drafts come from the real Procurement
role over stand-in lookups.

What is proven: the approver confirms one exact draft hash before the M5 approval; a purchase record needs all five
bindings (run, record, recommendation hash, draft hash, approver) in the application check AND in the database
trigger; the re-check of stock and orders is made by the store itself, after the approval, for every part of the
stored draft, and is at most 300 seconds old at creation; a part can be in one M6 record only, however much time
passes; a refusal after an approval is ``approved_but_not_created`` and never touches the M5 evidence."""

import ast
import inspect
import json
import re
import sqlite3
import textwrap
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

import procurement_helpers as ph
import team_helpers as th
import test_workflow_actions as ta
import test_workflow_state as ws
from capstone.schemas import team as tm
from capstone.tools import procurement_actions as pa
from capstone.tools import workflow_actions as wa

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "src" / "capstone" / "tools" / "procurement_actions.py").read_text(encoding="utf-8")
ASHA, VIKRAM = ph.ASHA, ph.VIKRAM
OUT = pa.PurchaseOutcome


@pytest.fixture
def env(tmp_path):
    return ph.Env(tmp_path)


def refused(env, run, reason, outcome=OUT.APPROVED_BUT_NOT_CREATED, store=None):
    """One creation attempt that must be refused with ``reason``: no record, one refusal event, M5 rows untouched."""
    before, events = env.m5_rows(), env.count("m6_events")
    result = run.create(store)
    assert (result.outcome, result.reason, result.record, result.created) == (outcome, reason, None, False)
    assert result.explanation == pa.EXPLANATIONS[reason] and result.as_state_ref() is None
    assert env.count("m6_purchase_records") == 0 == env.count("m6_purchase_lines")
    assert env.m5_rows() == before  # the M5 decision and approved action are byte-identical
    last = env.store.events(run.run_id)[-1]
    assert env.count("m6_events") == events + 1 and (last["kind"], last["reason"]) == ("purchase_refused", reason)
    return result


def raw_purchase(env, run, recheck, **overrides):
    """INSERT a purchase record with plain SQL: the application checks are bypassed, only the database decides."""
    values = dict(purchase_key=tm.purchase_key_for(run.run_id, run.draft_hash), run_id=run.run_id,
                  record_id=run.record_id, recommendation_hash=run.recommendation_hash, draft_hash=run.draft_hash,
                  approver=ASHA, kind="purchase_order", total_inr=38000, required_authorisation="automatic",
                  recheck_id=recheck, payload_json="{}", created_at=env.clock.text)
    values.update(overrides)
    env.sql("INSERT INTO m6_purchase_records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", tuple(values.values()))


def recheck_row(env, run):
    """A re-check made by the store for an approved run, without creating the record."""
    return env.store._recheck(env.store.stored_draft(run.run_id), env.m5.decision_for_run(run.run_id))


def db_refuses(match):
    return pytest.raises(sqlite3.IntegrityError, match=match)


# ---------------------------------------------------------------- 1. schema: M6 objects only, M5 untouched


def m5_objects(env):
    return env.sql("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE tbl_name NOT LIKE 'm6\\_%' ESCAPE '\\' "
                   "ORDER BY name"), env.sql("PRAGMA user_version")


def test_initialise_adds_only_m6_objects_and_leaves_every_m5_object_as_it_was(env):
    env.m5.initialize()
    before = m5_objects(env)
    assert env.sql("SELECT name FROM sqlite_master WHERE name LIKE 'm6%'") == []
    env.store.initialize()
    env.store.initialize()  # idempotent
    names = {row[0] for row in env.sql("SELECT name FROM sqlite_master WHERE name LIKE 'm6\\_%' ESCAPE '\\'")}
    assert names >= pa.EXPECTED_M6_OBJECTS and len(pa.EXPECTED_M6_OBJECTS) == len(pa.M6_SCHEMA) == 26
    assert m5_objects(env) == before and before[1] == [(wa.SCHEMA_VERSION,)]
    assert env.rows("m6_meta") == [(1, pa.M6_SCHEMA_VERSION)]
    env.m5.initialize()
    assert env.m5.integrity_violations() == () and env.m5.reconcile().clean


def test_the_m6_store_creates_the_m5_schema_first_on_an_empty_folder(env):
    assert not env.m5.database_path.exists()
    env.store.initialize()
    assert wa.EXPECTED_OBJECTS <= {row[0] for row in env.sql("SELECT name FROM sqlite_master")}
    assert env.m5.log_minor_issue(ta.auto_state()).created  # the unmodified M5 store works on the file


@pytest.mark.parametrize("damage", ["DROP TRIGGER m6_purchase_needs_evidence", "DROP INDEX m6_ux_one_purchase_per_part",
                                    "DROP TRIGGER m6_drafts_no_update", "DROP TABLE m6_events"])
def test_incomplete_m6_objects_make_the_store_unavailable_and_nothing_is_created(env, damage):
    run = env.approved()
    env.sql(damage)
    with pytest.raises(wa.StoreUnavailable):
        run.create()
    assert env.count("m6_purchase_records") == 0
    env.m5.initialize()  # M5 is unaffected


def test_an_unknown_m6_schema_version_is_refused(env):
    env.store.initialize()
    env.tamper("m6_meta", "schema_version = 2")
    with pytest.raises(wa.StoreUnavailable, match="version"):
        env.store.initialize()


@pytest.mark.parametrize("table", ph.M6_TABLES)
@pytest.mark.parametrize("statement", ["UPDATE {t} SET rowid = rowid", "DELETE FROM {t}"])
def test_every_m6_table_is_append_only(env, table, statement):
    run = env.approved()
    assert run.create().created and env.count(table) >= 1
    before = env.rows(table)
    with db_refuses("append_only"):
        env.sql(statement.format(t=table))
    assert env.rows(table) == before


def test_the_duplicate_rule_has_no_time_condition_and_the_thresholds_come_from_the_contract(env):
    env.store.initialize()
    (index_sql,) = env.sql("SELECT sql FROM sqlite_master WHERE name = 'm6_ux_one_purchase_per_part'")[0]
    assert index_sql == "CREATE UNIQUE INDEX m6_ux_one_purchase_per_part ON m6_purchase_lines(part_number)"
    lines_sql = env.sql("SELECT sql FROM sqlite_master WHERE name = 'm6_purchase_lines'")[0][0]
    assert not re.search(r"created_at|julianday|days|expire|WHERE", lines_sql + index_sql, re.I)
    assert "julianday" not in SOURCE and "DUPLICATE_WINDOW_DAYS = 30" in SOURCE  # 30 = the lookup argument only
    records_sql = env.sql("SELECT sql FROM sqlite_master WHERE name = 'm6_purchase_records'")[0][0]
    assert f"total_inr <= {tm.PURCHASE_ORDER_LIMIT_INR})" in records_sql
    assert f"total_inr > {tm.MAINTENANCE_MANAGER_LIMIT_INR})" in records_sql
    assert pa.RECHECK_VALID_SECONDS == 300


def test_the_store_is_built_on_the_m5_store_and_the_two_lookups(env):
    with pytest.raises(TypeError):
        pa.ProcurementStore(object())
    with pytest.raises(TypeError):
        pa.ProcurementStore(env.m5, object())
    assert pa.ProcurementStore(env.m5).lookups is None


# ---------------------------------------------------------------- 2. timestamps


def test_the_canonical_timestamp_is_utc_whole_seconds_and_what_m5_writes(env):
    moment = datetime(2026, 11, 25, 13, 30, 15, 999999, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert pa.canonical_timestamp(moment) == "2026-11-25T08:00:15+00:00" == moment.astimezone(UTC).isoformat(timespec="seconds")
    assert pa.parse_timestamp("2026-11-25T08:00:15+00:00") == datetime(2026, 11, 25, 8, 0, 15, tzinfo=UTC)
    assert env.m5._now() == env.store._now() == "2026-11-25T08:00:00+00:00"
    with pytest.raises(ValueError):
        pa.canonical_timestamp(datetime(2026, 11, 25, 8, 0))  # naive


@pytest.mark.parametrize("bad", ["2026-11-25T08:00:00", "2026-11-25T08:00:00Z", "2026-11-25T08:00:00.000+00:00",
                                 "2026-11-25T13:30:00+05:30", "2026-11-25", "2026-11-25 08:00:00+00:00",
                                 "2026-13-25T08:00:00+00:00", "2026-11-25T24:00:00+00:00", "yesterday at noon, I think",
                                 "", None, 20261125, datetime(2026, 11, 25, tzinfo=UTC)])
def test_anything_but_the_canonical_form_is_refused_by_the_validator(bad):
    with pytest.raises(ValueError):
        pa.parse_timestamp(bad)


def test_string_order_equals_time_order_across_day_month_and_year_boundaries():
    moments = [datetime(2026, 11, 25, 23, 59, 59, tzinfo=UTC) + timedelta(seconds=step)
               for step in (0, 1, 2, 86400, 6 * 86400, 37 * 86400, 400 * 86400, 3653 * 86400)]
    texts = [pa.canonical_timestamp(moment) for moment in moments]
    assert texts == sorted(texts) and len(set(texts)) == len(texts)
    assert [pa.parse_timestamp(text) for text in texts] == moments


@pytest.mark.parametrize("bad", ["2026-11-25T08:00:00", "2026-11-25T08:00:00Z", "2026-11-25T13:30:00+05:30",
                                 "2026-11-25T08:00:00.5+00:00", "2026-11-25", "now", ""])
def test_a_malformed_time_cannot_be_stored_even_past_the_application(env, bad):
    run = env.run()
    run.store_draft()
    with db_refuses("CHECK"):
        env.sql("INSERT INTO m6_events (run_id, kind, at) VALUES (?, 'draft_stored', ?)", (run.run_id, bad))
    with db_refuses("CHECK"):
        env.sql("INSERT INTO m6_drafts VALUES (?,?,?,?,?,?,?)",
                ("RUN-000000000000", "X", "a" * 64, "b" * 64, "{}", "pass", bad))


def test_every_time_the_store_writes_is_canonical(env):
    run = env.approved()
    env.erp.orders[th.P1] = [th.order()]
    refused(env, run, "recheck_not_verified")
    env.erp.orders.clear()
    assert run.create().created
    times = ([r[6] for r in env.rows("m6_drafts")] + [r[5] for r in env.rows("m6_confirmations")]
             + [t for r in env.rows("m6_rechecks") for t in r[7:9]] + [r[11] for r in env.rows("m6_purchase_records")]
             + [r[6] for r in env.rows("m6_events")])
    assert len(times) == 11 and all(pa.canonical_timestamp(pa.parse_timestamp(t)) == t for t in times)


# ---------------------------------------------------------------- 3. the stored draft


def test_a_draft_is_stored_once_in_canonical_form_with_its_hash(env):
    run = env.run()
    result = run.store_draft()
    assert result.created and result.record.draft == run.draft and result.record.verdict is tm.StoredVerdict.PASS
    ((run_id, record_id, rec_hash, digest, text, verdict, created_at),) = env.rows("m6_drafts")
    assert (run_id, record_id, rec_hash, digest, verdict) == (*run.ids, "pass") and created_at == env.clock.text
    assert text == ws.st.canonical_json(run.draft.model_dump(mode="json")) and digest == tm.draft_hash(json.loads(text))
    assert tm.StoredDraftRef.model_validate(result.as_state_ref()).status.value == "created"
    assert [(e["kind"], e["draft_hash"]) for e in env.store.events()] == [("draft_stored", run.draft_hash)]
    assert env.store.stored_draft(run.run_id) == result.record and env.store.stored_draft("RUN-000000000000") is None


def test_the_same_draft_again_returns_the_stored_one_whatever_the_key_order(env):
    run = env.run()
    run.store_draft()
    env.clock.advance(60)
    shuffled = json.loads(json.dumps(run.team, sort_keys=True, indent=3))
    shuffled["procurement_draft"] = dict(reversed(list(shuffled["procurement_draft"].items())))
    again = env.store.store_draft(shuffled)
    assert again.created is False and again.record.created_at == pa.canonical_timestamp(ph.T0)
    assert again.as_state_ref()["status"] == "existing" and env.count("m6_drafts") == 1 == env.count("m6_events")


def test_a_different_draft_for_the_run_is_a_conflict_and_changes_nothing(env):
    run = env.run()
    run.store_draft()
    before = env.rows("m6_drafts")
    other = th.changed_line(run.draft, quantity=5)
    with pytest.raises(pa.DraftConflict) as error:
        env.store.store_draft(ph.team_state(run.state, other))
    assert error.value.code == "draft_conflict" and env.rows("m6_drafts") == before and env.count("m6_events") == 1


def test_only_a_reviewed_draft_with_lines_of_a_pending_run_is_stored(env):
    run = env.run()
    env.store.initialize()
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.store_draft({**run.team, "reviews": []})
    assert error.value.code == "review_not_final"
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.store_draft({**run.team, "run_id": "RUN-000000000000"})
    assert error.value.code == "invalid_team_state"
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.store_draft({**run.team, "procurement_draft": None, "draft_hash": None,
                               "reviews": [ph.review(run.state, None)]})
    assert error.value.code == "draft_without_lines"
    empty = ph.Env(env.folder / "other", parts={th.P1: th.stocked(th.P1), th.P2: th.stocked()}).run()
    assert not empty.draft.has_lines
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.store_draft(empty.team)
    assert error.value.code == "draft_without_lines"
    auto = th.workflow(th.recommendation(text=run.state["recommendation"]["text"]))  # routed auto_log, not pending
    team = {**tm.initial_team_state(auto["raw_record"]), "workflow": auto, "evidence": ph.evidence(auto, (th.P1, th.P2)),
            "procurement_draft": run.draft.model_dump(mode="json"), "draft_hash": run.draft_hash,
            "reviews": [ph.review(auto, run.draft_hash)]}
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.store_draft(team)
    assert error.value.code == "not_pending_human_approval"
    assert env.count("m6_drafts") == 0 == env.count("m6_events")


def test_no_draft_can_be_added_once_the_run_has_a_decision(env):
    run = env.run()
    run.request_review()
    run.decide()  # approved through M5 alone
    with pytest.raises(pa.ProcurementRejected) as error:
        run.store_draft()
    assert error.value.code == "draft_after_decision" and env.count("m6_drafts") == 0
    with db_refuses("m6_draft_after_decision"):  # and the database says the same without the application
        env.sql("INSERT INTO m6_drafts VALUES (?,?,?,?,?,?,?)", (*run.ids, "{}", "pass", env.clock.text))
    result = run.create()
    assert (result.outcome, result.reason) == (OUT.NOTHING_TO_CREATE, "draft_missing") and env.count("m6_events") == 0


def test_an_escalated_draft_is_stored_as_escalated_and_can_never_be_confirmed_or_purchased(env):
    run = env.run(verdict="escalate")
    assert run.store_draft().record.verdict is tm.StoredVerdict.ESCALATED
    run.request_review()
    shown = env.store.approval_presentation(run.run_id)
    assert shown.can_confirm is False and "cannot be confirmed" in shown.text
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm()
    assert error.value.code == "draft_not_passed" and env.count("m6_confirmations") == 0
    with db_refuses("m6_confirmation_without_passed_draft"):
        env.sql("INSERT INTO m6_confirmations VALUES (?,?,?,?,?,?)", (*run.ids, ASHA, env.clock.text))
    env.clock.advance(5)
    run.decide()
    env.clock.advance(5)
    refused(env, run, "draft_not_passed")
    with db_refuses("m6_recheck_without_passed_draft"):
        env.sql("INSERT INTO m6_rechecks (run_id, record_id, draft_hash, outcome, reason_codes_json, parts_json, "
                "checked_at, valid_until) VALUES (?,?,?,'verified','[]','[]',?,?)",
                (run.run_id, run.record_id, run.draft_hash, env.clock.text,
                 pa.canonical_timestamp(env.clock.now + timedelta(seconds=300))))


def altered(run, **line):
    data = run.draft.model_dump(mode="json")
    data["lines"][0].update(line)
    return data


def consistent(run, **line):
    return th.changed_line(run.draft, **line).model_dump(mode="json")


TAMPERINGS = {
    "quantity_only": (lambda run: altered(run, quantity=40), "draft_invalid"),
    "quantity_and_totals": (lambda run: consistent(run, quantity=5), "draft_hash_mismatch"),
    "price": (lambda run: consistent(run, unit_cost_inr=1), "draft_hash_mismatch"),
    "part_number": (lambda run: altered(run, part_number=th.P3), "draft_hash_mismatch"),
    "supplier": (lambda run: altered(run, supplier_id="VPW-SUP-009"), "draft_hash_mismatch"),
    "not_a_draft": (lambda run: {"lines": "all of them"}, "draft_invalid"),
}


@pytest.mark.parametrize("name", TAMPERINGS)
def test_a_stored_draft_altered_outside_the_module_is_detected_and_never_purchased(env, name):
    run = env.approved()
    change, code = TAMPERINGS[name]
    env.tamper("m6_drafts", "draft_json = ?", (ws.st.canonical_json(change(run)),))
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.stored_draft(run.run_id)
    assert error.value.code == code
    with pytest.raises(pa.ProcurementRejected):
        env.store.approval_presentation(run.run_id)
    refused(env, run, code)
    assert env.store.integrity_violations() == (f"draft:{run.run_id}:{code}",)
    assert env.erp.called("find_spare_parts")[-1:] == [{"part_number": th.P2}]  # no lookup after the tampering


def test_a_stored_draft_that_is_not_canonical_text_or_not_bound_to_its_row_is_refused(env):
    run = env.approved()
    env.tamper("m6_drafts", "draft_json = ?", (json.dumps(run.draft.model_dump(mode="json"), indent=1),))
    refused(env, run, "draft_not_canonical")
    other = ph.Env(env.folder / "b")
    run = other.approved()
    other.tamper("m6_drafts", "record_id = 'PLANTGUARD-00077'")
    refused(other, run, "draft_binding_mismatch")


def test_a_draft_swapped_together_with_its_hash_still_fails_every_later_binding(env):
    run = env.approved()
    forged = th.changed_line(run.draft, quantity=40)
    env.tamper("m6_drafts", "draft_json = ?, draft_hash = ?",
               (ws.st.canonical_json(forged.model_dump(mode="json")), tm.draft_hash(forged)))
    assert env.store.stored_draft(run.run_id).draft == forged  # internally consistent now
    refused(env, run, "confirmation_for_other_draft")  # ...but the approver confirmed another hash
    recheck = None
    with db_refuses("m6_confirmation_missing"):
        raw_purchase(env, run, recheck, draft_hash=tm.draft_hash(forged))


# ---------------------------------------------------------------- 4. presentation and exact-hash confirmation


def test_the_approver_is_shown_the_complete_draft_and_its_recomputed_hash(env):
    run = env.run()
    run.store_draft()
    shown = env.store.approval_presentation(run.run_id)
    line, stock = run.draft.lines[0], run.draft.in_stock[0]
    for expected in (run.run_id, run.record_id, run.recommendation_hash, run.draft_hash, line.part_number,
                     line.description, f"quantity {line.quantity} x INR 9,500 = INR 38,000", line.supplier_id,
                     f"lead time {line.lead_time_days} days", f"on hand {line.on_hand}, reorder point {line.reorder_point}",
                     f"minimum order quantity {line.min_order_quantity}", stock.part_number, "Total: INR 38,000",
                     "mock purchase_order", "Policy authorisation level: automatic", "Human approval: REQUIRED",
                     "it does not replace your approval", "confirm this hash"):
        assert expected in shown.text
    assert shown.text.count(run.draft_hash) == 1 and shown.can_confirm and shown.draft == run.draft
    assert (shown.run_id, shown.record_id, shown.recommendation_hash, shown.draft_hash) == run.ids
    assert env.store.approval_presentation(run.run_id) == shown  # deterministic, and a read
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.approval_presentation("RUN-000000000000")
    assert error.value.code == "draft_missing"


def test_the_presentation_shows_every_note_and_stops_offering_confirmation_after_a_decision(env):
    run = env.run(parts=(th.P1, th.P2, th.P3), verdict="escalate")  # P3 is not in the inventory: a note, an escalation
    assert [note.part_number for note in run.draft.notes] == [th.P3] and run.draft.has_lines
    run.store_draft()
    assert f"cannot_evaluate / {run.draft.notes[0].code} / {th.P3}" in env.store.approval_presentation(run.run_id).text
    other = ph.Env(env.folder / "b")
    done = other.approved()
    assert other.store.approval_presentation(done.run_id).can_confirm is False


def test_a_confirmation_records_run_record_both_hashes_and_the_approver(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    env.clock.advance(30)
    result = run.confirm()
    assert result.created and env.rows("m6_confirmations") == [(*run.ids, ASHA, env.clock.text)]
    assert env.store.confirmation(run.run_id) == result.record and env.store.confirmation("RUN-000000000000") is None
    assert [e["kind"] for e in env.store.events()] == ["draft_stored", "draft_confirmed"]
    assert env.m5_rows()[0] == []  # a confirmation is not a decision and writes none
    env.clock.advance(30)
    again = run.confirm()
    assert again.created is False and again.record == result.record and env.count("m6_events") == 2


@pytest.mark.parametrize("field, value, code", [
    ("draft_hash", "d" * 64, "confirmation_for_other_draft"),
    ("draft_hash", "", "confirmation_for_other_draft"),
    ("recommendation_hash", "e" * 64, "confirmation_for_other_run"),
    ("record_id", "PLANTGUARD-00099", "confirmation_for_other_run"),
    ("run_id", "RUN-000000000000", "draft_missing"),
])
def test_a_confirmation_must_name_exactly_the_stored_draft(env, field, value, code):
    run = env.run()
    run.store_draft()
    run.request_review()
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm(**{field: value})
    assert error.value.code == code and env.count("m6_confirmations") == 0 and env.count("m6_events") == 1


def test_the_hash_of_a_changed_draft_cannot_be_confirmed(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    changed = tm.draft_hash(th.changed_line(run.draft, quantity=5))
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm(draft_hash=changed)
    assert error.value.code == "confirmation_for_other_draft"
    with db_refuses("m6_confirmation_without_passed_draft"):
        env.sql("INSERT INTO m6_confirmations VALUES (?,?,?,?,?,?)",
                (run.run_id, run.record_id, run.recommendation_hash, changed, ASHA, env.clock.text))
    for index, value in ((1, "PLANTGUARD-00099"), (2, "e" * 64)):  # another record, another recommendation
        row = [*run.ids, ASHA, env.clock.text]
        row[index] = value
        with db_refuses("m6_confirmation_without_passed_draft"):
            env.sql("INSERT INTO m6_confirmations VALUES (?,?,?,?,?,?)", tuple(row))


@pytest.mark.parametrize("approver", ["", "   ", "Asha\nRao", "Asha\x00", "A" * 101, None, 7])
def test_an_unusable_approver_name_is_refused(env, approver):
    run = env.run()
    run.store_draft()
    run.request_review()
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm(approver)
    assert error.value.code == "invalid_approver" and env.count("m6_confirmations") == 0
    with db_refuses("CHECK"):
        env.sql("INSERT INTO m6_confirmations VALUES (?,?,?,?,?,?)", (*run.ids, "  ", env.clock.text))


def test_the_approver_name_is_trimmed_exactly_as_m5_trims_it(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    assert run.confirm("  Asha Rao ").record.approver == ASHA
    env.clock.advance(5)
    run.decide(approver=" Asha Rao  ")
    env.clock.advance(5)
    assert run.create().created


def test_a_second_approver_cannot_confirm_the_same_draft(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    run.confirm(ASHA)
    with pytest.raises(pa.DraftConflict) as error:
        run.confirm(VIKRAM)
    assert error.value.code == "confirmation_conflict" and env.rows("m6_confirmations")[0][4] == ASHA


def test_a_run_that_is_not_awaiting_a_decision_cannot_be_confirmed(env):
    run = env.run()
    run.store_draft()
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm()
    assert error.value.code == "not_awaiting_decision" and env.count("m6_confirmations") == 0


@pytest.mark.parametrize("choice", ["approve", "reject"])
def test_a_confirmation_cannot_be_attached_to_a_decision_that_already_exists(env, choice):
    run = env.run()
    run.store_draft()
    run.request_review()
    env.clock.advance(5)
    run.decide(choice)  # decided through M5 alone: the approver never named the draft
    before = env.m5_rows()
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm()
    assert error.value.code == "confirmation_after_decision"
    with db_refuses("m6_confirmation_after_decision"):
        env.sql("INSERT INTO m6_confirmations VALUES (?,?,?,?,?,?)", (*run.ids, ASHA, env.clock.text))
    assert env.count("m6_confirmations") == 0 and env.m5_rows() == before
    if choice == "approve":
        refused(env, run, "confirmation_missing")
        assert env.store.reconcile().approved_but_not_created == (run.run_id,)
    else:
        refused(env, run, "run_rejected", OUT.NOT_APPROVED)


# ---------------------------------------------------------------- 5. creation: the application checks


def test_confirmation_then_m5_approval_then_recheck_creates_exactly_one_mock_record(env):
    run = env.approved()
    result = run.create()
    record = result.record
    assert result.outcome is OUT.CREATED and result.created and result.reason is None and result.mirror_ok
    assert (record.run_id, record.record_id, record.recommendation_hash, record.draft_hash) == run.ids
    assert record.purchase_key == tm.purchase_key_for(run.run_id, run.draft_hash) and record.approver == ASHA
    assert (record.kind, record.total_inr, record.required_authorisation) == ("purchase_order", 38000, "automatic")
    assert record.lines == ((th.P1, 4),) and record.created_at == env.clock.text
    decision = env.m5.decision_for_run(run.run_id)
    assert record.payload["mock"] is True and record.payload["human_approval"] == "required_and_recorded"
    assert (record.payload["m5_decision_key"], record.payload["decided_at"]) == (decision.decision_key, decision.decided_at)
    assert record.payload["policy_authorisation_level"] == "automatic"
    assert record.payload["lines"] == [line.model_dump(mode="json") for line in run.draft.lines]
    assert tm.PurchaseRecordRef.model_validate(result.as_state_ref()).status.value == "created"
    assert env.count("m6_purchase_records") == 1 == env.count("m6_purchase_lines") == env.count("m6_rechecks")
    assert [e["kind"] for e in env.store.events()] == ["draft_stored", "draft_confirmed", "purchase_created"]
    assert env.store.purchase_record(run.run_id) == record and env.store.purchase_records() == (record,)
    assert env.store.integrity_violations() == () and env.store.reconcile().clean and env.m5.reconcile().clean
    assert env.store.reconcile().approved_but_not_created == ()


def test_the_sequence_is_confirmation_then_decision_then_recheck_then_creation(env):
    run = env.approved()
    run.create()
    confirmed = env.store.confirmation(run.run_id).confirmed_at
    decided = env.m5.decision_for_run(run.run_id).decided_at
    (recheck,) = env.store.rechecks(run.run_id)
    created = env.store.purchase_record(run.run_id).created_at
    assert confirmed < decided < recheck.checked_at <= created <= recheck.valid_until
    assert pa.parse_timestamp(recheck.valid_until) - pa.parse_timestamp(recheck.checked_at) == timedelta(seconds=300)


def test_nothing_is_created_without_a_human_approval_whatever_else_exists(env):
    run = env.run()
    run.store_draft()
    refused(env, run, "approval_missing", OUT.NOT_APPROVED)  # a reviewer pass is not an approval
    run.request_review()
    run.confirm()
    refused(env, run, "approval_missing", OUT.NOT_APPROVED)  # nor is a confirmation
    env.m5.log_minor_issue(ta.auto_state())  # an automatic M5 action for the same record is not an approval either
    assert env.count("actions") == 2
    refused(env, run, "approval_missing", OUT.NOT_APPROVED)
    assert env.erp.calls == [("find_spare_parts", {"part_number": th.P1}),
                             ("get_open_purchase_orders", {"part_number": th.P1, "raised_within_days": 30}),
                             ("find_spare_parts", {"part_number": th.P2})]  # the drafting only: no re-check was made
    assert env.count("m6_rechecks") == 0


def test_a_rejected_run_never_gets_a_record_and_its_confirmation_is_inert(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    run.confirm()
    env.clock.advance(5)
    run.decide("reject")
    env.clock.advance(5)
    refused(env, run, "run_rejected", OUT.NOT_APPROVED)
    recheck = None
    with db_refuses("m6_approval_evidence_missing"):
        raw_purchase(env, run, recheck)
    assert env.store.reconcile().approved_but_not_created == ()


def test_the_confirmer_must_be_the_approver_of_the_m5_decision(env):
    run = env.approved(approver=ASHA, decider=VIKRAM)
    refused(env, run, "approver_mismatch")
    assert env.count("m6_rechecks") == 0  # refused before any lookup
    with db_refuses("m6_approval_evidence_missing"):  # as the confirmer: the decision is by someone else
        raw_purchase(env, run, None, approver=ASHA)
    with db_refuses("m6_confirmation_missing"):  # as the decider: the confirmation is by someone else
        raw_purchase(env, run, None, approver=VIKRAM)


def test_matching_names_alone_do_not_authorise_a_draft(env):
    """Same approver on a decision and on a record request, but no confirmation of the draft hash: refused."""
    run = env.run()
    run.store_draft()
    run.request_review()
    env.clock.advance(5)
    run.decide(approver=ASHA)
    env.clock.advance(5)
    refused(env, run, "confirmation_missing")
    with db_refuses("m6_confirmation_missing"):
        raw_purchase(env, run, None, approver=ASHA)


@pytest.mark.parametrize("overrides, reason", [
    ({"record_id": "PLANTGUARD-00099"}, "approval_for_other_record"),
    ({"recommendation_hash": "e" * 64}, "approval_for_other_recommendation"),
    ({}, "approved_action_missing"),
])
def test_a_decision_row_that_is_not_the_m5_approval_of_this_run_and_recommendation_is_refused(env, overrides, reason):
    """Decision rows written with plain SQL (never by M5): bound to another record or recommendation, or without the
    M5 approved action that ``record_decision`` always writes with an approval."""
    run = env.run()
    run.store_draft()
    run.request_review()
    run.confirm()
    env.clock.advance(5)
    ta.insert_decision(env.m5, run.state, decided_at=env.clock.text, **overrides)
    env.clock.advance(5)
    refused(env, run, reason)
    assert env.count("m6_rechecks") == 0


def test_an_approval_of_another_run_authorises_nothing(env):
    first, second = env.approved(0, (th.P1, th.P2)), env.run(1, (th.P1, th.P2))
    second.store_draft()
    second.request_review()
    second.confirm()
    refused(env, second, "approval_missing", OUT.NOT_APPROVED)
    with db_refuses("m6_approval_evidence_missing"):
        raw_purchase(env, second, recheck_row(env, first).recheck_id)
    assert first.create().created and env.store.purchase_record(second.run_id) is None


def test_a_changed_draft_cannot_reuse_the_approval(env):
    run = env.approved()
    changed = th.changed_line(run.draft, quantity=5)
    with pytest.raises(pa.ProcurementRejected) as error:
        env.store.store_draft(ph.team_state(run.state, changed))
    assert error.value.code in ("draft_after_decision", "draft_conflict")
    with pytest.raises(pa.ProcurementRejected) as error:
        run.confirm(draft_hash=tm.draft_hash(changed))
    assert error.value.code == "confirmation_for_other_draft"
    recheck = recheck_row(env, run)
    with db_refuses("m6_passed_draft_missing"):
        raw_purchase(env, run, recheck.recheck_id, draft_hash=tm.draft_hash(changed),
                     purchase_key=tm.purchase_key_for(run.run_id, tm.draft_hash(changed)))
    result = run.create()
    assert result.created and result.record.draft_hash == run.draft_hash and result.record.lines == ((th.P1, 4),)


# ---------------------------------------------------------------- 6. creation: the database trigger alone


TRIGGER_CASES = {
    "another_approver": ({"approver": VIKRAM}, "m6_approval_evidence_missing"),
    "another_run": ({"run_id": "RUN-000000000000"}, "m6_approval_evidence_missing"),
    "another_record": ({"record_id": "PLANTGUARD-00099"}, "m6_approval_evidence_missing"),
    "another_recommendation": ({"recommendation_hash": "e" * 64}, "m6_approval_evidence_missing"),
    "another_draft_hash": ({"draft_hash": "d" * 64}, "m6_passed_draft_missing"),
    "no_such_recheck": ({"recheck_id": 999}, "m6_recheck_missing"),
}


@pytest.mark.parametrize("name", TRIGGER_CASES)
def test_the_trigger_alone_enforces_each_binding_when_the_application_is_bypassed(env, name):
    run = env.approved()
    recheck = recheck_row(env, run)
    overrides, message = TRIGGER_CASES[name]
    with db_refuses(message):
        raw_purchase(env, run, recheck.recheck_id, **overrides)
    assert env.count("m6_purchase_records") == 0
    raw_purchase(env, run, recheck.recheck_id)  # control: the untouched row is accepted
    assert env.count("m6_purchase_records") == 1
    with db_refuses("UNIQUE"):  # and only once per run
        raw_purchase(env, run, recheck.recheck_id, purchase_key="f" * 64)


def test_the_trigger_refuses_a_record_before_any_decision_and_without_a_confirmation(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    with db_refuses("m6_approval_evidence_missing"):
        raw_purchase(env, run, None)
    run.confirm()
    with db_refuses("m6_approval_evidence_missing"):
        raw_purchase(env, run, None)
    other = ph.Env(env.folder / "b")
    late = other.run()
    late.store_draft()
    late.request_review()
    late.decide()
    with db_refuses("m6_confirmation_missing"):
        raw_purchase(other, late, None)


def test_a_confirmation_dated_after_the_decision_does_not_satisfy_the_trigger(env):
    run = env.approved()
    env.tamper("m6_confirmations", "confirmed_at = ?", (pa.canonical_timestamp(env.clock.now + timedelta(days=1)),))
    refused(env, run, "confirmation_after_decision")
    with db_refuses("m6_confirmation_missing"):
        raw_purchase(env, run, None)


@pytest.mark.parametrize("total, kind, level", [(38000, "purchase_requisition", "automatic"),
                                                (38000, "purchase_order", "maintenance_manager"),
                                                (38000, "purchase_order", "plant_head"),
                                                (200001, "purchase_order", "automatic"),
                                                (200001, "purchase_requisition", "plant_head"),
                                                (1000001, "purchase_requisition", "maintenance_manager"),
                                                (0, "purchase_order", "automatic"), (-5, "purchase_order", "automatic"),
                                                (38000.5, "purchase_order", "automatic"),
                                                (38000, "gift", "automatic"), (38000, "purchase_order", "nobody")])
def test_a_record_whose_kind_or_level_contradicts_its_total_cannot_exist(env, total, kind, level):
    run = env.approved()
    recheck = recheck_row(env, run)
    with db_refuses("CHECK"):
        raw_purchase(env, run, recheck.recheck_id, total_inr=total, kind=kind, required_authorisation=level)
    assert env.count("m6_purchase_records") == 0


# ---------------------------------------------------------------- 7. policy: kind and level only, never the approval


@pytest.mark.parametrize("total, kind, level", [(199_999, "purchase_order", "automatic"),
                                                (200_000, "purchase_order", "automatic"),
                                                (200_001, "purchase_requisition", "maintenance_manager"),
                                                (1_000_000, "purchase_requisition", "maintenance_manager"),
                                                (1_000_001, "purchase_requisition", "plant_head")])
def test_the_thresholds_choose_kind_and_level_and_never_replace_the_human_approval(tmp_path, total, kind, level):
    env = ph.Env(tmp_path, parts={th.P1: ph.priced(total), th.P2: th.stocked()})
    run = env.run()
    assert (run.draft.total_inr, run.draft.record_kind.value, run.draft.required_authorisation.value) == (total, kind, level)
    run.store_draft()
    run.request_review()
    refused(env, run, "approval_missing", OUT.NOT_APPROVED)  # the lowest level included
    run.confirm()
    env.clock.advance(5)
    run.decide()
    env.clock.advance(5)
    record = run.create().record
    assert (record.total_inr, record.kind, record.required_authorisation) == (total, kind, level)
    assert record.payload["human_approval"] == "required_and_recorded" and record.approver == ASHA
    assert f"Record if approved: mock {kind}" in pa.render_draft(env.store.stored_draft(run.run_id))


def test_two_lines_whose_sum_crosses_the_threshold_give_one_requisition_not_two_orders(tmp_path):
    env = ph.Env(tmp_path, parts={th.P1: ph.priced(150_000), th.P2: ph.priced(150_000, th.P2)})
    run = env.approved()
    record = run.create().record
    assert (record.kind, record.total_inr, record.required_authorisation) == ("purchase_requisition", 300_000,
                                                                              "maintenance_manager")
    assert record.lines == ((th.P1, 1), (th.P2, 1)) and env.count("m6_purchase_records") == 1


# ---------------------------------------------------------------- 8. the re-check: made by the store, never supplied


def test_no_public_method_accepts_a_recheck_result_a_flag_or_a_time(env):
    assert list(inspect.signature(pa.ProcurementStore.ensure_purchase_record).parameters) == ["self", "run_id"]
    public = [name for name, member in inspect.getmembers(pa.ProcurementStore, inspect.isfunction) if not name.startswith("_")]
    assert sorted(public) == ["approval_presentation", "confirm_draft", "confirmation", "ensure_purchase_record", "events",
                              "initialize", "integrity_violations", "purchase_record", "purchase_records",
                              "purchased_part_numbers", "rechecks", "reconcile", "refresh_mirror", "store_draft",
                              "stored_draft"]
    for name in public:
        parameters = set(inspect.signature(getattr(pa.ProcurementStore, name)).parameters)
        assert not parameters & {"recheck", "rechecked", "verified", "outcome", "checked_at", "inventory_checked",
                                 "orders_checked", "parts_checked", "now", "created_at"}, name
    with pytest.raises(TypeError):
        env.store.ensure_purchase_record("RUN-000000000000", {"outcome": "verified"})


def test_the_recheck_looks_up_every_part_of_the_stored_draft_after_the_approval(env):
    run = env.approved()
    drafting = len(env.erp.calls)
    result = run.create()
    assert env.erp.calls[drafting:] == [("find_spare_parts", {"part_number": th.P1}),
                                        ("get_open_purchase_orders", {"part_number": th.P1, "raised_within_days": 30}),
                                        ("find_spare_parts", {"part_number": th.P2})]
    (recheck,) = env.store.rechecks(run.run_id)
    assert result.recheck_id == recheck.recheck_id == result.record.recheck_id and recheck.verified
    assert (recheck.run_id, recheck.record_id, recheck.draft_hash) == (run.run_id, run.record_id, run.draft_hash)
    assert [(p["part_number"], p["role"]) for p in recheck.parts] == [(th.P1, "line"), (th.P2, "in_stock")]
    line = recheck.parts[0]
    assert (line["inventory_lookup"], line["inventory_verified"], line["orders_lookup"], line["orders_complete"],
            line["orders_found"]) == ("find_spare_parts", True, "get_open_purchase_orders", True, 0)
    assert (line["on_hand"], line["reorder_point"], line["unit_cost_inr"], line["codes"]) == (2, 5, 9500, [])
    assert recheck.checked_at >= env.m5.decision_for_run(run.run_id).decided_at


def test_the_recheck_reads_the_stored_draft_not_anything_a_caller_holds(env):
    run = env.approved(parts=(th.P1, th.P2))
    run.draft_hash, run.draft = "0" * 64, None  # whatever the caller's copy says is irrelevant
    result = run.create()
    assert result.created and result.record.draft_hash == env.store.stored_draft(run.run_id).draft_hash != run.draft_hash


RECHECK_FAILURES = {
    "inventory_failure": (lambda e: e.erp.parts.update({th.P1: th.failure("find_spare_parts")}), "stock_lookup_unverified"),
    "inventory_no_reply": (lambda e: e.erp.parts.update({th.P1: None}), "stock_lookup_unverified"),
    "inventory_raises": (lambda e: e.erp.parts.update({th.P1: RuntimeError("boom")}), "stock_lookup_unverified"),
    "inventory_garbage": (lambda e: e.erp.parts.update({th.P1: "all fine, trust me"}), "stock_lookup_unverified"),
    "inventory_ambiguous": (lambda e: e.erp.parts.update({th.P1: [th.part(), th.part()]}), "stock_lookup_unverified"),
    "part_gone": (lambda e: e.erp.parts.pop(th.P1), "stock_lookup_unverified"),
    "price_changed": (lambda e: e.erp.parts.update({th.P1: th.part(unit_cost_inr=9600)}), "price_mismatch"),
    "stock_fell": (lambda e: e.erp.parts.update({th.P1: th.part(on_hand=1)}), "quantity_mismatch"),
    "restocked": (lambda e: e.erp.parts.update({th.P1: th.part(on_hand=9)}), "quantity_mismatch"),
    "supplier_changed": (lambda e: e.erp.parts.update({th.P1: th.part(supplier_id="VPW-SUP-004")}), "line_differs_from_inventory"),
    "lead_time_changed": (lambda e: e.erp.parts.update({th.P1: th.part(lead_time_days=40)}), "line_differs_from_inventory"),
    "other_asset_class": (lambda e: e.erp.parts.update({th.P1: th.part(asset_code="ROBOT-WELD")}), "part_for_other_asset_class"),
    "orders_failure": (lambda e: e.erp.orders.update({th.P1: th.failure("get_open_purchase_orders")}), "order_lookup_unverified"),
    "orders_no_reply": (lambda e: e.erp.orders.update({th.P1: None}), "order_lookup_unverified"),
    "orders_raise": (lambda e: e.erp.orders.update({th.P1: TimeoutError()}), "order_lookup_unverified"),
    "order_now_exists": (lambda e: e.erp.orders.update({th.P1: [th.order()]}), "possible_duplicate_procurement"),
    "in_stock_part_now_low": (lambda e: e.erp.parts.update({th.P2: th.stocked(on_hand=3)}), "stock_status_mismatch"),
    "in_stock_part_changed": (lambda e: e.erp.parts.update({th.P2: th.stocked(on_hand=8)}), "stock_status_mismatch"),
    "in_stock_lookup_fails": (lambda e: e.erp.parts.update({th.P2: th.failure("find_spare_parts")}), "stock_lookup_unverified"),
}


@pytest.mark.parametrize("name", RECHECK_FAILURES)
def test_a_recheck_that_fails_or_disagrees_with_the_approved_draft_prevents_creation(env, name):
    run = env.approved()
    change, code = RECHECK_FAILURES[name]
    change(env)
    result = refused(env, run, "recheck_not_verified")
    (recheck,) = env.store.rechecks(run.run_id)
    assert code in result.recheck_reason_codes and result.recheck_reason_codes == recheck.reason_codes
    assert recheck.outcome == "not_verified" and result.recheck_id == recheck.recheck_id
    assert [p["part_number"] for p in recheck.parts] == [th.P1, th.P2]  # every part was still looked at
    assert env.store.events(run.run_id)[-1]["recheck_id"] == recheck.recheck_id
    with db_refuses("m6_recheck_missing"):  # a not-verified re-check authorises nothing in the database either
        raw_purchase(env, run, recheck.recheck_id)
    assert env.store.stored_draft(run.run_id).draft == run.draft  # the re-check never edits the draft
    assert env.store.reconcile().approved_but_not_created == (run.run_id,)


def test_every_attempt_makes_its_own_recheck_and_a_later_clean_one_creates_the_record(env):
    run = env.approved()
    env.erp.orders[th.P1] = th.failure("get_open_purchase_orders")
    refused(env, run, "recheck_not_verified")
    env.clock.advance(20)
    refused(env, run, "recheck_not_verified")
    env.erp.orders.clear()
    env.clock.advance(20)
    result = run.create()
    rechecks = env.store.rechecks(run.run_id)
    assert result.created and [r.outcome for r in rechecks] == ["not_verified", "not_verified", "verified"]
    assert result.record.recheck_id == rechecks[2].recheck_id and len({r.checked_at for r in rechecks}) == 3
    assert [e["kind"] for e in env.store.events(run.run_id)][-3:] == ["purchase_refused", "purchase_refused",
                                                                      "purchase_created"]


def test_without_the_lookups_nothing_can_be_created(env):
    run = env.approved()
    blind = env.reopened(lookups=False)
    refused(env, run, "recheck_unavailable", store=blind)
    assert env.count("m6_rechecks") == 0
    assert run.create().created  # the store that has the lookups can


@pytest.mark.parametrize("delay, created", [(0, True), (299, True), (300, True), (301, False), (86400, False)])
def test_a_recheck_is_valid_for_300_seconds_and_not_one_second_longer(env, delay, created):
    run = env.approved()
    env.erp.delay = delay  # the lookups take this long: the re-check is that old when the record is to be written
    if created:
        record = run.create().record
        (recheck,) = env.store.rechecks(run.run_id)
        assert pa.parse_timestamp(record.created_at) - pa.parse_timestamp(recheck.checked_at) == timedelta(seconds=delay)
    else:
        result = refused(env, run, "recheck_stale")
        (recheck,) = env.store.rechecks(run.run_id)
        assert recheck.verified and result.recheck_id == recheck.recheck_id  # verified, but too old: not extended
        env.clock.advance(5)
        assert run.create().created and len(env.store.rechecks(run.run_id)) == 2  # a fresh one is made


def test_the_database_enforces_the_freshness_window_on_its_own(env):
    run = env.approved()
    recheck = recheck_row(env, run)
    late = pa.canonical_timestamp(pa.parse_timestamp(recheck.valid_until) + timedelta(seconds=1))
    early = pa.canonical_timestamp(pa.parse_timestamp(recheck.checked_at) - timedelta(seconds=1))
    for moment in (late, early):
        with db_refuses("m6_recheck_missing"):
            raw_purchase(env, run, recheck.recheck_id, created_at=moment)
    raw_purchase(env, run, recheck.recheck_id, created_at=recheck.valid_until)  # exactly at the limit: accepted
    assert env.count("m6_purchase_records") == 1


RECHECK_INSERT = ("INSERT INTO m6_rechecks (run_id, record_id, draft_hash, outcome, reason_codes_json, parts_json, "
                  "checked_at, valid_until) VALUES (?,?,?,?,?,?,?,?)")


def fabricated(run, checked_at, *, outcome="verified", codes="[]", valid_for=300, **overrides):
    values = dict(run_id=run.run_id, record_id=run.record_id, draft_hash=run.draft_hash, outcome=outcome, codes=codes,
                  parts="[]", checked_at=pa.canonical_timestamp(checked_at),
                  valid_until=pa.canonical_timestamp(checked_at + timedelta(seconds=valid_for)))
    values.update(overrides)
    return tuple(values.values())


def test_a_fabricated_recheck_row_is_refused_by_the_database(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    run.confirm()
    with db_refuses("m6_recheck_before_approval"):  # no approval yet
        env.sql(RECHECK_INSERT, fabricated(run, env.clock.now))
    env.clock.advance(60)
    run.decide()
    decided = env.clock.now
    with db_refuses("m6_recheck_before_approval"):  # dated before the approval
        env.sql(RECHECK_INSERT, fabricated(run, decided - timedelta(seconds=1)))
    with db_refuses("m6_recheck_without_passed_draft"):  # for another draft
        env.sql(RECHECK_INSERT, fabricated(run, decided, draft_hash="d" * 64))
    with db_refuses("m6_recheck_before_approval"):  # for another run or record
        env.sql(RECHECK_INSERT, fabricated(run, decided, run_id="RUN-000000000000"))
    with db_refuses("m6_recheck_before_approval"):
        env.sql(RECHECK_INSERT, fabricated(run, decided, record_id="PLANTGUARD-00099"))
    with db_refuses("CHECK"):  # a longer validity than 300 seconds
        env.sql(RECHECK_INSERT, fabricated(run, decided, valid_for=3600))
    with db_refuses("CHECK"):  # "verified" with objections, or "not verified" without any
        env.sql(RECHECK_INSERT, fabricated(run, decided, codes='["price_mismatch"]'))
    with db_refuses("CHECK"):
        env.sql(RECHECK_INSERT, fabricated(run, decided, outcome="not_verified"))
    with db_refuses("CHECK"):
        env.sql(RECHECK_INSERT, fabricated(run, decided, outcome="probably"))
    assert env.count("m6_rechecks") == 0


def test_a_recheck_cannot_be_dated_before_the_approval(env):
    run = env.approved()
    env.clock.advance(-25)  # the clock now reads earlier than the recorded decision
    refused(env, run, "recheck_before_approval")
    assert env.count("m6_rechecks") == 0 and len(env.erp.called("get_open_purchase_orders")) == 1  # drafting only
    env.clock.advance(60)
    assert run.create().created


def test_a_recheck_of_one_draft_cannot_authorise_another_run_or_a_changed_draft(env):
    first = env.approved(0, (th.P1, th.P2))
    other = ph.Env(env.folder / "b", parts={th.P3: th.part(th.P3), th.P4: th.stocked(th.P4)})
    foreign = other.approved(1, (th.P3, th.P4))
    recheck = recheck_row(env, first)
    assert recheck_row(other, foreign).recheck_id == recheck.recheck_id == 1  # same ID, other database, other draft
    with db_refuses("m6_recheck_missing"):
        raw_purchase(env, first, recheck.recheck_id + 1)
    env.tamper("m6_rechecks", "draft_hash = ?", ("d" * 64,))
    with db_refuses("m6_recheck_missing"):
        raw_purchase(env, first, recheck.recheck_id)


# ---------------------------------------------------------------- 9. duplicates: one per run, one per part, no expiry


def test_creation_is_idempotent_and_an_existing_record_needs_no_new_recheck(env):
    run = env.approved()
    first = run.create()
    snapshot = [env.rows(table) for table in ph.M6_TABLES]
    calls = len(env.erp.calls)
    env.clock.advance(days=400)
    env.erp.parts.clear()  # the lookups would fail now: irrelevant, the purchase already happened
    for store in (env.store, env.reopened(), env.reopened(lookups=False)):
        again = run.create(store)
        assert again.outcome is OUT.EXISTING and again.created is False and again.record == first.record
        assert again.as_state_ref()["status"] == "existing"
    assert [env.rows(table) for table in ph.M6_TABLES] == snapshot and len(env.erp.calls) == calls


@pytest.mark.parametrize("later", [timedelta(days=1), timedelta(days=31), timedelta(days=3653)],
                         ids=["1_day", "31_days", "10_years"])
def test_a_part_in_an_m6_record_is_never_purchased_again_however_much_time_passes(env, later):
    first = env.approved(0)
    assert first.create().created
    env.clock.advance(seconds=later.total_seconds())
    second = env.approved(1)  # another record, another run, the same part, validly approved
    assert second.draft.lines[0].part_number == th.P1
    result = refused_keeping(env, second, "duplicate_part")
    assert result.recheck_id is not None and env.store.rechecks(second.run_id)[0].verified  # stock and orders were fine
    assert env.store.purchased_part_numbers() == (th.P1,)
    assert [r.run_id for r in env.store.purchase_records()] == [first.run_id]
    env.clock.advance(days=3653)
    refused_keeping(env, second, "duplicate_part")  # and it stays refused


def refused_keeping(env, run, reason):
    """Like ``refused`` when other runs' records exist: this run gets none and the others are untouched."""
    before, records, lines = env.m5_rows(), env.rows("m6_purchase_records"), env.rows("m6_purchase_lines")
    result = run.create()
    assert (result.outcome, result.reason, result.record) == (OUT.APPROVED_BUT_NOT_CREATED, reason, None)
    assert (env.rows("m6_purchase_records"), env.rows("m6_purchase_lines"), env.m5_rows()) == (records, lines, before)
    assert env.store.events(run.run_id)[-1]["reason"] == reason and env.store.purchase_record(run.run_id) is None
    return result


def test_the_unique_part_index_refuses_a_second_line_for_the_part_with_plain_sql(env):
    first, second = env.approved(0), env.approved(1)
    assert first.create().created
    refused_keeping(env, second, "duplicate_part")
    recheck = recheck_row(env, second)
    raw_purchase(env, second, recheck.recheck_id)  # the record row alone is acceptable to the database...
    with db_refuses("m6_purchase_lines.part_number"):  # ...but its line for the same part is not
        env.sql("INSERT INTO m6_purchase_lines VALUES (?,?,?)", (tm.purchase_key_for(second.run_id, second.draft_hash), th.P1, 4))
    assert env.rows("m6_purchase_lines") == [(tm.purchase_key_for(first.run_id, first.draft_hash), th.P1, 4)]
    assert f"purchase:{second.run_id}:record_integrity" in env.store.integrity_violations()  # a record without lines


def test_the_database_refuses_the_duplicate_line_inside_the_stores_own_transaction(env, monkeypatch):
    """The in-transaction pre-check is switched off: the unique index must refuse, and nothing may be half-written."""
    first, second = env.approved(0), env.approved(1)
    assert first.create().created
    source = inspect.getsource(pa.ProcurementStore._create)
    assert source.count('raise _Refused("duplicate_part")') == 1
    namespace = dict(vars(pa))
    exec(textwrap.dedent(source.replace('raise _Refused("duplicate_part")', "pass")), namespace)  # the method minus one check
    monkeypatch.setattr(pa.ProcurementStore, "_create", namespace["_create"])
    refused_keeping(env, second, "duplicate_part")
    assert env.count("m6_purchase_records") == 1 == env.count("m6_purchase_lines")


def test_earlier_m6_purchases_are_duplicate_candidates_for_every_later_draft(env):
    first = env.approved(0)
    first.create()
    env.clock.advance(days=3653)
    earlier = env.store.purchased_part_numbers()
    assert earlier == (th.P1,)
    later = env.run(1, verdict="escalate", earlier=earlier)  # the Procurement role is told: no line, a note, escalation
    assert not later.draft.has_lines
    assert [(note.kind.value, note.part_number) for note in later.draft.notes] == [("possible_duplicate", th.P1)]
    with pytest.raises(pa.ProcurementRejected) as error:
        later.store_draft()
    assert error.value.code == "draft_without_lines"


def test_different_parts_in_different_runs_each_get_their_record(tmp_path):
    env = ph.Env(tmp_path, parts={th.P1: th.part(), th.P2: th.stocked(), th.P3: th.part(th.P3), th.P4: th.stocked(th.P4)})
    first, second = env.approved(0, (th.P1, th.P2)), env.approved(1, (th.P3, th.P4))
    assert first.create().created and second.create().created
    assert env.store.purchased_part_numbers() == (th.P1, th.P3) and env.count("m6_purchase_records") == 2
    assert env.store.integrity_violations() == ()


def test_a_run_that_created_nothing_never_blocks_a_part(env):
    rejected = env.run(0)
    rejected.store_draft()
    rejected.request_review()
    rejected.confirm()
    rejected.decide("reject")
    unconfirmed = env.run(1)
    unconfirmed.store_draft()
    unconfirmed.request_review()
    unconfirmed.decide()
    refused(env, unconfirmed, "confirmation_missing")
    assert env.store.purchased_part_numbers() == ()
    assert env.approved(2).create().created  # the same part, bought by the one run that did everything


# ---------------------------------------------------------------- 10. recovery (same process; real crashes: integration)


def test_a_confirmation_left_without_a_decision_authorises_nothing_and_can_be_completed_by_the_same_approver(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    run.confirm(ASHA)
    restarted = env.reopened()  # the process died here; a new one starts
    refused(env, run, "approval_missing", OUT.NOT_APPROVED, store=restarted)
    with pytest.raises(pa.DraftConflict):
        restarted.confirm_draft(*run.ids, VIKRAM)
    assert restarted.confirm_draft(*run.ids, ASHA).created is False
    env.clock.advance(5)
    run.decide(approver=ASHA)
    env.clock.advance(5)
    assert run.create(restarted).created


def test_recovery_after_the_approval_creates_the_record_once_and_repeating_it_changes_nothing(env):
    run = env.approved()
    restarted = env.reopened()
    assert restarted.stored_draft(run.run_id).draft_hash == run.draft_hash  # recomputed from the file
    assert restarted.reconcile().approved_but_not_created == (run.run_id,)
    assert run.create(restarted).created
    snapshot = [env.rows(table) for table in ph.M6_TABLES] + list(env.m5_rows())
    for _ in range(5):
        assert run.create(env.reopened()).outcome is OUT.EXISTING
    assert [env.rows(table) for table in ph.M6_TABLES] + list(env.m5_rows()) == snapshot
    assert restarted.reconcile().approved_but_not_created == ()


def test_recovery_never_creates_approval_evidence(env):
    run = env.run()
    run.store_draft()
    run.request_review()
    for _ in range(3):
        run.create(env.reopened())
        env.store.reconcile()
    assert env.m5_rows()[0] == [] and env.count("m6_confirmations") == 0 and env.count("m6_purchase_records") == 0
    assert [e["kind"] for e in env.store.events()] == ["draft_stored"] + ["purchase_refused"] * 3


def test_a_record_that_no_longer_matches_its_draft_is_reported_not_adopted_and_not_repaired(env):
    run = env.approved()
    run.create()
    env.tamper("m6_purchase_records", "total_inr = 1")
    with pytest.raises(pa.ProcurementRejected) as error:
        run.create()
    assert error.value.code == "record_integrity"
    assert env.store.integrity_violations() == (f"purchase:{run.run_id}:record_integrity",)
    assert env.rows("m6_purchase_records")[0][7] == 1 and not env.store.reconcile().clean


def test_a_record_whose_evidence_was_removed_is_reported(env):
    run = env.approved()
    run.create()
    assert env.store.integrity_violations() == ()
    env.remove("m6_confirmations")
    assert env.store.integrity_violations() == (f"purchase:{run.run_id}:evidence_missing",)


# ---------------------------------------------------------------- 11. outcome, events, mirror


def test_every_reason_has_a_fixed_explanation_and_the_outcomes_are_the_five(env):
    assert [outcome.value for outcome in OUT] == ["created", "existing", "not_approved", "approved_but_not_created",
                                                 "nothing_to_create"]
    reasons = set(re.findall(r'_Refused\("([a-z_]+)"', SOURCE)) | {code for _, code in pa._TRIGGER_REASONS}
    rejected = set(re.findall(r'(?:ProcurementRejected|DraftConflict)\("([a-z_]+)"', SOURCE))
    assert len(reasons) >= 14 and (reasons | rejected) <= set(pa.EXPLANATIONS)
    assert all(text.endswith(".") and len(text) < 200 for text in pa.EXPLANATIONS.values())
    assert pa.PurchaseResult(OUT.APPROVED_BUT_NOT_CREATED, None, "duplicate_part").explanation == pa.EXPLANATIONS["duplicate_part"]


def test_approved_but_not_created_keeps_the_m5_approval_exactly_and_repeats_until_the_cause_is_gone(env):
    run = env.approved()
    env.erp.parts[th.P1] = th.part(unit_cost_inr=9999)
    decisions, actions = env.m5_rows()
    assert len(decisions) == 1 and decisions[0][4] == "approve" and [a[1] for a in actions] == ["request_human_review", "approved"]
    for attempt in range(3):
        env.clock.advance(7)
        result = refused(env, run, "recheck_not_verified")
        assert result.outcome is OUT.APPROVED_BUT_NOT_CREATED and result.recheck_reason_codes == ("price_mismatch",)
    assert env.m5_rows() == (decisions, actions) and env.m5.integrity_violations() == ()
    assert env.m5.decision_for_run(run.run_id).decision.value == "approve"  # the approval of the recommendation stands
    assert [e["reason"] for e in env.store.events(run.run_id) if e["kind"] == "purchase_refused"] == ["recheck_not_verified"] * 3
    assert env.store.reconcile().approved_but_not_created == (run.run_id,)


def test_events_hold_identifiers_codes_hashes_and_times_only(env):
    run = env.approved()
    env.erp.orders[th.P1] = [th.order()]
    refused(env, run, "recheck_not_verified")
    env.erp.orders.clear()
    run.create()
    events = env.store.events()
    assert [e["kind"] for e in events] == ["draft_stored", "draft_confirmed", "purchase_refused", "purchase_created"]
    assert [e["event_id"] for e in events] == [1, 2, 3, 4] and env.store.events(run.run_id) == events
    assert env.store.events("RUN-000000000000") == ()
    assert set(events[0]) == {"event_id", "run_id", "kind", "reason", "draft_hash", "recheck_id", "at"}
    text = json.dumps(env.rows("m6_events"))
    for secret in (ASHA, "Asha", "Drive bearing", "VPW-SUP", th.P1, "Replace or check", "9500"):
        assert secret not in text
    with db_refuses("CHECK"):
        env.sql("INSERT INTO m6_events (run_id, kind, at) VALUES ('RUN-1', 'supplier_emailed', ?)", (env.clock.text,))
    with db_refuses("CHECK"):  # a refusal always says why
        env.sql("INSERT INTO m6_events (run_id, kind, at) VALUES ('RUN-1', 'purchase_refused', ?)", (env.clock.text,))


def test_the_mirror_is_generated_from_the_database_and_is_never_read_back(env):
    run = env.approved()
    mirror = env.folder / pa.PURCHASE_MIRROR
    assert env.store.refresh_mirror() == ((), ()) and not mirror.exists()
    record = run.create().record
    (line,) = [json.loads(text) for text in mirror.read_text(encoding="utf-8").splitlines()]
    assert line["purchase_key"] == record.purchase_key and line["mock"] is True and line["policy_authorisation_level"] == "automatic"
    mirror.write_text(mirror.read_text(encoding="utf-8") + json.dumps({**line, "run_id": "RUN-FORGED000000"}) + "\n",
                      encoding="utf-8")
    assert env.count("m6_purchase_records") == 1 and env.store.purchased_part_numbers() == (th.P1,)  # a forged line is nothing
    assert env.store.reconcile().mirrors_written == (pa.PURCHASE_MIRROR,)
    assert len(mirror.read_text(encoding="utf-8").splitlines()) == 1 and env.store.refresh_mirror() == ((), ())


def test_a_mirror_failure_does_not_lose_or_block_the_record(tmp_path):
    env = ph.Env(tmp_path)
    blocked = tmp_path / "blocked"
    blocked.write_text("a file where the mirror folder should be", encoding="utf-8")
    env.m5 = ta.make_store(tmp_path, clock=env.clock, mirror_dir=blocked)
    env.store = pa.ProcurementStore(env.m5, env.erp)
    run = env.approved()
    result = run.create()
    assert result.created and result.mirror_ok is False and env.count("m6_purchase_records") == 1
    assert env.store.reconcile().mirror_errors and run.create().outcome is OUT.EXISTING


# ---------------------------------------------------------------- 12. boundaries of the module (source)


def imports_of(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module)
    return found


def test_the_store_never_writes_an_m5_table_and_has_no_update_or_delete():
    statements = re.findall(r"(INSERT INTO|UPDATE|DELETE FROM|ALTER TABLE|DROP \w+|PRAGMA user_version\s*=)\s+(\w+)?", SOURCE)
    assert {target for verb, target in statements if verb == "INSERT INTO"} == {
        "m6_meta", "m6_drafts", "m6_confirmations", "m6_rechecks", "m6_purchase_records", "m6_purchase_lines", "m6_events"}
    assert [verb for verb, _ in statements if verb != "INSERT INTO"] == []  # "BEFORE UPDATE ON" is DDL, not a write
    assert not re.search(r"(INSERT INTO|INTO)\s+(decisions|actions)\b", SOURCE)
    assert "record_decision" not in SOURCE.split('"""', 2)[2]  # mentioned in the docstring only: never called


def test_the_store_reaches_nothing_but_the_database_and_the_two_lookups():
    imports = imports_of(ROOT / "src" / "capstone" / "tools" / "procurement_actions.py")
    assert imports == {"__future__", "json", "os", "re", "sqlite3", "collections.abc", "contextlib", "dataclasses",
                       "datetime", "enum", "pathlib", "typing", "capstone.schemas.erp", "capstone.schemas.state",
                       "capstone.schemas.team", "capstone.tools.erp_lookups", "capstone.tools.workflow_actions"}
    for word in ("subprocess", "socket", "urllib", "requests", "httpx", "smtplib", "capstone.mcp", "litellm", "getenv",
                 "environ", ".env"):
        assert word not in SOURCE, word
    assert re.findall(r"self\.lookups\)\(|getattr\(self\.lookups, name\)", SOURCE) == ["getattr(self.lookups, name)"]
    assert set(re.findall(r'_lookup\(\s*"(\w+)"', SOURCE)) == {"find_spare_parts", "get_open_purchase_orders"}


def test_procurement_writes_are_not_reachable_through_mcp():
    for name in ("server.py", "client.py", "__init__.py"):
        path = ROOT / "src" / "capstone" / "mcp" / name
        text = path.read_text(encoding="utf-8")
        assert "procurement_actions" not in text and "ProcurementStore" not in text and "m6_purchase" not in text, name
        assert not any("procurement_actions" in (module or "") for module in imports_of(path))
    from capstone.schemas.erp import ERP_MCP_TOOL_NAMES
    assert ERP_MCP_TOOL_NAMES == ("find_spare_parts", "get_open_purchase_orders")


def test_the_tests_never_touch_the_project_runtime_folder():
    outputs = ROOT / "runtime" / "outputs"
    assert not (outputs / wa.ACTIONS_DB_FILE).exists() and not (outputs / pa.PURCHASE_MIRROR).exists()
