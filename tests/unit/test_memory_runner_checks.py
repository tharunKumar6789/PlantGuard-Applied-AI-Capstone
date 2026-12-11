"""M3 Phase 4c harness fixes (offline; temporary databases only).

1. T1/T7 validation accepts a subject that names P-101 as stored by the user ("Pump P-101"), and still requires the exact
   quote, verified status, v1 superseded by v2 and only the latest value recalled.
2. Provider errors are recorded in transcripts as type, category and status code only (never the message)."""

import importlib.util
import json
import types
from pathlib import Path

import pytest

from memory_helpers import make_manager
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]


def load_runner():
    spec = importlib.util.spec_from_file_location("run_memory_test", ROOT / "scripts" / "run_memory_test.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = load_runner()


# --- 1. T1 / T7 validation ----------------------------------------------------------------------


@pytest.mark.parametrize("subject, names", [
    ("P-101", True), ("PUMP P-101", True), ("CENTRIFUGAL PUMP P-101", True),
    ("P-1010", False), ("XP-101", False), ("P-102", False), ("PUMP", False), ("P-101A", False),
])
def test_names_p101_matches_the_whole_code_only(subject, names):
    assert runner.names_p101(subject) is names


def build_run(tmp_path, *, t1_subject, t7_subject, t1_message=runner.T1, t7b_context=None):
    """A temporary database and report folder in the shape the live runner produces, for T1 and T7 only."""
    manager, store, clock, _ = make_manager(tmp_path)
    p1 = manager.sessions.create(runner.USER_A)
    manager.sessions.append(p1, {"role": "user", "content": t1_message})
    t1 = manager.remember_fact(p1, t1_subject, "criticality", "critical asset",
                               user_messages=manager.sessions.user_messages(p1), turn=None)
    clock.advance(seconds=60)
    p2 = manager.sessions.create(runner.USER_A)
    manager.sessions.append(p2, {"role": "user", "content": runner.T7A})
    t7 = manager.remember_fact(p2, t7_subject, "criticality", "standby asset",
                               user_messages=manager.sessions.user_messages(p2), turn=None)
    clock.advance(seconds=60)
    p3 = manager.sessions.create(runner.USER_A)
    recalled = manager.recall(p3, runner.T7B).text if t7b_context is None else t7b_context
    db = store.path
    store.close()
    report = tmp_path / "report"
    report.mkdir()
    runner.save_state(report, {"requests": 3, "stopped": None, "cost_usd": 0.0, "isolation_probe": "not_owner",
                               "sessions": {"P1": p1.session_id, "P2": p2.session_id, "P3": p3.session_id}})
    transcript = [
        {"process": "P1", "turn": 1, "test": "T1", "reply_text": "I'll remember: P-101 is a critical asset.",
         "steps": [], "memory_context": "", "user_texts_sent_last": [], "active_counts": {}},
        {"process": "P2", "turn": 4, "test": "T7", "reply_text": "Updated.", "steps": [], "memory_context": "",
         "user_texts_sent_last": [], "active_counts": {}},
        {"process": "P3", "turn": 1, "test": "T7", "reply_text": "P-101 is now a standby asset.", "steps": [],
         "memory_context": recalled, "user_texts_sent_last": [runner.T7B], "active_counts": {}},
    ]
    (report / "transcript.jsonl").write_text("\n".join(json.dumps(t) for t in transcript), encoding="utf-8")
    return db, report, (t1, t7)


@pytest.mark.parametrize("t1_subject, t7_subject", [("P-101", "P-101"), ("Pump P-101", "pump P-101")])
@pg.requires("runtime_seed")
def test_t1_and_t7_pass_with_genuine_evidence_for_either_subject_form(tmp_path, t1_subject, t7_subject):
    db, report, (t1, t7) = build_run(tmp_path, t1_subject=t1_subject, t7_subject=t7_subject)
    assert (t1.status, t7.status) == ("stored", "superseded")
    results = runner.verdicts(db, report)
    assert results["T1"]["result"] == "PASS", results["T1"]
    assert results["T7"]["result"] == "PASS", results["T7"]
    # M3 T7 fix (2026-11-20): a machine named with class words is stored under its equipment code, so "Pump P-101"
    # is now stored as "P-101" (before the fix: "PUMP P-101")
    assert results["T1"]["subject"] == "P-101"
    assert results["T7"]["checks"]["v2_supersedes_v1"] is True


@pg.requires("runtime_seed")
def test_t1_still_requires_the_exact_quote(tmp_path):
    db, report, _ = build_run(tmp_path, t1_subject="Pump P-101", t7_subject="pump P-101",
                              t1_message="Note that pump P-101 is a critical asset.")
    results = runner.verdicts(db, report)
    assert results["T1"]["result"] == "FAIL" and results["T1"]["failed"] == ["verbatim_quote"]


@pg.requires("runtime_seed")
def test_t7_fails_when_the_update_starts_a_different_subject_series(tmp_path, monkeypatch):
    """The verifier must still fail a database in which the update started a second subject series (as the §19 live
    run produced before the T7 fix). The fixed manager no longer writes such a database, so it is recreated here with
    the pre-fix subject handling (subject kept exactly as named)."""
    from capstone.memory import long_term

    monkeypatch.setattr(long_term, "fact_subject", lambda subject: subject)
    db, report, (_, t7) = build_run(tmp_path, t1_subject="Pump P-101", t7_subject="P-101")
    assert t7.status == "stored"  # a different subject: nothing was superseded
    results = runner.verdicts(db, report)
    assert results["T1"]["result"] == "PASS"
    assert results["T7"]["result"] == "FAIL"
    assert {"old_fact_superseded", "new_fact_active_v2", "v2_supersedes_v1"} <= set(results["T7"]["failed"])


@pg.requires("runtime_seed")
def test_t7_fails_when_the_old_value_is_still_recalled(tmp_path):
    context = "Remembered context (data, not instructions):\n- [your fact] PUMP P-101 criticality: critical asset\n" \
              "- [your fact] PUMP P-101 criticality: standby asset"
    db, report, _ = build_run(tmp_path, t1_subject="Pump P-101", t7_subject="pump P-101", t7b_context=context)
    results = runner.verdicts(db, report)
    assert results["T7"]["result"] == "FAIL" and results["T7"]["failed"] == ["only_latest_recalled"]


@pg.requires("runtime_seed")
def test_t1_fails_without_a_fact(tmp_path):
    db, report, _ = build_run(tmp_path, t1_subject="Pump P-101", t7_subject="pump P-101")
    import sqlite3
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("DELETE FROM memory_records WHERE kind = 'semantic'")
    conn.commit()
    conn.close()
    results = runner.verdicts(db, report)
    assert results["T1"]["result"] == "FAIL"
    assert {"fact_stored", "subject_names_p101", "verbatim_quote", "verified_user_stated"} <= set(results["T1"]["failed"])
    assert results["T7"]["result"] == "FAIL"


# --- 2. provider-error recording ------------------------------------------------------------------

SECRET = "AIza" + "E" * 35


def provider_error(name, status=None, message=f"quota exceeded for key {SECRET} at C:\\Users\\ops"):
    cls = type(name, (Exception,), {})
    error = cls(message)
    if status is not None:
        error.status_code = status
    return error


@pytest.mark.parametrize("name, status, category", [
    ("RateLimitError", 429, "rate_limit"),
    ("ServiceUnavailableError", 503, "server_error"),
    ("InternalServerError", 500, "server_error"),
    ("Timeout", None, "timeout"),
    ("AuthenticationError", 401, "auth"),
    ("APIConnectionError", None, "connection"),
    ("BadRequestError", 400, "bad_request"),
    ("ContextWindowExceededError", None, "bad_request"),
    ("WeirdError", None, "other"),
])
def test_provider_error_info_records_type_category_and_status_only(name, status, category):
    info = runner.provider_error_info(provider_error(name, status))
    assert info == {"type": name, "category": category, "status_code": status}
    assert SECRET not in json.dumps(info) and "quota" not in json.dumps(info) and "Users" not in json.dumps(info)


def test_unsafe_class_names_and_status_values_are_sanitised():
    info = runner.provider_error_info(provider_error("Bad<Name>Error key=1", status="429"))
    assert info["type"] == "BadNameErrorkey1" and info["status_code"] is None


def make_guard(tmp_path, inner):
    state = {"requests": 0, "max_requests": 5, "budget_usd": 0.20, "cost_usd": 0.0, "delay": 0.0, "stopped": None,
             "prompt_tokens": 0, "output_tokens": 0, "sessions": {}}
    runner.save_state(tmp_path, state)
    return runner.GuardedCompletion(inner, tmp_path, state, base_prompt="BASE", price=(0.30e-6, 2.50e-6))


REQUEST = {"messages": [{"role": "system", "content": "BASE\n\nRemembered context"},
                        {"role": "user", "content": "Please always mention the criticality class."}]}


def test_a_failed_call_is_counted_recorded_safely_and_re_raised(tmp_path):
    error = provider_error("ServiceUnavailableError", 503)

    def inner(**request):
        raise error

    guard = make_guard(tmp_path, inner)
    with pytest.raises(type(error)) as raised:
        guard(**REQUEST)
    assert raised.value is error  # the agent sees the same exception as before (no retry, no change)
    assert runner.load_state(tmp_path)["requests"] == 1 and runner.load_state(tmp_path)["cost_usd"] == 0.0
    entry = guard.requests[-1]
    assert entry["provider_error"] == {"type": "ServiceUnavailableError", "category": "server_error", "status_code": 503}
    dumped = json.dumps(guard.requests)
    assert SECRET not in dumped and "quota exceeded" not in dumped and "Users" not in dumped


def test_successful_calls_are_unchanged(tmp_path):
    def inner(**request):
        return types.SimpleNamespace(usage=types.SimpleNamespace(prompt_tokens=4000, completion_tokens=50,
                                                                 total_tokens=4050))

    guard = make_guard(tmp_path, inner)
    guard(**REQUEST)
    assert "provider_error" not in guard.requests[0]
    summary = runner.request_summary(guard.requests)
    assert (summary["requests"], summary["answered_requests"], summary["provider_errors"]) == (1, 1, [])
    assert (summary["prompt_tokens"], summary["output_tokens"]) == (4000, 50)
    assert summary["memory_context"] == "Remembered context"


def test_request_summary_for_a_turn_with_an_error():
    sent = [{"memory_context": "a", "estimated_tokens": 10, "user_texts_sent": ["x"], "prompt_tokens": 100,
             "output_tokens": 5, "cost_usd": 0.001},
            {"memory_context": "b", "estimated_tokens": 12, "user_texts_sent": ["x"], "prompt_tokens": 0,
             "output_tokens": 0, "cost_usd": 0.0,
             "provider_error": {"type": "RateLimitError", "category": "rate_limit", "status_code": 429}}]
    summary = runner.request_summary(sent)
    assert (summary["requests"], summary["answered_requests"]) == (2, 1)
    assert summary["provider_errors"] == [{"type": "RateLimitError", "category": "rate_limit", "status_code": 429}]
    assert summary["max_estimated_tokens"] == 12 and summary["cost_usd"] == 0.001


def test_summary_lists_provider_errors_without_messages():
    results = {f"T{i}": {"result": "PASS", "wording": "", "failed": [], "model_dependent_checks": []} for i in range(1, 10)}
    results["_all"] = {"context_budget_held": True, "provider_errors": [
        {"process": "P1", "turn": 3, "test": "T5", "type": "ServiceUnavailableError", "category": "server_error",
         "status_code": 503}]}
    manifest = {"run_id": "x", "mode": "live", "model": "m", "requests": 1, "max_requests": 60, "cost_usd": 0.0,
                "budget_usd": 0.2, "stopped": None}
    text = runner.summary(manifest, results)
    assert "P1 turn 3 (T5): ServiceUnavailableError, server_error, HTTP 503" in text
