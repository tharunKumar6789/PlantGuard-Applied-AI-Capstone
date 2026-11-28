"""M6 P5: the frozen M5 action store next to the M6 procurement tables
(src/capstone/tools/procurement_actions.py on the unmodified src/capstone/tools/workflow_actions.py).

Offline; temporary folders only. What is proven: the M6 store adds objects and changes none; the unmodified M5 store
behaves the same on a file that holds M6 objects and M6 rows; M6 never writes an M5 row, mirror or queue line; the M5
schema text is the frozen one; and (on the development machine, where the manifest exists) the 37 frozen M5 files are
byte-identical to the manifest."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "unit"))
import procurement_helpers as ph  # noqa: E402
import team_helpers as th  # noqa: E402
import test_workflow_actions as ta  # noqa: E402
import test_workflow_state as ws  # noqa: E402
from capstone.schemas import state as st  # noqa: E402
from capstone.tools import procurement_actions as pa  # noqa: E402
from capstone.tools import workflow_actions as wa  # noqa: E402
from capstone.workflows import approvals as ap  # noqa: E402

M5_SCHEMA_SHA256 = "9c7dcaf2feefd48b349700f0e650a131f5654ad01e3c801b44555acdb831ce4d"
MANIFEST = ROOT.parent / "m6_install" / "m5_integrity" / "m5_frozen_source_manifest.json"
M5_FILES = (wa.MAINTENANCE_LOG_MIRROR, wa.APPROVED_MIRROR, wa.DECISIONS_MIRROR, "human_review_requests.jsonl")


def m5_objects(env):
    return env.sql("SELECT type, name, tbl_name, sql FROM sqlite_master WHERE tbl_name NOT LIKE 'm6\\_%' ESCAPE '\\' "
                   "ORDER BY name"), env.sql("PRAGMA user_version"), env.sql("PRAGMA journal_mode")


def m5_files(folder):
    return {name: (folder / name).read_bytes() for name in M5_FILES if (folder / name).exists()}


# ---------------------------------------------------------------- the frozen M5 schema


def test_the_m5_schema_text_and_version_are_the_frozen_ones():
    assert hashlib.sha256("\n".join(wa.SCHEMA).encode("utf-8")).hexdigest() == M5_SCHEMA_SHA256
    assert wa.SCHEMA_VERSION == 1 and len(wa.EXPECTED_OBJECTS) == 9
    assert not any(name.startswith("m6") for name in wa.EXPECTED_OBJECTS)
    assert not pa.EXPECTED_M6_OBJECTS & wa.EXPECTED_OBJECTS and all(n.startswith("m6_") for n in pa.EXPECTED_M6_OBJECTS)
    assert "user_version" not in "\n".join(pa.M6_SCHEMA) and not any(
        word in statement for statement in pa.M6_SCHEMA for word in ("ALTER ", "DROP ", "REPLACE "))


def test_the_frozen_m5_files_are_byte_identical_to_the_manifest():
    if not MANIFEST.is_file():
        pytest.skip("the M5 integrity manifest is kept outside the repository and is not on this machine")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    rows = manifest["frozen_m5_source_files"] + [
        entry for group in manifest["supporting_regression_evidence"].values() for entry in group]
    different = [row["path"] for row in rows
                 if hashlib.sha256((ROOT / row["path"]).read_bytes()).hexdigest() != row["sha256"]]
    assert len(rows) == 37 and different == []


# ---------------------------------------------------------------- M6 objects on an M5 database with history


def test_adding_the_m6_objects_to_an_m5_database_with_rows_changes_nothing_of_m5(tmp_path):
    env = ph.Env(tmp_path)
    env.m5.log_minor_issue(ta.auto_state())
    pending = ph.pending_state(5)
    env.m5.request_review(pending)
    env.m5.record_decision(pending, ws.decision(pending, decided_at=env.clock.text))
    objects, rows, files = m5_objects(env), env.m5_rows(), m5_files(tmp_path)
    assert len(rows[0]) == 1 and len(rows[1]) == 3 and len(files) == 4
    env.store.initialize()
    assert (m5_objects(env), env.m5_rows(), m5_files(tmp_path)) == (objects, rows, files)
    assert objects[1] == [(1,)] and objects[2] == [("delete",)]
    assert env.m5.integrity_violations() == () and env.m5.reconcile().clean
    assert env.m5.decision_for_run(pending["run_id"]).approver == "Asha Rao"
    result = env.store.ensure_purchase_record(pending["run_id"])  # approved through M5 alone: nothing to purchase
    assert (result.outcome, result.reason) == (pa.PurchaseOutcome.NOTHING_TO_CREATE, "draft_missing")
    assert env.m5_rows() == rows


def test_the_unmodified_m5_store_refuses_a_file_that_holds_only_foreign_objects_so_m6_goes_second(tmp_path):
    lone = tmp_path / "lone"
    lone.mkdir()
    env = ph.Env(lone)
    env.sql("CREATE TABLE m6_meta (id INTEGER PRIMARY KEY, schema_version INTEGER NOT NULL)")
    with pytest.raises(wa.StoreUnavailable):
        env.m5.initialize()
    with pytest.raises(wa.StoreUnavailable):  # the M6 store does not paper over it either
        env.store.initialize()
    fresh = ph.Env(tmp_path / "fresh")
    fresh.store.initialize()  # M5 first, M6 second: both usable
    fresh.m5.initialize()
    assert wa.EXPECTED_OBJECTS | pa.EXPECTED_M6_OBJECTS <= {r[0] for r in fresh.sql("SELECT name FROM sqlite_master")}


# ---------------------------------------------------------------- M5 behaviour with M6 rows present


def test_every_m5_operation_behaves_the_same_on_a_file_with_m6_rows(tmp_path):
    env = ph.Env(tmp_path)
    run = env.approved()
    assert run.create().created
    # A1: the auto-log of another record
    auto = ta.auto_state()
    first = env.m5.log_minor_issue(auto)
    assert first.created and env.m5.log_minor_issue(auto).created is False
    with pytest.raises(wa.ActionConflict):
        env.m5.log_minor_issue(ta.auto_state("Another text [manual-conv-belt#s4-01]."))
    # A2 + decisions: approve, the same again, a different one; a rejection needs a reason
    other = ph.pending_state(7)
    assert env.m5.request_review(other).created and env.m5.request_review(other).created is False
    approve = ws.decision(other, decided_at=env.clock.text)
    assert env.m5.record_decision(other, approve).created and env.m5.record_decision(other, approve).created is False
    with pytest.raises(wa.DecisionConflict):
        env.m5.record_decision(other, ws.decision(other, "reject", decided_at=env.clock.text))
    third = ph.pending_state(8)
    env.m5.request_review(third)
    with pytest.raises(wa.DecisionRejected):
        env.m5.record_decision(third, {**ws.decision(third, "reject", decided_at=env.clock.text), "note": ""})
    assert env.m5.record_decision(third, ws.decision(third, "reject", decided_at=env.clock.text)).approved_action is None
    # A3 needs its decision; the approval evidence check of the M5 approval module still works
    with pytest.raises(wa.ApprovalEvidenceMissing):
        fourth = ph.pending_state(9)
        env.m5.record_approved_recommendation({**fourth, "approval_status": "approved",
                                               "approval": ws.decision(fourth, decided_at=env.clock.text)})
    approved = {**other, "approval_status": "approved",
                "approval": env.m5.decision_for_run(other["run_id"]).as_state_approval()}
    ap.verify_evidence(st.validate_state(approved).model_dump(mode="json"), env.m5)
    # reads, mirrors, reconciliation, integrity
    assert len(env.m5.decisions()) == 3 and len(env.m5.actions()) == 6
    assert env.m5.reconcile().clean and env.m5.integrity_violations() == ()
    assert len(ta.mirror(env.m5, wa.APPROVED_MIRROR)) == 2 and len(ta.queue_lines(env.m5)) == 3
    # and the M6 side is still exactly one record
    assert env.count("m6_purchase_records") == 1 and env.store.integrity_violations() == ()


def test_m6_never_changes_an_m5_row_mirror_or_queue_line(tmp_path):
    env = ph.Env(tmp_path)
    run = env.approved()
    rows, files = env.m5_rows(), m5_files(tmp_path)
    assert len(rows[0]) == 1 and [a[1] for a in rows[1]] == ["request_human_review", "approved"] and len(files) == 3
    env.erp.orders[th.P1] = [th.order()]
    for _ in range(2):
        assert run.create().outcome is pa.PurchaseOutcome.APPROVED_BUT_NOT_CREATED
    env.erp.orders.clear()
    assert run.create().created and run.create().outcome is pa.PurchaseOutcome.EXISTING
    env.store.reconcile()
    env.store.integrity_violations()
    assert (env.m5_rows(), m5_files(tmp_path)) == (rows, files)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [wa.ACTIONS_DB_FILE, pa.PURCHASE_MIRROR, "human_review_requests.jsonl", wa.APPROVED_MIRROR, wa.DECISIONS_MIRROR])


def test_an_m5_tampering_finding_also_blocks_the_purchase(tmp_path):
    """A decision row re-pointed to another recommendation behind M5's back: M5 reports its approved action as
    unsupported, and M6 creates nothing."""
    env = ph.Env(tmp_path)
    run = env.approved()
    env.sql("DROP TRIGGER decisions_no_update")
    env.sql("UPDATE decisions SET recommendation_hash = ?", ("e" * 64,))
    env.sql(next(s for s in wa.SCHEMA if "decisions_no_update" in s))
    assert len(env.m5.integrity_violations()) == 1
    result = run.create()
    assert (result.outcome, result.reason) == (pa.PurchaseOutcome.APPROVED_BUT_NOT_CREATED,
                                               "approval_for_other_recommendation")
    assert env.count("m6_purchase_records") == 0


def test_the_project_runtime_folder_is_untouched():
    outputs = ROOT / "runtime" / "outputs"
    assert not (outputs / wa.ACTIONS_DB_FILE).exists() and not (outputs / pa.PURCHASE_MIRROR).exists()
