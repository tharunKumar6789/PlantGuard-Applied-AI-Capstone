"""Reset the simulated human-review store: delete runtime/outputs/human_review_requests.jsonl.

Only that one file is removed; mock API tables, seed data and other runtime files are never
touched. Because this discards every recorded review request, it refuses to run without --yes.
The path comes from runtime_root in configs/app.yaml. No LLM or network is used.

Examples (from the project root, with the virtual environment active):
    python scripts/reset_human_reviews.py          # shows what would be deleted, deletes nothing
    python scripts/reset_human_reviews.py --yes    # deletes the store

Exit codes: 0 deleted or nothing to delete, 2 refused (no --yes), 1 error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from capstone.settings import ConfigError, load_settings
from capstone.tools.actions import review_store_path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Delete the simulated human-review request store.")
    parser.add_argument("--yes", action="store_true", help="Really delete every recorded review request.")
    parser.add_argument("--store", type=Path, help="Store file (default: <runtime_root>/outputs/human_review_requests.jsonl).")
    return parser


def main(argv: list[str] | None = None, *, project_root: Path = PROJECT_ROOT) -> int:
    args = build_parser().parse_args(argv)
    try:
        store = args.store or review_store_path(load_settings(project_root, use_env_file=False))
        if not store.exists():
            print(f"nothing to reset: {store} does not exist")
            return 0
        lines = sum(1 for line in store.read_text(encoding="utf-8").splitlines() if line.strip())
        if not args.yes:
            print(f"would delete {store} ({lines} recorded request line(s)); run again with --yes to delete it")
            return 2
        store.unlink()
    except (ConfigError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"deleted {store} ({lines} recorded request line(s))")
    return 0


if __name__ == "__main__":
    sys.exit(main())
