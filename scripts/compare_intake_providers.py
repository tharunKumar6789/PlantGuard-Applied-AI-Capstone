"""M1.A2: run the same intake records through two providers and write a side-by-side comparison.

Makes real LLM calls: `count` records per model (one to 1 + max_repair_attempts calls each), paced
with a delay to stay inside free-tier rate limits. Output goes to
evaluation/reports/intake_runs/provider_comparison_<timestamp>/ (git-ignored; add it with
`git add -f` to commit the evidence).

Examples (from the project root, with the virtual environment active and both keys in .env):
    python scripts/compare_intake_providers.py                       # 20 records, Gemini flash-lite vs Groq gpt-oss-20b
    python scripts/compare_intake_providers.py --count 5 --delay 15  # small trial
    python scripts/compare_intake_providers.py --models gemini/gemini-flash-latest groq/openai/gpt-oss-120b

Exit codes: 0 every record ok on every model, 3 some records failed, 1 error (missing key, data, config).
"""

from __future__ import annotations

import argparse
import importlib.metadata
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from capstone.agents.intake_batch import DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS, RUNS_DIR, BatchError
from capstone.agents.intake_compare import (
    COMPARISON_JSON,
    COMPARISON_MD,
    DEFAULT_COUNT,
    DEFAULT_DELAY_SECONDS,
    DEFAULT_MODELS,
    DEFAULT_RETRY_PASSES,
    DEFAULT_RETRY_WAIT_SECONDS,
    CompareError,
    CompareOptions,
    compare,
    rebuild,
)
from capstone.guardrails.redaction import install_log_redaction
from capstone.settings import ConfigError, api_key_status, get_settings

EXIT_RECORDS_FAILED = 3
KEY_FOR_PROVIDER = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Compare two LLM providers on the same intake records.")
    parser.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS), help="LiteLLM provider/model strings (default: %(default)s).")
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT, help="Records to send to each model, from the start of the file (default %(default)s).")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS, help="Seconds between LLM calls (default %(default)s).")
    parser.add_argument(
        "--max-consecutive-provider-errors",
        type=int,
        default=DEFAULT_MAX_CONSECUTIVE_PROVIDER_ERRORS,
        help="Stop a model's run after this many provider errors in a row (default %(default)s).",
    )
    parser.add_argument("--retry-passes", type=int, default=DEFAULT_RETRY_PASSES, help="Extra passes that re-send only provider-error records (default %(default)s).")
    parser.add_argument("--retry-wait", type=float, default=DEFAULT_RETRY_WAIT_SECONDS, help="Seconds to wait before a retry pass (default %(default)s).")
    parser.add_argument("--out-dir", type=Path, help="Folder for the comparison (default: evaluation/reports/intake_runs/provider_comparison_<timestamp>).")
    parser.add_argument("--rebuild", type=Path, metavar="DIR", help="Recompute comparison.json and comparison.md from the run folders in DIR; no provider is called.")
    return parser


def missing_keys(models: list[str], status: dict[str, str]) -> list[str]:
    """Key variable names that a model's provider needs but that are EMPTY (values are never read here)."""
    missing = []
    for model in models:
        name = KEY_FOR_PROVIDER.get(model.split("/", 1)[0].lower())
        if name and status.get(name) != "SET" and name not in missing:
            missing.append(name)
    return missing


def price_lookup(model: str) -> dict:
    """Per-token list prices from the LiteLLM price map prepared by get_settings() (local, bundled)."""
    import litellm  # after get_settings(): the runtime (local price map) is prepared

    entry = litellm.model_cost.get(model) or {}
    return {
        "input_cost_per_token": entry.get("input_cost_per_token"),
        "output_cost_per_token": entry.get("output_cost_per_token"),
        "source": f"LiteLLM {_litellm_version()} bundled price map",
    }


def _litellm_version() -> str:
    try:
        return importlib.metadata.version("litellm")
    except importlib.metadata.PackageNotFoundError:
        return "unknown version"


def main(argv: list[str] | None = None, *, compare_fn=compare, rebuild_fn=rebuild) -> int:
    install_log_redaction()  # Phase 1 fix C-02: once per process, before anything can log
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    if args.rebuild is not None:
        try:
            get_settings()  # prepares the local price map before the lookup imports litellm
            comparison = rebuild_fn(args.rebuild, price_lookup=price_lookup)
        except (CompareError, ConfigError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"rebuilt:   {args.rebuild / COMPARISON_JSON} and {COMPARISON_MD} from {len(comparison['models'])} run folder(s)")
        return 0
    try:
        options = CompareOptions(
            models=tuple(args.models),
            count=args.count,
            delay_seconds=args.delay,
            max_consecutive_provider_errors=args.max_consecutive_provider_errors,
            retry_passes=args.retry_passes,
            retry_wait_seconds=args.retry_wait,
        )
        missing = missing_keys(list(options.models), api_key_status())
        if missing:
            print(f"error: {', '.join(missing)} not set (in .env or the environment); nothing was sent", file=sys.stderr)
            return 1
        settings = get_settings()
        out_dir = args.out_dir or settings.project_root / RUNS_DIR / f"provider_comparison_{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
        outcome = compare_fn(settings, out_dir=out_dir, options=options, price_lookup=price_lookup)
    except (CompareError, BatchError, ConfigError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    failed = 0
    print(f"folder:    {outcome.out_dir}")
    inputs = outcome.comparison["inputs"]
    print(f"inputs:    {inputs['count']} records, same for every model: {inputs['same_inputs_for_every_model']}")
    for m in outcome.comparison["models"]:
        failed += m["failed"] + m["not_processed"]
        lat = m["latency_seconds"]["ok_records"]
        cost = m["cost_usd"]["known_total"]
        unknown = "" if m["cost_usd"]["complete"] else f" ({m['cost_usd']['calls_with_unknown_cost']} call(s) unknown)"
        print(
            f"{m['model']}: ok {m['ok']}, failed {m['failed']}, not processed {m['not_processed']}; "
            f"tokens {m['tokens']['prompt_total']}/{m['tokens']['completion_total']}; "
            f"latency mean {lat['mean']} s, p95 {lat['p95']} s; "
            f"cost {'unknown' if cost is None else f'${cost:.6f}'}{unknown}"
        )
    print(f"files:     {COMPARISON_JSON}, {COMPARISON_MD} and one run folder per model")
    return EXIT_RECORDS_FAILED if failed else 0


if __name__ == "__main__":
    sys.exit(main())
