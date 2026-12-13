"""M8.C2: LLM-as-judge over stored PlantGuard answers. Default: PLAN ONLY (no provider call, no cost).

    python scripts/run_llm_judge.py [--per-case evaluation/reports/rag_eval/20261122T061013Z_A2/per_case.jsonl]
                                    [--model gemini/gemini-flash-lite-latest] [--out DIR]
    python scripts/run_llm_judge.py --execute --approval-id ID --max-cost-usd 0.10 [--delay-s 15] ...

Plan mode writes ``judge_plan.json`` / ``judge_plan.md``: the cases that would be judged, the model, the number of
requests, an estimate of tokens and cost (LiteLLM's local price table; no network), the cap and the delay.

Execute mode is a PAID run and exists for an owner-approved run only: it needs ``--execute``, ``--approval-id`` and
``--max-cost-usd``. It makes at most one judged request per case (``complete_structured`` may repair a malformed
reply within the configured repair limit), waits ``--delay-s`` between cases, stops before a case if the cost so far
has reached the cap or a provider error occurred, and never retries a failed run automatically. It writes
``judgements.jsonl``, ``judge_summary.json`` and ``judge_summary.md``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never fetch a price list from the network

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)]

DEFAULT_PER_CASE = PROJECT_ROOT / "evaluation" / "reports" / "rag_eval" / "20261122T061013Z_A2" / "per_case.jsonl"
DEFAULT_GOLDEN = PROJECT_ROOT / "data" / "plantguard" / "eval" / "golden_set.json"
DEFAULT_CHUNKS = PROJECT_ROOT / "data" / "processed" / "plantguard" / "chunks.jsonl"
DEFAULT_OUT = PROJECT_ROOT / "evaluation" / "reports" / "llm_judge"
DEFAULT_MODEL = "gemini/gemini-flash-lite-latest"
OUTPUT_TOKENS_PER_CASE = 250


def load_cases(per_case: Path, golden: Path, chunks: Path) -> list[Any]:
    from evaluation.llm_judge import build_cases

    rows = [json.loads(line) for line in per_case.read_text(encoding="utf-8").splitlines() if line.strip()]
    text_rows = golden.read_text(encoding="utf-8")
    golden_rows = ([json.loads(line) for line in text_rows.splitlines() if line.strip()]
                   if golden.suffix == ".jsonl" else json.loads(text_rows))  # the dev set is JSON lines
    text = {}
    for line in chunks.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            text[record["chunk_id"]] = record["text"]
    return build_cases(rows, golden_rows, text)


def price(model: str) -> tuple[float | None, float | None]:
    """USD per input and output token from LiteLLM's bundled (local) price table; None when not listed."""
    try:
        import litellm

        entry = litellm.model_cost.get(model) or litellm.model_cost.get(model.split("/", 1)[-1]) or {}
    except Exception:
        return None, None
    return entry.get("input_cost_per_token"), entry.get("output_cost_per_token")


def select(cases: list[Any], wanted: str | None) -> list[Any]:
    """Only the listed case IDs (comma-separated), in the source order; every listed ID must exist. Used to send
    the cases of an approved run that were never sent (for example after a provider outage stopped it); a case
    that was sent and failed is not re-sent by this, it is simply not listed."""
    if not wanted:
        return cases
    ids = [part.strip() for part in wanted.split(",") if part.strip()]
    unknown = sorted(set(ids) - {c.case_id for c in cases})
    if unknown or len(set(ids)) != len(ids):
        raise SystemExit(f"--cases: unknown or repeated case IDs: {unknown or ids}")
    return [c for c in cases if c.case_id in set(ids)]


def combine(parts: list[Path], out: Path, planned: list[str]) -> dict[str, Any]:
    """Offline: one summary over the judgements of several parts of one run (no provider call). Cases of the plan
    that no part holds are listed as not run. A case may appear again in a later part only if every earlier attempt
    at it failed (for example a provider 503 that was not retried): the later judgement counts, and each earlier
    failure stays listed under ``superseded_failures`` with its part and errors (its cost still counts). A case
    judged successfully twice, a failure after a success, or the same part given twice is refused."""
    from evaluation.llm_judge import Judgement, JudgeVerdict, summarise

    if len({p.resolve() for p in parts}) != len(parts):
        raise SystemExit("--combine: the same part is given more than once")
    judgements: dict[str, Any] = {}
    superseded: list[dict[str, Any]] = []
    spent, sources = 0.0, []
    for part in parts:
        summary = json.loads((part / "judge_summary.json").read_text(encoding="utf-8"))
        spent += summary.get("spent_usd") or 0.0
        sources.append({"part": relative(part), "spent_usd": summary.get("spent_usd"),
                        "stopped": summary.get("stopped"), "approval_id": summary.get("approval_id")})
        for line in (part / "judgements.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                verdict = JudgeVerdict.model_validate(row["verdict"]) if row["verdict"] is not None else None
                judgement = Judgement(row["case_id"], row["ok"], verdict, tuple(row["errors"]), row["attempts"],
                                      row["model"], row["cost_usd"], row["prompt_tokens"], row["completion_tokens"])
                earlier = judgements.get(judgement.case_id)
                if earlier is not None:
                    if earlier[0].ok:
                        raise SystemExit(f"--combine: {judgement.case_id} was already judged in {earlier[1]}")
                    superseded.append({"case_id": earlier[0].case_id, "part": earlier[1],
                                       "errors": list(earlier[0].errors), "superseded_by": relative(part)})
                judgements[judgement.case_id] = (judgement, relative(part))
    final = [j for j, _ in judgements.values()]
    report = summarise(final).as_json()
    report.update({"parts": sources, "spent_usd": round(spent, 6),
                   "failed_cases": [j.case_id for j in final if not j.ok],
                   "superseded_failures": superseded,
                   "not_run": [c for c in planned if c not in judgements]})
    out.mkdir(parents=True, exist_ok=True)
    (out / "judge_summary_combined.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (out / "judge_summary_combined.md").write_text(
        "# LLM-judge summary over all parts\n\n" + "\n".join(f"- {k}: {v}" for k, v in report.items()) + "\n",
        encoding="utf-8")
    return report


def relative(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return path.name


def plan(args: argparse.Namespace) -> dict[str, Any]:
    from evaluation.llm_judge import JUDGE_VERSION, estimate_tokens, judge_messages

    cases = load_cases(args.per_case, args.golden, args.chunks)
    prompt_tokens = estimate_tokens(cases)
    output_tokens = OUTPUT_TOKENS_PER_CASE * len(cases)
    cost_in, cost_out = price(args.model)
    estimate = (round(prompt_tokens * cost_in + output_tokens * cost_out, 4)
                if cost_in is not None and cost_out is not None else None)
    return {
        "judge_version": JUDGE_VERSION, "mode": "plan", "provider_calls_made": 0, "model": args.model,
        "source": relative(args.per_case), "cases": len(cases), "requests_minimum": len(cases),
        "requests_maximum_with_repairs": None,  # depends on configs/app.yaml max_repair_attempts at execution time
        "estimated_prompt_tokens": prompt_tokens, "estimated_output_tokens": output_tokens,
        "estimated_cost_usd": estimate, "price_source": "LiteLLM bundled price table (local)" if estimate is not None
        else "model not in the local price table: no estimate", "proposed_cap_usd": args.max_cost_usd,
        "delay_s": args.delay_s, "case_ids": [c.case_id for c in cases],
        "cases_with_missing_excerpts": {c.case_id: list(c.missing_excerpts) for c in cases if c.missing_excerpts},
        "status_counts": {s: sum(1 for c in cases if c.status == s) for s in sorted({c.status for c in cases})},
        "expected_outputs": ["judgements.jsonl", "judge_summary.json", "judge_summary.md"],
        "first_request_preview_chars": len(json.dumps(judge_messages(cases[0]))) if cases else 0,
    }


def render_plan(report: dict[str, Any]) -> str:
    rows = "\n".join(f"| {k} | {v} |" for k, v in report.items() if k not in ("case_ids", "cases_with_missing_excerpts"))
    return (f"# LLM-judge run plan (no provider call made)\n\nThis is a PLAN. Executing it is a paid run that needs the "
            f"owner's approval.\n\n| Item | Value |\n|---|---|\n{rows}\n\nCases: {', '.join(report['case_ids'])}\n")


def judge_call(settings: Any) -> Any:
    """The model call injected into ``evaluation.llm_judge.judge_case``: ``complete_structured`` with this run's
    settings. It lives here, not in ``evaluation/``, which must not import the LLM client (evaluator isolation)."""
    from capstone.llm import client as llm_client

    def call(messages: Any, response_model: Any) -> Any:
        return llm_client.complete_structured(messages, response_model, settings=settings)

    return call


def recording(call: Any, log: list[dict[str, Any]]) -> Any:
    """Wrap the model call so that every request and its validated response are kept as evidence: the judge's
    messages, the exact messages of the first attempt as the client sends them, the parsed verdict (or None), errors, attempts, the served model and the usage reported by the
    client. Nothing is retried here; the wrapped call's result is returned unchanged."""

    from capstone.llm import client as llm_client

    def wrapped(messages: Any, response_model: Any) -> Any:
        result = call(messages, response_model)
        value = getattr(result, "value", None)
        usage = getattr(result, "usage", None)
        # complete_structured puts its schema instruction first; a repair attempt (attempts > 1) adds messages
        wire = [llm_client._schema_instruction(response_model), *(dict(m) for m in messages)]
        log.append({"messages": messages, "wire_messages_first_attempt": wire,
                    "response": value.model_dump() if hasattr(value, "model_dump") else None,
                    "ok": getattr(result, "ok", None), "errors": list(getattr(result, "errors", ()) or ()),
                    "attempts": getattr(result, "attempts", None), "model": getattr(result, "model", None),
                    "usage": usage.model_dump() if hasattr(usage, "model_dump") else
                    (dict(usage) if isinstance(usage, dict) else None)})
        return result

    return wrapped


def execute(args: argparse.Namespace) -> int:
    from capstone.settings import load_settings
    from evaluation.llm_judge import judge_case, summarise

    cases = select(load_cases(args.per_case, args.golden, args.chunks), args.cases)
    settings = load_settings(environ={**os.environ, "LLM_MODEL": args.model})
    exchanges: list[dict[str, Any]] = []
    call = recording(judge_call(settings), exchanges)
    args.out.mkdir(parents=True, exist_ok=True)
    judgements, spent, stop_reason = [], 0.0, None
    for index, case in enumerate(cases):
        if spent >= args.max_cost_usd:
            stop_reason = f"cost cap reached before {case.case_id}"
            break
        if index:
            time.sleep(args.delay_s)
        before = len(exchanges)
        judgement = judge_case(case, call=call)
        for exchange in exchanges[before:]:
            exchange["case_id"] = case.case_id
        judgements.append(judgement)
        spent += judgement.cost_usd or 0.0
        print(f"{case.case_id}: ok={judgement.ok} cost={judgement.cost_usd}", flush=True)
        if not judgement.ok and any("provider error" in e or e.startswith("call raised") for e in judgement.errors):
            stop_reason = f"provider error at {case.case_id}; not retried"
            break
    summary = summarise(judgements).as_json()
    summary.update({"model": args.model, "approval_id": args.approval_id, "cap_usd": args.max_cost_usd,
                    "spent_usd": round(spent, 6), "stopped": stop_reason, "source": relative(args.per_case)})
    (args.out / "exchanges.jsonl").write_text("".join(json.dumps(e, default=str) + "\n" for e in exchanges),
                                              encoding="utf-8")
    (args.out / "judgements.jsonl").write_text("".join(json.dumps(j.as_json()) + "\n" for j in judgements),
                                               encoding="utf-8")
    (args.out / "judge_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (args.out / "judge_summary.md").write_text(
        "# LLM-judge summary\n\n" + "\n".join(f"- {k}: {v}" for k, v in summary.items()) + "\n", encoding="utf-8")
    return 0 if stop_reason is None else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--per-case", type=Path, default=DEFAULT_PER_CASE)
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--chunks", type=Path, default=DEFAULT_CHUNKS)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--max-cost-usd", type=float, default=0.10)
    parser.add_argument("--delay-s", type=float, default=15.0)
    parser.add_argument("--execute", action="store_true", help="PAID: call the provider (owner approval required)")
    parser.add_argument("--approval-id", help="reference of the owner's written approval (required with --execute)")
    parser.add_argument("--cases", help="execute only these case IDs (comma-separated), e.g. those never sent")
    parser.add_argument("--combine", type=Path, nargs="+", metavar="PART",
                        help="offline: one summary over the judgements.jsonl of these part folders, into --out")
    args = parser.parse_args(argv)
    if args.combine:
        planned = [c.case_id for c in load_cases(args.per_case, args.golden, args.chunks)]
        report = combine(args.combine, args.out, planned)
        print(json.dumps({k: report[k] for k in ("cases", "judged", "failed", "spent_usd", "not_run")}))
        return 0
    if args.max_cost_usd <= 0 or args.delay_s < 0:
        parser.error("--max-cost-usd must be positive and --delay-s not negative")
    if args.execute:
        if not args.approval_id:
            parser.error("--execute is a paid run: --approval-id is required")
        return execute(args)
    report = plan(args)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "judge_plan.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (args.out / "judge_plan.md").write_text(render_plan(report), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("cases", "model", "estimated_cost_usd", "proposed_cap_usd")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
