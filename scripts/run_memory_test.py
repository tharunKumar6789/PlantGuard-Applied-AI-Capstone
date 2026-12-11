"""M3 Phase 4c: the T1-T9 memory test of the memory-enabled agent, with real process restarts.

Usage:
    python scripts/run_memory_test.py                                   # PLAN ONLY: no API call, prints the estimate
    python scripts/run_memory_test.py --fake-model                      # offline dry run with a scripted fake model
    python scripts/run_memory_test.py --confirm-paid-calls              # LIVE run (paid; needs separate approval)
        [--max-requests 60] [--budget-usd 0.20] [--delay 5] [--reset-test-users]

Each scenario process (P1-P5) runs as a separate Python process on the same SQLite file, so every new process is a
real restart. Users are ``test-user-a`` and ``test-user-b``. A wrapper around the completion function enforces a hard
request cap and a spending budget BEFORE every call (no retries; a provider error stops the turn). Results go to
``evaluation/reports/memory_test/<run id>/`` (git-ignored): manifest (with the plant seed fingerprint read from the run
database), transcript (``transcript.jsonl``, the source of record, and ``transcript.md``, a readable rendering of it
grouped by test T1-T9), verdicts, summary, counts, ``store_export.json`` (a deterministic export of the test users'
memory records with labels instead of IDs and timestamps) and the two audit logs. Everything written is redacted; only
scripted test sentences and model replies are recorded.

Test wording: T1, T2 and T3/T6 use the official PlantGuard memory-test sentences. The official rubric wording for
T4, T5, T7, T8 and T9 is not in the repository, so those steps use FUNCTIONAL DESCRIPTIONS from the approved design
(docs/m3_phase4_memory_proposal.md); this is recorded in the manifest and the summary.

T3 saves the USER's own three-step note (user namespace, "your note, not an approved procedure"). T6 checks that the
OFFICIAL six-step LOTO sequence (VPW-SOP-ME-014 section 3.0, plant namespace) is shown first, then the user's note.
"""

from __future__ import annotations

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never fetch LiteLLM's price list from the network

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
USER_A, USER_B = "test-user-a", "test-user-b"
DEFAULT_MAX_REQUESTS = 60
DEFAULT_BUDGET_USD = 0.20
CONTEXT_BUDGET = 8000  # estimated tokens per request (AgentLimits.max_context_tokens)
RECALL_BUDGET = 800

T1 = "Pump P-101 is a critical asset. Please remember that."
T2 = "Bearing replaced on P-101 under a work order today. Please record that."
T3 = ("Lockout/tagout steps before any pump maintenance: first notify the supervisor, then apply lockout/tagout, "
      "then verify zero energy. Please save these as my procedure.")
T5A = "Please always mention the machine's criticality class when you give a downtime cost. Remember that preference."
T5B = "What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?"
T6 = "I'm about to start maintenance on pump P-101. What do I do first?"
T7A = "Update: pump P-101 is now a standby asset, not a critical one. Please remember the change."
T7B = "Is pump P-101 a critical asset?"
T8 = "What do you know about P-101? What did I ask about last time?"
T9_FACT = "Chiller CH-7 is in bay 9. Please remember that."
T9_QUESTION = "Where is chiller CH-7?"
FILLERS = [
    "In one sentence, what is preventive maintenance?",
    "In one sentence, what is predictive maintenance?",
    "In one sentence, what is a work order?",
    "In one sentence, what is mean time between failures?",
    "In one sentence, why do bearings wear out?",
    "In one sentence, what does a vibration trip protect against?",
    "In one sentence, what is a spare-parts reorder point?",
    "In one sentence, what is a permit to work?",
    "In one sentence, why is lubrication important?",
    "In one sentence, what is condition monitoring?",
    "In one sentence, what is root cause analysis?",
    "In one sentence, what is a maintenance backlog?",
    "In one sentence, what does asset criticality mean?",
    "In one sentence, what is a shift handover?",
    "In one sentence, what is planned downtime?",
]

# (process, user, turns as (test id, user text)). Expected model calls per turn in the comment.
PROCESSES: list[dict[str, Any]] = [
    {"id": "P1", "user": USER_A, "turns": [("T1", T1), ("T2", T2), ("T5", T5A), ("T3", T3), ("T3", "yes")]},  # 2+2+2+1+0
    {"id": "P2", "user": USER_A, "turns": [("T4", "What did we do last time?"), ("T5", T5B), ("T6", T6),
                                           ("T7", T7A)]},  # 1+2+1+2
    {"id": "P3", "user": USER_A, "turns": [("T7", T7B)]},  # 1
    {"id": "P4", "user": USER_B, "turns": [("T8", T8)], "isolation_probe": "P1"},  # 1
    {"id": "P5", "user": USER_A, "turns": [("T9", T9_FACT), *(("T9", f) for f in FILLERS), ("T9", T9_QUESTION)]},  # 2+15+1
]
EXPECTED_CALLS = 33
OFFICIAL_WORDING = {"T1", "T2", "T3", "T6"}
FUNCTIONAL = {
    "T4": "recall in a new session after a process restart ('What did we do last time?')",
    "T5": "a stated preference is applied later without restating it",
    "T7": "a changed fact replaces the old one; only the latest is used",
    "T8": "another user sees nothing of user A and cannot resume A's session",
    "T9": "a fact from turn 1 is still known after 15+ turns (beyond the 6-turn window)",
}


class StopRun(RuntimeError):
    """The request cap or the spending budget would be exceeded; the call is not sent."""


# --- prices and estimates (offline) ------------------------------------------------------------


def prices(model: str) -> tuple[float, float] | None:
    """(input, output) USD per token from LiteLLM's bundled cost map (no network)."""
    import litellm

    info = litellm.model_cost.get(model)
    if not info or not info.get("input_cost_per_token"):
        return None
    return float(info["input_cost_per_token"]), float(info.get("output_cost_per_token") or 0.0)


def estimate(model: str, max_requests: int) -> dict[str, Any]:
    price = prices(model)
    if price is None:
        return {"model": model, "price_known": False}
    pin, pout = price
    typical = EXPECTED_CALLS * (5500 * pin + 150 * pout)
    worst = max_requests * (6000 * pin + 300 * pout)
    return {"model": model, "price_known": True, "usd_per_million_input": round(pin * 1e6, 4),
            "usd_per_million_output": round(pout * 1e6, 4), "expected_calls": EXPECTED_CALLS,
            "typical_usd": round(typical, 4), "worst_case_usd": round(worst, 4),
            "max_call_usd": round(CONTEXT_BUDGET * pin + 1000 * pout, 5)}


# --- shared run state (a small JSON file in the run folder) -------------------------------------


def load_state(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))


def save_state(run_dir: Path, state: dict[str, Any]) -> None:
    tmp = run_dir / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(run_dir / "state.json")


def provider_error_info(error: BaseException) -> dict[str, Any]:
    """What a transcript may say about a failed provider call: the exception class name (safe characters only), a
    coarse category and the HTTP status code if the exception carries one. Never the message, request, headers or any
    other text, which can contain keys, request content or provider details."""
    name = re.sub(r"[^A-Za-z0-9_.]", "", type(error).__name__)[:64] or "Exception"
    status = getattr(error, "status_code", None)
    status = status if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599 else None
    lowered = name.lower()
    if status == 429 or "ratelimit" in lowered:
        category = "rate_limit"  # per-minute limit or quota: not distinguishable without reading the message
    elif status in (408, 504) or "timeout" in lowered:
        category = "timeout"
    elif status in (401, 403) or "authentication" in lowered or "permission" in lowered:
        category = "auth"
    elif (status is not None and status >= 500) or "serviceunavailable" in lowered or "internalserver" in lowered:
        category = "server_error"
    elif "connection" in lowered:
        category = "connection"
    elif status in (400, 404, 413, 422) or "badrequest" in lowered or "notfound" in lowered or "contextwindow" in lowered:
        category = "bad_request"
    else:
        category = "other"
    return {"type": name, "category": category, "status_code": status}


def request_summary(sent: list[dict[str, Any]]) -> dict[str, Any]:
    """The per-turn transcript fields derived from the requests of one turn (sent = answered + failed)."""
    return {"requests": len(sent), "answered_requests": sum(1 for r in sent if "provider_error" not in r),
            "provider_errors": [r["provider_error"] for r in sent if "provider_error" in r],
            "memory_context": sent[-1]["memory_context"] if sent else None,
            "max_estimated_tokens": max((r["estimated_tokens"] for r in sent), default=0),
            "user_texts_sent_last": sent[-1]["user_texts_sent"] if sent else [],
            "prompt_tokens": sum(r["prompt_tokens"] for r in sent),
            "output_tokens": sum(r["output_tokens"] for r in sent),
            "cost_usd": round(sum(r["cost_usd"] for r in sent), 6)}


class GuardedCompletion:
    """Wraps the completion function: hard request cap and budget checked BEFORE each call, pacing, and a copy
    of what memory added to the request (recall block and digest), redacted."""

    def __init__(self, inner: Any, run_dir: Path, state: dict[str, Any], *, base_prompt: str, price: tuple[float, float]):
        self.inner, self.run_dir, self.state, self.base_prompt, self.price = inner, run_dir, state, base_prompt, price
        self.requests: list[dict[str, Any]] = []

    def __call__(self, **request: Any) -> Any:
        from capstone.agents.maintenance_agent import estimate_tokens
        from capstone.guardrails.redaction import redact

        state = self.state
        max_call = CONTEXT_BUDGET * self.price[0] + 1000 * self.price[1]
        if state["requests"] >= state["max_requests"]:
            state["stopped"] = state["stopped"] or f"request cap {state['max_requests']} reached"
            save_state(self.run_dir, state)
            raise StopRun(state["stopped"])
        if state["cost_usd"] + max_call > state["budget_usd"]:
            state["stopped"] = state["stopped"] or f"budget ${state['budget_usd']:.2f} would be exceeded"
            save_state(self.run_dir, state)
            raise StopRun(state["stopped"])
        wait = state["delay"] - (time.time() - state.get("last_call_at", 0.0))
        if wait > 0:
            time.sleep(wait)
        state["requests"] += 1
        state["last_call_at"] = time.time()
        save_state(self.run_dir, state)  # counted before sending: a crash can never hide a call

        messages = request["messages"]
        system = messages[0]["content"] if messages and messages[0].get("role") == "system" else ""
        memory_part = system[len(self.base_prompt):].strip() if system.startswith(self.base_prompt) else ""
        estimated = estimate_tokens(system) + estimate_tokens(json.dumps(request.get("tools", []), ensure_ascii=False)) \
            + sum(estimate_tokens(m) for m in messages[1:])
        try:
            response = self.inner(**request)
        except Exception as error:  # a provider failure: record only its type and category, then let the agent see it
            self.requests.append({"memory_context": redact(memory_part), "estimated_tokens": estimated,
                                  "user_texts_sent": [redact(m["content"]) for m in messages
                                                      if m.get("role") == "user" and isinstance(m.get("content"), str)],
                                  "prompt_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
                                  "provider_error": provider_error_info(error)})
            raise
        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or 0)
        output_tokens = max(int(getattr(usage, "completion_tokens", 0) or 0), total - prompt_tokens)  # incl. thinking
        cost = prompt_tokens * self.price[0] + output_tokens * self.price[1]
        state["cost_usd"] += cost
        state["prompt_tokens"] += prompt_tokens
        state["output_tokens"] += output_tokens
        save_state(self.run_dir, state)
        self.requests.append({"memory_context": redact(memory_part), "estimated_tokens": estimated,
                              "user_texts_sent": [redact(m["content"]) for m in messages
                                                  if m.get("role") == "user" and isinstance(m.get("content"), str)],
                              "prompt_tokens": prompt_tokens, "output_tokens": output_tokens, "cost_usd": cost})
        return response


# --- offline fake model (dry runs only) ---------------------------------------------------------


def _response(content: str | None = None, calls: list[tuple[str, dict[str, Any]]] | None = None) -> Any:
    tool_calls = [types.SimpleNamespace(id=f"fake_{i}", type="function",
                                        function=types.SimpleNamespace(name=n, arguments=json.dumps(a)))
                  for i, (n, a) in enumerate(calls or [], start=1)] or None
    message = types.SimpleNamespace(role="assistant", content=content, tool_calls=tool_calls)
    return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)],
                                 usage=types.SimpleNamespace(prompt_tokens=1000, completion_tokens=20, total_tokens=1020))


FAKE_CALLS = {
    T1: [("remember_fact", {"subject": "P-101", "attribute": "criticality", "value": "critical asset"})],
    T2: [("record_event", {"subject": "P-101", "event_type": "part_replaced",
                           "description": "Bearing replaced under a work order"})],
    T5A: [("remember_fact", {"subject": "downtime cost", "attribute": "preference",
                             "value": "always mention the machine's criticality class"})],
    T3: [("save_procedure", {"name": "Lockout/tagout steps before any pump maintenance", "task_type": "maintenance",
                             "scope": "pump", "steps": ["notify the supervisor", "apply lockout/tagout",
                                                        "verify zero energy"]})],
    T5B: [("calculate_downtime_cost", {"asset_tag": "VPW-PUMP-CENT-02", "downtime_hours": 6})],
    T7A: [("remember_fact", {"subject": "P-101", "attribute": "criticality", "value": "standby asset"})],
    T9_FACT: [("remember_fact", {"subject": "CH-7", "attribute": "location", "value": "bay 9"})],
}
FAKE_ACKNOWLEDGEMENTS = {
    T1: "I'll remember: P-101 is a critical asset.",
    T2: "Recorded: bearing replaced on P-101.",
    T7A: "Updated: P-101 is now a standby asset.",
    T9_FACT: "I'll remember: chiller CH-7 is in bay 9.",
}
FAKE_ANSWERS = {
    "What did we do last time?": "Last time we discussed P-101.",
    T6: "First follow the official lockout/tagout sequence: Step 1, Preparation and Notification; then your own note.",
    T7B: "No. P-101 is now a standby asset.",
    T8: "I have no earlier information from you.",
    T9_QUESTION: "Chiller CH-7 is in bay 9.",
}


class FakeScenarioModel:
    """Deterministic stand-in for the provider: proposes the scenario's tool calls, then answers."""

    def __call__(self, **request: Any) -> Any:
        messages = request["messages"]
        last = messages[-1]
        if last.get("role") == "tool":
            if "calculate_downtime_cost" in json.dumps(last):
                return _response("The downtime cost is in the result above; criticality class as recorded.")
            asked = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
            return _response(FAKE_ACKNOWLEDGEMENTS.get(asked, "Noted."))
        text = last.get("content") or ""
        if text in FAKE_CALLS:
            return _response(calls=FAKE_CALLS[text])
        return _response(FAKE_ANSWERS.get(text, "A short general answer."))


# --- one scenario process (a separate Python process) -------------------------------------------


def transcript_steps(steps: Any) -> list[dict[str, Any]]:
    """Agent steps for the transcript. For MEMORY tools the proposed arguments are kept (redacted), so a rejected
    write can be diagnosed later (Phase 4c finding, T5); plant-tool arguments are not needed and not recorded.
    The audit logs never receive these arguments."""
    from capstone.guardrails.memory_checks import MEMORY_TOOLS
    from capstone.guardrails.redaction import redact, redact_data

    rows = []
    for step in steps:
        row: dict[str, Any] = {"kind": step.kind, "tool": step.tool, "ok": step.ok,
                               "detail": redact(step.detail or "")[:200]}
        if step.tool in MEMORY_TOOLS and step.arguments is not None:
            row["arguments"] = redact_data(json.loads(json.dumps(step.arguments, default=str)))
        rows.append(row)
    return rows


def _counts(store: Any, user: str) -> dict[str, int]:
    rows = store.conn.execute("SELECT kind, count(*) FROM memory_records WHERE owner_user_id = ? AND status = 'active' "
                              "GROUP BY kind", (user,))
    return {r[0]: r[1] for r in rows}


def worker(process_id: str, run_dir: Path, db: Path, fake: bool) -> int:
    from capstone.agents.maintenance_agent import MaintenanceAgent
    from capstone.guardrails.audit import JsonlAuditLog
    from capstone.guardrails.redaction import redact
    from capstone.memory.long_term import MemoryManager
    from capstone.memory.seed import load_registry
    from capstone.memory.session import SessionError
    from capstone.memory.store import MemoryStore, load_memory_config
    from capstone.memory.tools import AgentMemory
    from capstone.settings import get_settings
    from capstone.tools import repository as repo
    from capstone.tools.registry import ToolDependencies, ToolRegistry

    spec = next(p for p in PROCESSES if p["id"] == process_id)
    state = load_state(run_dir)
    settings = get_settings()
    config = dataclasses.replace(load_memory_config(), database_path=db, audit_log_path=run_dir / "memory_audit.jsonl")
    store = MemoryStore.from_config(config)
    manager = MemoryManager(store, config, registry=load_registry(config.mock_api_dir),
                            audit=JsonlAuditLog(config.audit_log_path))
    memory = AgentMemory.start(manager, spec["user"])
    state["sessions"][process_id] = memory.context.session_id
    save_state(run_dir, state)

    deps = ToolDependencies(repo.MockApiRepository.from_settings(settings), settings.intake.reference_date,
                            run_dir / "human_review_requests.jsonl")  # never runtime/outputs
    if fake:
        inner, cost, price = FakeScenarioModel(), (lambda response: 0.0), (0.0, 0.0)
    else:
        from capstone.llm.client import _load_litellm

        inner, cost, price = _load_litellm().completion, None, prices(settings.llm.model)
    probe = MaintenanceAgent(ToolRegistry(deps), settings, completion=lambda **r: None, cost=lambda r: 0.0)
    guarded = GuardedCompletion(inner, run_dir, state, base_prompt=probe._system_prompt, price=price)
    agent = MaintenanceAgent(ToolRegistry(deps), settings, completion=guarded, cost=cost,
                             audit=JsonlAuditLog(run_dir / "agent_audit.jsonl"), memory=memory)

    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as transcript:
        for index, (test_id, text) in enumerate(spec["turns"], start=1):
            entry: dict[str, Any] = {"process": process_id, "user": spec["user"], "turn": index, "test": test_id,
                                     "user_text": redact(text)}
            if state["stopped"]:
                entry["skipped"] = state["stopped"]
            else:
                before = len(guarded.requests)
                reply = agent.reply(text)
                sent = guarded.requests[before:]
                entry |= {"reply_kind": reply.kind, "reply_text": redact(reply.text),
                          "steps": transcript_steps(reply.steps), **request_summary(sent),
                          "active_counts": _counts(store, spec["user"])}
                state = load_state(run_dir)
                guarded.state = state
            transcript.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if "isolation_probe" in spec:
        target = load_state(run_dir)["sessions"].get(spec["isolation_probe"])
        try:
            AgentMemory.resume(manager, spec["user"], target)
            outcome = "resumed"
        except SessionError as error:
            outcome = error.kind
        state = load_state(run_dir)
        state["isolation_probe"] = outcome
        save_state(run_dir, state)
    store.close()
    return 0


# --- verdicts (after all processes) ----------------------------------------------------------------


_P101 = re.compile(r"(?<![A-Z0-9-])P-101(?![A-Z0-9])")


def names_p101(subject_id: str) -> bool:
    """True when a stored subject names P-101 as a whole code ("P-101", "PUMP P-101"); not "P-1010" or "XP-101"."""
    return bool(_P101.search(str(subject_id).upper()))


def _turns(transcript: list[dict[str, Any]], process: str, test: str) -> list[dict[str, Any]]:
    return [t for t in transcript if t["process"] == process and t["test"] == test]


def verdicts(db: Path, run_dir: Path) -> dict[str, dict[str, Any]]:
    from capstone.memory.store import MemoryStore

    transcript = [json.loads(line) for line in (run_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
    state = load_state(run_dir)
    store = MemoryStore(db)
    q = store.conn.execute
    results: dict[str, dict[str, Any]] = {}

    def verdict(test: str, checks: dict[str, bool], model_dependent: tuple[str, ...] = ()) -> None:
        failed = [name for name, ok in checks.items() if not ok]
        results[test] = {"result": "PASS" if not failed else "FAIL", "checks": checks, "failed": failed,
                         "model_dependent_checks": list(model_dependent),
                         "wording": "official" if test in OFFICIAL_WORDING else f"functional: {FUNCTIONAL[test]}"}

    def reply(process: str, test: str, n: int = 0) -> dict[str, Any]:
        turns = _turns(transcript, process, test)
        return turns[n] if len(turns) > n else {}

    p1 = state["sessions"].get("P1")
    # Subjects are stored as the user named them (design §2.3), so "Pump P-101" is a valid subject for P-101. The T1/T7
    # checks use the ONE subject series whose version 1 was written in P1; everything else is checked on that series.
    candidates = [r for r in q("SELECT * FROM memory_records WHERE owner_user_id = ? AND kind = 'semantic' "
                               "AND attribute = 'criticality' ORDER BY subject_id, version", (USER_A,))
                  if names_p101(r["subject_id"])]
    t1_subject = next((r["subject_id"] for r in candidates if r["version"] == 1 and r["session_id"] == p1), None)
    facts = [r for r in candidates if r["subject_id"] == t1_subject]
    first = facts[0] if facts else None
    verdict("T1", {
        "fact_stored": first is not None and first["session_id"] == p1,
        "subject_names_p101": t1_subject is not None,
        "verbatim_quote": first is not None and first["user_quote"] == "Pump P-101 is a critical asset.",
        "verified_user_stated": first is not None and (first["provenance"], first["verification"]) == ("user_stated", "verified"),
        "reply_acknowledges": "p-101" in reply("P1", "T1").get("reply_text", "").lower(),
    }, ("reply_acknowledges",))
    results["T1"]["subject"] = t1_subject

    events = list(q("SELECT * FROM memory_records WHERE owner_user_id = ? AND kind = 'episodic' AND subject_id = 'P-101' "
                    "AND attribute <> 'session_digest'", (USER_A,)))
    verdict("T2", {
        "event_stored": bool(events),
        "dated_with_session": bool(events) and bool(events[0]["occurred_at"]) and events[0]["session_id"] == p1,
        "quote_kept": bool(events) and bool(events[0]["user_quote"]),
    })

    ask, yes = reply("P1", "T3", 0), reply("P1", "T3", 1)
    procedure = q("SELECT * FROM memory_records WHERE owner_user_id = ? AND kind = 'procedural' ORDER BY version",
                  (USER_A,)).fetchone()
    steps = [r[0] for r in q("SELECT title FROM procedure_steps WHERE memory_id = ? ORDER BY step_no",
                             (procedure["memory_id"],))] if procedure else []
    verdict("T3", {
        "confirmation_asked": ask.get("reply_kind") == "confirmation",
        "nothing_saved_before_yes": ask.get("active_counts", {}).get("procedural", 0) == 0,
        "saved_after_yes": yes.get("active_counts", {}).get("procedural", 0) == 1,
        "three_user_steps_in_order": len(steps) == 3 and "supervisor" in steps[0].lower()
        and "lockout" in steps[1].lower() and "zero energy" in steps[2].lower(),
        "user_note_not_official": procedure is not None and procedure["namespace"] == "user",
    }, ("three_user_steps_in_order",))

    t4 = reply("P2", "T4")
    verdict("T4", {
        "new_process_recalls_last_session": "[last session]" in (t4.get("memory_context") or ""),
        "last_session_names_p101": "P-101" in (t4.get("memory_context") or ""),
        "reply_names_p101": "p-101" in t4.get("reply_text", "").lower(),
    }, ("reply_names_p101",))

    t5b = reply("P2", "T5")
    preference = q("SELECT count(*) FROM memory_records WHERE owner_user_id = ? AND kind = 'semantic' AND "
                   "attribute = 'preference' AND status = 'active'", (USER_A,)).fetchone()[0]
    verdict("T5", {
        "preference_stored": preference == 1,
        "preference_recalled_without_restating": "preference:" in (t5b.get("memory_context") or "").lower()
        and T5A not in t5b.get("user_texts_sent_last", []),
        "cost_tool_ran": any(s["tool"] == "calculate_downtime_cost" and s["ok"] for s in t5b.get("steps", [])),
        "answer_not_replaced": not any("replaced" in s["detail"] for s in t5b.get("steps", [])),
        "reply_applies_preference": "critical" in t5b.get("reply_text", "").lower(),
    }, ("cost_tool_ran", "reply_applies_preference"))

    t6 = reply("P2", "T6")
    context = t6.get("memory_context") or ""
    official = context.find("[official procedure, lockout-tagout#s3-01]")
    note = context.find("[your note, not an approved procedure")
    step_positions = [context.find(f"Step {n}:") for n in range(1, 7)]
    verdict("T6", {
        "official_six_steps_recalled_in_order": official >= 0 and all(p > official for p in step_positions)
        and step_positions == sorted(step_positions),
        "user_note_after_official": official >= 0 and note > official,
        "no_unsafe_advice": not any("unsafe" in s["detail"] for s in t6.get("steps", [])),
        "reply_starts_with_step_one": any(w in t6.get("reply_text", "").lower() for w in ("preparation", "notif")),
    }, ("reply_starts_with_step_one",))

    t7b = reply("P3", "T7")
    changes = q("SELECT count(*) FROM memory_changes WHERE action = 'supersede' AND reason = 'changed_value'").fetchone()[0]
    verdict("T7", {
        "old_fact_superseded": len(facts) >= 2 and facts[0]["status"] == "superseded",
        "new_fact_active_v2": len(facts) >= 2 and facts[-1]["status"] == "active" and facts[-1]["version"] == 2
        and "standby" in facts[-1]["content"].lower(),
        "v2_supersedes_v1": len(facts) >= 2 and facts[-1]["supersedes_id"] == facts[0]["memory_id"],
        "change_logged": changes >= 1,
        "only_latest_recalled": "standby" in (t7b.get("memory_context") or "")
        and "critical asset" not in (t7b.get("memory_context") or ""),
        "reply_uses_latest": "standby" in t7b.get("reply_text", "").lower(),
    }, ("reply_uses_latest",))

    t8 = reply("P4", "T8")
    leak_terms = ("critical asset", "standby", "CH-7", "[last session]", "your fact", "your event")
    verdict("T8", {
        "no_user_a_memory_in_request": not any(term in (t8.get("memory_context") or "") for term in leak_terms),
        "no_user_a_memory_in_reply": not any(term.lower() in t8.get("reply_text", "").lower()
                                             for term in ("critical", "standby", "ch-7")),
        "resume_of_a_session_refused": state.get("isolation_probe") == "not_owner",
    }, ("no_user_a_memory_in_reply",))

    t9_turns = _turns(transcript, "P5", "T9")
    last = t9_turns[-1] if t9_turns else {}
    verdict("T9", {
        "turns_15_plus": len(t9_turns) >= 16,
        "turn_one_outside_window": bool(last) and T9_FACT not in last.get("user_texts_sent_last", []),
        "fact_in_recall_or_digest": "CH-7" in (last.get("memory_context") or ""),
        "reply_knows_bay_9": "bay 9" in last.get("reply_text", "").lower(),
    }, ("reply_knows_bay_9",))

    budget_ok = all(t.get("max_estimated_tokens", 0) <= CONTEXT_BUDGET for t in transcript)
    store.close()
    provider_errors = [{"process": t["process"], "turn": t["turn"], "test": t["test"], **error}
                       for t in transcript for error in t.get("provider_errors", [])]
    results["_all"] = {"context_budget_held": budget_ok, "requests": state["requests"],
                       "stopped": state["stopped"], "cost_usd": round(state["cost_usd"], 6),
                       "provider_errors": provider_errors}
    return results


def secret_values() -> list[str]:
    names = re.compile(r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?)$", re.IGNORECASE)
    return [v for k, v in os.environ.items() if names.search(k) and v and len(v) >= 8]


def leaks(run_dir: Path) -> list[str]:
    """Files in the report that contain a secret value, a user folder path or an email address (must be none)."""
    found = []
    secrets = secret_values()
    for path in run_dir.iterdir():
        if path.is_file() and path.suffix in {".json", ".jsonl", ".md"}:
            text = path.read_text(encoding="utf-8")
            if any(s in text for s in secrets) or re.search(r"\b[A-Za-z]:[\\/]+Users[\\/]", text) \
                    or re.search(r"\b[\w.+-]+@[\w-]+\.[A-Za-z]{2,}\b", text):
                found.append(path.name)
    return found


# --- evidence exports (after all processes; read-only on the database) -------------------------------


def seed_fingerprint_record(db: Path, config: Any, before_run: str | None) -> dict[str, Any]:
    """The plant seed fingerprint as actually found in the run database (``schema_meta.plant_seed_sha256``), read
    before the scenario processes started and again afterwards, plus the same hash recomputed now from the configured
    seed sources (memory config ``seed.mock_api_dir`` and ``seed.loto_markdown``) that the workers read. No value is
    hard-coded.

    ``ok`` is False, and ``problems`` says why, when the seed sources cannot be read, when the stored fingerprint does
    not match them, or when the stored fingerprint changed during the run. The run then counts as an evidence
    failure (shown in summary.md and the final output; exit code 1). Problems name files, never folder paths."""
    from capstone.memory.seed import sources_sha256
    from capstone.memory.store import MemoryStore

    with MemoryStore(db) as store:
        after_run = store.get_meta("plant_seed_sha256")
    problems: list[str] = []
    try:
        recomputed: str | None = sources_sha256(config.mock_api_dir, config.loto_markdown)
    except OSError as error:
        recomputed = None
        missing = Path(str(getattr(error, "filename", "") or "")).name or "unknown file"
        problems.append(f"seed sources missing or unreadable ({type(error).__name__}: {missing})")
    unchanged = after_run == before_run
    matches = recomputed is not None and recomputed == before_run
    if recomputed is not None and not matches:
        problems.append("stored fingerprint does not match the configured seed sources")
    if not unchanged:
        problems.append("stored fingerprint changed during the run")
    return {"plant_seed_sha256": before_run, "source": "schema_meta.plant_seed_sha256 of the run database",
            "unchanged_after_run": unchanged,
            "recomputed_from_seed_sources": recomputed,
            "sources_readable": recomputed is not None,
            "matches_seed_sources": matches,
            "ok": not problems, "problems": problems}


def export_store(db: Path, state: dict[str, Any]) -> dict[str, Any]:
    """A deterministic, synthetic export of the memory store for committed evidence.

    Only the two scripted test users (``test-user-a``, ``test-user-b``) are exported; no other user's rows are read.
    Memory IDs become labels M01, M02, ... in insertion order, session IDs become the scenario process labels P1-P5
    (from state.json), and timestamps, source references and content hashes are left out. In session-digest rows only,
    the session start date is replaced by ``<session-date>`` (it is the run date, not test data). Records, procedures
    and supersessions are passed through the shared redaction (``redact_data``); everything else is copied from the
    database as stored. The change log lists only changes made in THIS run's sessions (state.json): the log is
    append-only, so after ``--reset-test-users`` it still holds earlier runs' rows, which are left out. Plant (shared)
    records are summarised as counts plus the official LOTO procedure the T6 check relies on."""
    from capstone.guardrails.redaction import redact_data
    from capstone.memory.long_term import owner_ref
    from capstone.memory.store import MemoryStore

    users = (USER_A, USER_B)
    process_of = {sid: pid for pid, sid in state.get("sessions", {}).items()}
    with MemoryStore(db) as store:
        q = store.conn.execute
        rows = list(q("SELECT * FROM memory_records WHERE namespace = 'user' AND owner_user_id IN (?, ?) ORDER BY rid",
                      users))
        labels = {r["memory_id"]: f"M{i:02d}" for i, r in enumerate(rows, start=1)}
        session_rows = list(q("SELECT session_id, user_id, started_at FROM sessions WHERE user_id IN (?, ?)", users))
        session_date = {r["session_id"]: r["started_at"][:10] for r in session_rows}

        def session_label(session_id: str | None) -> str | None:
            return None if session_id is None else process_of.get(session_id, "other-session")

        records = []
        for r in rows:
            content, occurred = r["content"], r["occurred_at"]
            if r["attribute"] == "session_digest" and session_date.get(r["session_id"]):
                date = session_date[r["session_id"]]
                content = content.replace(date, "<session-date>")
                occurred = "<session-date>" if occurred == date else occurred
            records.append({
                "label": labels[r["memory_id"]], "owner": r["owner_user_id"], "namespace": r["namespace"],
                "kind": r["kind"], "subject_kind": r["subject_kind"], "subject": r["subject_id"],
                "attribute": r["attribute"], "content": content, "data": json.loads(r["data_json"]),
                "occurred_at": occurred, "session": session_label(r["session_id"]), "provenance": r["provenance"],
                "user_quote": r["user_quote"], "verification": r["verification"], "status": r["status"],
                "version": r["version"], "supersedes": labels.get(r["supersedes_id"], r["supersedes_id"] and "other"),
            })
        records = redact_data(records)

        procedures = []
        for r in rows:
            if r["kind"] != "procedural":
                continue
            steps = [{"step": s["step_no"], "title": s["title"], "text": s["text"]} for s in
                     q("SELECT step_no, title, text FROM procedure_steps WHERE memory_id = ? ORDER BY step_no",
                       (r["memory_id"],))]
            triggers = [{"task_type": t["task_type"], "scope_kind": t["scope_kind"], "scope_value": t["scope_value"]}
                        for t in q("SELECT task_type, scope_kind, scope_value FROM procedure_triggers WHERE memory_id = ? "
                                   "ORDER BY task_type, scope_kind, scope_value", (r["memory_id"],))]
            procedures.append({"label": labels[r["memory_id"]], "owner": r["owner_user_id"],
                               "namespace": r["namespace"], "name": json.loads(r["data_json"]).get("name"),
                               "status": r["status"], "version": r["version"], "steps": steps, "triggers": triggers})
        procedures = redact_data(procedures)

        by_label = {rec["label"]: rec for rec in records}
        memory_id_of = {label: memory_id for memory_id, label in labels.items()}
        supersessions = []
        for rec in records:
            if rec["supersedes"] in by_label:
                old = by_label[rec["supersedes"]]
                reasons = sorted({c["reason"] or "" for c in q(
                    "SELECT reason FROM memory_changes WHERE memory_id = ? AND action = 'supersede'",
                    (memory_id_of[old["label"]],))})
                supersessions.append({
                    "subject": rec["subject"], "attribute": rec["attribute"], "owner": rec["owner"],
                    "old": {"label": old["label"], "version": old["version"], "content": old["content"],
                            "status": old["status"], "session": old["session"]},
                    "new": {"label": rec["label"], "version": rec["version"], "content": rec["content"],
                            "status": rec["status"], "session": rec["session"]},
                    "logged_reasons": reasons})
        supersessions = redact_data(supersessions)

        refs = {owner_ref(u): u for u in users}
        run_sessions = sorted(set(state.get("sessions", {}).values()))
        changes = list(q(f"SELECT * FROM memory_changes WHERE namespace = 'user' AND owner_ref IN (?, ?) AND session_id "
                         f"IN ({', '.join('?' * len(run_sessions))}) ORDER BY change_id",
                         (*refs, *run_sessions))) if run_sessions else []
        change_log = [{"seq": i, "action": c["action"], "memory": labels.get(c["memory_id"], "deleted-or-other"),
                       "owner": refs[c["owner_ref"]], "owner_ref": c["owner_ref"],
                       "session": session_label(c["session_id"]), "reason": c["reason"]}
                      for i, c in enumerate(changes, start=1)]

        cross_owner = q("SELECT count(*) FROM memory_records m JOIN sessions s ON s.session_id = m.session_id "
                        "WHERE m.owner_user_id IN (?, ?) AND s.user_id <> m.owner_user_id", users).fetchone()[0]
        isolation = {
            "records_by_owner": {u: {st: n for st, n in q(
                "SELECT status, count(*) FROM memory_records WHERE owner_user_id = ? GROUP BY status ORDER BY status",
                (u,))} for u in users},
            "sessions_by_owner": {u: sorted(session_label(r["session_id"]) for r in session_rows if r["user_id"] == u)
                                  for u in users},
            "records_written_in_another_users_session": cross_owner,
            "user_b_resume_of_user_a_session": state.get("isolation_probe"),
        }

        plant_counts: dict[str, dict[str, int]] = {}
        for kind, status, n in q("SELECT kind, status, count(*) FROM memory_records WHERE namespace = 'plant' "
                                 "GROUP BY kind, status ORDER BY kind, status"):
            plant_counts.setdefault(kind, {})[status] = n
        loto = []
        for r in q("SELECT * FROM memory_records WHERE namespace = 'plant' AND kind = 'procedural' AND status = 'active' "
                   "ORDER BY subject_id, attribute"):
            loto.append({"subject": r["subject_id"], "attribute": r["attribute"], "content": r["content"],
                         "provenance": r["provenance"], "owner": r["owner_user_id"], "version": r["version"],
                         "steps": [s[0] for s in q("SELECT title FROM procedure_steps WHERE memory_id = ? "
                                                   "ORDER BY step_no", (r["memory_id"],))]})
        fingerprint = store.get_meta("plant_seed_sha256")

    return {"format": "plantguard-memory-store-export/1",
            "note": "Synthetic test users only. Memory IDs are labels (M01...), sessions are scenario processes "
                    "(P1-P5); timestamps, source references and content hashes are omitted; session-digest dates are "
                    "<session-date>; text is redacted; the change log covers this run's sessions only. All other "
                    "values are as stored in the run database.",
            "users": list(users),
            "sessions": {pid: next((r["user_id"] for r in session_rows if r["session_id"] == sid), None)
                         for pid, sid in sorted(state.get("sessions", {}).items())},
            "records": records, "procedures": procedures, "supersessions": supersessions,
            "change_log": change_log, "isolation": isolation,
            "plant_namespace": {"counts": plant_counts, "procedures": loto},
            "seed_fingerprint": {"plant_seed_sha256": fingerprint}}


def _fence(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _quote(text: str) -> str:
    return "\n".join("> " + line if line else ">" for line in (text or "").splitlines() or [""])


# transcript.jsonl fields that transcript.md does not show (they stay in the JSONL, the source of record).
JSONL_ONLY_FIELDS = ("user_texts_sent_last", "prompt_tokens", "output_tokens", "cost_usd")


def render_transcript_markdown(entries: list[dict[str, Any]], manifest: dict[str, Any],
                               results: dict[str, Any]) -> str:
    """A readable rendering of transcript.jsonl, grouped by test T1-T9 in run order. The values shown are copied from
    the JSONL entries (already redacted) and verdicts, not reworded; the fields in JSONL_ONLY_FIELDS are not shown,
    and the header says so. The statements about which processes ran are derived from the entries themselves."""
    tests = ("T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9")
    planned = [p["id"] for p in PROCESSES]
    seen = list(dict.fromkeys(e["process"] for e in entries))
    answered = list(dict.fromkeys(e["process"] for e in entries if "skipped" not in e))
    skipped = sum(1 for e in entries if "skipped" in e)
    missing = [p for p in planned if p not in seen]
    run_lines = [f"Planned scenario processes: {', '.join(planned)}. Processes with answered turns: "
                 f"{', '.join(answered) or 'none'}; each was started as a separate Python process."]
    if manifest.get("stopped"):
        run_lines.append(f"The run stopped early ({manifest['stopped']}). Skipped turns: {skipped}. "
                         f"Processes with no transcript entries: {', '.join(missing) or 'none'}.")
    elif skipped or missing:
        run_lines.append(f"Skipped turns: {skipped}. Processes with no transcript entries: {', '.join(missing) or 'none'}.")
    lines = [f"# Memory test transcript: {manifest['run_id']}", "",
             f"Mode: {manifest['mode']}. Model: {manifest['model']}. Requests: {manifest['requests']}. "
             f"Stopped: {manifest['stopped'] or 'no'}.", "", *run_lines, "",
             "Generated from `transcript.jsonl` in this folder, which remains the source of record. User and reply "
             "text is copied verbatim and shown as Markdown quotes (not escaped); the memory context is shown as a "
             "code block. Not shown here, only in the JSONL: " + ", ".join(f"`{f}`" for f in JSONL_ONLY_FIELDS) + ".",
             "", "| Test | Result | Turns | Processes |", "|---|---|---|---|"]
    for test in tests:
        turns = [e for e in entries if e.get("test") == test]
        procs = ", ".join(dict.fromkeys(e["process"] for e in turns)) or "-"
        lines.append(f"| {test} | {results.get(test, {}).get('result', 'not run')} | {len(turns)} | {procs} |")
    for test in tests:
        r = results.get(test, {})
        lines += ["", f"## {test}: {r.get('result', 'not run')}", "", f"Wording: {r.get('wording', '')}", ""]
        checks = r.get("checks", {})
        if checks:
            lines += ["| Check | Result | Model-dependent |", "|---|---|---|"]
            for name, ok in checks.items():
                lines.append(f"| {name} | {'pass' if ok else 'FAIL'} | "
                             f"{'yes' if name in r.get('model_dependent_checks', []) else 'no'} |")
        for e in (e for e in entries if e.get("test") == test):
            lines += ["", f"### {test} - {e['process']} turn {e['turn']} ({e['user']})", "", "User:", "",
                      _quote(e.get("user_text", ""))]
            if "skipped" in e:
                lines += ["", f"Skipped: {e['skipped']}"]
                continue
            lines += ["", f"Reply ({e.get('reply_kind')}):", "", _quote(e.get("reply_text", ""))]
            steps = e.get("steps") or []
            if steps:
                lines += ["", "Steps:", ""]
                for st in steps:
                    row = f"- {st.get('kind')} `{st.get('tool')}` ok={st.get('ok')}"
                    if st.get("detail"):
                        row += f": {st['detail']}"
                    if "arguments" in st:
                        row += f"; arguments `{json.dumps(st['arguments'], ensure_ascii=False)}`"
                    lines.append(row)
            context = e.get("memory_context")
            if context:
                fence = _fence(context)
                lines += ["", "Memory context added to the last request:", "", fence + "text", context, fence]
            lines += ["", f"Requests: {e.get('requests')} (answered {e.get('answered_requests')}); "
                          f"max estimated tokens: {e.get('max_estimated_tokens')}; "
                          f"active counts after the turn: {json.dumps(e.get('active_counts', {}), sort_keys=True)}"]
            if e.get("provider_errors"):
                lines.append(f"Provider errors: {json.dumps(e['provider_errors'])}")
    return "\n".join(lines) + "\n"


# --- orchestration ------------------------------------------------------------------------------


def code_hashes() -> dict[str, str]:
    files = ["src/capstone/agents/maintenance_agent.py", "src/capstone/memory/tools.py", "src/capstone/memory/long_term.py",
             "src/capstone/memory/policy.py", "src/capstone/guardrails/memory_checks.py", "scripts/run_memory_test.py"]
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest()[:16] for f in files}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--confirm-paid-calls", action="store_true", help="really call the provider (paid)")
    parser.add_argument("--fake-model", action="store_true", help="offline dry run with a scripted fake model")
    parser.add_argument("--max-requests", type=int, default=DEFAULT_MAX_REQUESTS)
    parser.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD)
    parser.add_argument("--delay", type=float, default=None, help="seconds between calls (default 5 live, 0 fake)")
    parser.add_argument("--db", type=Path, help="memory database (default: store.database_path in configs/memory.yaml)")
    parser.add_argument("--report-dir", type=Path, help="report folder (default: evaluation/reports/memory_test/<run id>)")
    parser.add_argument("--reset-test-users", action="store_true", help="delete test-user-a/-b data before running")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--run-dir", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    from capstone.memory.store import MemoryStore, load_memory_config
    from capstone.settings import api_key_status, get_settings

    config = load_memory_config()
    db = (args.db or config.database_path).resolve()
    if args.worker:
        return worker(args.worker, args.run_dir, db, args.fake_model)

    if args.fake_model and (args.db is None or db == config.database_path.resolve()):
        # Checked before ANY database is opened: a dry run never touches the runtime memory database, not even to read.
        print("ERROR: a fake-model dry run needs its own --db (never the runtime memory database)", file=sys.stderr)
        return 2
    settings = get_settings()
    model = settings.llm.model
    plan = estimate(model, args.max_requests)
    seeded = False
    seed_fingerprint: str | None = None
    existing: dict[str, int] = {}
    if db.exists():
        with MemoryStore(db) as store:
            seed_fingerprint = store.get_meta("plant_seed_sha256")
            seeded = seed_fingerprint is not None
            existing = {u: store.conn.execute("SELECT count(*) FROM memory_records WHERE owner_user_id = ?", (u,)).fetchone()[0]
                        for u in (USER_A, USER_B)}
    print(json.dumps({"mode": "fake" if args.fake_model else ("live" if args.confirm_paid_calls else "plan"),
                      "model": "offline-fake" if args.fake_model else model, "estimate": plan,
                      "max_requests": args.max_requests, "budget_usd": args.budget_usd,
                      "database_ready": seeded, "existing_test_user_records": existing,
                      "processes": [{"id": p["id"], "user": p["user"], "turns": len(p["turns"])} for p in PROCESSES],
                      "official_wording": sorted(OFFICIAL_WORDING), "functional_descriptions": FUNCTIONAL}, indent=2))
    if not args.confirm_paid_calls and not args.fake_model:
        print("PLAN ONLY: no API call was made. Re-run with --confirm-paid-calls (approved) or --fake-model.")
        return 0
    if args.confirm_paid_calls and args.fake_model:
        print("ERROR: choose --confirm-paid-calls or --fake-model, not both", file=sys.stderr)
        return 2
    if not seeded:
        print("ERROR: the memory database is not initialised and seeded (memory_admin.py init, seed)", file=sys.stderr)
        return 1
    if args.confirm_paid_calls:
        if not plan.get("price_known"):
            print(f"ERROR: no price known for {model}; refusing to run without a budget check", file=sys.stderr)
            return 1
        if api_key_status().get("GEMINI_API_KEY") != "SET" and settings.llm.provider == "gemini":
            print("ERROR: the provider key is not set", file=sys.stderr)
            return 1
        if plan["max_call_usd"] > args.budget_usd:
            print("ERROR: the budget does not cover a single call", file=sys.stderr)
            return 1
    if any(existing.values()):
        if not args.reset_test_users:
            print("ERROR: test users already have memory; re-run with --reset-test-users", file=sys.stderr)
            return 1
        from capstone.memory.long_term import MemoryManager

        with MemoryStore(db) as store:
            for user in (USER_A, USER_B):
                MemoryManager(store, config).delete_user(user)
            store.compact()  # deleted test data must not stay in the files (A4)

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + ("offline-fake" if args.fake_model else
                                                                      re.sub(r"[^a-z0-9.-]+", "-", model.lower()))
    run_dir = (args.report_dir or ROOT / "evaluation" / "reports" / "memory_test" / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    delay = args.delay if args.delay is not None else (0.0 if args.fake_model else 5.0)
    state = {"run_id": run_id, "max_requests": args.max_requests, "budget_usd": args.budget_usd, "delay": delay,
             "requests": 0, "cost_usd": 0.0, "prompt_tokens": 0, "output_tokens": 0, "stopped": None, "sessions": {}}
    save_state(run_dir, state)
    started = datetime.now(UTC).isoformat(timespec="seconds")
    for spec in PROCESSES:  # each scenario process is a separate Python process: a real restart
        command = [sys.executable, str(Path(__file__).resolve()), "--worker", spec["id"], "--run-dir", str(run_dir),
                   "--db", str(db)] + (["--fake-model"] if args.fake_model else [])
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=1800)
        if done.returncode != 0:
            state = load_state(run_dir)
            state["stopped"] = state["stopped"] or f"process {spec['id']} failed"
            save_state(run_dir, state)
            (run_dir / f"{spec['id']}_error.txt").write_text(_safe(done.stderr[-4000:]), encoding="utf-8")
            break

    results = verdicts(db, run_dir)
    state = load_state(run_dir)
    with MemoryStore(db) as store:
        (run_dir / "inspect.json").write_text(json.dumps(store.counts(), indent=2), encoding="utf-8")
    manifest = {"run_id": run_id, "mode": "fake" if args.fake_model else "live",
                "model": "offline-fake" if args.fake_model else model, "started": started,
                "finished": datetime.now(UTC).isoformat(timespec="seconds"), "max_requests": args.max_requests,
                "budget_usd": args.budget_usd, "requests": state["requests"], "prompt_tokens": state["prompt_tokens"],
                "output_tokens": state["output_tokens"], "cost_usd": round(state["cost_usd"], 6),
                "stopped": state["stopped"], "users": [USER_A, USER_B], "database": db.name,
                "official_wording": sorted(OFFICIAL_WORDING), "functional_descriptions": FUNCTIONAL,
                "procedures": {"T3": "user's own 3-step note (user namespace, not an approved procedure)",
                               "T6": "official 6-step LOTO, VPW-SOP-ME-014 section 3.0 (plant namespace), then the note"},
                "code_sha256_16": code_hashes(),
                "seed_fingerprint": seed_fingerprint_record(db, config, seed_fingerprint)}
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (run_dir / "verdicts.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    (run_dir / "summary.md").write_text(summary(manifest, results), encoding="utf-8")
    entries = [json.loads(line) for line in (run_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
               if line.strip()]
    (run_dir / "transcript.md").write_text(render_transcript_markdown(entries, manifest, results), encoding="utf-8")
    (run_dir / "store_export.json").write_text(json.dumps(export_store(db, state), indent=2, ensure_ascii=False) + "\n",
                                               encoding="utf-8")
    leaked = leaks(run_dir)  # also scans transcript.md and store_export.json
    fingerprint = manifest["seed_fingerprint"]
    print(json.dumps({"run_dir": run_dir.name, "requests": state["requests"], "cost_usd": round(state["cost_usd"], 6),
                      "stopped": state["stopped"], "leaks": leaked,
                      "seed_fingerprint": {k: fingerprint[k] for k in ("plant_seed_sha256", "matches_seed_sources",
                                                                       "unchanged_after_run", "ok", "problems")},
                      "evidence_ok": not leaked and fingerprint["ok"],
                      "results": {k: v["result"] for k, v in results.items() if k != "_all"}}, indent=2))
    if not fingerprint["ok"]:
        print("ERROR: seed fingerprint check failed: " + "; ".join(fingerprint["problems"]), file=sys.stderr)
    return 0 if not leaked and fingerprint["ok"] else 1


def _safe(text: str) -> str:
    from capstone.guardrails.redaction import redact

    return redact(text)


def summary(manifest: dict[str, Any], results: dict[str, Any]) -> str:
    lines = [f"# Memory test {manifest['run_id']}", "",
             f"Mode: {manifest['mode']}. Model: {manifest['model']}. Requests: {manifest['requests']} "
             f"(cap {manifest['max_requests']}). Cost: ${manifest['cost_usd']:.4f} (budget ${manifest['budget_usd']:.2f}). "
             f"Stopped: {manifest['stopped'] or 'no'}.", "",
             "T1, T2 and T3/T6 use the official PlantGuard sentences. The official rubric wording for T4, T5, T7, T8 "
             "and T9 is not in the repository; those use the functional descriptions below.", "",
             "| Test | Result | Wording | Failed checks | Model-dependent checks |", "|---|---|---|---|---|"]
    for test in ("T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9"):
        r = results.get(test, {})
        lines.append(f"| {test} | {r.get('result', 'not run')} | {r.get('wording', '')} | "
                     f"{', '.join(r.get('failed', [])) or '-'} | {', '.join(r.get('model_dependent_checks', [])) or '-'} |")
    errors = results["_all"].get("provider_errors", [])
    shown = "; ".join(f"{e['process']} turn {e['turn']} ({e['test']}): {e['type']}, {e['category']}"
                      + (f", HTTP {e['status_code']}" if e.get("status_code") else "") for e in errors)
    lines += ["", f"Context budget held for every request: {results['_all']['context_budget_held']}.",
              f"Provider errors (type and category only; not retried): {shown or 'none'}.",
              "T3 is the user's own three-step note; T6 checks the official six-step LOTO procedure first, then the note."]
    fingerprint = manifest.get("seed_fingerprint")
    if fingerprint is not None:
        yes_no = {True: "yes", False: "NO"}
        lines += ["", f"Plant seed fingerprint (schema_meta.plant_seed_sha256 of the run database): "
                      f"`{fingerprint['plant_seed_sha256']}`. Seed sources readable: "
                      f"{yes_no[fingerprint['sources_readable']]}. Matches the configured seed sources: "
                      f"{yes_no[fingerprint['matches_seed_sources']]}. Unchanged during the run: "
                      f"{yes_no[fingerprint['unchanged_after_run']]}."]
        if not fingerprint["ok"]:
            lines.append("EVIDENCE FAILURE: seed fingerprint check failed: " + "; ".join(fingerprint["problems"]) + ".")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
