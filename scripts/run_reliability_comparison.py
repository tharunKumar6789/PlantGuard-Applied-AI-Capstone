"""M7: seeded fault-injection run, success rate with and without the reliability wrappers (offline, no model calls).

    python scripts/run_reliability_comparison.py [--seed 20261212] [--requests 100] [--out evaluation/reports/reliability_comparison]

Writes ``comparison.json`` and ``comparison.md``. The same seed gives the same file (no timestamps, no wall-clock
figures in the report). See ``capstone.reliability.experiment`` for the method.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

DEFAULT_OUT = PROJECT_ROOT / "evaluation" / "reports" / "reliability_comparison"
DEFAULT_SEED = 20261212


def build_requests(mock_dir: Path, count: int) -> dict[str, list[dict[str, Any]]]:
    """Valid requests from the seeded tables, in table order, repeated to ``count``."""
    parts = [row["part_number"] for row in json.loads((mock_dir / "inventory.json").read_text(encoding="utf-8"))]
    assets = [row["asset_tag"] for row in json.loads((mock_dir / "assets.json").read_text(encoding="utf-8"))]
    return {"erp": [{"part_number": parts[i % len(parts)]} for i in range(count)],
            "sensor_feed": [{"asset_tag": assets[i % len(assets)], "hours": 24} for i in range(count)]}


def run(seed: int, count: int) -> dict[str, Any]:
    from capstone.reliability.experiment import PROFILES, FaultyLookups, FaultyTools, run_arm
    from capstone.reliability.retries import load_reliability_config
    from capstone.settings import load_settings
    from capstone.tools.erp_lookups import LocalErpLookups, erp_dependencies, erp_registry
    from capstone.tools.registry import ToolDependencies, ToolRegistry
    from capstone.tools.repository import MockApiRepository

    settings = load_settings(environ={}, use_env_file=False)  # never reads .env
    repository = MockApiRepository.from_settings(settings)
    mock_dir = Path(repository.runtime_dir)
    config = load_reliability_config(PROJECT_ROOT / "configs" / "reliability.yaml")
    lookups = LocalErpLookups(erp_registry(erp_dependencies(mock_dir, settings.intake.reference_date)))
    tools = ToolRegistry(ToolDependencies.from_settings(settings))
    requests = build_requests(mock_dir, count)
    makers = {"erp": lambda layer: FaultyLookups(lookups, layer), "sensor_feed": lambda layer: FaultyTools(tools, layer)}
    rows = []
    for profile in PROFILES:
        for dependency in ("erp", "sensor_feed"):
            for wrapped in (False, True):
                result = run_arm(dependency, requests[dependency], wrapped=wrapped, seed=seed, profile=profile,
                                 config=config, make_service=makers[dependency], repository=repository)
                row = {"profile": profile.name, **result.as_json()}
                row.pop("wall_ms_mean")  # machine-dependent; kept out so the report is reproducible
                rows.append(row)
    return {
        "experiment": "m7_reliability_with_without_wrappers",
        "seed": seed,
        "requests_per_arm": count,
        "model_calls": 0,
        "limits": {"max_attempts": config.retry.max_attempts, "waits_s": list(config.retry.waits_s),
                   "breaker_failure_threshold": config.breaker_failure_threshold,
                   "breaker_open_seconds": config.breaker_open_seconds},
        "profiles": [{"name": p.name, "attempt_failure_rate": p.attempt_failure_rate,
                      "outage_request_windows": [list(w) for w in p.outages]} for p in PROFILES],
        "simulated_request_interval_s": 5.0,
        "results": rows,
    }


def render(report: dict[str, Any]) -> str:
    lines = [
        "# M7 reliability comparison: with and without the wrappers",
        "",
        f"Seed `{report['seed']}`, {report['requests_per_arm']} requests per arm, offline (0 model calls). Both arms "
        "meet exactly the same injected faults: whether attempt *k* of request *i* fails is SHA-256(seed, dependency, "
        "i, k). The services behind the faults are the real seeded mock tables. Time is simulated (one request every "
        f"{report['simulated_request_interval_s']} s; retry waits advance the same clock).",
        "",
        f"Wrapper limits (`configs/reliability.yaml`): {report['limits']}.",
        "",
        "Profiles: " + "; ".join(f"`{p['name']}`: each attempt fails with p={p['attempt_failure_rate']}"
                                 + (f", every attempt fails for requests {p['outage_request_windows']}"
                                    if p["outage_request_windows"] else "") for p in report["profiles"]) + ".",
        "",
        "| Profile | Dependency | Wrappers | Succeeded | Success rate | Calls to service | Retries | "
        "Refused by open breaker | Fallback records | Simulated wait (s) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in report["results"]:
        lines.append(f"| {r['profile']} | {r['dependency']} | {'with' if r['wrappers'] else 'without'} | "
                     f"{r['succeeded']}/{r['requests']} | {r['success_rate']:.0%} | {r['calls_to_service']} | "
                     f"{r['retries']} | {r['answered_without_a_call']} | {r['fallbacks']} | {r['simulated_wait_s']} |")
    lines += [
        "",
        "Reading: *without* wrappers a failed attempt is a failed request. *With* wrappers a transient failure is "
        "retried (at most 3 attempts) and a request that still fails gets an explicit fallback record instead of a "
        "silent error; during an outage the circuit breaker opens after 3 failed requests and further requests are "
        "refused at once (no call to the failing service) until the 30 s cool-down, so the outage is not hammered. "
        "An open breaker does not make a request succeed: inside the outage window every request fails in both arms; "
        "the gain in the outage profile comes from retries outside the window, and the breaker reduces the load on the "
        "failing service.",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    if args.requests < 1:
        parser.error("--requests must be at least 1")
    report = run(args.seed, args.requests)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "comparison.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (args.out / "comparison.md").write_text(render(report), encoding="utf-8")
    for r in report["results"]:
        print(f"{r['profile']:9} {r['dependency']:11} {'with   ' if r['wrappers'] else 'without'} "
              f"{r['succeeded']:3}/{r['requests']} calls={r['calls_to_service']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
