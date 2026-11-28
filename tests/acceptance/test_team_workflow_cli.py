"""M6 P7 acceptance: the team command line (scripts/team_workflow.py) and its demonstration
(scripts/demo_team_workflow.py), run as real commands.

Every ``cli(...)`` call and every step of the demonstration is a separate operating-system process against a
temporary state folder. Stand-in models only (scenario files in tests/fixtures/team/); the real M4 answer pipeline
runs on a temporary index; inventory and purchase orders are the real seeded tables, read through the local MCP
server unless a test says otherwise. Mock purchase records only. The production runtime folders are checked for
being untouched at the end of the module.

Official M6 requirements covered through the operator's interface (design §1): R2 bounded handoffs, R3/R7 the MCP
tools run the same business logic as the local ones, R4 the reviewer can escalate, R5 the five roles, R6/R10 the
inventory/ERP mocks over MCP, demonstrated, R8 approval enforcement and no duplicate procurement."""

import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "team_workflow.py"
DEMO = ROOT / "scripts" / "demo_team_workflow.py"
M5_CLI = ROOT / "scripts" / "workflow.py"
FIXTURES = ROOT / "tests" / "fixtures" / "team"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
MOCK = ROOT / "runtime" / "mock_api"
PRODUCTION = [ROOT / "runtime/outputs", ROOT / "runtime/checkpoints", ROOT / "runtime/qdrant", ROOT / "runtime/memory",
              MOCK]
pytestmark = pytest.mark.skipif(
    not (MEMORY_DB.is_file() and (MOCK / "assets.json").is_file() and (ROOT / "runtime/qdrant").is_dir()),
    reason="runtime data not present (seed_runtime, ingest_corpus, memory seed)")
ROLES = ["log_intake", "manual_rag", "maintenance_recommendation", "procurement", "safety_reviewer"]
ASHA = "Asha Rao"

sys.path.insert(0, str(ROOT / "scripts"))
import demo_team_workflow as demo_script  # noqa: E402


def tree(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size) for p in Path(path).rglob("*") if p.is_file())


@pytest.fixture(scope="module", autouse=True)
def production_runtime_is_untouched():
    before = ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest(),
              hashlib.sha256((MOCK / "purchase_orders.json").read_bytes()).hexdigest())
    yield
    assert ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest(),
            hashlib.sha256((MOCK / "purchase_orders.json").read_bytes()).hexdigest()) == before
    assert not (ROOT / "runtime" / "offline").exists()


class Result:
    def __init__(self, done: subprocess.CompletedProcess):
        self.code, self.out, self.err = done.returncode, done.stdout, done.stderr
        try:
            self.json = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else None
        except ValueError:
            self.json = None


def cli(state: Path, *arguments: str, as_json: bool = True, lookups: str = "mcp", script: Path = CLI) -> Result:
    command = [sys.executable, str(script), "--state-dir", str(state), *(["--json"] if as_json else [])]
    if script == CLI:
        command += ["--lookups", lookups]
    return Result(subprocess.run([*command, *arguments], capture_output=True, text=True, timeout=600, cwd=ROOT))


def scenario(name: str) -> str:
    return str(FIXTURES / f"{name}.json")


def rows(state: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(state / "outputs" / "workflow_actions.sqlite3")
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def binding(result: Result) -> list[str]:
    request = result.json["request"]
    return ["--record-id", request["record_id"], "--hash", request["recommendation_hash"]]


# ---------------------------------------------------------------- the demonstration (run once, as a real process)


@pytest.fixture(scope="module")
def transcript(tmp_path_factory):
    report = tmp_path_factory.mktemp("team_demo_report")
    done = subprocess.run([sys.executable, str(DEMO), "--report-dir", str(report)], capture_output=True, text=True,
                          timeout=1500, cwd=ROOT)
    assert done.returncode == 0, done.stderr[-3000:] + done.stdout[-1000:]
    data = json.loads((report / "transcript.json").read_text(encoding="utf-8"))
    by_part: dict[str, list[dict]] = {}
    for step in data["steps"]:
        by_part.setdefault(step["part"], []).append(step)
    return data, report, by_part


def test_the_demonstration_passes_with_every_command_in_its_own_process(transcript):
    data, report, by_part = transcript
    assert data["outcome"] == "PASSED" and data["lookups"] == "mcp" and len(data["steps"]) == 16
    assert list(by_part) == list(demo_script.PARTS)
    assert all(step["checks"] for step in data["steps"])  # every command has at least one verified expectation
    assert all("--lookups" in step["command"] and "<state>" in step["command"] for step in data["steps"])


def test_r2_r5_the_five_roles_coordinate_with_bounded_handoffs(transcript):
    _, _, by_part = transcript
    logged = by_part[demo_script.PARTS[0]][0]["result"]["run"]
    assert [h["from"] for h in logged["handoffs"]] == ROLES[:4] and [h["to"] for h in logged["handoffs"]] == ROLES[1:]
    assert [h["purpose"] for h in logged["handoffs"]] == ["evidence", "recommendation", "procurement_check", "review"]
    for part in demo_script.PARTS[:5]:
        run = by_part[part][0]["result"]["run"]
        assert 4 <= len(run["handoffs"]) <= 8 and run["revision_count"] <= 1 and len(run["reviews"]) >= 1
        assert [h["seq"] for h in run["handoffs"]] == list(range(1, len(run["handoffs"]) + 1))


def test_r4_the_reviewer_escalates_to_a_human_and_never_approves(transcript):
    _, _, by_part = transcript
    escalated = by_part[demo_script.PARTS[3]][0]["result"]
    run = escalated["run"]
    assert run["reviews"][-1]["verdict"] == "escalate" and run["handoffs"][-1] == {
        "seq": 5, "from": "safety_reviewer", "to": "human", "purpose": "escalation",
        "reason_codes": run["reviews"][-1]["reason_codes"]}
    assert escalated["waiting"] and run["approval"] is None and run["approval_status"] == "pending"
    assert run["draft"]["notes"][0]["code"] == "existing_purchase_order"
    for part in demo_script.PARTS[:5]:  # a reviewer verdict is pass, revise or escalate; a decision is always a human's
        for step in by_part[part]:
            run = step["result"].get("run") or {}
            assert {r["verdict"] for r in run.get("reviews", [])} <= {"pass", "revise", "escalate"}
            if run.get("approval"):
                assert run["approval"]["approver"] == ASHA


def test_r8_no_auto_log_and_no_purchase_without_the_exact_draft_approval(transcript):
    _, _, by_part = transcript
    part = by_part[demo_script.PARTS[1]]
    waiting, no_hash, wrong_hash, rejected = (step["result"] for step in part)
    assert waiting["run"]["overlay"] == {"rules": ["m6_procurement_requires_approval"], "original_route": "auto_log"}
    assert [a["action_type"] for a in waiting["run"]["actions"]] == ["request_human_review"]
    assert waiting["request"]["procurement"]["policy_authorisation_level"] == "maintenance_manager"
    assert (no_hash["error"], wrong_hash["error"]) == ("DecisionRejected", "DecisionRejected")
    assert rejected["run"]["outcome"] == "rejected" and rejected["run"]["purchase_record"] is None
    assert not any(a["action_type"] == "approved" for a in rejected["run"]["actions"])


def test_r8_one_approved_run_gives_exactly_one_mock_record_and_never_a_duplicate(transcript):
    _, _, by_part = transcript
    waiting, approved, again, resumed, conflict = (step["result"] for step in by_part[demo_script.PARTS[2]])
    record = approved["run"]["purchase_record"]
    assert record["status"] == "created" and record["kind"] == "purchase_requisition" and approved["mock"] is True
    assert record["draft_hash"] == waiting["request"]["procurement"]["draft_hash"] == waiting["run"]["draft"]["draft_hash"]
    assert record["total_inr"] == sum(line["line_total_inr"] for line in waiting["run"]["draft"]["lines"]) == 274800
    assert (again["invocations"], resumed["invocations"]) == (0, 0)
    assert again["run"]["purchase_record"] == resumed["run"]["purchase_record"] == record
    assert conflict["error"] == "DecisionConflict"
    later = by_part[demo_script.PARTS[4]][0]["result"]["run"]  # the same parts in a later run
    bought = {line["part_number"] for line in waiting["run"]["draft"]["lines"]}
    assert later["draft"]["lines"] == [] and {n["part_number"] for n in later["draft"]["notes"]} == bought
    assert "possible_duplicate_procurement" in later["reviews"][-1]["reason_codes"] and later["purchase_record"] is None
    summary = by_part[demo_script.PARTS[5]][-1]["checks"][-1]
    assert summary == "1 log entry, 4 review requests, 3 decisions, 2 stored drafts, 1 confirmation, 1 purchase record"


def test_the_transcript_is_reproducible_text_without_times_paths_or_secrets(transcript):
    _, report, _ = transcript
    markdown = (report / "transcript.md").read_text(encoding="utf-8")
    raw = (report / "transcript.json").read_text(encoding="utf-8")
    for text in (markdown, raw):
        assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", text)
        assert "plantguard_team_demo_" not in text and "AppData" not in text and str(ROOT) not in text
        assert "API_KEY" not in text.upper() and "input_value" not in text
    assert "Outcome: **PASSED**. 16 commands, each in its own process." in markdown and "<time>" in raw
    assert all(f"## {part}" in markdown for part in demo_script.PARTS)


def test_the_demo_refuses_the_project_runtime_folder_and_a_non_empty_folder(tmp_path):
    report = tmp_path / "report"
    refused = subprocess.run([sys.executable, str(DEMO), "--report-dir", str(report), "--state-dir", str(ROOT / "runtime")],
                             capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert refused.returncode == 2 and "never uses the project's runtime folder" in refused.stderr
    used = tmp_path / "used"
    used.mkdir()
    (used / "something.txt").write_text("x", encoding="utf-8")
    refused = subprocess.run([sys.executable, str(DEMO), "--report-dir", str(report), "--state-dir", str(used)],
                             capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert refused.returncode == 2 and "must be an empty folder" in refused.stderr and not report.exists()


# ---------------------------------------------------------------- the command line itself


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    """One state folder with a run waiting for approval (started through the MCP server)."""
    folder = tmp_path_factory.mktemp("team_state")
    started = cli(folder, "start", "--offline-scenario", scenario("minor_robot_parts_to_buy"))
    assert started.code == 0 and started.json["waiting"], started.err[-2000:]
    return folder, started


def test_r3_r7_local_and_mcp_lookups_give_the_same_run(state, tmp_path):
    _, through_mcp = state
    local = cli(tmp_path, "start", "--offline-scenario", scenario("minor_robot_parts_to_buy"), lookups="local")
    assert local.code == 0 and local.json["run"] == through_mcp.json["run"]
    assert local.json["request"] == through_mcp.json["request"]
    assert local.json["run"]["draft"]["draft_hash"] == through_mcp.json["run"]["draft"]["draft_hash"]


def test_status_shows_the_operator_the_complete_draft_and_fills_nothing_in(state):
    folder, started = state
    run_id = started.json["run"]["run_id"]
    shown = cli(folder, "status", run_id, as_json=False)
    request = started.json["request"]
    assert shown.code == 0 and "WAITING FOR A HUMAN DECISION" in shown.out and "MOCK" in shown.out.upper()
    for expected in (request["record_id"], request["recommendation_hash"], request["procurement"]["draft_hash"],
                     "VPW-P-00017", "Human approval: REQUIRED", "it is not authentication",
                     "--draft-hash <draft hash>", "Total: INR 274,800", "mock purchase_requisition"):
        assert expected in shown.out, expected
    assert f"--draft-hash {request['procurement']['draft_hash']}" not in shown.out  # never pre-filled
    assert cli(folder, "status", run_id).json["invocations"] == 0
    pending = cli(folder, "pending")
    assert [r["run_id"] for r in pending.json["pending"]] == [run_id] and pending.json["unreadable"] == []


def test_refusals_change_nothing_and_have_exit_code_3(state):
    folder, started = state
    run_id, request = started.json["run"]["run_id"], started.json["request"]
    before = rows(folder, "SELECT COUNT(*) FROM decisions") + rows(folder, "SELECT COUNT(*) FROM m6_confirmations")
    attempts = [
        ["approve", run_id, *binding(started), "--approver", ASHA],
        ["approve", run_id, *binding(started), "--approver", ASHA, "--draft-hash", "0" * 64],
        ["approve", run_id, "--record-id", "PLANTGUARD-00000", "--hash", request["recommendation_hash"], "--approver", ASHA,
         "--draft-hash", request["procurement"]["draft_hash"]],
        ["approve", run_id, "--record-id", request["record_id"], "--hash", "e" * 64, "--approver", ASHA, "--draft-hash",
         request["procurement"]["draft_hash"]],
        ["reject", run_id, *binding(started), "--approver", "   ", "--reason", "no"],
        ["resume", "RUN-000000000000"],
        ["status", "not-a-run-id"],
        ["start"],
    ]
    for arguments in attempts:
        refused = cli(folder, *arguments)
        assert refused.code == 3 and refused.json["ok"] is False, arguments
    assert rows(folder, "SELECT COUNT(*) FROM decisions") + rows(folder, "SELECT COUNT(*) FROM m6_confirmations") == before == [(0,), (0,)]
    assert cli(folder, "approve", run_id).code == 2  # an incomplete command line
    assert cli(folder, "resume", run_id).json["waiting"]


def test_an_approval_through_the_m5_command_line_releases_no_purchase_record(tmp_path):
    started = cli(tmp_path, "start", "--offline-scenario", scenario("minor_robot_rejected"))
    run_id = started.json["run"]["run_id"]
    assert cli(tmp_path, "status", run_id, script=M5_CLI).code == 3  # M5 has no run of its own for this record
    m5_run = cli(tmp_path, "start", "--offline-scenario", scenario("minor_robot_rejected"), script=M5_CLI)
    assert m5_run.code == 0, m5_run.err[-1500:]
    if m5_run.json["waiting"]:  # M5 alone routes this criticality-C event to auto_log unless a review already exists
        approved = cli(tmp_path, "approve", run_id, *binding(m5_run), "--approver", ASHA, script=M5_CLI)
        assert approved.code == 0
        done = cli(tmp_path, "resume", run_id)
        assert done.json["run"]["purchase_record"] is None
        assert done.json["run"]["errors"][-1]["kind"] == "approved_but_not_created"
    assert rows(tmp_path, "SELECT COUNT(*) FROM m6_purchase_records") == [(0,)]


def test_the_approved_run_is_recorded_once_with_all_its_evidence(state):
    folder, started = state
    run_id, request = started.json["run"]["run_id"], started.json["request"]
    approve = ["approve", run_id, *binding(started), "--approver", ASHA, "--draft-hash", request["procurement"]["draft_hash"]]
    done = cli(folder, *approve)
    assert done.code == 0 and done.json["run"]["purchase_record"]["status"] == "created" and done.json["run"]["errors"] == []
    text = cli(folder, "status", run_id, as_json=False).out
    assert "MOCK purchase_requisition" in text and "nothing is ordered" in text.lower()
    assert cli(folder, *approve).json["invocations"] == 0
    ((key, run, approver, kind, total, level),) = rows(
        folder, "SELECT purchase_key, run_id, approver, kind, total_inr, required_authorisation FROM m6_purchase_records")
    assert (run, approver, kind, total, level) == (run_id, ASHA, "purchase_requisition", 274800, "maintenance_manager")
    assert rows(folder, "SELECT part_number, quantity FROM m6_purchase_lines ORDER BY part_number") == [
        ("VPW-P-00000", 9), ("VPW-P-00017", 11)]
    assert rows(folder, "SELECT approver, draft_hash FROM m6_confirmations") == [(ASHA, request["procurement"]["draft_hash"])]
    assert rows(folder, "SELECT outcome FROM m6_rechecks") == [("verified",)]
    assert [r[0] for r in rows(folder, "SELECT kind FROM m6_events ORDER BY event_id")] == [
        "draft_stored", "draft_confirmed", "purchase_created"]
    assert rows(folder, "SELECT action_type FROM actions ORDER BY rowid") == [("request_human_review",), ("approved",)]
    mirror = (folder / "outputs" / "purchase_records.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(mirror) == 1 and json.loads(mirror[0])["mock"] is True


# ---------------------------------------------------------------- R1, R6, R9-R11: the pieces exist and stay read-only


def test_r1_r11_the_required_files_exist_and_the_command_line_only_calls_the_library():
    for path in ("src/capstone/agents/team_roles.py", "src/capstone/agents/rag_agent.py",
                 "src/capstone/agents/procurement_agent.py", "src/capstone/agents/safety_reviewer.py",
                 "src/capstone/agents/reviewer_agent.py", "src/capstone/agents/action_agent.py",
                 "src/capstone/mcp/server.py", "src/capstone/mcp/client.py", "src/capstone/workflows/team_graph.py",
                 "src/capstone/workflows/team_runner.py", "src/capstone/tools/procurement_actions.py",
                 "tests/integration/test_mcp_erp.py", "tests/integration/test_team_graph_over_mcp.py"):
        assert (ROOT / path).is_file(), path
    source = CLI.read_text(encoding="utf-8")
    for word in ("INSERT", "sqlite3", "record_decision", "confirm_draft", "ensure_purchase_record", "store_draft",
                 "use_env_file=True", "os.environ["):
        assert word not in source, word
    assert "trn.decide_team_run(" in source and "loopback_only()" in source
    demo_source = DEMO.read_text(encoding="utf-8")
    assert "INSERT" not in demo_source and "UPDATE" not in demo_source and "DELETE" not in demo_source


def test_r6_the_mcp_allow_list_is_still_the_two_read_only_lookups():
    from capstone.schemas.erp import ERP_MCP_TOOL_NAMES

    assert ERP_MCP_TOOL_NAMES == ("find_spare_parts", "get_open_purchase_orders")
    for name in ("server.py", "client.py"):
        text = (ROOT / "src" / "capstone" / "mcp" / name).read_text(encoding="utf-8")
        assert "procurement_actions" not in text and "team_runner" not in text and "team_graph" not in text


def test_only_loopback_connections_are_allowed_by_the_command_line():
    import importlib.util
    import socket

    spec = importlib.util.spec_from_file_location("team_cli_under_test", CLI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = socket.socket.connect, socket.create_connection
    try:
        module.loopback_only()
        with socket.socket() as probe:
            with pytest.raises(RuntimeError, match="offline only"):
                probe.connect(("93.184.216.34", 80))
        with pytest.raises(RuntimeError, match="offline only"):
            socket.create_connection(("example.com", 80))
    finally:
        socket.socket.connect, socket.create_connection = original
