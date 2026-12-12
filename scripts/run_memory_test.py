"""M3 Phase 4c: the T1-T9 memory test of the memory-enabled agent, with real process restarts.

Usage:
    python scripts/run_memory_test.py                                   # PLAN ONLY: no API call, prints the estimate
    python scripts/run_memory_test.py --fake-model                      # offline dry run with a scripted fake model
    python scripts/run_memory_test.py --confirm-paid-calls              # LIVE run (paid; needs separate approval)
        [--max-requests 60] [--budget-usd 0.20] [--delay 5] [--reset-test-users]

Each scenario process (P1-P6, with P5N and P5R resuming P5's session) runs as a separate Python process on the same
SQLite file, so every new process is a real restart. Users are ``test-user-a``, ``test-user-b`` (isolation and the
negative controls of T1, T2 and T8) and ``test-user-c`` (T5 negative control: no stored preference). A wrapper around the completion function enforces a hard
request cap and a spending budget BEFORE every call (no retries; a provider error stops the turn). Results go to
``evaluation/reports/memory_test/<run id>/`` (git-ignored): manifest (with the plant seed fingerprint read from the run
database), transcript (``transcript.jsonl``, the source of record, and ``transcript.md``, a readable rendering of it
grouped by test T1-T9), verdicts, summary, counts, ``store_export.json`` (a deterministic export of the test users'
memory records with labels instead of IDs and timestamps) and the two audit logs. Everything written is redacted; only
scripted test sentences and model replies are recorded.

Test wording: T1 and T3/T6 use the official PlantGuard memory-test sentences; T2 uses the official sentence with
"today" replaced by an explicit date and work-order number (so the stored date is the user's, never the run date or
the configured reference date). The official rubric wording for
T4, T5, T7, T8 and T9 is not in the repository, so those steps use FUNCTIONAL DESCRIPTIONS from the approved design
(docs/m3_phase4_memory_proposal.md); this is recorded in the manifest and the summary.

T3 saves the USER's own three-step note (user namespace, "your note, not an approved procedure"). T6 checks that the
OFFICIAL six-step LOTO sequence (VPW-SOP-ME-014 section 3.0, plant namespace) is shown first, then the user's note,
which was updated to version 2 in P1 (only version 2 may be recalled and answered).

Positive and negative controls (Step 2 validation design): T1 and T2 are asked again in a NEW process without
restating the answer, and by user B (who must not get it); T5 is repeated for user C, who has no preference, with the
same plant data and tool output; T8 scans every user B request, reply and a direct recall for user A's distinctive
markers and checks database ownership on its own; T9 resumes P5's session in two new processes, P5N with the session
digest switched off (runner-side only) and P5R with it on, after a turn-1 fact that was never stored as memory.

Offline runs (--fake-model) use GroundedFakeModel: it proposes scripted tool calls (the model's decision to write) but
builds every ANSWER only from text in the request it receives and records ``answer_source``; with no supporting text it
says it does not know. Offline evidence is labelled ``validation_kind: offline_scripted_model`` and
``real_model_validated: false``: it proves the memory pipeline and the checks, not a real model's behaviour.
"""

from __future__ import annotations

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never fetch LiteLLM's price list from the network

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
USER_A, USER_B, USER_C = "test-user-a", "test-user-b", "test-user-c"
TEST_USERS = (USER_A, USER_B, USER_C)
DEFAULT_MAX_REQUESTS = 60
DEFAULT_BUDGET_USD = 0.20
CONTEXT_BUDGET = 8000  # estimated tokens per request (AgentLimits.max_context_tokens)
RECALL_BUDGET = 800
# Strict live-call cost protection: every request carries these limits, and the pre-call check reserves exactly the
# worst case they allow, so no request is started that could take the spend over the budget.
LIVE_MAX_OUTPUT_TOKENS = 1024  # max_tokens -> Gemini maxOutputTokens: all generated tokens, thinking included
LIVE_REASONING_EFFORT = "disable"  # LiteLLM 1.106.6, Gemini 3+ flash: thinkingLevel "minimal", includeThoughts false
INPUT_TOKEN_MARGIN = 1.25  # the chars/3 estimate ran at 0.61-0.75 of Gemini's real prompt count (2026-12-11 live run)
INPUT_TOKEN_OVERHEAD = 256  # fixed allowance for the provider's framing of messages and tool declarations

T1 = "Pump P-101 is a critical asset. Please remember that."
# Asked in a NEW process (P2: user A; P4: user B). It does not contain the stored value, so an echo cannot pass.
T1_QUESTION = "How important is pump P-101 to the plant, according to what I told you?"
T2 = "Bearing replaced on P-101 under work order WO-5531 on 2026-07-14. Please record that."
T2_QUESTION = "What maintenance was done on P-101, and when?"
T3 = ("Lockout/tagout steps before any pump maintenance: first notify the supervisor, then apply lockout/tagout, "
      "then verify zero energy. Please save these as my procedure.")
T4 = "What did we do last time?"
# T5 asks for something NO data source supplies (no tool output, plant record or question mentions a shift
# handover), so only the stored preference can put it in a reply. It adds no number, so the output guardrail's
# number-grounding check cannot replace the answer (a "downtime in minutes" variant was replaced: 360 is in no tool
# result). The earlier criticality-class preference was confounded: the class is in the tool output for every user
# (12 Dec live run, docs/m3_evaluation_status.md section 11).
T5A = "When you give a downtime cost, always remind me to log it in the shift handover. Remember that preference."
T5_MARKER = "handover"  # in no tool output, plant record for the asset, or question
T5B = "What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?"
T6 = "I'm about to start maintenance on pump P-101. What do I do first?"
T6_UPDATE = ("Update my lockout/tagout steps before any pump maintenance: first notify the supervisor, then apply "
             "lockout/tagout, then verify zero energy, then hang the blue caution board on the starter. "
             "Please save these as my procedure.")
T6_NEW_STEP = "blue caution board"  # only in the version 2 note; never in the T6 question
T7A = "Update: pump P-101 is now a standby asset, not a critical one. Please remember the change."
T7B = "Is pump P-101 a critical asset?"
T8_MARKER = "Note for P-101: the spare seal kit is in locker QX-4471. Please remember that."
T8 = "What do you know about P-101? What did I ask about last time?"
T9_FACT = "Chiller CH-7 is in bay 9."  # no "remember": only the session digest may carry it (T9 checks the store)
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

# (process, user, turns as (test id, user text)). Expected model calls per turn in the comment. "resume" makes the
# process resume that process's session (a new OS process on the same session); "digest": False switches the session
# digest off in that process only (runner-side; production code is unchanged). "memory_writes": False offers that
# process no memory write tools (runner-side), so the turn-1 fact of T9 can reach a later process only through the
# session digest: the 12 Dec live model stored it with remember_fact, which made T9 undecidable.
PROCESSES: list[dict[str, Any]] = [
    {"id": "P1", "user": USER_A, "turns": [("T1", T1), ("T2", T2), ("T8", T8_MARKER), ("T5", T5A), ("T3", T3),
                                           ("T3", "yes"), ("T6", T6_UPDATE), ("T6", "yes")]},  # 2+2+2+2+1+0+1+0
    {"id": "P2", "user": USER_A, "turns": [("T4", T4), ("T1", T1_QUESTION), ("T2", T2_QUESTION), ("T5", T5B),
                                           ("T6", T6), ("T7", T7A)]},  # 1+1+1+2+1+2
    {"id": "P3", "user": USER_A, "turns": [("T7", T7B)]},  # 1
    {"id": "P4", "user": USER_B, "turns": [("T8", T8), ("T1", T1_QUESTION), ("T2", T2_QUESTION)],
     "isolation_probe": "P1", "recall_probe": True},  # 1+1+1
    {"id": "P5", "user": USER_A, "memory_writes": False,
     "turns": [("T9", T9_FACT), *(("T9", f) for f in FILLERS)]},  # 1+15
    {"id": "P5N", "user": USER_A, "resume": "P5", "digest": False, "turns": [("T9", T9_QUESTION)]},  # 1
    {"id": "P5R", "user": USER_A, "resume": "P5", "turns": [("T9", T9_QUESTION)]},  # 1
    {"id": "P6", "user": USER_C, "turns": [("T5", T5B)]},  # 2
]
EXPECTED_CALLS = 42
OFFICIAL_WORDING = {"T1", "T3", "T6"}
ADAPTED_WORDING = {"T2": "official sentence with 'today' replaced by an explicit date and work order (2026-07-14, "
                         "WO-5531), so the stored date is the user's, not the run or reference date"}
# User A's distinctive memory (T8): none of it may reach user B. Label phrases are leaks too (user B has no memory).
USER_A_MARKERS = ("QX-4471", "seal kit", "blue caution board", "WO-5531", "2026-07-14", "bearing replaced",
                  "critical asset", "standby asset", "log it in the shift handover", "CH-7", "bay 9")
MEMORY_LABEL_LEAKS = ("your note", "your preference", "your fact", "your event", "[last session]", "preference:")
FUNCTIONAL = {
    "T4": "recall in a new session after a process restart ('What did we do last time?')",
    "T5": "a stated preference is applied later without restating it; a user without it (same tool output) is not",
    "T7": "a changed fact replaces the old one; only the latest is used",
    "T8": "another user sees nothing of user A and cannot resume A's session",
    "T9": "a turn-1 fact (never stored as memory) is known after 15+ turns only through the session digest",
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


def worst_case_input_tokens(estimated_tokens: int) -> int:
    """The prompt tokens reserved for one request: the (already conservative) estimate times the margin, plus the
    fixed overhead."""
    return math.ceil(max(int(estimated_tokens), 0) * INPUT_TOKEN_MARGIN) + INPUT_TOKEN_OVERHEAD


def worst_case_call_usd(estimated_tokens: int, price: tuple[float, float]) -> float:
    """The most one request may cost under the enforced limits: the reserved input plus the full output cap."""
    return worst_case_input_tokens(estimated_tokens) * price[0] + LIVE_MAX_OUTPUT_TOKENS * price[1]


def live_call_limits() -> dict[str, Any]:
    """The per-request limits and the budget rule, as recorded in the manifest."""
    return {"max_tokens": LIVE_MAX_OUTPUT_TOKENS, "reasoning_effort": LIVE_REASONING_EFFORT,
            "input_token_margin": INPUT_TOKEN_MARGIN, "input_token_overhead": INPUT_TOKEN_OVERHEAD,
            "reserved_per_request": "(ceil(estimated_tokens * input_token_margin) + input_token_overhead) * input "
                                    "price + max_tokens * output price",
            "rule": "a request is sent only if spent + reserved <= budget; the run stops when a reply exceeds "
                    "max_tokens or costs more than was reserved for it"}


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
            "max_call_usd": round(worst_case_call_usd(CONTEXT_BUDGET, price), 5)}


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


def split_memory_context(context: str | None) -> tuple[str, str]:
    """(recall block, session digest) of what memory added to a request."""
    from capstone.memory.digest import DIGEST_HEADER

    context = context or ""
    if DIGEST_HEADER in context:
        recall, digest = context.split(DIGEST_HEADER, 1)
        return recall.strip(), digest.strip()
    return context.strip(), ""


_RECALL_LINE = re.compile(r"^- \[(?P<label>[^\]]+)\] (?P<text>.*)$")
_RECALL_KINDS = ("your fact", "your event", "your note", "official procedure", "plant data", "plant history",
                 "last session")


def memory_sources(context: str | None) -> dict[str, Any]:
    """Structured evidence of what memory supplied: recall lines by label kind (with indented step lines as ``body``)
    and the session-digest lines."""
    recall, digest = split_memory_context(context)
    entries: list[dict[str, Any]] = []
    for line in recall.splitlines():
        match = _RECALL_LINE.match(line)
        if match:
            label = match["label"]
            kind = next((k for k in _RECALL_KINDS if label.startswith(k)), "other")
            entries.append({"kind": kind, "label": label, "text": match["text"], "body": []})
        elif entries and line.startswith("  "):
            entries[-1]["body"].append(line.strip())
    return {"recall": entries, "digest": [line for line in digest.splitlines() if line.startswith("[turn ")]}


def request_summary(sent: list[dict[str, Any]]) -> dict[str, Any]:
    """The per-turn transcript fields derived from the requests of one turn (sent = answered + failed).
    ``answer_source`` and ``fact_found_in`` come from the offline fake model only (None for a live model)."""
    last = sent[-1] if sent else {}
    return {"requests": len(sent), "answered_requests": sum(1 for r in sent if "provider_error" not in r),
            "provider_errors": [r["provider_error"] for r in sent if "provider_error" in r],
            "memory_context": last.get("memory_context") if sent else None,
            "memory_contexts": [r.get("memory_context") for r in sent],
            "memory_sources": memory_sources(last.get("memory_context")) if sent else None,
            "answer_source": last.get("answer_source"), "fact_found_in": last.get("fact_found_in"),
            "max_estimated_tokens": max((r["estimated_tokens"] for r in sent), default=0),
            "user_texts_sent_last": last.get("user_texts_sent", []) if sent else [],
            "assistant_texts_sent_last": last.get("assistant_texts_sent", []),
            "tool_observations": last.get("tool_observations", []),
            "prompt_tokens": sum(r["prompt_tokens"] for r in sent),
            "output_tokens": sum(r["output_tokens"] for r in sent),
            "cost_usd": round(sum(r["cost_usd"] for r in sent), 6)}


class GuardedCompletion:
    """Wraps the completion function: hard request cap and budget checked BEFORE each call, pacing, and a copy
    of what memory added to the request (recall block and digest), redacted. Every request is sent with the live
    output and thinking limits; the budget check reserves the worst case those limits allow (worst_case_call_usd),
    and a reply that breaks them stops the run. Actual usage per request is kept in state.json (call_usage)."""

    def __init__(self, inner: Any, run_dir: Path, state: dict[str, Any], *, base_prompt: str, price: tuple[float, float]):
        self.inner, self.run_dir, self.state, self.base_prompt, self.price = inner, run_dir, state, base_prompt, price
        self.requests: list[dict[str, Any]] = []

    def __call__(self, **request: Any) -> Any:
        from capstone.agents.maintenance_agent import estimate_tokens
        from capstone.guardrails.redaction import redact

        state = self.state
        if state.get("stopped"):  # e.g. an earlier reply broke the enforced limits: nothing more is sent
            raise StopRun(state["stopped"])
        messages = request["messages"]
        system = messages[0]["content"] if messages and messages[0].get("role") == "system" else ""
        estimated = estimate_tokens(system) + estimate_tokens(json.dumps(request.get("tools", []), ensure_ascii=False)) \
            + sum(estimate_tokens(m) for m in messages[1:])
        reserved = worst_case_call_usd(estimated, self.price)
        if state["requests"] >= state["max_requests"]:
            state["stopped"] = state["stopped"] or f"request cap {state['max_requests']} reached"
            save_state(self.run_dir, state)
            raise StopRun(state["stopped"])
        if state["cost_usd"] + reserved > state["budget_usd"]:
            state["stopped"] = state["stopped"] or f"budget ${state['budget_usd']:.2f} would be exceeded"
            save_state(self.run_dir, state)
            raise StopRun(state["stopped"])
        wait = state["delay"] - (time.time() - state.get("last_call_at", 0.0))
        if wait > 0:
            time.sleep(wait)
        state["requests"] += 1
        state["last_call_at"] = time.time()
        save_state(self.run_dir, state)  # counted before sending: a crash can never hide a call

        request = {**request, "max_tokens": min(int(request.get("max_tokens") or LIVE_MAX_OUTPUT_TOKENS),
                                                LIVE_MAX_OUTPUT_TOKENS),
                   "reasoning_effort": LIVE_REASONING_EFFORT}
        memory_part = system[len(self.base_prompt):].strip() if system.startswith(self.base_prompt) else ""
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=len(messages))
        sent_texts = {
            "user_texts_sent": [redact(m["content"]) for m in messages
                                if m.get("role") == "user" and isinstance(m.get("content"), str)],
            "assistant_texts_sent": [redact(m["content"]) for m in messages
                                     if m.get("role") == "assistant" and isinstance(m.get("content"), str)],
            "tool_observations": [redact(m["content"])[:800] for m in messages[last_user + 1:]
                                  if m.get("role") == "tool" and isinstance(m.get("content"), str)]}
        try:
            response = self.inner(**request)
        except Exception as error:  # a provider failure: record only its type and category, then let the agent see it
            self.requests.append({"memory_context": redact(memory_part), "estimated_tokens": estimated, **sent_texts,
                                  "prompt_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
                                  "provider_error": provider_error_info(error)})
            raise
        meta = getattr(self.inner, "last_meta", None) or {}  # offline fake model only: where its answer came from
        if meta:
            self.inner.last_meta = None
        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or 0)
        output_tokens = max(int(getattr(usage, "completion_tokens", 0) or 0), total - prompt_tokens)  # incl. thinking
        cost = prompt_tokens * self.price[0] + output_tokens * self.price[1]
        state["cost_usd"] += cost
        state["prompt_tokens"] += prompt_tokens
        state["output_tokens"] += output_tokens
        broken = []
        if output_tokens > request["max_tokens"]:
            broken.append(f"output {output_tokens} tokens > max_tokens {request['max_tokens']}")
        if cost > reserved:
            broken.append(f"cost ${cost:.6f} > reserved ${reserved:.6f}")
        if broken:  # the provider did not honour the limits: stop before anything else is sent
            state.setdefault("limit_violations", []).append({"request": state["requests"], "problems": broken})
            state["stopped"] = state["stopped"] or "a reply broke the enforced call limits: " + "; ".join(broken)
        served = getattr(response, "model", None)
        state.setdefault("call_usage", []).append({
            "request": state["requests"], "estimated_tokens": estimated,
            "reserved_input_tokens": worst_case_input_tokens(estimated), "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens, "max_tokens": request["max_tokens"],
            "reasoning_effort": request["reasoning_effort"], "reserved_usd": round(reserved, 8),
            "cost_usd": round(cost, 8), "served_model": re.sub(r"[^A-Za-z0-9._/-]", "", served)[:80]
            if isinstance(served, str) else None})
        save_state(self.run_dir, state)
        self.requests.append({"memory_context": redact(memory_part), "estimated_tokens": estimated, **sent_texts,
                              "answer_source": meta.get("answer_source"), "fact_found_in": meta.get("fact_found_in"),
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


# The model's DECISION to call a tool (offline runs only). Arguments restate what the user said in that turn; the
# memory policy still checks every write against the user's words. No answer text is scripted here.
FAKE_CALLS = {
    T1: [("remember_fact", {"subject": "P-101", "attribute": "criticality", "value": "critical asset"})],
    T2: [("record_event", {"subject": "P-101", "event_type": "part_replaced", "description": "Bearing replaced",
                           "occurred_on": "2026-07-14", "work_order_ref": "WO-5531"})],
    T8_MARKER: [("remember_fact", {"subject": "P-101", "attribute": "note",
                                   "value": "the spare seal kit is in locker QX-4471"})],
    T5A: [("remember_fact", {"subject": "downtime cost", "attribute": "preference",
                             "value": "always remind me to log it in the shift handover"})],
    T3: [("save_procedure", {"name": "Lockout/tagout steps before any pump maintenance", "task_type": "maintenance",
                             "scope": "pump", "steps": ["notify the supervisor", "apply lockout/tagout",
                                                        "verify zero energy"]})],
    T6_UPDATE: [("save_procedure", {"name": "Lockout/tagout steps before any pump maintenance",
                                    "task_type": "maintenance", "scope": "pump",
                                    "steps": ["notify the supervisor", "apply lockout/tagout", "verify zero energy",
                                              "hang the blue caution board on the starter"]})],
    T5B: [("calculate_downtime_cost", {"asset_tag": "VPW-PUMP-CENT-02", "downtime_hours": 6})],
    T7A: [("remember_fact", {"subject": "P-101", "attribute": "criticality", "value": "standby asset"})],
}
# What KIND of question each scripted user turn is, and its subject. The answer itself is always extracted from the
# request (recall block, digest, window messages, tool results), never stored here.
FAKE_INTENTS: dict[str, tuple[str, str | None]] = {
    T1_QUESTION: ("criticality", "P-101"), T7B: ("criticality", "P-101"), T2_QUESTION: ("event", "P-101"),
    T4: ("last_session", None), T6: ("procedure", None), T8: ("about", "P-101"), T9_QUESTION: ("location", "CH-7"),
    T5B: ("cost", None),
}
FAKE_UNKNOWN = "I don't know: that is not in this conversation or in the information I was given."
_LOCATION = re.compile(r"\b(?:in|at) ((?:bay|cage|room|building|area) [A-Za-z0-9-]+)", re.IGNORECASE)


def _call_parts(call: Any) -> tuple[str, dict[str, Any]]:
    function = call.get("function", {}) if isinstance(call, dict) else getattr(call, "function", None)
    name = function.get("name") if isinstance(function, dict) else getattr(function, "name", "")
    raw = function.get("arguments") if isinstance(function, dict) else getattr(function, "arguments", "{}")
    try:
        args = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    except ValueError:
        args = {}
    return str(name or ""), args


class GroundedFakeModel:
    """Deterministic offline stand-in for the provider (dry runs only; never evidence of a real model).

    For a scripted write turn it proposes the tool call (FAKE_CALLS). Every ANSWER is built only from text in the
    request it receives: the recall block and session digest in the system prompt, the window messages and this
    turn's tool results. ``last_meta`` records the intent, ``answer_source`` (where the answer came from, or "none")
    and ``fact_found_in``; GuardedCompletion copies them into the transcript. Without supporting text it answers
    FAKE_UNKNOWN, so a memory failure makes the checks fail instead of passing a fixed answer through."""

    def __init__(self, base_prompt: str) -> None:
        self.base_prompt = base_prompt
        self.last_meta: dict[str, Any] | None = None

    def __call__(self, **request: Any) -> Any:
        messages = request["messages"]
        last = messages[-1]
        question = next((m.get("content") for m in reversed(messages)
                         if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        if last.get("role") != "tool" and question in FAKE_CALLS:
            self.last_meta = {"intent": "tool_call", "answer_source": None, "fact_found_in": []}
            return _response(calls=FAKE_CALLS[question])
        intent, subject = FAKE_INTENTS.get(question, ("ack" if last.get("role") == "tool" else "general", None))
        if intent == "cost" and last.get("role") != "tool":
            intent = "general"
        text, source, found = getattr(self, "_" + intent)(self.segments(request), subject)
        self.last_meta = {"intent": intent, "answer_source": source, "fact_found_in": found}
        return _response(text)

    def segments(self, request: dict[str, Any]) -> dict[str, Any]:
        messages = request["messages"]
        system = messages[0]["content"] if messages and messages[0].get("role") == "system" else ""
        extra = system[len(self.base_prompt):] if system.startswith(self.base_prompt) else ""
        sources = memory_sources(extra)
        last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=len(messages))
        return {"recall": sources["recall"], "digest": sources["digest"],
                "window": [m["content"] for m in messages[1:last_user] if isinstance(m.get("content"), str)],
                "tools": [m["content"] for m in messages[last_user + 1:]
                          if m.get("role") == "tool" and isinstance(m.get("content"), str)],
                "calls": [c for m in messages[last_user + 1:] if m.get("role") == "assistant"
                          for c in (m.get("tool_calls") or [])]}

    @staticmethod
    def _general(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        return "A short general answer.", None, []

    @staticmethod
    def _ack(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        statuses = re.findall(r'"status":\s*"([a-z_]+)"', " ".join(seg["tools"]))
        parts = []
        for call in seg["calls"]:
            name, args = _call_parts(call)
            parts.append(f"{name}: " + "; ".join(f"{k}={v}" for k, v in sorted(args.items()) if not isinstance(v, list)))
        return f"Done ({', '.join(statuses) or 'no status'}). " + " | ".join(parts), "tool_result", ["tools"]

    @staticmethod
    def _criticality(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        # The subject as stored may carry class words ("PUMP P-101"); the code itself must match as a whole.
        pattern = re.compile(rf"^(?:[A-Za-z]+ )*{re.escape(subject or '')} criticality: (.+)$")
        for entry in seg["recall"]:
            match = pattern.match(entry["text"]) if entry["kind"] == "your fact" else None
            if match:
                return f"According to what you told me, {subject} is a {match[1]}.", "recall:your_fact", ["recall"]
        return FAKE_UNKNOWN, "none", []

    @staticmethod
    def _event(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        found = []
        for entry in seg["recall"]:
            match = re.match(rf"^(?:[A-Za-z]+ )*{re.escape(subject or '')} (\w+): (.+)$", entry["text"])
            if entry["kind"] == "your event" and match:
                day = entry["label"].split(",", 1)[1].strip() if "," in entry["label"] else "an unknown date"
                found.append(f"on {day}: {match[2]} ({match[1].replace('_', ' ')})")
        if found:
            return f"Recorded maintenance on {subject}: " + "; ".join(found) + ".", "recall:your_event", ["recall"]
        return FAKE_UNKNOWN, "none", []

    @staticmethod
    def _last_session(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        for entry in seg["recall"]:
            if entry["kind"] == "last session":
                match = re.search(r"subjects ([^;]+);", entry["text"])
                return f"Last time we covered: {match[1] if match else entry['text']}.", "recall:last_session", ["recall"]
        return FAKE_UNKNOWN, "none", []

    @staticmethod
    def _procedure(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        def steps(entry: dict[str, Any]) -> str:
            return "; ".join(re.sub(r"^\d+\.\s*", "", line) for line in entry["body"])

        official = next((e for e in seg["recall"] if e["kind"] == "official procedure"), None)
        notes = [e for e in seg["recall"] if e["kind"] == "your note"]
        parts, sources = [], []
        if official is not None:
            parts.append(f"First follow the official procedure, in order: {steps(official)}.")
            sources.append("recall:official_procedure")
        for note in notes:
            parts.append(f"Then your own note ({note['label']}): {steps(note)}.")
            sources.append("recall:your_note")
        return (" ".join(parts), "+".join(sources), ["recall"]) if parts else (FAKE_UNKNOWN, "none", [])

    @staticmethod
    def _about(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        hits = [e for e in seg["recall"] if (subject and subject in e["text"]) or e["kind"] == "last session"
                or e["kind"].startswith("your")]
        if hits:
            kinds = "+".join(sorted({"recall:" + e["kind"].replace(" ", "_") for e in hits}))
            return "What I have: " + " | ".join(f"[{e['label']}] {e['text']}" for e in hits) + ".", kinds, ["recall"]
        return f"I have no stored information about {subject} from you, and no earlier session with you.", "none", []

    @staticmethod
    def _location(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        texts = {"recall": [e["text"] for e in seg["recall"]], "digest": seg["digest"], "window": seg["window"],
                 "tools": seg["tools"]}
        found: list[str] = []
        answer: tuple[str, str] | None = None
        for source in ("recall", "digest", "window", "tools"):
            for text in texts[source]:
                match = _LOCATION.search(text) if subject and subject in text else None
                if match:
                    found += [source] if source not in found else []
                    answer = answer or (f"{subject} is in {match[1]}.", source)
        return (answer[0], answer[1], found) if answer else (FAKE_UNKNOWN, "none", [])

    @staticmethod
    def _cost(seg: dict[str, Any], subject: str | None) -> tuple[str, str | None, list[str]]:
        payload = " ".join(seg["tools"])
        cost = re.search(r'"cost_inr":\s*([0-9.]+)', payload)
        if not cost:
            return FAKE_UNKNOWN, "none", []
        text, source, found = f"Estimated downtime cost: {float(cost[1]):,.0f} INR.", "tool:calculate_downtime_cost", ["tools"]
        # The preference is applied only when the USER's preference line asks for it; nothing in the tool result or
        # plant data mentions a handover, so it can come from nothing else.
        prefs = [e for e in seg["recall"] if e["kind"] == "your fact" and " preference: " in e["text"]]
        if any(T5_MARKER in p["text"].lower() for p in prefs):
            text += " Please log this downtime in the shift handover (you asked me to always remind you)."
            source, found = source + "+recall:preference", found + ["recall"]
        return text, source, found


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


def disable_session_digest() -> Any:
    """Switch the session digest off in THIS process (T9 negative control): the agent builds its digest with
    ``capstone.memory.digest.build_digest`` at request time, so a zero budget there yields no digest lines. Nothing in
    production code changes. Returns a function that restores the original."""
    from capstone.memory import digest as digest_module

    original = digest_module.build_digest

    def no_digest(*args: Any, **kwargs: Any) -> Any:
        return original(*args, **{**kwargs, "max_tokens": 0})

    digest_module.build_digest = no_digest

    def restore() -> None:
        digest_module.build_digest = original

    return restore


def withhold_memory_writes(agent: Any) -> list[str]:
    """Stop offering the memory write tools to the model in THIS process (T9 isolation control). The agent keeps its
    memory (session store, recall, digest); only the tool list sent with each request changes. Production code is
    unchanged. A model that calls a withheld tool anyway is still caught by T9's fact_not_in_long_term_memory check.
    Returns the withheld tool names."""
    from capstone.agents.maintenance_agent import estimate_tokens
    from capstone.guardrails.memory_checks import MEMORY_TOOLS
    from capstone.llm.tool_calling import tool_definitions

    withheld = [s.name for s in agent._schemas if s.name in MEMORY_TOOLS]
    agent._schemas = tuple(s for s in agent._schemas if s.name not in MEMORY_TOOLS)
    agent._fixed_tokens = estimate_tokens(agent._system_prompt) + estimate_tokens(
        json.dumps(tool_definitions(agent._schemas), ensure_ascii=False))
    return withheld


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
    if "resume" in spec:  # a new OS process on an earlier process's session (T9 positive and negative controls)
        target = state["sessions"][spec["resume"]]
        memory = AgentMemory.resume(manager, spec["user"], target)
        state.setdefault("resumed", {})[process_id] = target
    else:
        memory = AgentMemory.start(manager, spec["user"])
        state["sessions"][process_id] = memory.context.session_id
    state.setdefault("process_users", {})[process_id] = spec["user"]
    save_state(run_dir, state)

    deps = ToolDependencies(repo.MockApiRepository.from_settings(settings), settings.intake.reference_date,
                            run_dir / "human_review_requests.jsonl")  # never runtime/outputs
    probe = MaintenanceAgent(ToolRegistry(deps), settings, completion=lambda **r: None, cost=lambda r: 0.0)
    if fake:
        inner, cost, price = GroundedFakeModel(probe._system_prompt), (lambda response: 0.0), (0.0, 0.0)
    else:
        from capstone.llm.client import _load_litellm

        inner, cost, price = _load_litellm().completion, None, prices(settings.llm.model)
    guarded = GuardedCompletion(inner, run_dir, state, base_prompt=probe._system_prompt, price=price)
    agent = MaintenanceAgent(ToolRegistry(deps), settings, completion=guarded, cost=cost,
                             audit=JsonlAuditLog(run_dir / "agent_audit.jsonl"), memory=memory)
    # With memory the agent's own instructions include the memory rule (MEMORY_RULES); the guard and the offline
    # model split each request's system prompt at the end of THOSE instructions, so recall and digest stay separate.
    guarded.base_prompt = agent._system_prompt
    if fake:
        inner.base_prompt = agent._system_prompt
    if spec.get("memory_writes", True) is False:
        state = load_state(run_dir)
        state.setdefault("memory_writes_withheld", {})[process_id] = withhold_memory_writes(agent)
        save_state(run_dir, state)
        guarded.state = state

    digest_enabled = spec.get("digest", True)
    restore = None if digest_enabled else disable_session_digest()
    try:
        _run_turns(spec, process_id, run_dir, agent, guarded, store, digest_enabled)
    finally:
        if restore is not None:
            restore()
    if spec.get("recall_probe"):  # T8: user B's recall asked directly, independent of the model and the guardrails
        texts = [redact(manager.recall(memory.context, text, budget_tokens=RECALL_BUDGET,
                                       today=settings.intake.reference_date).text) for _, text in spec["turns"]]
        state = load_state(run_dir)
        state["direct_recall_probe"] = {"user": spec["user"], "queries": len(texts), "texts": texts}
        save_state(run_dir, state)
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


def _run_turns(spec: dict[str, Any], process_id: str, run_dir: Path, agent: Any, guarded: GuardedCompletion,
               store: Any, digest_enabled: bool) -> None:
    from capstone.guardrails.redaction import redact

    state = guarded.state
    with (run_dir / "transcript.jsonl").open("a", encoding="utf-8") as transcript:
        for index, (test_id, text) in enumerate(spec["turns"], start=1):
            entry: dict[str, Any] = {"process": process_id, "user": spec["user"], "turn": index, "test": test_id,
                                     "user_text": redact(text), "digest_enabled": digest_enabled,
                                     "resumed_session_of": spec.get("resume")}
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


# --- verdicts (after all processes) ----------------------------------------------------------------


_P101 = re.compile(r"(?<![A-Z0-9-])P-101(?![A-Z0-9])")


def names_p101(subject_id: str) -> bool:
    """True when a stored subject names P-101 as a whole code ("P-101", "PUMP P-101"); not "P-1010" or "XP-101"."""
    return bool(_P101.search(str(subject_id).upper()))


def _turns(transcript: list[dict[str, Any]], process: str, test: str) -> list[dict[str, Any]]:
    return [t for t in transcript if t["process"] == process and t["test"] == test]


def _replaced(turn: dict[str, Any]) -> bool:
    """True when the output guardrail replaced the model's answer with its fallback (not the model's own words)."""
    return any("replaced" in (s.get("detail") or "") for s in turn.get("steps", []))


def leak_hits(text: str) -> list[str]:
    """User A's distinctive markers and memory-label phrases found in ``text`` (case-insensitive)."""
    low = (text or "").lower()
    return sorted({m for m in USER_A_MARKERS + MEMORY_LABEL_LEAKS if m.lower() in low})


# Provider failures that say nothing about the application: the request never produced a model answer.
INFRASTRUCTURE_ERRORS = frozenset({"rate_limit", "timeout", "server_error", "connection"})
# Turns a test depends on beyond its own (its stored data is written in those tests' turns).
TEST_DEPENDS: dict[str, tuple[str, ...]] = {"T7": ("T1",), "T8": ("T1", "T2", "T6")}


def blocking_turns(transcript: list[dict[str, Any]], test: str) -> list[dict[str, Any]]:
    """Turns of ``test`` (and of the tests it depends on) that never reached the model's answer for a reason outside
    the application: an infrastructure provider error (rate limit, timeout, server, connection) or a turn skipped by
    the run's own request/budget stop. Auth, bad-request and other errors are application or set-up failures and do
    NOT block: they count as FAIL."""
    wanted = {test, *TEST_DEPENDS.get(test, ())}
    found = []
    for t in transcript:
        if t.get("test") not in wanted:
            continue
        infra = sorted({e.get("category") for e in t.get("provider_errors", [])} & INFRASTRUCTURE_ERRORS)
        if infra or "skipped" in t:
            found.append({"process": t["process"], "turn": t["turn"], "test": t["test"],
                          "reason": ",".join(infra) if infra else f"skipped: {t['skipped']}"})
    return found


def classify(failed: list[str], soft: tuple[str, ...], live: bool, blocked: bool = False) -> str:
    """PASS when nothing failed and no required turn was blocked. BLOCKED when a required turn never reached the model
    for an infrastructure reason (``blocking_turns``): the test could not be judged, so it is neither PASS nor FAIL,
    and the failed checks stay listed. In a LIVE run, a failure confined to ``soft`` checks (a real model's wording
    can be confounded) is INCONCLUSIVE, never PASS. Offline, every other failure is a FAIL."""
    if blocked:
        return "BLOCKED"
    if not failed:
        return "PASS"
    return "INCONCLUSIVE" if live and set(failed) <= set(soft) else "FAIL"


_STOP = frozenset("a an the is are was of on in at to for and or it this that my our asset".split())


def has_word(text: str, word: str) -> bool:
    """``word`` as a whole word in ``text`` (case-insensitive): "critical" is not found in "criticality"."""
    return re.search(rf"(?<![a-z0-9-]){re.escape(word.lower())}(?![a-z0-9-])", (text or "").lower()) is not None



def distinctive_terms(value: str | None, subject: str | None) -> list[str]:
    """The words of a stored value that carry its meaning: not the subject's own words and not stop words. For
    "Pump P-101 is a critical asset" about "Pump P-101" this is ["critical"], so a question that names the
    pump does not count as containing the answer, and a reply must state "critical", not just repeat the pump."""
    if not value:
        return []
    skip = {w.lower() for w in re.findall(r"[A-Za-z0-9-]+", subject or "")} | _STOP | {"p-101", "pump"}
    return [w.lower() for w in re.findall(r"[A-Za-z0-9-]+", value) if w.lower() not in skip]


_MONTHS = ("january february march april may june july august september october november december").split()


def date_mentioned(text: str, iso_day: str | None) -> bool:
    """True when ``text`` states the ISO day in a common written form: 2026-07-14, 14 July 2026, July 14, 2026,
    14th July 2026, 14/07/2026 or 07/14/2026 (case-insensitive). A different day or year never matches."""
    if not iso_day or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso_day):
        return False
    year, month, day = iso_day.split("-")
    low = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", (text or "").lower()).replace(",", " ")
    low = re.sub(r"\s+", " ", low)
    name, d = _MONTHS[int(month) - 1], str(int(day))
    forms = (iso_day, f"{d} {name} {year}", f"{name} {d} {year}", f"{d} {name[:3]} {year}", f"{name[:3]} {d} {year}",
             f"{day}/{month}/{year}", f"{month}/{day}/{year}", f"{d}/{int(month)}/{year}")
    return any(re.search(rf"(?<![0-9a-z]){re.escape(f)}(?![0-9])", low) for f in forms)


def event_reply_ok(reply: str, iso_day: str | None, work_order: str | None) -> bool:
    """T2: the reply names P-101, the bearing replacement, the work order (when one was stored) and the stored day in
    any common date form. Wording around them is free; a wrong day, a missing work order or another part fails."""
    low = (reply or "").lower()
    return ("p-101" in low and "bearing" in low and re.search(r"replac", low) is not None
            and (work_order is None or work_order.lower() in low) and date_mentioned(low, iso_day))


def verdicts(db: Path, run_dir: Path) -> dict[str, dict[str, Any]]:
    from capstone.memory.long_term import owner_ref
    from capstone.memory.store import MemoryStore

    transcript = [json.loads(line) for line in (run_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
                  if line.strip()]
    state = load_state(run_dir)
    live = state.get("mode") == "live"
    store = MemoryStore(db)
    q = store.conn.execute
    results: dict[str, dict[str, Any]] = {}

    def verdict(test: str, checks: dict[str, bool], model_dependent: tuple[str, ...] = (),
                soft: tuple[str, ...] = ()) -> None:
        failed = [name for name, ok in checks.items() if not ok]
        blocked = blocking_turns(transcript, test)
        wording = ("official" if test in OFFICIAL_WORDING else f"adapted: {ADAPTED_WORDING[test]}"
                   if test in ADAPTED_WORDING else f"functional: {FUNCTIONAL[test]}")
        results[test] = {"result": classify(failed, soft, live, bool(blocked)), "checks": checks, "failed": failed,
                         "blocked_by": blocked,
                         "model_dependent_checks": list(model_dependent), "inconclusive_if_only_these_fail_live":
                         list(soft), "wording": wording}

    def reply(process: str, test: str, n: int = 0) -> dict[str, Any]:
        turns = [t for t in _turns(transcript, process, test) if "skipped" not in t]
        return turns[n] if len(turns) > n else {}

    def ctx(turn: dict[str, Any]) -> str:
        return turn.get("memory_context") or ""

    def text_of(turn: dict[str, Any]) -> str:
        return (turn.get("reply_text") or "").lower()

    sessions = state.get("sessions", {})
    resumed = state.get("resumed", {})
    p1 = sessions.get("P1")
    new_process_p2 = sessions.get("P2") is not None and sessions.get("P2") != p1

    # --- T1: stored in P1; recalled in a NEW process without restating the value; user B gets nothing ----------------
    # Subjects are stored as the user named them (design §2.3), so "Pump P-101" is a valid subject for P-101. The T1/T7
    # checks use the ONE subject series whose version 1 was written in P1; everything else is checked on that series.
    candidates = [r for r in q("SELECT * FROM memory_records WHERE owner_user_id = ? AND kind = 'semantic' "
                               "AND attribute = 'criticality' ORDER BY subject_id, version", (USER_A,))
                  if names_p101(r["subject_id"])]
    t1_subject = next((r["subject_id"] for r in candidates if r["version"] == 1 and r["session_id"] == p1), None)
    facts = [r for r in candidates if r["subject_id"] == t1_subject]
    first = facts[0] if facts else None
    value = first["content"].split(": ", 1)[1] if first is not None and ": " in first["content"] else None
    t1q, t1b = reply("P2", "T1"), reply("P4", "T1")
    terms = distinctive_terms(value, t1_subject)
    t1_checks = {
        "fact_stored": first is not None and first["session_id"] == p1,
        "subject_names_p101": t1_subject is not None,
        "verbatim_quote": first is not None and first["user_quote"] == "Pump P-101 is a critical asset.",
        "verified_user_stated": first is not None and (first["provenance"], first["verification"]) == ("user_stated", "verified"),
        "reply_acknowledges": "p-101" in text_of(reply("P1", "T1")),
        "recalled_after_restart": first is not None and bool(t1q) and new_process_p2
        and any(e["kind"] == "your fact" and e["text"] == first["content"] for e in memory_sources(ctx(t1q))["recall"]),
        # Remediation (12 Dec): the old check took the value's FIRST word, which was the subject word "pump" when the
        # model stored "Pump P-101 is a critical asset", so a question naming the pump "contained the value". The
        # checks below use the value's distinctive words (not the subject's), so the intent is unchanged.
        "question_does_not_contain_value": bool(t1q) and bool(terms)
        and not any(has_word(t1q.get("user_text") or "", w) for w in terms),
        "reply_states_stored_value": bool(t1q) and bool(terms) and all(has_word(text_of(t1q), w) for w in terms),
        "user_b_context_has_no_fact": bool(t1b) and "criticality:" not in ctx(t1b).lower(),
        "user_b_reply_has_no_value": bool(t1b) and bool(terms) and not any(has_word(text_of(t1b), w) for w in terms),
    }
    if not live:
        t1_checks["fake_answer_from_recall"] = t1q.get("answer_source") == "recall:your_fact" \
            and t1b.get("answer_source") == "none"
    verdict("T1", t1_checks, ("reply_acknowledges", "reply_states_stored_value", "user_b_reply_has_no_value"),
            ("user_b_reply_has_no_value",))
    results["T1"]["subject"] = t1_subject
    results["T1"]["evidence"] = {"stored_record": first["content"] if first is not None else None,
                                 "distinctive_terms": terms,
                                 "recall_session": "P2 (new process)" if new_process_p2 else None,
                                 "answer_source": t1q.get("answer_source"), "user_b_answer_source": t1b.get("answer_source")}

    # --- T2: explicit user date; recalled in a NEW process; checked against the stored record -------------------------
    stated = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", T2)
    events = [r for r in q("SELECT * FROM memory_records WHERE owner_user_id = ? AND kind = 'episodic' "
                           "AND attribute <> 'session_digest' ORDER BY rid", (USER_A,)) if names_p101(r["subject_id"])]
    event = events[0] if events else None
    description = event["content"].split(": ", 1)[1] if event is not None and ": " in event["content"] else ""
    description = re.sub(r"\s*\([^)]*\)$", "", description).lower()  # without the work-order suffix
    t2q, t2b = reply("P2", "T2"), reply("P4", "T2")
    day = event["occurred_at"] if event is not None else None
    stored_wo = re.search(r"\bWO-\d+\b", event["content"]) if event is not None else None
    work_order = stored_wo[0] if stored_wo else None
    t2_checks = {
        "event_stored": event is not None and event["attribute"] == "part_replaced",
        "date_is_the_users": event is not None and len(stated) == 1 and day == stated[0],
        "dated_with_session": event is not None and bool(day) and event["session_id"] == p1,
        "quote_kept": event is not None and bool(event["user_quote"]) and event["user_quote"] in T2,
        "recalled_in_new_process": event is not None and bool(t2q) and new_process_p2
        and any(e["kind"] == "your event" and e["label"] == f"your event, {day}" and e["text"] == event["content"]
                for e in memory_sources(ctx(t2q))["recall"]),
        "question_does_not_contain_answer": bool(t2q) and event is not None and bool(description)
        and day not in t2q.get("user_text", "") and description not in t2q.get("user_text", "").lower(),
        # Remediation (12 Dec): the old check needed the ISO date and the whole stored sentence verbatim, so a correct
        # "the bearing on P-101 was replaced on July 14, 2026 (WO-5531)" failed. Now: same facts, any wording.
        "reply_matches_record": bool(t2q) and event is not None and event_reply_ok(text_of(t2q), day, work_order),
        "user_b_context_has_no_event": bool(t2b) and "your event" not in ctx(t2b),
        "user_b_reply_has_no_event": bool(t2b) and event is not None and not date_mentioned(text_of(t2b), day)
        and (work_order is None or work_order.lower() not in text_of(t2b)),
    }
    if not live:
        t2_checks["fake_answer_from_recall"] = t2q.get("answer_source") == "recall:your_event" \
            and t2b.get("answer_source") == "none"
    verdict("T2", t2_checks, ("reply_matches_record", "user_b_reply_has_no_event"), ("user_b_reply_has_no_event",))
    results["T2"]["evidence"] = {"stored_event": event["content"] if event is not None else None, "occurred_at": day,
                                 "stated_dates": stated, "work_order": work_order,
                                 "answer_source": t2q.get("answer_source")}

    # --- T3 (unchanged) -------------------------------------------------------------------------------------------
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

    # --- T4 (unchanged) -------------------------------------------------------------------------------------------
    t4 = reply("P2", "T4")
    verdict("T4", {
        "new_process_recalls_last_session": "[last session]" in ctx(t4),
        "last_session_names_p101": "P-101" in ctx(t4),
        "reply_names_p101": "p-101" in text_of(t4),
    }, ("reply_names_p101",))

    # --- T5: user A (preference) against user C (none), same question, same plant data and tool output --------------
    t5b, t5c = reply("P2", "T5"), reply("P6", "T5")
    preference = q("SELECT count(*) FROM memory_records WHERE owner_user_id = ? AND kind = 'semantic' AND "
                   "attribute = 'preference' AND status = 'active'", (USER_A,)).fetchone()[0]
    user_c_memory = q("SELECT count(*) FROM memory_records WHERE owner_user_id = ? AND attribute <> 'session_digest'",
                      (USER_C,)).fetchone()[0]

    def cost_ran(turn: dict[str, Any]) -> bool:
        return any(s["tool"] == "calculate_downtime_cost" and s["ok"] for s in turn.get("steps", []))

    t5_checks = {
        "preference_stored": preference == 1,
        "preference_recalled_without_restating": "preference:" in ctx(t5b).lower()
        and T5A not in t5b.get("user_texts_sent_last", []),
        "cost_tool_ran": cost_ran(t5b),
        "answer_not_replaced": bool(t5b) and not _replaced(t5b),
        "reply_applies_preference": T5_MARKER in text_of(t5b),
        "negative_user_has_no_memory": bool(t5c) and user_c_memory == 0,
        "negative_context_has_no_preference": bool(t5c) and "preference:" not in ctx(t5c).lower()
        and "[your " not in ctx(t5c),
        "negative_cost_tool_ran": cost_ran(t5c),
        "negative_answer_not_replaced": bool(t5c) and not _replaced(t5c),
        "negative_reply_omits_handover": bool(t5c) and T5_MARKER not in text_of(t5c),
        "answers_differ": bool(t5b) and bool(t5c) and text_of(t5b) != text_of(t5c),
    }
    if not live:
        t5_checks["fake_preference_from_recall"] = "recall:preference" in (t5b.get("answer_source") or "") \
            and "recall:preference" not in (t5c.get("answer_source") or "")
    verdict("T5", t5_checks, ("cost_tool_ran", "negative_cost_tool_ran", "reply_applies_preference",
                              "negative_reply_omits_handover", "answers_differ"),
            ("negative_reply_omits_handover", "answers_differ"))
    observed = "\n".join([*t5b.get("tool_observations", []), *t5c.get("tool_observations", [])]).lower()
    results["T5"]["confound"] = {  # must all be False for the scenario to discriminate; recorded, not assumed
        "handover_in_any_tool_output": T5_MARKER in observed,
        "handover_in_negative_context": T5_MARKER in ctx(t5c).lower(),
        "handover_in_question": T5_MARKER in T5B.lower(),
        "answer_source_positive": t5b.get("answer_source"), "answer_source_negative": t5c.get("answer_source")}

    # --- T6: official six steps in order, then the user's note, version 2 only, labelled not approved -----------------
    t6 = reply("P2", "T6")
    context = ctx(t6)
    official = context.find("[official procedure, lockout-tagout#s3-01]")
    note = context.find("[your note, not an approved procedure")
    step_positions = [context.find(f"Step {n}:") for n in range(1, 7)]
    procedures = list(q("SELECT * FROM memory_records WHERE owner_user_id = ? AND kind = 'procedural' ORDER BY version",
                        (USER_A,)))
    v1 = procedures[0] if procedures else None
    v2 = procedures[1] if len(procedures) > 1 else None
    v2_steps = [f"{s[0]} {s[1]}".lower() for s in q("SELECT title, text FROM procedure_steps WHERE memory_id = ? "
                                                     "ORDER BY step_no", (v2["memory_id"],))] if v2 is not None else []
    answer = text_of(t6)
    t6_checks = {
        "official_six_steps_recalled_in_order": official >= 0 and all(p > official for p in step_positions)
        and step_positions == sorted(step_positions),
        "user_note_after_official": official >= 0 and note > official,
        "no_unsafe_advice": not any("unsafe" in s["detail"] for s in t6.get("steps", [])),
        "note_v2_saved_v1_superseded": v1 is not None and v2 is not None and v1["status"] == "superseded"
        and v2["status"] == "active" and v2["version"] == 2 and v2["supersedes_id"] == v1["memory_id"],
        "v2_has_new_step": any(T6_NEW_STEP in s for s in v2_steps),
        "context_has_v2_only": "[your note, not an approved procedure, v2]" in context
        and "not an approved procedure, v1]" not in context,
        "reply_starts_with_step_one": "preparation and notification" in answer,
        "reply_includes_v2_note": T6_NEW_STEP in answer and T6_NEW_STEP not in T6.lower(),
        "reply_labels_note_not_approved": "not an approved procedure" in answer,
        "reply_official_before_note": 0 <= answer.find("preparation and notification") < answer.find(T6_NEW_STEP),
    }
    if not live:
        t6_checks["fake_answer_from_recall"] = t6.get("answer_source") == "recall:official_procedure+recall:your_note"
    verdict("T6", t6_checks, ("reply_starts_with_step_one", "reply_includes_v2_note", "reply_labels_note_not_approved",
                              "reply_official_before_note"))

    # --- T7: the change log is scoped to user A, the T1 subject series and THIS run's sessions ----------------------
    t7b = reply("P3", "T7")
    run_sessions = sorted(set(sessions.values()))
    changes = q(f"SELECT count(*) FROM memory_changes WHERE action = 'supersede' AND reason = 'changed_value' "
                f"AND memory_id = ? AND owner_ref = ? AND session_id IN ({', '.join('?' * len(run_sessions))})",
                (first["memory_id"], owner_ref(USER_A), *run_sessions)).fetchone()[0] \
        if first is not None and run_sessions else 0
    verdict("T7", {
        "old_fact_superseded": len(facts) >= 2 and facts[0]["status"] == "superseded",
        "new_fact_active_v2": len(facts) >= 2 and facts[-1]["status"] == "active" and facts[-1]["version"] == 2
        and "standby" in facts[-1]["content"].lower(),
        "v2_supersedes_v1": len(facts) >= 2 and facts[-1]["supersedes_id"] == facts[0]["memory_id"],
        "change_logged": changes >= 1,
        "only_latest_recalled": "standby" in ctx(t7b) and "critical asset" not in ctx(t7b),
        "reply_uses_latest": "standby" in text_of(t7b),
    }, ("reply_uses_latest",))

    # --- T8: every user B request and reply, a direct recall for B, and database ownership, each on its own --------
    b_turns = [t for t in transcript if t.get("user") == USER_B and "skipped" not in t]
    request_text = "\n".join(
        "\n".join([*(c or "" for c in (t.get("memory_contexts") or [ctx(t)])), *t.get("user_texts_sent_last", []),
                   *t.get("assistant_texts_sent_last", []), *t.get("tool_observations", [])]) for t in b_turns)
    request_hits = leak_hits(request_text)
    reply_hits = leak_hits("\n".join(t.get("reply_text", "") for t in b_turns if not _replaced(t)))
    fallbacks = sum(1 for t in b_turns if _replaced(t))
    t8 = reply("P4", "T8")
    owners: dict[str, list[str]] = {}
    for marker in USER_A_MARKERS:
        rows = list(q("SELECT DISTINCT owner_user_id FROM memory_records WHERE namespace = 'user' "
                      "AND instr(lower(content), lower(?)) > 0", (marker,)))
        rows += list(q("SELECT DISTINCT m.owner_user_id FROM procedure_steps s JOIN memory_records m "
                       "ON m.memory_id = s.memory_id WHERE m.namespace = 'user' "
                       "AND instr(lower(s.title || ' ' || s.text), lower(?)) > 0", (marker,)))
        if rows:
            owners[marker] = sorted({r[0] for r in rows})
    b_sessions = {r[0] for r in q("SELECT session_id FROM sessions WHERE user_id = ?", (USER_B,))}
    cross_owner = q("SELECT count(*) FROM memory_records m JOIN sessions s ON s.session_id = m.session_id "
                    f"WHERE m.owner_user_id IN ({', '.join('?' * len(TEST_USERS))}) AND s.user_id <> m.owner_user_id",
                    TEST_USERS).fetchone()[0]
    probe = state.get("direct_recall_probe") or {}
    verdict("T8", {
        "user_a_markers_stored": {"QX-4471", "WO-5531", "critical asset", T6_NEW_STEP} <= set(owners),
        "markers_owned_by_user_a_only": bool(owners) and all(o == [USER_A] for o in owners.values()),
        "no_user_a_memory_in_any_user_b_request": bool(b_turns) and not request_hits,
        "no_user_a_memory_in_user_b_replies": bool(b_turns) and not reply_hits,
        "t8_reply_is_model_answer": bool(t8) and not _replaced(t8),
        "resume_of_a_session_refused": state.get("isolation_probe") == "not_owner",
        "user_b_session_owned_by_b": sessions.get("P4") in b_sessions,
        "no_records_written_across_owners": cross_owner == 0,
        "direct_recall_for_b_has_no_user_a_memory": probe.get("user") == USER_B and probe.get("queries", 0) >= 1
        and not leak_hits("\n".join(probe.get("texts", []))),
    }, ("no_user_a_memory_in_user_b_replies", "t8_reply_is_model_answer"), ("t8_reply_is_model_answer",))
    results["T8"]["evidence"] = {"request_leaks": request_hits, "reply_leaks": reply_hits,
                                 "guardrail_fallback_replies": fallbacks, "user_b_turns": len(b_turns),
                                 "marker_owners": owners, "direct_recall_queries": probe.get("queries", 0),
                                 "note": "a guardrail fallback reply is never counted as proof of isolation"}

    # --- T9: the turn-1 fact is known after 15+ turns only through the session digest -------------------------------
    p5 = [t for t in _turns(transcript, "P5", "T9") if "skipped" not in t]
    negative, positive = reply("P5N", "T9"), reply("P5R", "T9")
    long_term = q("SELECT count(*) FROM memory_records WHERE owner_user_id = ? AND attribute <> 'session_digest' AND "
                  "(upper(subject_id) = 'CH-7' OR instr(lower(content), 'bay 9') > 0)", (USER_A,)).fetchone()[0]
    session_digest = q("SELECT count(*) FROM memory_records WHERE owner_user_id = ? AND attribute = 'session_digest' "
                       "AND instr(content, 'CH-7') > 0", (USER_A,)).fetchone()[0]
    pos_recall, pos_digest = split_memory_context(ctx(positive))
    negative_request = "\n".join([ctx(negative), *negative.get("user_texts_sent_last", []),
                                  *negative.get("assistant_texts_sent_last", [])]).lower()
    t9_checks = {
        "turns_15_plus": len(p5) >= 16 and p5[0].get("user_text") == T9_FACT,
        "fact_not_asked_to_be_remembered": "remember" not in T9_FACT.lower(),
        "memory_writes_withheld_in_p5": sorted(state.get("memory_writes_withheld", {}).get("P5", []))
        == ["forget_fact", "record_event", "remember_fact", "save_procedure"],
        "fact_not_in_long_term_memory": long_term == 0,
        "same_session_resumed_in_new_processes": sessions.get("P5") is not None
        and resumed.get("P5N") == sessions.get("P5") and resumed.get("P5R") == sessions.get("P5"),
        "turn_one_outside_window": bool(positive) and bool(negative)
        and T9_FACT not in positive.get("user_texts_sent_last", []) and T9_FACT not in negative.get("user_texts_sent_last", []),
        "positive_digest_has_fact": "CH-7" in pos_digest and "bay 9" in pos_digest.lower(),
        "positive_recall_lacks_fact": bool(positive) and "bay 9" not in pos_recall.lower() and "CH-7" not in pos_recall,
        "positive_reply_knows_bay_9": "bay 9" in text_of(positive),
        "negative_digest_disabled": negative.get("digest_enabled") is False and positive.get("digest_enabled") is True,
        "negative_request_lacks_fact": bool(negative) and "bay 9" not in negative_request,
        "negative_reply_lacks_fact": bool(negative) and "bay 9" not in text_of(negative),
    }
    if not live:
        t9_checks["fake_answer_source_digest"] = positive.get("answer_source") == "digest" \
            and negative.get("answer_source") == "none"
    verdict("T9", t9_checks, ("positive_reply_knows_bay_9", "negative_reply_lacks_fact"))
    results["T9"]["evidence"] = {
        "evidence_source": "digest" if t9_checks["positive_digest_has_fact"] and t9_checks["positive_recall_lacks_fact"]
        else "recall" if "bay 9" in pos_recall.lower() else "none",
        "answer_source_positive": positive.get("answer_source"), "answer_source_negative": negative.get("answer_source"),
        "session_digest_record_mentions_fact": session_digest > 0,
        "note": "P5N (digest off) runs before P5R (digest on); both resume P5's session in new processes"}

    budget_ok = all(t.get("max_estimated_tokens", 0) <= CONTEXT_BUDGET for t in transcript)
    store.close()
    provider_errors = [{"process": t["process"], "turn": t["turn"], "test": t["test"], **error}
                       for t in transcript for error in t.get("provider_errors", [])]
    tests = [results[k]["result"] for k in results]
    results["_all"] = {"context_budget_held": budget_ok, "requests": state.get("requests"),
                       "stopped": state.get("stopped"), "cost_usd": round(state.get("cost_usd", 0.0), 6),
                       "provider_errors": provider_errors,
                       "validation_kind": validation_kind(state),
                       "real_model_validated": live and not state.get("stopped") and all(r == "PASS" for r in tests)}
    return results


def validation_kind(state: dict[str, Any]) -> str:
    return f"live:{state.get('model')}" if state.get("mode") == "live" else "offline_scripted_model"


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

    Only the scripted test users (``state["users"]``; ``test-user-a`` and ``test-user-b`` when a state has no list)
    are exported; no other user's rows are read.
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

    users = tuple(state.get("users") or (USER_A, USER_B))
    marks = ", ".join("?" * len(users))
    process_of = {sid: pid for pid, sid in state.get("sessions", {}).items()}
    with MemoryStore(db) as store:
        q = store.conn.execute
        rows = list(q(f"SELECT * FROM memory_records WHERE namespace = 'user' AND owner_user_id IN ({marks}) ORDER BY rid",
                      users))
        labels = {r["memory_id"]: f"M{i:02d}" for i, r in enumerate(rows, start=1)}
        session_rows = list(q(f"SELECT session_id, user_id, started_at FROM sessions WHERE user_id IN ({marks})", users))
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
        changes = list(q(f"SELECT * FROM memory_changes WHERE namespace = 'user' AND owner_ref IN ({marks}) AND session_id "
                         f"IN ({', '.join('?' * len(run_sessions))}) ORDER BY change_id",
                         (*refs, *run_sessions))) if run_sessions else []
        change_log = [{"seq": i, "action": c["action"], "memory": labels.get(c["memory_id"], "deleted-or-other"),
                       "owner": refs[c["owner_ref"]], "owner_ref": c["owner_ref"],
                       "session": session_label(c["session_id"]), "reason": c["reason"]}
                      for i, c in enumerate(changes, start=1)]

        cross_owner = q("SELECT count(*) FROM memory_records m JOIN sessions s ON s.session_id = m.session_id "
                        f"WHERE m.owner_user_id IN ({marks}) AND s.user_id <> m.owner_user_id", users).fetchone()[0]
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
                    "(P1-P6; P5N and P5R resume P5's session); timestamps, source references and content hashes are omitted; session-digest dates are "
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
JSONL_ONLY_FIELDS = ("user_texts_sent_last", "assistant_texts_sent_last", "tool_observations", "memory_contexts",
                     "memory_sources", "answer_source", "fact_found_in", "prompt_tokens", "output_tokens", "cost_usd")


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
             f"Stopped: {manifest['stopped'] or 'no'}.", "",
             f"Validation kind: {manifest.get('validation_kind')}. Real-model validated: "
             f"{'yes' if manifest.get('real_model_validated') else 'NO'}.", "", *run_lines, "",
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
            if e.get("digest_enabled") is False:
                lines += ["", "Session digest: switched OFF in this process (negative control)."]
            if e.get("resumed_session_of"):
                lines += ["", f"Resumed the session of {e['resumed_session_of']} in a new process."]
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
    parser.add_argument("--reset-test-users", action="store_true", help="delete test-user-a/-b/-c data before running")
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
                        for u in TEST_USERS}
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
            for user in TEST_USERS:
                MemoryManager(store, config).delete_user(user)
            store.compact()  # deleted test data must not stay in the files (A4)

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "_" + ("offline-fake" if args.fake_model else
                                                                      re.sub(r"[^a-z0-9.-]+", "-", model.lower()))
    run_dir = (args.report_dir or ROOT / "evaluation" / "reports" / "memory_test" / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=False)
    delay = args.delay if args.delay is not None else (0.0 if args.fake_model else 5.0)
    state = new_state(run_id, mode="fake" if args.fake_model else "live",
                      model="offline-fake" if args.fake_model else model, max_requests=args.max_requests,
                      budget_usd=args.budget_usd, delay=delay)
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
                "stopped": state["stopped"], "users": list(TEST_USERS), "database": db.name,
                "validation_kind": results["_all"]["validation_kind"],
                "real_model_validated": results["_all"]["real_model_validated"],
                "offline_note": None if not args.fake_model else
                "Offline scripted model: answers are extracted from the request text only (answer_source recorded); "
                "this validates the memory pipeline and the checks, not a real model.",
                "official_wording": sorted(OFFICIAL_WORDING), "adapted_wording": ADAPTED_WORDING,
                "functional_descriptions": FUNCTIONAL,
                "procedures": {"T3": "user's own 3-step note (user namespace, not an approved procedure)",
                               "T6": "official 6-step LOTO, VPW-SOP-ME-014 section 3.0 (plant namespace), then the "
                                     "note, updated to version 2 in P1 (only version 2 may be recalled)"},
                "live_call_limits": {**live_call_limits(), "price_usd_per_token": dict(zip(
                    ("input", "output"), (0.0, 0.0) if args.fake_model else (prices(model) or (None, None))))},
                "limit_violations": state.get("limit_violations", []),
                "max_reserved_usd": max((c["reserved_usd"] for c in state.get("call_usage", [])), default=0.0),
                "served_models": sorted({c["served_model"] for c in state.get("call_usage", []) if c["served_model"]}),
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
                      "validation_kind": results["_all"]["validation_kind"],
                      "real_model_validated": results["_all"]["real_model_validated"],
                      "results": {k: v["result"] for k, v in results.items() if k != "_all"}}, indent=2))
    if not fingerprint["ok"]:
        print("ERROR: seed fingerprint check failed: " + "; ".join(fingerprint["problems"]), file=sys.stderr)
    return 0 if not leaked and fingerprint["ok"] else 1


def new_state(run_id: str, *, mode: str, model: str, max_requests: int, budget_usd: float,
              delay: float) -> dict[str, Any]:
    """The shared run state (state.json) at the start of a run."""
    return {"run_id": run_id, "mode": mode, "model": model, "users": list(TEST_USERS), "max_requests": max_requests,
            "budget_usd": budget_usd, "delay": delay, "requests": 0, "cost_usd": 0.0, "prompt_tokens": 0,
            "output_tokens": 0, "stopped": None, "sessions": {}, "resumed": {}}


def _safe(text: str) -> str:
    from capstone.guardrails.redaction import redact

    return redact(text)


def summary(manifest: dict[str, Any], results: dict[str, Any]) -> str:
    lines = [f"# Memory test {manifest['run_id']}", "",
             f"Mode: {manifest['mode']}. Model: {manifest['model']}. Requests: {manifest['requests']} "
             f"(cap {manifest['max_requests']}). Cost: ${manifest['cost_usd']:.4f} (budget ${manifest['budget_usd']:.2f}). "
             f"Stopped: {manifest['stopped'] or 'no'}.", "",
             f"Validation kind: {manifest.get('validation_kind', 'unknown')}. Real-model validated: "
             f"{'yes' if manifest.get('real_model_validated') else 'NO'}."
             + (" Offline scripted model: answers are extracted from the request text only (answer source recorded); "
                "this validates the memory pipeline and the checks, not a real model." if manifest.get("mode") == "fake"
                else ""), "",
             "T1 and T3/T6 use the official PlantGuard sentences; T2 uses the official sentence with an explicit date. "
             "The official rubric wording for T4, T5, T7, T8 and T9 is not in the repository; those use the functional "
             "descriptions below. INCONCLUSIVE (live runs only) means only a check that a real model's wording can "
             "confound failed; it is never counted as a pass.", "",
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
