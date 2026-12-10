"""M2.C1: run the pump-alarm scenario through the maintenance agent and save a transcript.

By default the model is scripted (no key, no network): the transcript shows the bounded ReAct
loop, validation, confirmation and the real tools on the seeded data, and says so in its first
line. With --live the configured provider (LLM_MODEL in configs/app.yaml or .env) chooses the
tools itself; that is the evidence of model tool selection and costs a few cents.

Preconditions: runtime/mock_api/ seeded (python scripts/seed_runtime.py); --live also needs the
provider's API key in .env. Human-review requests go to a temporary file, never runtime/outputs/.

Examples (from the project root, with the virtual environment active):
    python scripts/demo_agent.py                      # scripted model, transcript in evaluation/reports/agent_demo/<timestamp>_scripted/
    python scripts/demo_agent.py --live               # real provider decisions (approval: a few paid calls)
    python scripts/demo_agent.py --out-dir DIR        # write the transcript somewhere else

Exit codes: 0 every step as expected, 2 the scenario ran but a step deviated (transcript still
written), 3 a precondition is missing (seed, key), 1 error.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from capstone.agents.agent_demo import REPORTS_DIR, TRANSCRIPT_JSON, TRANSCRIPT_MD, DemoError, run_demo
from capstone.guardrails.redaction import install_log_redaction
from capstone.settings import ConfigError, api_key_status, get_settings
from capstone.tools import repository as repo

EXIT_DEVIATED = 2
EXIT_PRECONDITION = 3
KEY_FOR_PROVIDER = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Record one conversation with the PlantGuard maintenance agent.")
    parser.add_argument("--live", action="store_true", help="Let the configured provider choose the tools (paid calls).")
    parser.add_argument("--out-dir", type=Path, help="Folder for the transcript (default: evaluation/reports/agent_demo/<timestamp>_<mode>).")
    parser.add_argument("--review-store", type=Path, help="Human-review store to append to (default: a temporary file).")
    return parser


def missing_key(model: str, status: dict[str, str]) -> str | None:
    """The key variable the model's provider needs, when it is EMPTY (values are never read here)."""
    name = KEY_FOR_PROVIDER.get(model.split("/", 1)[0].lower())
    return name if name and status.get(name) != "SET" else None


def main(argv: list[str] | None = None, *, run_fn=run_demo, settings_fn=get_settings, key_status_fn=api_key_status) -> int:
    install_log_redaction()  # once per process, before anything can log
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    mode = "live" if args.live else "scripted"
    try:
        settings = settings_fn()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if not (repo.runtime_dir_for(settings) / repo.SEED_MANIFEST).is_file():
        print("error: runtime/mock_api/ is not seeded; run `python scripts/seed_runtime.py` first (it copies the 14 "
              "tables from data/plantguard/mock_api/)", file=sys.stderr)
        return EXIT_PRECONDITION
    if mode == "live":
        name = missing_key(settings.llm.model, key_status_fn())
        if name:
            print(f"error: {name} not set (in .env or the environment); nothing was sent", file=sys.stderr)
            return EXIT_PRECONDITION
    out_dir = args.out_dir or settings.project_root / REPORTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}_{mode}"
    try:
        outcome = run_fn(settings, out_dir=out_dir, mode=mode, review_store=args.review_store)
    except DemoError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    totals = outcome.transcript["totals"]
    served = ", ".join(outcome.transcript["model"]["served"]) or "not reported"
    print(f"outcome:   {outcome.outcome} ({mode} model; configured {outcome.transcript['model']['configured']}; served {served})")
    for step in outcome.transcript["steps"]:
        executed = ", ".join(f"{r['tool']} {'ok' if r['ok'] else 'FAILED'}" for r in step["tool_results"]) or "none"
        flag = "" if step["as_expected"] else f"  <-- {step['deviation']}"
        print(f"step {step['index']}:    {step['reply']['kind']:<13} executed {executed}; pending {step['pending_confirmation'] or '-'}{flag}")
    cost = totals["cost_usd"]
    print(f"model:     {totals['model_calls']} call(s), {totals['prompt_tokens']}/{totals['completion_tokens']} tokens, "
          f"{totals['latency_seconds']} s, cost {'unknown' if cost is None else f'${cost:.6f}'}")
    print(f"files:     {outcome.out_dir / TRANSCRIPT_MD} and {TRANSCRIPT_JSON}")
    return 0 if outcome.outcome == "PASSED" else EXIT_DEVIATED


if __name__ == "__main__":
    sys.exit(main())
