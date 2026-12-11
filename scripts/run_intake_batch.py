"""Run the PlantGuard M1 intake agent over every record in records.jsonl.

Makes real LLM calls (one to 1 + max_repair_attempts per record) with the model in LLM_MODEL or
configs/app.yaml. Results go to evaluation/reports/intake_runs/<run_id>/ (git-ignored).

Examples (from the project root, with the virtual environment active):
    python scripts/run_intake_batch.py --limit 10          # small paid trial
    python scripts/run_intake_batch.py                     # all records, 4 s between calls
    python scripts/run_intake_batch.py --resume <run_id>   # continue; finished records are skipped
    python scripts/run_intake_batch.py --resume <run_id> --retry-failed   # also retry provider errors

Exit codes: 0 completed with no failed records, 3 completed with failed records, 2 stopped early
(limit or provider errors), 130 interrupted, 1 error. Failed records are listed on stderr.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from capstone.agents.intake_agent import IntakeAgent
from capstone.agents.intake_batch import (
    DEFAULT_DELAY_SECONDS,
    DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS,
    RESULTS,
    RUNS_DIR,
    BatchError,
    BatchOptions,
    RunStatus,
    run_batch,
)
from capstone.guardrails.redaction import install_log_redaction
from capstone.settings import ConfigError, get_settings

EXIT_CODES = {
    RunStatus.COMPLETED: 0,
    RunStatus.LIMIT_REACHED: 2,
    RunStatus.STOPPED_ON_PROVIDER_ERRORS: 2,
    RunStatus.INTERRUPTED: 130,
}
EXIT_RECORDS_FAILED = 3
MAX_FAILED_IDS_SHOWN = 10


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the PlantGuard intake agent over records.jsonl.")
    parser.add_argument("--limit", type=int, help="Process at most N pending records in this session.")
    parser.add_argument("--resume", metavar="RUN_ID", help="Continue an existing run; finished records are skipped.")
    parser.add_argument("--retry-failed", action="store_true", help="With --resume, also retry records whose latest result was a provider error.")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS, help="Seconds between LLM calls (default %(default)s).")
    parser.add_argument(
        "--max-consecutive-provider-errors",
        type=int,
        default=DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS,
        help="Stop after this many provider errors in a row (default %(default)s).",
    )
    parser.add_argument("--runs-dir", type=Path, help="Folder for runs (default: evaluation/reports/intake_runs).")
    return parser


def main(argv: list[str] | None = None, *, agent: IntakeAgent | None = None) -> int:
    install_log_redaction()  # Phase 1 fix C-02: once per process, before anything can log
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    if args.retry_failed and not args.resume:
        print("--retry-failed needs --resume RUN_ID", file=sys.stderr)
        return 1
    try:
        agent = agent or IntakeAgent(get_settings())
        options = BatchOptions(
            limit=args.limit,
            delay_seconds=args.delay,
            max_consecutive_provider_errors=args.max_consecutive_provider_errors,
            retry_failed=args.retry_failed,
        )
        runs_dir = args.runs_dir or agent.settings.project_root / RUNS_DIR
        outcome = run_batch(agent, runs_dir=runs_dir, options=options, resume_run_id=args.resume)
    except (BatchError, ConfigError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    summary = outcome.summary
    usage = summary["usage"]
    known = "none" if usage["known_cost_usd"] is None else f"${usage['known_cost_usd']:.6f}"
    print(f"run_id:    {outcome.run_id}")
    print(f"status:    {outcome.status}")
    print(f"this run:  processed {outcome.processed}, skipped {outcome.skipped} already done")
    print(f"overall:   ok {summary['ok']}, failed {summary['failed']}, not processed {summary['not_processed']}")
    print(f"tokens:    prompt {usage['prompt_tokens']}, completion {usage['completion_tokens']}")
    print(f"cost:      {known} known; {usage['results_with_unknown_cost']} result(s) with unknown cost")
    print(f"folder:    {outcome.run_dir}")
    if summary["failed"]:
        ids = summary["failed_record_ids"]
        shown = ", ".join(ids[:MAX_FAILED_IDS_SHOWN])
        more = f" (+{len(ids) - MAX_FAILED_IDS_SHOWN} more)" if len(ids) > MAX_FAILED_IDS_SHOWN else ""
        print(f"FAILED:    {summary['failed']} record(s) failed: {summary['failure_kinds']}", file=sys.stderr)
        print(f"FAILED:    {shown}{more}; details in {outcome.run_dir / RESULTS}", file=sys.stderr)
    code = EXIT_CODES.get(outcome.status, 1)
    if code == 0 and summary["failed"]:
        return EXIT_RECORDS_FAILED
    return code


if __name__ == "__main__":
    sys.exit(main())
