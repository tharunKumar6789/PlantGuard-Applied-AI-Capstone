"""M5.C4/C5 and M6.C4/C5: the process-level kill-and-resume demonstration runs and keeps exactly-once records.

Runs ``scripts/demo_kill_resume.py`` (separate processes, the unmodified command lines, an external kill) into a
temporary folder. Offline: stand-in models, local MCP child process only."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import pg_helpers as pg  # noqa: E402

pytestmark = pg.requires("seed_tables", "runtime_seed")  # the CLIs read the seeded runtime copy


@pytest.mark.parametrize("only", ["m5", "m6"])
def test_killed_decisions_resume_to_exactly_one_record(tmp_path, only):
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "demo_kill_resume.py"), "--only", only, "--out",
                           str(tmp_path)], capture_output=True, text=True, timeout=1800, cwd=ROOT)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    report = json.loads((tmp_path / "transcript.json").read_text(encoding="utf-8"))
    assert report["passed"] and report["model_calls"] == 0
    for item in report["scenarios"]:
        killed = item["steps"][1]
        assert killed["process"] == "B" and killed["blocked_interpreter_terminated"]
        assert not killed["worker_exit_was_normal"]
        assert item["steps"][2]["status"] != "completed" and item["steps"][3]["status"] == "completed"
        final = item["final_counts"]
        assert final["decisions"] == 1 and final["approved_actions"] == (1 if item["decision"] == "approve" else 0)
        if "mock_purchase_records" in final:
            escalated = item.get("draft_can_be_confirmed") is False  # an escalated draft never becomes a record
            assert final["mock_purchase_records"] == (1 if item["decision"] == "approve" and not escalated else 0)
    if only == "m6":  # independent re-check of M6.C4/C5: a criticality-A pump through procurement over MCP
        critical = [s for s in report["scenarios"] if s.get("criticality") == "A"]
        assert len(critical) == 2 and all(s["asset_tag"] == "VPW-PUMP-CENT-01" and s["purchase_lines"] for s in critical)
        assert all(s["draft_verdict"] == "escalated" and s["final_counts"]["mock_purchase_records"] == 0
                   for s in critical)
    committed = ROOT / "evaluation" / "reports" / "kill_resume_demo" / "transcript.json"
    if committed.exists():
        names = {s["name"] for s in report["scenarios"]}
        stored = {s["name"]: s for s in json.loads(committed.read_text(encoding="utf-8"))["scenarios"]}
        assert {name: stored[name] for name in names} == {s["name"]: s for s in report["scenarios"]}
