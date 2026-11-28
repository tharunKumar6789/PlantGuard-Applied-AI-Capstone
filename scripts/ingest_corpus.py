"""Ingest and chunk the document corpus (M3 Phase 2). Offline: no model calls, no embeddings, no index.

Usage:
    python scripts/ingest_corpus.py            # build and write data/processed/plantguard/*.jsonl
    python scripts/ingest_corpus.py --check    # rebuild in memory; exit 1 if the written files differ

By default nothing is written when any listed document had to be skipped (use --allow-skips to write
the partial corpus anyway).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from capstone.rag.ingestion import (
    DEFAULT_CONFIG_PATH,
    IngestionError,
    build_corpus,
    load_ingestion_config,
    serialise,
    write_outputs,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--check", action="store_true", help="compare a fresh build with the written files")
    parser.add_argument("--allow-skips", action="store_true", help="write even if documents were skipped")
    args = parser.parse_args(argv)

    try:
        config = load_ingestion_config(args.config)
        build = build_corpus(config)
    except IngestionError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    files = serialise(build, config)
    report = json.loads(files["ingestion_report.json"])
    counts = report["counts"]
    print(f"documents {counts['documents']}/{counts['index_entries']}, chunks {counts['chunks']}, "
          f"errors {counts['errors']}, warnings {counts['warnings']}, "
          f"duplicates dropped {counts['duplicate_chunks_dropped']}")
    for issue in report["issues"]:
        print(f"  {issue['severity'].upper()} {issue['code']} [{issue['subject']}]: {issue['message']}")

    if args.check:
        different = [name for name, data in files.items()
                     if not (config.output_dir / name).is_file() or (config.output_dir / name).read_bytes() != data]
        print("outputs up to date" if not different else f"outputs differ: {different}")
        return 1 if different else 0
    if build.errors and not args.allow_skips:
        print("nothing written: some documents were skipped (use --allow-skips to write anyway)", file=sys.stderr)
        return 1
    write_outputs(files, config.output_dir)
    target = config.output_dir
    if target.resolve().is_relative_to(config.root.resolve()):
        target = target.resolve().relative_to(config.root.resolve())
    print(f"wrote {', '.join(files)} to {target.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
