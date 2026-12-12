"""M3 Step 3: A4 lifecycle evidence (D1 delete_user, P1 purge, C1 compaction, I1 privacy) on temporary databases.

Runs the scenarios of scripts/run_a4_evidence.py with synthetic users and a fixed clock, checks every acceptance
check by name, runs the script end to end (evidence files, SHA256SUMS, evidence scan) and proves with negative
controls that broken deletion, compaction, retention boundaries or PII checks make the scenarios fail."""

import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import timedelta

import pytest

from capstone.memory.long_term import MemoryManager
from capstone.memory.store import MemoryStore
from memory_helpers import ROOT
import pg_helpers as pg  # noqa: E402  (skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed")

SCRIPT = ROOT / "scripts" / "run_a4_evidence.py"


def _load():
    spec = importlib.util.spec_from_file_location("run_a4_evidence", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


ev = _load()

D1_CHECKS = {
    "delete_counts_match_before_state", "user_a_rows_removed_in_every_table", "user_a_had_rows_of_every_kind_before",
    "user_b_unchanged_by_content_hash", "plant_unchanged", "sqlite_integrity_ok", "foreign_keys_ok",
    "fts_integrity_ok", "fts_has_no_user_a_marker", "markers_present_before_deletion",
    "user_a_marker_absent_from_db_wal_shm", "user_a_id_absent_from_db_wal_shm", "user_b_marker_still_present",
    "free_pages_zero_after_compaction", "old_sessions_cannot_be_resumed", "user_a_new_session_recalls_nothing_of_a",
    "user_a_new_session_has_no_records", "user_b_cannot_recall_user_a", "user_b_recall_still_works",
    "user_b_unchanged_after_recall_again", "change_log_append_only_grew_by_deletions",
    "change_log_delete_row_per_record", "change_log_owner_is_hash_not_id", "audit_log_has_no_raw_id_or_marker",
}
P1_CHECKS = {
    "dry_run_changes_nothing:sessions_exact_boundary", "sessions_kept_at_exact_30_days",
    "dry_run_changes_nothing:sessions_boundary_plus_1s", "sessions_expire_one_second_later",
    "sessions_purge_matches_dry_run", "session_messages_deleted", "sessions_marked_expired_not_deleted",
    "expired_session_cannot_be_loaded", "dry_run_changes_nothing:superseded_exact_boundary",
    "superseded_kept_at_exact_90_days", "dry_run_changes_nothing:superseded_boundary_plus_1s",
    "superseded_cleared_one_second_later", "superseded_purge_matches_dry_run",
    "superseded_rows_kept_with_content_cleared", "superseded_procedure_steps_deleted",
    "superseded_procedure_triggers_retained_as_documented", "forgotten_fact_tombstone_retained_as_documented",
    "repeat_purge_is_idempotent", "recall_refreshed_the_location_fact", "recall_did_not_refresh_the_note",
    "dry_run_changes_nothing:active_t0_exact_boundary", "active_kept_at_exact_365_days",
    "dry_run_changes_nothing:active_t0_boundary_plus_1s", "active_expire_one_second_later",
    "only_the_unrecalled_t0_record_deleted", "user_b_active_records_survive_t0_boundary",
    "dry_run_changes_nothing:active_t1_exact_boundary", "active_t1_kept_at_exact_365_days",
    "dry_run_changes_nothing:active_t1_boundary_plus_1s", "active_t1_expire_one_second_later",
    "exactly_the_expected_t1_records_deleted", "session_summaries_expire_with_active_rule",
    "recall_extended_location_fact_survives", "user_b_active_records_survive_t1_boundary",
    "extended_record_kept_at_exact_boundary", "extended_record_deleted_one_second_later",
    "no_user_record_outlives_retention", "documented_leftovers_present", "plant_records_never_expire",
    "final_repeat_purge_is_idempotent", "user_b_records_also_expired_by_rule_at_end",
}
C1_CHECKS = {
    "there_were_free_pages_to_compact", "free_pages_zero_after_each_run", "second_run_has_nothing_to_free",
    "records_and_tables_unchanged", "counts_unchanged", "recall_unchanged_for_a_b_and_plant",
    "recall_results_not_empty", "integrity_ok_after_each_run", "wal_empty_after_each_run", "runs_consistent",
}
I1_CHECKS = {
    "pii_rejected:fact_with_email", "pii_rejected:event_with_phone", "pii_rejected:procedure_step_with_email",
    "pii_rejected:procedure_name_with_id_number", "no_record_stored_from_pii_writes",
    "stored_session_summary_drops_pii_question", "change_log_has_no_raw_user_id", "audit_log_has_no_raw_user_id_or_pii",
    "audit_log_uses_owner_hash", "cli_rejects_invalid_user_id", "cli_without_yes_only_previews",
    "cli_unknown_user_changes_nothing", "cli_with_yes_deletes_and_reports_counts_only",
    "cli_output_has_no_raw_id_or_text", "cli_audit_has_compaction_and_no_raw_id",
}


def assert_all_pass(result, required):
    """Every required check exists, is exactly True, and the scenario reports PASS with nothing failed."""
    assert required <= set(result["checks"]), sorted(required - set(result["checks"]))
    assert [name for name in required if result["checks"][name] is not True] == []
    assert result["failed"] == []
    assert result["result"] == "PASS"


@pytest.fixture(scope="module")
def delete_result(tmp_path_factory):
    return ev.scenario_delete(tmp_path_factory.mktemp("d1"))


@pytest.fixture(scope="module")
def purge_result(tmp_path_factory):
    return ev.scenario_purge(tmp_path_factory.mktemp("p1"))


@pytest.fixture(scope="module")
def compaction_result(tmp_path_factory):
    return ev.scenario_compaction(tmp_path_factory.mktemp("c1"))


@pytest.fixture(scope="module")
def privacy_result(tmp_path_factory):
    return ev.scenario_privacy(tmp_path_factory.mktemp("i1"))


# --- D1 -----------------------------------------------------------------------------------------------------------


def test_d1_delete_user_all_checks_pass(delete_result):
    assert_all_pass(delete_result, D1_CHECKS)


def test_d1_change_log_retention_is_recorded_without_raw_ids(delete_result):
    retention = delete_result["change_log_retention"]
    assert retention["rows_for_deleted_records"] > 0
    assert retention["delete_rows_reason_delete_user"] == delete_result["delete_user_counts"]["records"]
    assert retention["owner_ref_is_truncated_sha256_of_user_id"] is True
    assert retention["raw_user_id_in_change_log"] is False
    assert retention["distinct_session_ids_kept"] > 0
    assert retention["of_which_sessions_still_exist"] == 0


def test_d1_documents_what_database_deletion_does_not_cover(delete_result):
    text = " ".join(delete_result["not_covered_by_database_deletion"]).lower()
    for topic in ("change log", "audit logs", "reports", "backups", "not device-level or forensic erasure"):
        assert topic in text, topic


def test_d1_old_sessions_refused_and_raw_files_clean(delete_result):
    assert delete_result["resume_old_sessions"] == ["not_found", "not_found"]
    after = delete_result["raw_file_presence_after"]
    assert not any(any(files.values()) for name, files in after.items() if name.startswith("user_a"))


# --- P1 -----------------------------------------------------------------------------------------------------------


def test_p1_purge_all_boundary_checks_pass(purge_result):
    assert_all_pass(purge_result, P1_CHECKS)


def test_p1_rules_match_configured_retention(purge_result):
    rules = purge_result["rules_from_code"]
    assert "< now - 30 days (strict)" in rules["session_messages"]
    assert "< now - 90 days (strict)" in rules["superseded_versions"]
    assert "< now - 365 days (strict)" in rules["active_user_memory"]


# --- C1 -----------------------------------------------------------------------------------------------------------


def test_c1_compaction_all_checks_pass(compaction_result):
    assert_all_pass(compaction_result, C1_CHECKS)
    runs = compaction_result["runs"]
    assert [r["run"] for r in runs] == [1, 2]
    assert runs[0]["free_pages_before"] > 0
    assert all(r["free_pages_after"] == 0 and r["wal_bytes_after"] == 0 for r in runs)
    assert "forensic" not in json.dumps(compaction_result).lower()  # no forensic claim in C1


# --- I1 -----------------------------------------------------------------------------------------------------------


def test_i1_privacy_all_checks_pass(privacy_result):
    assert_all_pass(privacy_result, I1_CHECKS)


def test_i1_pii_writes_rejected_with_pii_reason(privacy_result):
    writes = privacy_result["write_results"]
    assert len(writes) == 4
    assert all(w["status"] == "rejected" and "pii" in str(w["reason"]) for w in writes.values()), writes


def test_i1_does_not_claim_admin_authentication(privacy_result):
    findings = privacy_result["findings_not_assertions"]
    assert findings["admin_authentication"].startswith("none")
    cli = privacy_result["admin_cli"]
    assert cli["invalid_id_exit_code"] != 0
    assert cli["delete_exit_code"] == 0


# --- E: the script end to end -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    out = tmp_path_factory.mktemp("evidence") / "a4"
    done = subprocess.run([sys.executable, str(SCRIPT), "--out", str(out)], cwd=ROOT, capture_output=True,
                          text=True, timeout=900)
    return out, done


def test_e_script_passes_and_writes_every_file(evidence):
    out, done = evidence
    assert done.returncode == 0, done.stderr[-2000:]
    assert sorted(p.name for p in out.iterdir()) == sorted([*ev.EVIDENCE_FILES, "SHA256SUMS.txt"])
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["validation_kind"] == "offline_lifecycle_test"
    assert manifest["result"] == "PASS"
    assert manifest["fixed_clock_start"] == ev.START.isoformat()
    assert manifest["retention_config"] == {"session_messages_days": 30, "superseded_days": 90,
                                            "active_user_memory_days": 365}
    assert {k: v["result"] for k, v in manifest["scenarios"].items()} == {
        "delete_user": "PASS", "purge": "PASS", "compaction": "PASS", "privacy": "PASS"}
    assert all(v["failed"] == [] for v in manifest["scenarios"].values())
    assert "evidence_scan_problems" not in manifest


def test_e_checksums_verify_and_files_use_lf(evidence):
    out, _ = evidence
    lines = (out / "SHA256SUMS.txt").read_bytes().decode("utf-8").splitlines(keepends=True)
    assert len(lines) == len(ev.EVIDENCE_FILES)
    for line in lines:
        assert line.endswith("\n") and not line.endswith("\r\n")
        digest, name = line.rstrip("\n").split("  ", 1)
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest, name
    assert all(b"\r" not in (out / n).read_bytes() for n in ev.EVIDENCE_FILES)


def test_e_evidence_has_no_private_values(evidence):
    out, _ = evidence
    assert ev.scan_evidence(out) == []
    text = "".join((out / n).read_text(encoding="utf-8") for n in ev.EVIDENCE_FILES)
    for value in (*ev.USERS.values(), *ev.MARKERS.values(), ev.PII_EMAIL, ev.PII_PHONE, str(ROOT)):
        assert value not in text


def test_e_script_refuses_a_non_empty_out_folder(evidence):
    out, _ = evidence
    done = subprocess.run([sys.executable, str(SCRIPT), "--out", str(out)], cwd=ROOT, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 2
    assert "new or empty folder" in done.stderr


# --- negative controls: the checks detect broken behaviour ---------------------------------------------------------


def test_scan_detects_raw_ids_emails_and_paths(tmp_path):
    for name in ev.EVIDENCE_FILES:
        (tmp_path / name).write_text("{}", encoding="utf-8")
    (tmp_path / "purge.json").write_text(json.dumps({"x": ev.USERS["user_a"]}), encoding="utf-8")
    (tmp_path / "privacy.json").write_text(json.dumps({"x": "someone@example.com"}), encoding="utf-8")
    (tmp_path / "compaction.json").write_text(json.dumps({"x": "C:/Users/someone/db"}), encoding="utf-8")
    problems = ev.scan_evidence(tmp_path)
    assert "purge.json: forbidden value" in problems
    assert "privacy.json: email address" in problems
    assert "compaction.json: local path" in problems


def _noop_compact(self):
    free = int(self.conn.execute("PRAGMA freelist_count").fetchone()[0])
    return {"free_pages_before": free, "free_pages_after": free}


def test_control_d1_fails_without_compaction(tmp_path, monkeypatch):
    monkeypatch.setattr(MemoryStore, "compact", _noop_compact)
    result = ev.scenario_delete(tmp_path)
    assert result["result"] == "FAIL"
    # without compaction user A's marker and ID survive in the database/WAL bytes (FTS segments, old pages)
    assert {"user_a_marker_absent_from_db_wal_shm", "user_a_id_absent_from_db_wal_shm"} <= set(result["failed"])


def test_control_c1_fails_without_compaction(tmp_path, monkeypatch):
    monkeypatch.setattr(MemoryStore, "compact", _noop_compact)
    result = ev.scenario_compaction(tmp_path)
    assert result["result"] == "FAIL"
    assert "free_pages_zero_after_each_run" in result["failed"]


def test_control_d1_fails_when_delete_user_keeps_sessions(tmp_path, monkeypatch):
    def records_only(self, user_id):
        with self.store.transaction() as conn:
            n = conn.execute("DELETE FROM memory_records WHERE namespace = 'user' AND owner_user_id = ?",
                             (user_id,)).rowcount
        return {"records": n, "sessions": 0, "messages": 0, "users": 0}

    monkeypatch.setattr(MemoryManager, "delete_user", records_only)
    result = ev.scenario_delete(tmp_path)
    assert result["result"] == "FAIL"
    assert "user_a_rows_removed_in_every_table" in result["failed"]


def test_control_p1_fails_on_off_by_one_purge(tmp_path, monkeypatch):
    real_purge = MemoryManager.purge

    def one_second_early(self, *, dry_run=False):
        clock = self.clock
        self.clock = lambda: clock() + timedelta(seconds=1)
        try:
            return real_purge(self, dry_run=dry_run)
        finally:
            self.clock = clock

    monkeypatch.setattr(MemoryManager, "purge", one_second_early)
    result = ev.scenario_purge(tmp_path)
    assert result["result"] == "FAIL"
    assert "sessions_kept_at_exact_30_days" in result["failed"]


def test_control_i1_fails_without_pii_detection(tmp_path, monkeypatch):
    import capstone.memory.long_term as long_term
    import capstone.memory.policy as policy

    monkeypatch.setattr(policy, "pii_found", lambda text: None)
    monkeypatch.setattr(long_term, "pii_found", lambda text: None)
    result = ev.scenario_privacy(tmp_path)
    assert result["result"] == "FAIL"
    assert any(name.startswith("pii_rejected:") for name in result["failed"])
    assert "stored_session_summary_drops_pii_question" in result["failed"]
