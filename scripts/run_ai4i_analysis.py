"""PlantGuard AI4I 2020 realism analysis (level B). Offline, read-only, standard library only.

Usage (from the project root):
    python scripts/run_ai4i_analysis.py                          # writes evaluation/reports/ai4i_realism/
    python scripts/run_ai4i_analysis.py --out DIR                # another (empty) report folder
    python scripts/run_ai4i_analysis.py --ai4i FILE --toolkit-dir DIR --out DIR

Reads data/external/ai4i2020/ai4i2020.csv and the toolkit seed tables in data/plantguard/mock_api/ (never runtime/),
and writes results.json and report.md to an empty folder. It does not change the datasets or any application data,
converts no units, and trains nothing. Exit codes: 0 done; 2 invalid command line; 3 refused (input invalid or the
report folder not empty).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:  # evaluation/ is repository tooling, not part of the package
    sys.path.insert(0, str(PROJECT_ROOT))

import yaml  # noqa: E402

from evaluation.ai4i.analysis import build_report, markdown, toolkit_profile  # noqa: E402
from evaluation.ai4i.loader import DEFAULT_PATH, Ai4iError, load_ai4i  # noqa: E402

DEFAULT_TOOLKIT = PROJECT_ROOT / "data" / "plantguard" / "mock_api"
DEFAULT_OUT = PROJECT_ROOT / "evaluation" / "reports" / "ai4i_realism"


def sensor_error_codes() -> list[float]:
    config = yaml.safe_load((PROJECT_ROOT / "configs" / "app.yaml").read_text(encoding="utf-8"))
    return [float(c) for c in config["intake"]["sensor_error_codes"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="run_ai4i_analysis.py", description="AI4I 2020 realism analysis (offline).")
    parser.add_argument("--ai4i", type=Path, default=PROJECT_ROOT / DEFAULT_PATH)
    parser.add_argument("--toolkit-dir", type=Path, default=DEFAULT_TOOLKIT)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_request:
        return int(exit_request.code or 0)
    if args.out.exists() and any(args.out.iterdir()):
        print(f"refused: the report folder {args.out} is not empty; results are never overwritten", file=sys.stderr)
        return 3
    try:
        dataset = load_ai4i(args.ai4i)
        toolkit = toolkit_profile(args.toolkit_dir, sensor_error_codes())
    except (Ai4iError, OSError, KeyError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 3
    report = build_report(dataset, toolkit)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.json").write_text(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                                           encoding="utf-8", newline="\n")
    (args.out / "report.md").write_text(markdown(report), encoding="utf-8", newline="\n")
    print(f"rows: {dataset.total_rows} ({len(dataset.rows)} valid); sha256 matches documentation: "
          f"{dataset.checksum_matches_documentation}; results digest: {report['results_digest']}")
    print(f"written: {args.out / 'results.json'} and {args.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
