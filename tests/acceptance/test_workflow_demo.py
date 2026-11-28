"""M5 P7 acceptance: the end-to-end offline demonstration (scripts/demo_workflow.py), run as a real command.

The demo starts every workflow operation as its own ``python scripts/workflow.py`` process against a temporary state
folder and checks each step itself; this test runs it once into a temporary report folder and checks the transcript.
Offline; stand-in models; the production runtime folders and evaluation/reports/ are not written by the test."""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "scripts" / "demo_workflow.py"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
WATCHED = [ROOT / "runtime/outputs", ROOT / "runtime/checkpoints", ROOT / "runtime/qdrant", ROOT / "runtime/memory",
           ROOT / "evaluation/reports"]
pytestmark = pytest.mark.skipif(
    not (MEMORY_DB.is_file() and (ROOT / "runtime/mock_api/assets.json").is_file() and (ROOT / "runtime/qdrant").is_dir()),
    reason="runtime data not present (seed_runtime, ingest_corpus, memory seed)")
PARTS = ["1. A minor criticality-C event is auto-logged", "2. A critical event reaches human approval",
         "7. Wrong hash and unknown run ID are refused", "3. Approval and successful resume",
         "4. A rejected recommendation", "5. An abstained recommendation can only be rejected",
         "6. Review-queue failure and explicit retry", "Summary"]


def tree(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size) for p in Path(path).rglob("*") if p.is_file())


def demo(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(DEMO), *arguments], capture_output=True, text=True, timeout=900, cwd=ROOT)


@pytest.fixture(scope="module")
def transcript(tmp_path_factory):
    before = ([tree(p) for p in WATCHED], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest())
    report = tmp_path_factory.mktemp("demo_report")
    done = demo("--report-dir", str(report))
    after = ([tree(p) for p in WATCHED], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest())
    return done, report, before == after


def test_the_demonstration_passes_end_to_end(transcript):
    done, report, untouched = transcript
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    assert "demo PASSED: 31 commands in separate processes" in done.stdout and done.stderr == ""
    assert untouched  # production runtime folders, memory database and evaluation/reports are exactly as before
    assert sorted(p.name for p in report.iterdir()) == ["transcript.json", "transcript.md"]


def test_the_transcript_covers_the_seven_scenarios_with_checked_expectations(transcript):
    _, report, _ = transcript
    data = json.loads((report / "transcript.json").read_text(encoding="utf-8"))
    assert data["outcome"] == "PASSED" and data["cli_processes"] == 31
    steps = data["steps"]
    assert list(dict.fromkeys(s["part"] for s in steps)) == PARTS
    commands = [s for s in steps if "command" in s]
    assert all(s["checks"] for s in commands)  # every command step has at least one verified expectation
    assert all(s["command"].startswith("python scripts/workflow.py --state-dir <state> --json ") for s in commands)
    by_part = {part: [s for s in commands if s["part"] == part] for part in PARTS}

    logged = by_part[PARTS[0]][0]["result"]["run"]
    assert (logged["route"], logged["outcome"], logged["asset"]["criticality"]) == ("auto_log", "logged", "C")
    assert by_part[PARTS[0]][1]["exit_code"] == 3 and by_part[PARTS[0]][1]["result"]["error"] == "RunAlreadyExists"

    waiting = by_part[PARTS[1]][0]["result"]
    assert waiting["waiting"] and waiting["run"]["asset"]["criticality"] == "A" and waiting["run"]["route"] == "human_approval"

    assert [s["exit_code"] for s in by_part[PARTS[2]]] == [3, 3, 3, 3, 0]
    assert [s["result"].get("error") for s in by_part[PARTS[2]]][:4] == ["DecisionRejected", "DecisionRejected", "RunNotFound", "RunNotFound"]

    approved = by_part[PARTS[3]]
    assert approved[0]["result"]["run"]["outcome"] == "approved_recorded" and approved[0]["result"]["invocations"] == 1
    assert [s["result"].get("invocations") for s in approved[1:3]] == [0, 0]  # repeated approval, resume: nothing ran
    assert approved[3]["result"]["error"] == "DecisionConflict"
    assert approved[0]["result"]["run"]["recommendation_hash"] == waiting["request"]["recommendation_hash"]

    rejected = by_part[PARTS[4]]
    assert rejected[2]["result"]["run"]["outcome"] == "rejected"
    assert not any(a["action_type"] == "approved" for a in rejected[2]["result"]["run"]["actions"])
    assert rejected[1]["exit_code"] == 3 and rejected[3]["result"]["error"] == "DecisionConflict"

    abstained = by_part[PARTS[5]]
    assert abstained[0]["result"]["request"]["allowed_decisions"] == ["reject"]
    assert abstained[1]["result"]["error"] == "DecisionRejected" and abstained[2]["result"]["run"]["outcome"] == "rejected"

    retry = by_part[PARTS[6]]
    assert retry[0]["exit_code"] == 1 and retry[0]["result"]["run"]["status"] == "failed"
    assert retry[2]["result"]["error"] == "RunAlreadyExists" and "--retry-failed" not in retry[2]["command"]
    assert "--retry-failed" in retry[3]["command"] and retry[3]["result"]["waiting"]
    assert retry[3]["result"]["run"]["run_id"] == retry[0]["result"]["run"]["run_id"]
    assert [(a["number"], a["status"]) for a in retry[4]["result"]["attempts"]] == [(1, "failed"), (2, "awaiting_approval")]
    assert len(retry[4]["result"]["attempts"][1]["retries"]) == 1
    assert retry[6]["result"]["run"]["outcome"] == "approved_recorded"

    summary = by_part["Summary"][0]
    assert summary["result"]["pending"] == [] and summary["result"]["total_runs"] == 5
    assert "1 log entry, 4 review requests, 2 approved records, 4 decisions, 4 queue lines" in summary["checks"]


def test_the_transcript_is_reproducible_text_without_times_paths_or_secrets(transcript):
    _, report, _ = transcript
    markdown = (report / "transcript.md").read_text(encoding="utf-8")
    raw = (report / "transcript.json").read_text(encoding="utf-8")
    for text in (markdown, raw):
        assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", text)  # timestamps are placeholders
        assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)  # checkpoint IDs too
        assert "plantguard_demo_" not in text and "AppData" not in text and str(ROOT) not in text  # no local paths
        assert "API_KEY" not in text.upper() and "input_value" not in text
    assert "Outcome: **PASSED**. 31 commands, each in its own process." in markdown
    for part in PARTS:
        assert f"## {part}" in markdown
    steps = json.loads(raw)["steps"]
    checks = sum(len(s.get("checks", [])) for s in steps)
    assert markdown.count("- checked: ") == checks >= 31  # every verified expectation is shown, at least one per command
    assert "<time>" in raw and "<checkpoint>" in raw


def test_the_demo_refuses_the_project_runtime_folder_and_a_non_empty_folder(tmp_path):
    report = tmp_path / "report"
    for folder in (ROOT / "runtime", ROOT / "runtime" / "checkpoints"):
        refused = demo("--report-dir", str(report), "--state-dir", str(folder))
        assert refused.returncode == 2 and "never uses the project's runtime folder" in refused.stderr
    used = tmp_path / "used"
    used.mkdir()
    (used / "something.txt").write_text("x", encoding="utf-8")
    refused = demo("--report-dir", str(report), "--state-dir", str(used))
    assert refused.returncode == 2 and "must be an empty folder" in refused.stderr
    assert not report.exists() and [p.name for p in used.iterdir()] == ["something.txt"]
