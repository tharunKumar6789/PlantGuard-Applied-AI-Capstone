"""Evaluate a finished PlantGuard intake run offline and write JSON and Markdown reports.

Makes no LLM calls and re-processes nothing: it compares the run's stored results with the
answer key in records.jsonl and with the human-reviewed reference files. Settings are read from
configs/app.yaml without the .env file, so no API key is loaded.

Examples (from the project root, with the virtual environment active):
    python scripts/run_evaluation.py --run-id 20261030T141417Z_gemini-flash-lite-latest

Reports go to evaluation/reports/intake_eval/<run_id>__<input hash>/ (git-ignored). They contain
answer-key values: never send them to an LLM or index them.

Exit codes: 0 evaluated with complete references, 2 evaluated but a reference file is missing or
not fully confirmed (only confirmed lines were scored), 1 error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # evaluation/ is repository tooling, not part of the package
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.references import DEFAULT_REFERENCE_DIR, ReferenceFileError  # noqa: E402
from evaluation.runner import (  # noqa: E402
    DEFAULT_TOLERANCE,
    EVAL_DIR,
    EvalOptions,
    EvaluationError,
    evaluate,
    run_dir_for,
    write_reports,
)
from capstone.settings import ConfigError, load_settings  # noqa: E402

RUNS_DIR = Path("evaluation") / "reports" / "intake_runs"
EXIT_INCOMPLETE_REFERENCES = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate a finished PlantGuard intake run (offline).")
    parser.add_argument("--run-id", required=True, help="Run folder name under the runs directory.")
    parser.add_argument("--runs-dir", type=Path, help="Folder with intake runs (default: evaluation/reports/intake_runs).")
    parser.add_argument("--records", type=Path, help="records.jsonl (default: the path recorded in the run manifest).")
    parser.add_argument("--reference-dir", type=Path, help="Reference files (default: evaluation/datasets/plantguard).")
    parser.add_argument("--out-dir", type=Path, help="Report folder (default: evaluation/reports/intake_eval).")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE, help="Text-reading tolerance (default %(default)s).")
    return parser


def main(argv: list[str] | None = None, *, project_root: Path = PROJECT_ROOT, git_info=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(project_root, use_env_file=False)
        run_dir = run_dir_for(args.runs_dir or project_root / RUNS_DIR, args.run_id)
        evaluation = evaluate(
            run_dir,
            base_config=settings.intake,
            reference_dir=args.reference_dir or project_root / DEFAULT_REFERENCE_DIR,
            records_path=args.records,
            project_root=project_root,
            options=EvalOptions(tolerance=args.tolerance),
            git_info=git_info,
        )
        folder = write_reports(evaluation, args.out_dir or project_root / EVAL_DIR)
    except (ConfigError, EvaluationError, ReferenceFileError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    report = evaluation.report
    checks = report["checks"]
    headline = report["results"]["all_records"]["missing_fields"]["as_labelled"]
    print(f"eval_id:   {evaluation.eval_id}")
    print(f"records:   {checks['records']} (ok {checks['results_ok']}, failed {len(checks['results_failed'])})")
    print(
        f"missing_fields (as labelled): exact-set accuracy {headline['exact_set']['accuracy']}, "
        f"micro F1 {headline['micro']['f1']}"
    )
    print(f"leakage scan clean: {checks['leakage']['clean']}")
    print(f"folder:    {folder}")
    if not checks["references_complete"]:
        print("NOTE:      reference files are missing or not fully confirmed; only confirmed lines were scored", file=sys.stderr)
        return EXIT_INCOMPLETE_REFERENCES
    return 0


if __name__ == "__main__":
    sys.exit(main())
