"""M3 evidence outputs of the T1-T9 runner, OFFLINE only (fake model, temporary databases, temporary report folders):
the seed fingerprint in the manifest, the synthetic store export and the Markdown transcript. --confirm-paid-calls is
never passed."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pg_helpers as pg  # noqa: E402  (skip, not error, without the private data package)

pytestmark = pg.requires("runtime_seed")

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_memory_test.py"


def admin(db: Path, *args: str) -> None:
    done = subprocess.run([sys.executable, "scripts/memory_admin.py", "--db", str(db), "--audit",
                           str(db.parent / "admin_audit.jsonl"), *args], cwd=ROOT, capture_output=True, text=True,
                          timeout=300)
    assert done.returncode == 0, done.stderr


def seeded_db(folder: Path) -> Path:
    folder.mkdir()
    db = folder / "memory.sqlite3"
    admin(db, "init")
    admin(db, "seed")
    return db


def run_fake(db: Path, report: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--fake-model", "--db", str(db), "--report-dir", str(report),
                           *extra], cwd=ROOT, capture_output=True, text=True, timeout=900, env=dict(os.environ))


def outcome(stdout: str) -> dict:
    return json.loads(stdout[stdout.rindex('{\n  "run_dir"'):])


def fake_run(folder: Path) -> Path:
    db = seeded_db(folder)
    report = folder / "report"
    done = run_fake(db, report)
    assert done.returncode == 0, done.stderr
    result = outcome(done.stdout)
    assert result["evidence_ok"] is True and result["seed_fingerprint"]["ok"] is True and result["leaks"] == []
    return report


def test_fake_run_writes_fingerprint_export_and_markdown_transcript(tmp_path):
    from capstone.memory.seed import sources_sha256
    from capstone.memory.store import load_memory_config

    first, second = fake_run(tmp_path / "one"), fake_run(tmp_path / "two")

    # 1. Seed fingerprint: the value actually stored in the run database, and the live hash of the seed sources.
    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    fingerprint = manifest["seed_fingerprint"]
    with sqlite3.connect(tmp_path / "one" / "memory.sqlite3") as conn:
        stored = conn.execute("SELECT value FROM schema_meta WHERE key = 'plant_seed_sha256'").fetchone()[0]
    config = load_memory_config()
    assert fingerprint["plant_seed_sha256"] == stored
    assert fingerprint["recomputed_from_seed_sources"] == sources_sha256(config.mock_api_dir, config.loto_markdown)
    assert fingerprint["matches_seed_sources"] is True and fingerprint["unchanged_after_run"] is True

    # 2. Store export: present, deterministic across two independent runs, shows supersession and isolation.
    export_text = (first / "store_export.json").read_text(encoding="utf-8")
    assert export_text == (second / "store_export.json").read_text(encoding="utf-8")
    export = json.loads(export_text)
    assert export["sessions"] == {"P1": "test-user-a", "P2": "test-user-a", "P3": "test-user-a", "P4": "test-user-b",
                                  "P5": "test-user-a", "P6": "test-user-c"}
    # P5N and P5R open no session of their own: each resumes P5's session in a new process (T9 controls).
    state = json.loads((first / "state.json").read_text(encoding="utf-8"))
    assert state["resumed"] == {"P5N": state["sessions"]["P5"], "P5R": state["sessions"]["P5"]}
    assert export["seed_fingerprint"]["plant_seed_sha256"] == stored
    procedure_pair, pair = export["supersessions"]  # T6: the note's version 2 (P1), then T7: the changed fact (P2)
    assert (procedure_pair["old"]["content"], procedure_pair["old"]["status"], procedure_pair["old"]["version"],
            procedure_pair["old"]["session"]) == ("Lockout/tagout steps before any pump maintenance (3 steps)",
                                                  "superseded", 1, "P1")
    assert (procedure_pair["new"]["content"], procedure_pair["new"]["status"], procedure_pair["new"]["version"],
            procedure_pair["new"]["session"]) == ("Lockout/tagout steps before any pump maintenance (4 steps)",
                                                  "active", 2, "P1")
    assert (pair["subject"], pair["old"]["content"], pair["old"]["status"], pair["old"]["session"]) == (
        "P-101", "P-101 criticality: critical asset", "superseded", "P1")
    assert (pair["new"]["content"], pair["new"]["status"], pair["new"]["version"], pair["new"]["session"]) == (
        "P-101 criticality: standby asset", "active", 2, "P2")
    assert export["isolation"]["records_written_in_another_users_session"] == 0
    assert export["isolation"]["user_b_resume_of_user_a_session"] == "not_owner"
    assert export["isolation"]["records_by_owner"]["test-user-b"] == {"active": 1}
    assert [s["title"] for s in export["procedures"][0]["steps"]] == ["notify the supervisor", "apply lockout/tagout",
                                                                      "verify zero energy"]
    assert len(export["plant_namespace"]["procedures"][0]["steps"]) == 6

    # 3. Markdown transcript: generated from the JSONL, which is kept; T1-T9 each have a section.
    entries = [json.loads(line) for line in (first / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 37
    md = (first / "transcript.md").read_text(encoding="utf-8")
    verdicts = json.loads((first / "verdicts.json").read_text(encoding="utf-8"))
    for test in [f"T{i}" for i in range(1, 10)]:
        assert f"## {test}: {verdicts[test]['result']}" in md
    for e in entries:
        assert f"### {e['test']} - {e['process']} turn {e['turn']} ({e['user']})" in md
        for text in (e["user_text"], e["reply_text"]):  # quoted line by line ("> ..."), otherwise verbatim
            assert all(f"> {line}" in md for line in text.splitlines() if line), text
        if e.get("memory_context"):
            assert e["memory_context"] in md
    for name in ("store_export.json", "transcript.md", "manifest.json"):
        text = (first / name).read_text(encoding="utf-8")
        assert "C:\\Users" not in text and "C:/Users" not in text, name


def test_reset_run_export_excludes_the_previous_runs_change_log(tmp_path):
    first = fake_run(tmp_path / "one")
    db = tmp_path / "one" / "memory.sqlite3"
    reset = run_fake(db, tmp_path / "one" / "report_after_reset", "--reset-test-users")
    assert reset.returncode == 0, reset.stderr
    assert outcome(reset.stdout)["evidence_ok"] is True

    fresh = json.loads((first / "store_export.json").read_text(encoding="utf-8"))
    after = json.loads((tmp_path / "one" / "report_after_reset" / "store_export.json").read_text(encoding="utf-8"))
    with sqlite3.connect(db) as conn:  # the earlier run's history is still in the append-only log ...
        deleted = conn.execute("SELECT count(*) FROM memory_changes WHERE action = 'delete'").fetchone()[0]
        total = conn.execute("SELECT count(*) FROM memory_changes WHERE namespace = 'user'").fetchone()[0]
    assert deleted == len(fresh["records"]) and total > len(after["change_log"])
    # ... but the export lists only the current run's changes, exactly as after a fresh run.
    assert {c["session"] for c in after["change_log"]} <= {"P1", "P2", "P3", "P4", "P5", "P6"}
    assert all(c["action"] != "delete" and c["memory"] != "deleted-or-other" for c in after["change_log"])
    assert after == fresh


def test_fingerprint_mismatch_fails_the_run_visibly(tmp_path):
    db = seeded_db(tmp_path / "one")
    different = hashlib.sha256(b"a different set of seed sources").hexdigest()
    with sqlite3.connect(db) as conn:  # temporary database only
        conn.execute("UPDATE schema_meta SET value = ? WHERE key = 'plant_seed_sha256'", (different,))
    report = tmp_path / "one" / "report"
    done = run_fake(db, report)
    assert done.returncode == 1
    assert ("ERROR: seed fingerprint check failed: stored fingerprint does not match the configured seed sources"
            in done.stderr)
    result = outcome(done.stdout)
    assert result["evidence_ok"] is False and result["leaks"] == []
    assert result["seed_fingerprint"]["plant_seed_sha256"] == different
    assert (result["seed_fingerprint"]["ok"], result["seed_fingerprint"]["matches_seed_sources"]) == (False, False)
    manifest = json.loads((report / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["seed_fingerprint"]["ok"] is False and manifest["seed_fingerprint"]["plant_seed_sha256"] == different
    summary = (report / "summary.md").read_text(encoding="utf-8")
    assert "Matches the configured seed sources: NO" in summary
    assert "EVIDENCE FAILURE: seed fingerprint check failed" in summary
