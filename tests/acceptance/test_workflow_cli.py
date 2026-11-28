"""M5 P7 acceptance: the workflow command line (scripts/workflow.py) run as a real command.

Every ``cli(...)`` call below starts ``python scripts/workflow.py`` as a separate operating-system process against a
temporary state folder; the process refuses all network connections itself. Stand-in models only (scenario files in
tests/fixtures/workflow/); the real M4 answer pipeline runs on a temporary index. A few argument-only checks call
``main(argv)`` in this process to keep the suite fast; they are marked as such.

README criteria covered here through the operator's interface: conditional routing works (auto-log versus human
approval), the human interrupt persists across processes, an approved resume does not repeat an action, approval is
enforced (binding, reject-only runs, first decision wins), retry is opt-in. The production runtime folders are
checked for being untouched at the end of the module."""

import hashlib
import importlib.util
import io
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "workflow.py"
FIXTURES = ROOT / "tests" / "fixtures" / "workflow"
MEMORY_DB = ROOT / "runtime/memory/plantguard_memory.sqlite3"
PRODUCTION = [ROOT / "runtime/outputs", ROOT / "runtime/checkpoints", ROOT / "runtime/qdrant", ROOT / "runtime/memory"]
pytestmark = pytest.mark.skipif(
    not (MEMORY_DB.is_file() and (ROOT / "runtime/mock_api/assets.json").is_file() and (ROOT / "runtime/qdrant").is_dir()),
    reason="runtime data not present (seed_runtime, ingest_corpus, memory seed)")
UNKNOWN = "RUN-000000000000"

from capstone.workflows import locks  # noqa: E402


def tree(path):
    return sorted((p.relative_to(path).as_posix(), p.stat().st_size) for p in Path(path).rglob("*") if p.is_file())


@pytest.fixture(scope="module", autouse=True)
def production_runtime_is_untouched():
    before = ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest())
    yield
    assert ([tree(p) for p in PRODUCTION], hashlib.sha256(MEMORY_DB.read_bytes()).hexdigest()) == before
    assert not (ROOT / "runtime" / "offline").exists()  # the temporary index is never built in the project


@pytest.fixture(scope="module")
def workflow_module():
    spec = importlib.util.spec_from_file_location("workflow_cli_under_test", CLI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Result:
    def __init__(self, done: subprocess.CompletedProcess):
        self.code, self.out, self.err = done.returncode, done.stdout, done.stderr
        try:
            self.json = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else None
        except ValueError:
            self.json = None


def cli(state: Path, *arguments: str, as_json: bool = True, cwd: Path = ROOT) -> Result:
    """One real CLI process."""
    command = [sys.executable, str(CLI), "--state-dir", str(state), *(["--json"] if as_json else []), *arguments]
    return Result(subprocess.run(command, capture_output=True, text=True, timeout=300, cwd=cwd))


def scenario(name: str) -> str:
    return str(FIXTURES / f"{name}.json")


def start(state: Path, name: str, *extra: str) -> Result:
    return cli(state, "start", "--offline-scenario", scenario(name), *extra)


def binding(result: Result) -> list[str]:
    return [result.json["run"]["run_id"], "--record-id", result.json["request"]["record_id"],
            "--hash", result.json["request"]["recommendation_hash"]]


def rows(state: Path, table: str = "actions") -> list:
    path = state / "outputs" / "workflow_actions.sqlite3"
    if not path.is_file():
        return []
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT * FROM {table}").fetchall()
    finally:
        conn.close()


def count(state: Path, action_type: str) -> int:
    return sum(1 for r in rows(state) if r[1] == action_type)


def queue_lines(state: Path) -> int:
    path = state / "outputs" / "human_review_requests.jsonl"
    return len([x for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]) if path.is_file() else 0


def evidence(state: Path):
    return (rows(state), rows(state, "decisions"), queue_lines(state))


# ---------------------------------------------------------------- start, status, pending, history


def test_start_status_pending_and_history_for_an_auto_logged_and_a_waiting_run(tmp_path):
    logged = start(tmp_path, "minor_belt_auto_log")
    assert logged.code == 0 and logged.json["ok"] and logged.json["scenario"] == "minor_belt_auto_log"
    run = logged.json["run"]
    assert (run["status"], run["outcome"], run["route"], run["risk_reasons"]) == ("completed", "logged", "auto_log", ["minor_c_asset"])
    assert run["actions"] == [{"action_type": "log_minor_issue", "status": "created", "review_id": None}]
    assert not logged.json["waiting"] and logged.json["request"] is None
    assert count(tmp_path, "log_minor_issue") == 1 and rows(tmp_path, "decisions") == []

    waiting = start(tmp_path, "critical_compressor_approve")
    assert waiting.code == 0 and waiting.json["waiting"]
    run_w = waiting.json["run"]
    assert (run_w["status"], run_w["route"], run_w["approval_status"]) == ("awaiting_approval", "human_approval", "pending")
    request = waiting.json["request"]
    assert request["allowed_decisions"] == ["approve", "reject"] and len(request["recommendation_hash"]) == 64
    assert request["recommendation"] == run_w["recommendation"]["text"] and "[manual-air-comp#s4-01]" in request["recommendation"]

    status = cli(tmp_path, "status", run_w["run_id"])  # the interrupt persisted: another process sees the same request
    assert status.code == 0 and status.json["waiting"] and status.json["request"] == request and status.json["run"] == run_w
    done = cli(tmp_path, "status", run["run_id"])
    assert done.code == 0 and not done.json["waiting"] and done.json["finished"] and done.json["run"]["outcome"] == "logged"

    pending = cli(tmp_path, "pending")
    assert pending.code == 0 and pending.json["total_runs"] == 2 and pending.json["unreadable"] == []
    assert [(p["run_id"], p["record_id"], p["request"]["allowed_decisions"]) for p in pending.json["pending"]] == [
        (run_w["run_id"], run_w["record_id"], ["approve", "reject"])]

    history = cli(tmp_path, "history", run_w["run_id"])
    (attempt,) = history.json["attempts"]
    assert history.code == 0 and (attempt["number"], attempt["status"], attempt["is_latest"], attempt["retries"]) == (
        1, "awaiting_approval", True, [])
    before = evidence(tmp_path)
    for command in (("status", run_w["run_id"]), ("pending",), ("history", run_w["run_id"])):  # read-only commands
        assert cli(tmp_path, *command).code == 0
    assert evidence(tmp_path) == before
    assert cli(tmp_path, "history", run_w["run_id"]).json == history.json  # no checkpoint was added by reading


def test_the_text_output_tells_the_operator_what_to_decide_and_how(tmp_path):
    shown = start(tmp_path, "critical_compressor_approve", ) if False else cli(
        tmp_path, "start", "--offline-scenario", scenario("critical_compressor_approve"), as_json=False)
    assert shown.code == 0 and shown.err == ""
    text = shown.out
    for expected in ("status: awaiting_approval", "route: human_approval   reasons: criticality_a",
                     "asset: VPW-AIR-COMP-01   criticality: A", "WAITING FOR A HUMAN DECISION",
                     "record ID: PLANTGUARD-90002", "allowed decisions: approve, reject",
                     "Top up compressor fluid to sight-glass midpoint", "cited: manual-air-comp#s4-01",
                     "The approver name is recorded for audit; it is not authentication."):
        assert expected in text, expected
    run_id = next(line.split()[1] for line in text.splitlines() if line.startswith("run RUN-"))
    record_hash = next(line.split()[-1] for line in text.splitlines() if "recommendation hash:" in line)
    assert f"approve {run_id} --record-id PLANTGUARD-90002 --hash {record_hash} --approver NAME" in text
    listed = cli(tmp_path, "pending", as_json=False)
    assert "1 run(s) waiting for a decision" in listed.out and run_id in listed.out and "1 run(s) in total" in listed.out
    approved = cli(tmp_path, "approve", run_id, "--record-id", "PLANTGUARD-90002", "--hash", record_hash,
                   "--approver", "Asha Rao", as_json=False)
    assert approved.code == 0 and "outcome: approved_recorded" in approved.out and "decision: approve by Asha Rao" in approved.out
    assert "action: approved (existing)" in approved.out and "WAITING" not in approved.out
    history = cli(tmp_path, "history", run_id, as_json=False)
    assert f"run {run_id}: 1 attempt(s)" in history.out and "<- latest state" in history.out


def test_the_same_event_cannot_be_started_twice_and_nothing_is_duplicated(tmp_path):
    first = start(tmp_path, "minor_belt_auto_log")
    waiting = start(tmp_path, "critical_compressor_approve")
    before = evidence(tmp_path)
    for name in ("minor_belt_auto_log", "critical_compressor_approve"):
        again = start(tmp_path, name)
        assert again.code == 3 and again.json == {"ok": False, "command": "start", "error": "RunAlreadyExists",
                                                  "exit_code": 3, "message": again.json["message"]}
        assert "was not overwritten" in again.json["message"]
    text = cli(tmp_path, "start", "--offline-scenario", scenario("minor_belt_auto_log"), as_json=False)
    assert text.code == 3 and text.out == "" and "refused (RunAlreadyExists)" in text.err and "Nothing was changed." in text.err
    assert "Traceback" not in text.err
    assert evidence(tmp_path) == before and count(tmp_path, "log_minor_issue") == 1 and queue_lines(tmp_path) == 1
    assert cli(tmp_path, "status", waiting.json["run"]["run_id"]).json["request"] == waiting.json["request"]
    assert cli(tmp_path, "status", first.json["run"]["run_id"]).json["run"] == first.json["run"]


# ---------------------------------------------------------------- approve


def test_approval_is_bound_to_the_run_record_and_hash_and_happens_exactly_once(tmp_path):
    waiting = start(tmp_path, "critical_compressor_approve")
    other = start(tmp_path, "critical_compressor_reject")
    run_id, record_id = waiting.json["run"]["run_id"], waiting.json["run"]["record_id"]
    good_hash = waiting.json["request"]["recommendation_hash"]
    before = evidence(tmp_path)
    wrong = [
        ([run_id, "--record-id", record_id, "--hash", "9" * 64], "DecisionRejected"),
        ([run_id, "--record-id", record_id, "--hash", good_hash[:12]], "DecisionRejected"),  # a prefix is not the hash
        ([run_id, "--record-id", record_id, "--hash", other.json["request"]["recommendation_hash"]], "DecisionRejected"),
        ([run_id, "--record-id", other.json["run"]["record_id"], "--hash", good_hash], "DecisionRejected"),
        ([other.json["run"]["run_id"], "--record-id", record_id, "--hash", good_hash], "DecisionRejected"),
        ([UNKNOWN, "--record-id", record_id, "--hash", good_hash], "RunNotFound"),
        (["RUN-nonsense", "--record-id", record_id, "--hash", good_hash], "RunNotFound"),
    ]
    for arguments, error in wrong:
        refused = cli(tmp_path, "approve", *arguments, "--approver", "Asha Rao")
        assert refused.code == 3 and refused.json["error"] == error and refused.json["ok"] is False, arguments
    for approver in ("", "   "):
        blank = cli(tmp_path, "approve", *binding(waiting), "--approver", approver)
        assert blank.code == 3 and blank.json["error"] == "DecisionRejected"
        assert "input_value" not in blank.json["message"] and "errors.pydantic.dev" not in blank.json["message"]
    assert evidence(tmp_path) == before  # refusals wrote nothing
    assert cli(tmp_path, "status", run_id).json["waiting"]

    approved = cli(tmp_path, "approve", *binding(waiting), "--approver", "Asha Rao", "--note", "Proceed at the next stop.")
    run = approved.json["run"]
    assert approved.code == 0 and (run["status"], run["outcome"], run["approval_status"]) == ("completed", "approved_recorded", "approved")
    assert (run["approval"]["approver"], run["approval"]["note"], run["approval"]["decision"]) == (
        "Asha Rao", "Proceed at the next stop.", "approve")
    assert run["recommendation_hash"] == good_hash and approved.json["invocations"] == 1
    assert [(a["action_type"], a["status"]) for a in run["actions"]] == [("request_human_review", "created"), ("approved", "existing")]
    assert len(rows(tmp_path, "decisions")) == 1 and count(tmp_path, "approved") == 1

    after = evidence(tmp_path)
    for _ in range(2):  # repeated approval and repeated resume: no node runs, nothing is written
        repeat = cli(tmp_path, "approve", *binding(waiting), "--approver", "Someone Else")
        assert repeat.code == 0 and repeat.json["invocations"] == 0 and repeat.json["run"]["approval"]["approver"] == "Asha Rao"
        resumed = cli(tmp_path, "resume", run_id)
        assert resumed.code == 0 and resumed.json["invocations"] == 0 and resumed.json["run"] == run
    conflict = cli(tmp_path, "reject", *binding(waiting), "--approver", "Asha Rao", "--reason", "Changed my mind.")
    assert conflict.code == 3 and conflict.json["error"] == "DecisionConflict" and "first valid decision stands" in conflict.json["message"]
    assert evidence(tmp_path) == after and count(tmp_path, "approved") == 1 and count(tmp_path, "request_human_review") == 2
    assert cli(tmp_path, "status", other.json["run"]["run_id"]).json["waiting"]  # the other run was never touched
    assert [p["run_id"] for p in cli(tmp_path, "pending").json["pending"]] == [other.json["run"]["run_id"]]


def test_binding_arguments_are_mandatory_and_never_filled_in(tmp_path, workflow_module):
    waiting = start(tmp_path, "critical_compressor_approve")
    run_id, record_id = waiting.json["run"]["run_id"], waiting.json["run"]["record_id"]
    good_hash = waiting.json["request"]["recommendation_hash"]
    incomplete = [
        ["approve", run_id, "--record-id", record_id, "--approver", "Asha Rao"],  # no --hash
        ["approve", run_id, "--hash", good_hash, "--approver", "Asha Rao"],  # no --record-id
        ["approve", run_id, "--record-id", record_id, "--hash", good_hash],  # no --approver
        ["approve", "--record-id", record_id, "--hash", good_hash, "--approver", "Asha Rao"],  # no run
        ["reject", run_id, "--record-id", record_id, "--hash", good_hash, "--approver", "Asha Rao"],  # no --reason
        ["reject", run_id, "--record-id", record_id, "--approver", "Asha Rao", "--reason", "No."],
        ["reject", run_id, "--hash", good_hash, "--approver", "Asha Rao", "--reason", "No."],
        ["reject", run_id, "--record-id", record_id, "--hash", good_hash, "--reason", "No."],
        ["approve", run_id, "--record-id", record_id, "--hash", good_hash, "--approver", "Asha Rao", "--reason", "x"],
    ]
    real = cli(tmp_path, *incomplete[0])  # one as a real process ...
    assert real.code == 2 and "--hash" in real.err and real.out == ""
    real = cli(tmp_path, *incomplete[4])
    assert real.code == 2 and "--reason" in real.err
    for arguments in incomplete:  # ... all of them through the same entry point
        assert workflow_module.main(["--state-dir", str(tmp_path), "--json", *arguments], out=io.StringIO(), err=io.StringIO()) == 2
    assert rows(tmp_path, "decisions") == [] and cli(tmp_path, "status", run_id).json["waiting"]


# ---------------------------------------------------------------- reject


def test_rejection_needs_a_reason_and_never_creates_an_approved_action(tmp_path):
    waiting = start(tmp_path, "critical_compressor_reject")
    run_id = waiting.json["run"]["run_id"]
    for reason in ("", "   ", "\t"):
        blank = cli(tmp_path, "reject", *binding(waiting), "--approver", "Asha Rao", "--reason", reason)
        assert blank.code == 3 and blank.json["error"] == "DecisionRejected" and "a rejection needs a note" in blank.json["message"]
    assert rows(tmp_path, "decisions") == [] and cli(tmp_path, "status", run_id).json["waiting"]

    rejected = cli(tmp_path, "reject", *binding(waiting), "--approver", "Asha Rao", "--reason", "Within limits; monitor one more shift.")
    run = rejected.json["run"]
    assert rejected.code == 0 and (run["status"], run["outcome"], run["approval_status"]) == ("completed", "rejected", "rejected")
    assert (run["approval"]["decision"], run["approval"]["note"]) == ("reject", "Within limits; monitor one more shift.")
    assert [a["action_type"] for a in run["actions"]] == ["request_human_review"]
    assert len(rows(tmp_path, "decisions")) == 1 and count(tmp_path, "approved") == 0
    assert not (tmp_path / "outputs" / "approved_recommendations.jsonl").exists()

    after = evidence(tmp_path)
    late = cli(tmp_path, "approve", *binding(waiting), "--approver", "Asha Rao")
    assert late.code == 3 and late.json["error"] == "DecisionConflict"
    again = cli(tmp_path, "reject", *binding(waiting), "--approver", "Other", "--reason", "Typed again.")
    assert again.code == 0 and again.json["invocations"] == 0 and again.json["run"]["approval"]["note"] == "Within limits; monitor one more shift."
    assert cli(tmp_path, "resume", run_id).json["invocations"] == 0
    assert evidence(tmp_path) == after and count(tmp_path, "approved") == 0
    assert cli(tmp_path, "pending").json["pending"] == []


def test_a_non_actionable_recommendation_can_only_be_rejected(tmp_path):
    waiting = start(tmp_path, "abstained_reject_only")
    request = waiting.json["request"]
    assert waiting.code == 0 and waiting.json["waiting"] and waiting.json["run"]["recommendation"]["status"] == "abstained"
    assert request["can_approve"] is False and request["allowed_decisions"] == ["reject"]
    text = cli(tmp_path, "status", waiting.json["run"]["run_id"], as_json=False).out
    assert "allowed decisions: reject" in text and "cannot be approved" in text
    assert "approve: python" not in text and "reject:  python scripts/workflow.py reject" in text

    refused = cli(tmp_path, "approve", *binding(waiting), "--approver", "Asha Rao")
    assert refused.code == 3 and refused.json["error"] == "DecisionRejected"
    assert "only an answered recommendation can be approved" in refused.json["message"]
    assert rows(tmp_path, "decisions") == [] and count(tmp_path, "approved") == 0
    assert cli(tmp_path, "pending").json["pending"][0]["request"]["allowed_decisions"] == ["reject"]

    closed = cli(tmp_path, "reject", *binding(waiting), "--approver", "Asha Rao", "--reason", "No usable recommendation.")
    assert closed.code == 0 and closed.json["run"]["outcome"] == "rejected" and count(tmp_path, "approved") == 0
    assert cli(tmp_path, "approve", *binding(waiting), "--approver", "Asha Rao").code == 3 and count(tmp_path, "approved") == 0


# ---------------------------------------------------------------- resume, unknown runs, missing checkpoints


def test_resume_never_starts_a_run_and_missing_checkpoints_are_refused(tmp_path, workflow_module):
    state = tmp_path / "state"
    for command in (("resume", UNKNOWN), ("status", UNKNOWN), ("history", UNKNOWN),
                    ("approve", UNKNOWN, "--record-id", "PLANTGUARD-90002", "--hash", "9" * 64, "--approver", "A"),
                    ("reject", UNKNOWN, "--record-id", "PLANTGUARD-90002", "--hash", "9" * 64, "--approver", "A", "--reason", "x")):
        refused = cli(state, *command)
        assert refused.code == 3 and refused.json["error"] == "RunNotFound" and refused.json["ok"] is False, command
    empty = cli(state, "pending")
    assert empty.code == 0 and empty.json["pending"] == [] and empty.json["total_runs"] == 0
    # Asking about an unknown run creates no checkpoint database, no action database and no run. (A decision command
    # takes the per-run lock before it looks the run up, so an empty lock file under checkpoints/locks may exist.)
    assert not (state / "checkpoints" / "plantguard_workflow.sqlite3").exists() and not (state / "outputs").exists()
    assert not (state / "offline").exists()
    leftovers = [p.relative_to(state).as_posix() for p in state.rglob("*") if p.is_file()]
    assert all(name.startswith("checkpoints/locks/") and name.endswith(".lock") for name in leftovers), leftovers

    waiting = start(state, "critical_compressor_approve")
    run_id = waiting.json["run"]["run_id"]
    before = evidence(state)
    for bad in (UNKNOWN, "RUN-xyz", "PLANTGUARD-90002", "../checkpoints", "RUN-0123456789ab", ""):  # in this process: fast
        for command in ("resume", "status", "history"):
            out = io.StringIO()
            code = workflow_module.main(["--state-dir", str(state), "--json", command, bad], out=out, err=io.StringIO())
            assert code == 3 and json.loads(out.getvalue())["error"] == "RunNotFound", (command, bad)
    text = cli(state, "resume", UNKNOWN, as_json=False)
    assert text.code == 3 and "refused (RunNotFound)" in text.err and "Nothing was changed." in text.err and text.out == ""
    assert cli(state, "pending").json["total_runs"] == 1 and evidence(state) == before  # nothing was started

    idle = cli(state, "resume", run_id)  # waiting, no decision: resume keeps waiting
    assert idle.code == 0 and idle.json["waiting"] and idle.json["invocations"] == 0 and idle.json["request"] == waiting.json["request"]
    assert evidence(state) == before and rows(state, "decisions") == []


def test_start_needs_a_usable_offline_scenario_and_live_providers_stay_disabled(tmp_path):
    none = cli(tmp_path, "start")
    assert none.code == 3 and none.json["error"] == "Refused" and "live providers are not enabled" in none.json["message"]
    assert "--offline-scenario" in none.json["message"]
    retry_only = cli(tmp_path, "start", "--retry-failed")
    assert retry_only.code == 3 and "live providers are not enabled" in retry_only.json["message"]
    missing = cli(tmp_path, "start", "--offline-scenario", str(tmp_path / "nope.json"))
    assert missing.code == 3 and missing.json["error"] == "OfflineError" and "cannot read the scenario file" in missing.json["message"]
    files = {
        "not_json.json": ("{nope", "not valid JSON"),
        "extra.json": (json.dumps({**json.loads((FIXTURES / "minor_belt_auto_log.json").read_text(encoding="utf-8")),
                                   "result": "auto_log"}), "unknown scenario keys"),
        "canned.json": (json.dumps({**json.loads((FIXTURES / "minor_belt_auto_log.json").read_text(encoding="utf-8")),
                                    "answer": {"mode": "canned", "status": "answered"}}), "answer.mode"),
        "bad_record.json": (json.dumps({"scenario_version": 1, "name": "x", "record": {"record_id": "bad id"},
                                        "answer": {"mode": "extractive"}}), "unusable record_id"),
    }
    for name, (content, message) in files.items():
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        refused = cli(tmp_path, "start", "--offline-scenario", str(path))
        assert refused.code == 3 and refused.json["error"] == "OfflineError" and message in refused.json["message"], name
    assert not (tmp_path / "checkpoints").exists() and not (tmp_path / "outputs").exists()  # nothing was started
    assert cli(tmp_path, "pending").json["total_runs"] == 0


def test_an_invalid_intake_record_is_a_clarification_not_a_crash(tmp_path):
    data = json.loads((FIXTURES / "minor_belt_auto_log.json").read_text(encoding="utf-8"))
    data["record"]["asset_tag"] = "VPW-CONV-BELT-99"  # not in the asset register
    path = tmp_path / "unknown_asset.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = cli(tmp_path / "state", "start", "--offline-scenario", str(path))
    run = result.json["run"]
    assert result.code == 0 and (run["status"], run["outcome"], run["route"]) == ("completed", "clarification_requested", "clarify")
    assert run["actions"] == [] and rows(tmp_path / "state") == []


# ---------------------------------------------------------------- retry is opt-in


def test_retry_is_opt_in_refused_when_not_eligible_and_recorded_in_the_history(tmp_path):
    queue = tmp_path / "outputs" / "human_review_requests.jsonl"
    queue.mkdir(parents=True)  # a folder where the queue file should be: the queue line cannot be written
    failed = start(tmp_path, "queue_failure_retry")
    run = failed.json["run"]
    assert failed.code == 1 and run["status"] == "failed" and not failed.json["waiting"]  # exit code 1: the run failed
    assert [(e["node"], e["kind"]) for e in run["errors"]] == [("request_review", "review_queue_unavailable")]
    assert count(tmp_path, "request_human_review") == 1 and cli(tmp_path, "pending").json["pending"] == []
    text = cli(tmp_path, "status", run["run_id"], as_json=False)
    assert text.code == 0 and "status: failed" in text.out and "WAITING" not in text.out

    undecidable = cli(tmp_path, "approve", run["run_id"], "--record-id", run["record_id"], "--hash", run["recommendation_hash"],
                      "--approver", "Asha Rao")
    assert undecidable.code == 3 and undecidable.json["error"] == "DecisionRejected" and "not waiting for a decision" in undecidable.json["message"]
    assert cli(tmp_path, "resume", run["run_id"]).json["run"]["status"] == "failed"  # resume does not restart it

    still = start(tmp_path, "queue_failure_retry", "--retry-failed")  # the queue is still blocked: fails again, recorded
    assert still.code == 1 and still.json["run"]["status"] == "failed" and still.json["run"]["actions"][0]["status"] == "existing"
    queue.rmdir()
    plain = start(tmp_path, "queue_failure_retry")  # never the default
    assert plain.code == 3 and plain.json["error"] == "RunAlreadyExists"
    retried = start(tmp_path, "queue_failure_retry", "--retry-failed")
    assert retried.code == 0 and retried.json["waiting"] and retried.json["run"]["run_id"] == run["run_id"]
    assert retried.json["run"]["actions"] == [{"action_type": "request_human_review", "status": "existing",
                                               "review_id": run["actions"][0]["review_id"]}]
    assert count(tmp_path, "request_human_review") == 1 and queue_lines(tmp_path) == 1 and rows(tmp_path, "decisions") == []

    history = cli(tmp_path, "history", run["run_id"])
    attempts = history.json["attempts"]
    assert [(a["number"], a["status"], a["is_latest"]) for a in attempts] == [
        (1, "failed", False), (2, "failed", False), (3, "awaiting_approval", True)]
    assert attempts[0]["retries"] == [] and [r["attempt"] for a in attempts[1:] for r in a["retries"]] == [2, 3]
    assert attempts[2]["retries"][0]["failed_checkpoint_id"] == attempts[1]["checkpoint_ids"][-1]
    assert attempts[1]["retries"][0]["failed_errors"] == [["request_review", "review_queue_unavailable"]]
    shown = cli(tmp_path, "history", run["run_id"], as_json=False).out
    assert "3 attempt(s)" in shown and shown.count("retry accepted at") == 2 and "attempt 1: status failed" in shown

    for name, expected in (("queue_failure_retry", "not finished"),):  # waiting: no further retry
        again = start(tmp_path, name, "--retry-failed")
        assert again.code == 3 and again.json["error"] == "RunAlreadyExists" and expected in again.json["message"]
    done = cli(tmp_path, "approve", *binding(retried), "--approver", "Ravi Kumar")
    assert done.code == 0 and done.json["run"]["outcome"] == "approved_recorded" and count(tmp_path, "approved") == 1
    final = start(tmp_path, "queue_failure_retry", "--retry-failed")  # decided: never retryable
    assert final.code == 3 and final.json["error"] == "RunAlreadyExists"
    assert len(cli(tmp_path, "history", run["run_id"]).json["attempts"]) == 3 and count(tmp_path, "approved") == 1


def test_retry_flag_on_runs_that_did_not_fail_changes_nothing(tmp_path):
    logged = start(tmp_path, "minor_belt_auto_log")
    waiting = start(tmp_path, "critical_compressor_reject")
    before = evidence(tmp_path)
    for name in ("minor_belt_auto_log", "critical_compressor_reject"):
        refused = start(tmp_path, name, "--retry-failed")
        assert refused.code == 3 and refused.json["error"] == "RunAlreadyExists" and "cannot be retried" in refused.json["message"]
    assert evidence(tmp_path) == before
    for result in (logged, waiting):
        (attempt,) = cli(tmp_path, "history", result.json["run"]["run_id"]).json["attempts"]
        assert attempt["retries"] == []


# ---------------------------------------------------------------- busy runs and storage problems


def test_a_run_that_is_busy_in_another_process_is_refused_with_exit_code_4(tmp_path):
    waiting = start(tmp_path, "critical_compressor_approve")
    run_id = waiting.json["run"]["run_id"]
    before = evidence(tmp_path)
    with locks.run_lock(tmp_path / "checkpoints" / "locks", run_id):  # this process holds the run
        for command in (("approve", *binding(waiting), "--approver", "Asha Rao"), ("resume", run_id),
                        ("start", "--offline-scenario", scenario("critical_compressor_approve"), "--retry-failed")):
            busy = cli(tmp_path, *command)
            assert busy.code == 4 and busy.json["error"] == "RunBusy", command
        text = cli(tmp_path, "resume", run_id, as_json=False)
        assert text.code == 4 and "refused (RunBusy)" in text.err and "Nothing was changed." in text.err
        assert cli(tmp_path, "status", run_id).code == 0  # reading does not need the lock
    assert evidence(tmp_path) == before
    assert cli(tmp_path, "approve", *binding(waiting), "--approver", "Asha Rao").json["run"]["outcome"] == "approved_recorded"


def test_a_damaged_checkpoint_file_gives_exit_code_5_and_is_not_replaced(tmp_path):
    waiting = start(tmp_path, "critical_compressor_approve")
    run_id = waiting.json["run"]["run_id"]
    folder = tmp_path / "checkpoints"
    for extra in list(folder.glob("*-wal")) + list(folder.glob("*-shm")):
        extra.unlink()
    garbage = b"not a database" * 300
    (folder / "plantguard_workflow.sqlite3").write_bytes(garbage)
    before = evidence(tmp_path)
    for command in (("status", run_id), ("resume", run_id), ("history", run_id), ("pending",),
                    ("approve", *binding(waiting), "--approver", "Asha Rao"),
                    ("start", "--offline-scenario", scenario("critical_compressor_approve")),
                    ("start", "--offline-scenario", scenario("critical_compressor_approve"), "--retry-failed")):
        broken = cli(tmp_path, *command)
        assert broken.code == 5 and broken.json["error"] == "CheckpointUnavailable", command
    text = cli(tmp_path, "status", run_id, as_json=False)
    assert text.code == 5 and "error (CheckpointUnavailable)" in text.err and "Traceback" not in text.err
    assert (folder / "plantguard_workflow.sqlite3").read_bytes() == garbage and evidence(tmp_path) == before
    assert rows(tmp_path, "decisions") == []


def test_a_checkpoint_that_claims_an_approval_is_reported_not_trusted(tmp_path):
    from capstone.workflows import approvals as ap
    from capstone.workflows import checkpoints as cp
    from capstone.workflows import graph as wg
    from capstone.workflows import offline as off

    waiting = start(tmp_path, "critical_compressor_approve")
    other = start(tmp_path, "critical_compressor_reject")
    run = waiting.json["run"]
    forged = ap.make_decision(run["run_id"], run["record_id"], run["recommendation_hash"], "approve", "Mallory")
    with off.offline_deps(tmp_path, None, with_pipeline=False) as deps:  # someone edits the checkpoint by hand
        with cp.open_checkpointer(tmp_path / "checkpoints", must_exist=True) as saver:
            wg.build_graph(deps, saver).update_state(cp.thread_config(run["run_id"]), {
                "approval_status": "approved", "approval": forged, "status": "running"}, as_node="await_approval")
    for command in (("status", run["run_id"]), ("resume", run["run_id"]),
                    ("approve", *binding(waiting), "--approver", "Asha Rao")):
        refused = cli(tmp_path, *command)
        assert refused.code == 5 and refused.json["error"] == "CheckpointInconsistent", command
    assert rows(tmp_path, "decisions") == [] and count(tmp_path, "approved") == 0
    listed = cli(tmp_path, "pending")
    assert listed.code == 0 and [p["run_id"] for p in listed.json["pending"]] == [other.json["run"]["run_id"]]
    assert [u["run_id"] for u in listed.json["unreadable"]] == [run["run_id"]]
    assert "UNREADABLE" in cli(tmp_path, "pending", as_json=False).out


# ---------------------------------------------------------------- command line itself


@pytest.mark.parametrize("argv", [
    [], ["launch"], ["start", "--offline-scenario"], ["status"], ["resume"], ["history"], ["status", "A", "B"],
    ["pending", "extra"], ["--state-dir"], ["--no-such-option", "pending"], ["start", "--input", "x.json"],
    ["approve"], ["reject"], ["start", "--retry-failed", "yes"],
])
def test_invalid_command_lines_return_exit_code_2(tmp_path, workflow_module, argv, capsys):
    assert workflow_module.main(["--state-dir", str(tmp_path), *argv]) == 2  # (in this process)
    captured = capsys.readouterr()
    assert "usage:" in captured.err and captured.out == ""
    assert list(tmp_path.iterdir()) == []


def test_invalid_command_line_as_a_real_process_and_help(tmp_path):
    bad = cli(tmp_path, "launch")
    assert bad.code == 2 and "usage:" in bad.err and "invalid choice" in bad.err and bad.out == ""
    nothing = subprocess.run([sys.executable, str(CLI)], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert nothing.returncode == 2 and "usage:" in nothing.stderr
    helped = subprocess.run([sys.executable, str(CLI), "--help"], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert helped.returncode == 0
    for command in ("start", "status", "pending", "approve", "reject", "resume", "history", "--state-dir", "--json"):
        assert command in helped.stdout
    approve_help = subprocess.run([sys.executable, str(CLI), "approve", "--help"], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert approve_help.returncode == 0 and "not authentication" in approve_help.stdout
    assert list(tmp_path.iterdir()) == []


def test_the_default_state_folder_is_runtime_and_the_cli_works_from_another_directory(tmp_path, workflow_module):
    args = workflow_module.build_parser().parse_args(["pending"])
    assert args.state_dir == ROOT / "runtime" and args.json is False  # (not executed with the default: tests use tmp)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    state = tmp_path / "state"
    logged = cli(state, "start", "--offline-scenario", scenario("minor_belt_auto_log"), cwd=elsewhere)
    assert logged.code == 0 and logged.json["run"]["outcome"] == "logged"
    assert sorted(p.name for p in state.iterdir()) == ["checkpoints", "offline", "outputs"] and list(elsewhere.iterdir()) == []
    assert (state / "offline" / "scenarios" / f"{logged.json['run']['run_id']}.json").is_file()
    assert (state / "offline" / "fake_index").is_dir() and (state / "checkpoints" / "plantguard_workflow.sqlite3").is_file()


def test_the_cli_contains_no_workflow_rules_of_its_own():
    source = CLI.read_text(encoding="utf-8")
    code = source.split('"""', 2)[2]
    for forbidden in ("sqlite3", "INSERT", "record_decision", "interrupt(", "Command(", "build_graph", "run_lock(",
                      "recommendation_hash(", "can_approve(", "decide(", "route ==", "litellm", "api_key", '".env"',
                      "load_dotenv", "use_env_file", "answer_question", "write_text", "open("):
        assert forbidden not in code, forbidden
    for used in ("cp.start_run(", "cp.resume_run(", "cp.decide_run(", "cp.load_run(", "cp.run_history(", "cp.list_runs("):
        assert code.count(used) >= 1, used  # every command goes through the P6 library
    assert "retry_failed=args.retry_failed" in code and 'action="store_true"' in code  # retry only when asked
    assert "socket.socket.connect = _refuse_network" in code


def test_the_cli_process_refuses_network_connections(tmp_path):
    probe = ("import runpy, socket, sys\n"
             "sys.argv = ['workflow.py', '--state-dir', sys.argv[1], '--json', 'pending']\n"
             "try:\n    runpy.run_path(sys.argv_path, run_name='__main__')\nexcept SystemExit as e:\n    code = e.code\n"
             "try:\n    socket.create_connection(('127.0.0.1', 9))\n    print('CONNECTED')\n"
             "except RuntimeError as e:\n    print('BLOCKED', code, e)\n").replace("sys.argv_path", repr(str(CLI)))
    done = subprocess.run([sys.executable, "-c", probe, str(tmp_path)], capture_output=True, text=True, timeout=120, cwd=ROOT)
    assert "BLOCKED 0 network access is disabled" in done.stdout and "CONNECTED" not in done.stdout, done.stdout + done.stderr
