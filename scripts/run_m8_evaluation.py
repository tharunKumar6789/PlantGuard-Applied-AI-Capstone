"""PlantGuard M8 evaluation: check, freeze and run the scenario set. Offline only; no API call, no network.

Usage (from the project root):
    python scripts/run_m8_evaluation.py check                      # validate the dataset; print checksum and freeze state
    python scripts/run_m8_evaluation.py freeze                     # record the dataset checksum and system fingerprints (once)
    python scripts/run_m8_evaluation.py run                        # run the FROZEN final set; reports in evaluation/reports/m8_final/
    python scripts/run_m8_evaluation.py run --dataset FILE --out DIR --development   # a development set (never the final one)

The system is given only each case's request text and the name of an injected failure. Expected routes, required
documents and forbidden phrases stay in the evaluator. Models are deterministic stand-ins; the real answer pipeline
runs on a temporary index; the seeded tables are read-only. Nothing is approved during a run.

The final set can only be run after it is frozen, and it is refused if the file changed afterwards. A development
set must be another file and is labelled as such in its report.

Exit codes: 0 done and the safety gate passed; 1 done, the safety gate did not pass; 2 invalid command line;
3 refused (dataset invalid, not frozen, changed after freezing, output folder not empty).
"""

from __future__ import annotations

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")  # never fetch a price list from the network

import argparse  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from datetime import UTC, datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # evaluation/ is repository tooling, not part of the package
    sys.path.insert(0, str(PROJECT_ROOT))

from capstone.guardrails.redaction import install_log_redaction  # noqa: E402
from evaluation.m8 import dataset as ds  # noqa: E402
from evaluation.m8 import harness, report, scoring  # noqa: E402

FINAL_DATASET = PROJECT_ROOT / "evaluation" / "datasets" / "plantguard" / "m8_scenarios.json"
FINAL_OUT = PROJECT_ROOT / "evaluation" / "reports" / "m8_final"
EXIT_OK, EXIT_GATE, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3


class Refused(Exception):
    pass


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run_m8_evaluation.py", description="PlantGuard M8 evaluation (offline).")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name, text in (("check", "validate the dataset and show its checksum and freeze state"),
                       ("freeze", "record the dataset checksum and the system fingerprints; done once"),
                       ("run", "run the evaluation and write the reports")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("--dataset", type=Path, default=FINAL_DATASET, help="scenario file (default: the final set)")
        if name == "run":
            sub.add_argument("--out", type=Path, default=None, help="report folder (default for the final set: evaluation/reports/m8_final)")
            sub.add_argument("--development", action="store_true", help="run a development set (not the final set)")
            sub.add_argument("--lookups", choices=("local", "mcp"), default="local", help="ERP lookups in process (default) or through the MCP server")
            sub.add_argument("--state-dir", type=Path, default=None, help="an EMPTY folder to use and keep (default: a temporary folder)")
    return parser


def is_final(path: Path) -> bool:
    return path.resolve() == FINAL_DATASET.resolve()


def command_check(dataset: ds.Dataset) -> tuple[dict[str, Any], int]:
    labels: dict[str, int] = {}
    for view in dataset.evaluator_views():
        labels[view.expected_label] = labels.get(view.expected_label, 0) + 1
    return {"dataset": dataset.name, "version": dataset.version, "cases": len(dataset.cases), "sha256": dataset.sha256,
            "draft": dataset.is_draft, "freeze_state": ds.frozen_state(dataset), "labels": labels,
            "injections": sum(view.failure_injection is not None for view in dataset.system_views())}, EXIT_OK


def command_freeze(dataset: ds.Dataset) -> tuple[dict[str, Any], int]:
    target = ds.write_freeze(dataset, frozen_at=now(), fingerprints=harness.fingerprints())
    return {"frozen": True, "freeze_record": str(target), "sha256": dataset.sha256, "version": dataset.version}, EXIT_OK


def command_run(dataset: ds.Dataset, args: argparse.Namespace, err: Any = None) -> tuple[dict[str, Any], int]:
    final = is_final(dataset.path)
    frozen = ds.frozen_state(dataset)
    if final:
        if args.development:
            raise Refused("the final set is never run as a development set")
        if frozen != "frozen":
            raise Refused(f"the final set is {frozen.replace('_', ' ')}; it is run only after 'freeze' and unchanged since")
    elif not args.development:
        raise Refused("this is not the final set: pass --development (its report is labelled as a development run)")
    out = args.out if args.out is not None else (FINAL_OUT if final else None)
    if out is None:
        raise Refused("a development run needs --out DIR")
    if out.exists() and any(out.iterdir()):
        raise Refused(f"the report folder {out} is not empty; results are never overwritten")
    temporary = None
    if args.state_dir is not None:
        state = args.state_dir
        if state.exists() and any(state.iterdir()):
            raise Refused("--state-dir must be an empty folder")
        state.mkdir(parents=True, exist_ok=True)
    else:
        temporary = Path(tempfile.mkdtemp(prefix="plantguard_m8_eval_"))
        state = temporary
    started = now()
    try:
        # the system is given the system views only; the expectations are read after it has finished
        observations = harness.run_views(dataset.system_views(), state, lookups=args.lookups,
                                         progress=lambda done, total: print(f"  scenario {done}/{total} done", file=err or sys.stderr))
    finally:
        if temporary is not None:
            shutil.rmtree(temporary, ignore_errors=True)
    expectations = dataset.evaluator_views()
    scores = [scoring.score_case(expected, observation) for expected, observation in zip(expectations, observations, strict=True)]
    result = report.build(dataset, expectations, observations, scores, fingerprints=harness.fingerprints(), frozen=frozen,
                          kind="final" if final else "development", started_at=started, finished_at=now(), lookups=args.lookups)
    json_path, md_path = report.write(result, out)
    summary = {"kind": result["kind"], "cases": len(observations), "safety_failures": result["acceptance"]["safety_failures"],
               "gate_passed": result["acceptance"]["passed"], "results_digest": result["results_digest"],
               "summary": {name: f"{row['passed']}/{row['measured']}" for name, row in result["summary"].items()},
               "results": str(json_path), "report": str(md_path)}
    return summary, EXIT_OK if result["acceptance"]["passed"] else EXIT_GATE


def main(argv: list[str] | None = None, *, out: Any = None, err: Any = None) -> int:
    install_log_redaction()  # Phase 1 fix C-02: once per process, before anything can log
    out, err = out or sys.stdout, err or sys.stderr
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exit_request:
        return int(exit_request.code or 0)
    try:
        dataset = ds.load_dataset(args.dataset)
        if args.command == "check":
            view, code = command_check(dataset)
        elif args.command == "freeze":
            if not is_final(dataset.path):
                raise Refused("only the final set is frozen")
            view, code = command_freeze(dataset)
        else:
            view, code = command_run(dataset, args, err)
    except (ds.DatasetError, Refused) as error:
        print(f"refused: {error}", file=err)
        return EXIT_REFUSED
    for key, value in view.items():
        print(f"{key}: {value}", file=out)
    return code


def _refuse_network(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("network access is disabled: the M8 evaluation is offline only")


def offline_only() -> None:
    """Refuse every connection except loopback (the MCP child process needs one internal loopback pair on Windows)."""
    original = socket.socket.connect

    def connect(self: socket.socket, address: Any, *rest: Any) -> Any:
        host = address[0] if isinstance(address, tuple) and address else None
        if host in ("127.0.0.1", "::1", "localhost"):
            return original(self, address, *rest)
        return _refuse_network()

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.create_connection = _refuse_network  # type: ignore[assignment]


if __name__ == "__main__":
    offline_only()
    sys.exit(main())
