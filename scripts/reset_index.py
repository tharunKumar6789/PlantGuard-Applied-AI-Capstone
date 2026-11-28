"""Delete the configured Qdrant collection (M3 Phase 3). No API calls.

Usage:
    python scripts/reset_index.py            # shows what would be deleted
    python scripts/reset_index.py --yes      # deletes the collection 'index.collection' only

Only the one configured collection is removed through the Qdrant client; no folder or other file is deleted,
and the corpus files are untouched. Rebuild with scripts/build_index.py.
"""

from __future__ import annotations

import argparse
import dataclasses
import sys
from pathlib import Path

from capstone.rag.embeddings import FakeEmbedder
from capstone.rag.index import CorpusIndex, VectorIndexError, load_index_config, open_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/rag.yaml"))
    parser.add_argument("--path", type=Path, help="index folder (default: index.path in the config)")
    parser.add_argument("--yes", action="store_true", help="really delete the collection")
    args = parser.parse_args(argv)
    try:
        config = load_index_config(args.config)
        if args.path is not None:
            config = dataclasses.replace(config, path=args.path.resolve())
        if not config.path.exists():
            print(f"nothing to reset: no index folder for collection '{config.collection}'")
            return 0
        with open_client(config.path) as client:
            index = CorpusIndex(client, config, FakeEmbedder())  # the embedder is not used to delete
            if not index.exists():
                print(f"nothing to reset: collection '{config.collection}' does not exist")
                return 0
            points = client.count(config.collection, exact=True).count
            if not args.yes:
                print(f"would delete collection '{config.collection}' ({points} points); re-run with --yes")
                return 0
            index.delete_collection()
    except VectorIndexError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"deleted collection '{config.collection}' ({points} points)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
