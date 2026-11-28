"""Seed runtime/mock_api/ with a copy of the 14 PlantGuard mock API tables.

The seed tables in data/plantguard/mock_api/ (Data Toolkit output) are only read. The copy and a
seed_manifest.json with each file's SHA-256 go to runtime/mock_api/ (git-ignored). Folders come
from data_root, runtime_root and domain in configs/app.yaml. No LLM or network is used.

Examples (from the project root, with the virtual environment active):
    python scripts/seed_runtime.py            # first seed; refuses if a copy already exists
    python scripts/seed_runtime.py --reset    # replace the runtime copy with a fresh one
    python scripts/seed_runtime.py --check    # compare seed and copy with the recorded hashes

Exit codes: 0 success (or --check found no differences), 2 --check found differences, 1 error
or refusal.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from capstone.settings import ConfigError, load_settings
from capstone.tools.repository import SEED_MANIFEST, SeedError, runtime_dir_for, seed_dir_for, seed_runtime, verify_seed

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seed runtime/mock_api/ from the generated mock API tables.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reset", action="store_true", help="Replace an existing runtime copy.")
    mode.add_argument("--check", action="store_true", help="Only compare seed files and the copy with the manifest.")
    parser.add_argument("--seed-dir", type=Path, help="Seed folder (default: <data_root>/<domain>/mock_api).")
    parser.add_argument("--runtime-dir", type=Path, help="Runtime folder (default: <runtime_root>/mock_api).")
    return parser


def main(argv: list[str] | None = None, *, project_root: Path = PROJECT_ROOT) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    try:
        if args.seed_dir and args.runtime_dir:
            seed_dir, runtime_dir = args.seed_dir, args.runtime_dir
        else:
            settings = load_settings(project_root, use_env_file=False)
            seed_dir = args.seed_dir or seed_dir_for(settings)
            runtime_dir = args.runtime_dir or runtime_dir_for(settings)

        if args.check:
            check = verify_seed(seed_dir, runtime_dir)
            print(f"seed files changed since seeding:   {', '.join(check.seed_changed) or 'none'}")
            print(f"runtime files changed since seeding: {', '.join(check.runtime_changed) or 'none'}")
            print(f"missing files:                      {', '.join(check.missing) or 'none'}")
            return 0 if check.ok else 2

        result = seed_runtime(seed_dir, runtime_dir, reset=args.reset)
    except (SeedError, ConfigError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"seeded:    {len(result.files)} tables {'(reset)' if result.reset else ''}".rstrip())
    print(f"from:      {result.seed_dir}")
    print(f"to:        {result.runtime_dir}")
    print(f"manifest:  {result.runtime_dir / SEED_MANIFEST} (SHA-256 of every file; seed files verified unchanged)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
