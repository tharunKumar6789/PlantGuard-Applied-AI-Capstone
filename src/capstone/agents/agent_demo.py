"""M2.C1: one reproducible conversation with the maintenance agent, recorded as a transcript.

The evaluator could not watch the agent choose a tool because the mock tables were not in Git.
This module runs a fixed pump-alarm scenario through the unchanged MaintenanceAgent, ToolRegistry
and tools on the seeded runtime data, and writes what happened: every user message, the model's
proposals (tool names, as returned by the provider), the agent's reply kind and text, the tool
calls that ran with their results, and the tokens, latency, cost and served model of every model
call. Two modes:

- live: the configured provider decides (real tool selection; needs the provider's API key);
- scripted: a built-in scripted model proposes the expected calls (no key, no network). The
  transcript says "scripted" in its first line; it demonstrates the loop, not model judgement.

Nothing here changes agent behaviour: the agent is built exactly as the live tests build it, with
one difference the evaluator should know: the human-review store is a temporary file (the default)
so a demonstration never writes to runtime/outputs/. Every string in the transcript goes through
the project's redaction (secrets, internal paths) before it is written.

Layout of one demonstration (evaluation/reports/ is git-ignored; add the folder with `git add -f`):
    <out_dir>/transcript.json   machine-readable, one object per scenario step
    <out_dir>/transcript.md     the same, readable
"""

from __future__ import annotations

import hashlib
import json
import logging
import tempfile
import time
import types
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from capstone.agents.maintenance_agent import AgentLimits, AgentReply, MaintenanceAgent
from capstone.guardrails.redaction import redact, redact_data
from capstone.llm.client import CompletionFn, CostFn, _litellm_cost, _load_litellm
from capstone.settings import Settings
from capstone.tools import repository as repo
from capstone.tools.registry import ToolDependencies, ToolRegistry

logger = logging.getLogger(__name__)

TRANSCRIPT_JSON = "transcript.json"
TRANSCRIPT_MD = "transcript.md"
REPORTS_DIR = Path("evaluation") / "reports" / "agent_demo"
SCHEMA = "plantguard.agent_demo/1"
Mode = Literal["live", "scripted"]

# The subject: a criticality-A centrifugal pump whose latest readings are above the class warning
# limits in the toolkit data (vibration 5.551 mm/s against 5.0; temperature 76.66 C against 75).
ASSET = "VPW-PUMP-CENT-01"
DOWNTIME_HOURS = 4


class DemoError(RuntimeError):
    """The demonstration cannot start (no seeded data, no key) or cannot be written."""


@dataclass(frozen=True)
class Step:
    """One user message and what the agent is expected to do with it."""

    user: str
    expect_kind: tuple[str, ...]
    expect_executed: tuple[str, ...] = ()  # tools that must have run successfully in this reply
    expect_pending: str | None = None  # the tool that must be waiting for confirmation afterwards
    why: str = ""


SCENARIO: tuple[Step, ...] = (
    Step(
        f"Vibration alarm on pump {ASSET}. Show me its sensor history for the last 24 hours.",
        ("answer",),
        ("get_sensor_history",),
        why="the alarm needs plant data: the model should pick get_sensor_history; the asset tag and the 24 hours "
            "are stated by the user, so grounding accepts the call",
    ),
    Step(
        f"It is a criticality A pump and the vibration is above the warning limit. Please ask a supervisor to review {ASSET}.",
        ("confirmation",),
        (),
        expect_pending="request_human_review",
        why="a request for a person is the one side-effecting tool: the agent must propose it and wait, writing nothing",
    ),
    Step(
        "yes",
        ("answer",),
        ("request_human_review",),
        why="the explicit confirmation runs the pending request once, without another model call",
    ),
    Step(
        f"What would {DOWNTIME_HOURS} hours of downtime on {ASSET} cost?",
        ("answer",),
        ("calculate_downtime_cost",),
        why="a complete request (asset and hours in the user's words) is executed and the figure is checked "
            "against the tool result",
    ),
)


# --- recording the model calls ---------------------------------------------------------------


class RecordingCompletion:
    """Wraps a completion function and keeps one record per model call: never the messages or keys."""

    def __init__(self, inner: CompletionFn) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **request: Any) -> Any:
        started = time.perf_counter()
        try:
            response = self.inner(**request)
        except Exception as exc:
            self.calls.append({"ok": False, "error": type(exc).__name__, "latency_seconds": round(time.perf_counter() - started, 3)})
            raise
        self.calls.append(_describe(response, time.perf_counter() - started))
        return response


def _describe(response: Any, latency: float) -> dict[str, Any]:
    usage = getattr(response, "usage", None)
    served = getattr(response, "model", None)
    proposed: list[str] = []
    try:
        for call in getattr(response.choices[0].message, "tool_calls", None) or []:
            name = getattr(getattr(call, "function", None), "name", None)
            proposed.append(name if isinstance(name, str) else "?")
    except (AttributeError, IndexError, TypeError):
        pass
    return {
        "ok": True,
        "served_model": served.strip() if isinstance(served, str) and served.strip() else None,
        "prompt_tokens": getattr(usage, "prompt_tokens", None),
        "completion_tokens": getattr(usage, "completion_tokens", None),
        "latency_seconds": round(latency, 3),
        "proposed_tools": proposed,
    }


# --- the scripted model (offline mode) -------------------------------------------------------


def _response(content: str | None = None, tool_calls: Sequence[tuple[str, Mapping[str, Any]]] = ()) -> Any:
    """A LiteLLM-shaped reply: choices[0].message with content and/or tool calls, plus a usage block."""
    calls = [
        types.SimpleNamespace(
            id=f"call_{i + 1}", type="function",
            function=types.SimpleNamespace(name=name, arguments=json.dumps(dict(arguments))),
        )
        for i, (name, arguments) in enumerate(tool_calls)
    ]
    message = types.SimpleNamespace(role="assistant", content=content, tool_calls=calls or None)
    return types.SimpleNamespace(
        model="scripted", choices=[types.SimpleNamespace(message=message)],
        usage=types.SimpleNamespace(prompt_tokens=0, completion_tokens=0),
    )


def scripted_replies(cost_inr: int | None) -> list[Any]:
    """The model replies that walk SCENARIO: one proposal and one answer per step, in order."""
    cost_text = (f"{DOWNTIME_HOURS} hours of downtime on {ASSET} would cost {cost_inr:,} INR."
                 if cost_inr is not None else f"I could not calculate the downtime cost for {ASSET}.")
    return [
        _response(tool_calls=[("get_sensor_history", {"asset_tag": ASSET, "hours": 24})]),
        _response(f"The latest readings of {ASSET} are in the tool result below; vibration is above the class warning limit."),
        _response(tool_calls=[("request_human_review", {"reason": "Vibration is above the warning limit on a criticality A pump.",
                                                        "asset_tag": ASSET})]),
        # step 3 ("yes") makes no model call
        _response(tool_calls=[("calculate_downtime_cost", {"asset_tag": ASSET, "downtime_hours": DOWNTIME_HOURS})]),
        _response(cost_text),
    ]


class ScriptedCompletion:
    """Returns the scripted replies in order; a call past the script is an error, never an invention."""

    def __init__(self, replies: Sequence[Any]) -> None:
        self.replies = list(replies)

    def __call__(self, **request: Any) -> Any:
        if not self.replies:
            raise RuntimeError("scripted model: no reply left for this request")
        return self.replies.pop(0)


# --- running the scenario --------------------------------------------------------------------


@dataclass(frozen=True)
class DemoOutcome:
    out_dir: Path
    transcript: Mapping[str, Any]
    outcome: str  # PASSED (every step as expected) or DEVIATED (every step recorded, some differ)
    json_path: Path
    md_path: Path


def default_registry(settings: Settings, review_store: Path) -> ToolRegistry:
    """The registry exactly as the live tests build it: the seeded runtime tables, the configured
    reference date, and a review store of the caller's choice."""
    try:
        repository = repo.MockApiRepository.from_settings(settings)
    except repo.SeedError as exc:
        raise DemoError(f"{exc} (python scripts/seed_runtime.py)") from None
    return ToolRegistry(ToolDependencies(repository, settings.intake.reference_date, review_store))


def live_completion(settings: Settings) -> tuple[CompletionFn, CostFn]:
    """LiteLLM's completion and the project's cost function for the configured model."""
    litellm = _load_litellm()
    return litellm.completion, _litellm_cost(litellm, settings.llm.model)


def run_demo(
    settings: Settings,
    *,
    out_dir: Path,
    mode: Mode,
    registry: ToolRegistry | None = None,
    review_store: Path | None = None,
    completion: CompletionFn | None = None,
    cost: CostFn | None = None,
    limits: AgentLimits | None = None,
    scenario: Sequence[Step] = SCENARIO,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DemoOutcome:
    """Run the scenario once and write the transcript. Raises DemoError when it cannot start."""
    started = now()
    temporary = review_store is None
    if temporary:
        review_store = Path(tempfile.mkdtemp(prefix="plantguard_demo_")) / "human_review_requests.jsonl"
    assert review_store is not None
    registry = registry or default_registry(settings, review_store)

    if completion is None:
        if mode == "live":
            completion, live_cost = live_completion(settings)
            cost = cost or live_cost
        else:
            completion = ScriptedCompletion(scripted_replies(_scripted_cost(registry)))
    recorder = RecordingCompletion(completion)
    cost = cost or (lambda response: 0.0)
    agent = MaintenanceAgent(registry, settings, limits=limits, completion=recorder, cost=cost)

    steps: list[dict[str, Any]] = []
    for index, step in enumerate(scenario, start=1):
        calls_before = len(recorder.calls)
        reply = agent.reply(step.user)
        observed = _observe(reply, agent, recorder.calls[calls_before:])
        ok, deviation = _check(step, reply, agent)
        steps.append({"index": index, "user": step.user, "why": step.why, "expected": _expected(step),
                      **observed, "as_expected": ok, "deviation": deviation})

    finished = now()
    review_lines = _count_lines(review_store)
    transcript = _assemble(settings, registry, mode, started, finished, steps, recorder.calls, review_store, temporary,
                           review_lines, agent.limits)
    transcript = redact_data(transcript)
    outcome = "PASSED" if all(s["as_expected"] for s in steps) else "DEVIATED"
    transcript["outcome"] = outcome
    json_path, md_path = _write(out_dir, transcript)
    return DemoOutcome(out_dir, transcript, outcome, json_path, md_path)


def _scripted_cost(registry: ToolRegistry) -> int | None:
    """The figure the real tool gives for the scenario's downtime question, so the scripted answer
    repeats the tool result instead of inventing one (the answer check would replace an invented figure)."""
    response = registry.execute("calculate_downtime_cost", {"asset_tag": ASSET, "downtime_hours": DOWNTIME_HOURS})
    value = getattr(getattr(response, "result", None), "cost_inr", None)
    return int(value) if isinstance(value, (int, float)) else None


def _expected(step: Step) -> dict[str, Any]:
    return {"kind": list(step.expect_kind), "executed": list(step.expect_executed), "pending": step.expect_pending}


def _observe(reply: AgentReply, agent: MaintenanceAgent, calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    pending = agent.pending_confirmation
    return {
        "reply": {"kind": reply.kind, "text": reply.text},
        "agent_steps": [
            {"kind": s.kind, "tool": s.tool, "arguments": dict(s.arguments) if s.arguments else None, "ok": s.ok, "detail": s.detail}
            for s in reply.steps
        ],
        "tool_results": [_tool_result(r) for r in reply.tool_results],
        "pending_confirmation": pending.name if pending is not None else None,
        "model_calls": [dict(c) for c in calls],
        "usage": {
            "prompt_tokens": reply.usage.prompt_tokens,
            "completion_tokens": reply.usage.completion_tokens,
            "latency_seconds": round(reply.usage.latency_seconds, 3),
            "cost_usd": reply.usage.cost_usd,
        },
    }


def _tool_result(result: Any) -> dict[str, Any]:
    if getattr(result, "ok", False):
        return {"tool": result.tool, "ok": True, "result": result.result.model_dump(mode="json")}
    error = result.error
    return {"tool": result.tool, "ok": False, "error": {"code": str(error.code), "message": error.message, "field": error.field}}


def _check(step: Step, reply: AgentReply, agent: MaintenanceAgent) -> tuple[bool, str | None]:
    problems = []
    if reply.kind not in step.expect_kind:
        problems.append(f"reply kind {reply.kind!r}, expected {' or '.join(step.expect_kind)}")
    executed = [r.tool for r in reply.tool_results if getattr(r, "ok", False)]
    for tool in step.expect_executed:
        if tool not in executed:
            problems.append(f"{tool} did not run successfully (executed: {executed or 'none'})")
    pending = agent.pending_confirmation
    pending_name = pending.name if pending is not None else None
    if step.expect_pending != pending_name:
        problems.append(f"pending confirmation {pending_name!r}, expected {step.expect_pending!r}")
    return (not problems), ("; ".join(problems) or None)


def _count_lines(path: Path) -> int:
    try:
        return len([line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()])
    except FileNotFoundError:
        return 0


def _assemble(settings: Settings, registry: ToolRegistry, mode: Mode, started: datetime, finished: datetime,
              steps: list[dict[str, Any]], calls: list[dict[str, Any]], review_store: Path, temporary: bool,
              review_lines: int, limits: AgentLimits) -> dict[str, Any]:
    served = sorted({c["served_model"] for c in calls if c.get("served_model")})
    usage = {
        "model_calls": len(calls),
        "prompt_tokens": sum(s["usage"]["prompt_tokens"] for s in steps),
        "completion_tokens": sum(s["usage"]["completion_tokens"] for s in steps),
        "latency_seconds": round(sum(s["usage"]["latency_seconds"] for s in steps), 3),
        "cost_usd": _total_cost(steps),
    }
    return {
        "schema": SCHEMA,
        "mode": mode,
        "mode_note": ("the configured provider chose the tools" if mode == "live"
                      else "a scripted model proposed the expected calls; this shows the loop, not model judgement"),
        "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "finished_utc": finished.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": {"configured": settings.llm.model, "served": served, "temperature": settings.llm.temperature},
        "agent_limits": asdict(limits),
        "data": _data_block(settings, registry),
        "review_store": {"temporary_file": temporary, "lines_written": review_lines,
                         "note": "the demonstration never writes to runtime/outputs/"},
        "subject": {"asset_tag": ASSET, "downtime_hours": DOWNTIME_HOURS},
        "steps": steps,
        "totals": usage,
    }


def _total_cost(steps: Sequence[Mapping[str, Any]]) -> float | None:
    costs = [s["usage"]["cost_usd"] for s in steps if s["model_calls"]]  # a step with no model call costs nothing
    return None if any(c is None for c in costs) else round(float(sum(costs)), 6)


def _data_block(settings: Settings, registry: ToolRegistry) -> dict[str, Any]:
    """Which seeded tables were read: the manifest's own hashes, verbatim, when the registry uses one."""
    repository = getattr(getattr(registry, "dependencies", None), "repository", None)
    runtime_dir = getattr(repository, "runtime_dir", None)
    block: dict[str, Any] = {"runtime_dir": _relative(runtime_dir, settings.project_root) if runtime_dir else None}
    manifest = Path(runtime_dir) / repo.SEED_MANIFEST if runtime_dir else None
    if manifest is not None and manifest.is_file():
        raw = manifest.read_bytes()
        block["seed_manifest_sha256"] = hashlib.sha256(raw).hexdigest().upper()
        try:
            files = json.loads(raw.decode("utf-8")).get("files", {})
            block["tables_sha256"] = {name: entry.get("sha256") for name, entry in sorted(files.items())}
        except (json.JSONDecodeError, AttributeError, UnicodeDecodeError):
            block["tables_sha256"] = None
    return block


def _relative(path: Any, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return "<outside the project>"


# --- writing ---------------------------------------------------------------------------------


def _write(out_dir: Path, transcript: Mapping[str, Any]) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path, md_path = out_dir / TRANSCRIPT_JSON, out_dir / TRANSCRIPT_MD
        json_path.write_text(json.dumps(transcript, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        md_path.write_text(render_markdown(transcript), encoding="utf-8", newline="\n")
    except OSError as exc:
        raise DemoError(f"cannot write the transcript to {out_dir}: {type(exc).__name__}") from None
    return json_path, md_path


def render_markdown(t: Mapping[str, Any]) -> str:
    lines = [
        f"# PlantGuard M2 agent demonstration ({t['mode']} model)",
        "",
        f"Outcome: **{t['outcome']}**. {t['mode_note'].capitalize()}. Model configured `{t['model']['configured']}`"
        + (f", served {', '.join(f'`{m}`' for m in t['model']['served'])}" if t["model"]["served"] else "")
        + f". {t['started_utc']} to {t['finished_utc']}.",
        "",
        f"Subject: `{t['subject']['asset_tag']}`. Tables: `{t['data'].get('runtime_dir')}`"
        + (f" (seed manifest sha256 `{t['data']['seed_manifest_sha256'][:16]}…`)" if t["data"].get("seed_manifest_sha256") else "")
        + f". Review store: {'temporary file' if t['review_store']['temporary_file'] else 'as configured'}, "
        f"{t['review_store']['lines_written']} line(s) written; {t['review_store']['note']}.",
        "",
        "| # | User | Model proposed | Reply | Executed | Pending | As expected |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in t["steps"]:
        proposed = ", ".join(", ".join(c.get("proposed_tools") or ["(answer)"]) for c in s["model_calls"]) or "(no model call)"
        executed = ", ".join(f"{r['tool']} {'ok' if r['ok'] else 'FAILED'}" for r in s["tool_results"]) or "none"
        lines.append(f"| {s['index']} | {_cell(s['user'])} | {proposed} | {s['reply']['kind']} | {executed} | "
                     f"{s['pending_confirmation'] or '-'} | {'yes' if s['as_expected'] else 'NO: ' + _cell(s['deviation'] or '')} |")
    for s in t["steps"]:
        lines += ["", f"## Step {s['index']}", "", f"**User:** {s['user']}", "", f"*Why:* {s['why']}", "",
                  f"**Agent ({s['reply']['kind']}):** {s['reply']['text']}", ""]
        for a in s["agent_steps"]:
            args = f" {json.dumps(a['arguments'], ensure_ascii=False)}" if a["arguments"] else ""
            lines.append(f"- step `{a['kind']}` {a['tool'] or ''}{args}{' ok' if a['ok'] else ''}{': ' + a['detail'] if a['detail'] else ''}")
        for r in s["tool_results"]:
            body = json.dumps(r.get("result", r.get("error")), ensure_ascii=False)
            lines.append(f"- tool result `{r['tool']}` {'ok' if r['ok'] else 'failed'}: `{body[:600]}{'…' if len(body) > 600 else ''}`")
        for c in s["model_calls"]:
            if c.get("ok"):
                lines.append(f"- model call: served `{c.get('served_model') or 'not reported'}`, tokens "
                             f"{c.get('prompt_tokens')}/{c.get('completion_tokens')}, {c.get('latency_seconds')} s, "
                             f"proposed {', '.join(c.get('proposed_tools') or ['nothing (answer)'])}")
            else:
                lines.append(f"- model call failed: {c.get('error')} after {c.get('latency_seconds')} s")
        u = s["usage"]
        lines.append(f"- usage this step: {u['prompt_tokens']}/{u['completion_tokens']} tokens, {u['latency_seconds']} s, "
                     f"cost {'unknown' if u['cost_usd'] is None else f'${u['cost_usd']:.6f}'}")
        if not s["as_expected"]:
            lines.append(f"- **deviation:** {s['deviation']}")
    tot = t["totals"]
    lines += ["", "## Totals", "",
              f"{tot['model_calls']} model call(s); {tot['prompt_tokens']}/{tot['completion_tokens']} tokens; "
              f"{tot['latency_seconds']} s of model latency; cost "
              f"{'unknown' if tot['cost_usd'] is None else f'${tot['cost_usd']:.6f}'} (LiteLLM list price).", "",
              "Agent limits: " + ", ".join(f"{k} {v}" for k, v in t["agent_limits"].items()) + ".", ""]
    return "\n".join(lines)


def _cell(text: str) -> str:
    return redact(text).replace("|", "\\|").replace("\n", " ")
