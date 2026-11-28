"""Inspect the local Qdrant index and optionally run a semantic search (M3 Phase 3).

Usage:
    python scripts/inspect_index.py                                  # collection details; no API call
    python scripts/inspect_index.py --query "lockout steps" --asset-code PUMP-CENT --confirm-paid-calls
    python scripts/inspect_index.py --path <dir> --fake-embeddings --query "..."   # offline index only

A query embeds one text with the configured model (one paid request), so it needs --confirm-paid-calls
unless --fake-embeddings is used on a fake index.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from capstone.rag.embeddings import EmbeddingError, FakeEmbedder, LiteLLMEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, VectorIndexError, load_index_config, open_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/rag.yaml"))
    parser.add_argument("--path", type=Path, help="index folder (default: index.path in the config)")
    parser.add_argument("--query")
    parser.add_argument("--asset-code")
    parser.add_argument("--no-general", action="store_true", help="with --asset-code, exclude general SOPs")
    parser.add_argument("--top-k", type=int)
    parser.add_argument("--fake-embeddings", action="store_true")
    parser.add_argument("--confirm-paid-calls", action="store_true")
    args = parser.parse_args(argv)

    try:
        config = load_index_config(args.config)
        embedding_config = load_embedding_config(args.config)
        if args.path is not None:
            config = dataclasses.replace(config, path=args.path.resolve())
        if not config.path.exists():
            print(json.dumps({"collection": config.collection, "exists": False, "reason": "no index folder"}))
            return 1
        embedder = (FakeEmbedder(dimension=embedding_config.dimension) if args.fake_embeddings
                    else LiteLLMEmbedder(embedding_config))
        with open_client(config.path) as client:
            index = CorpusIndex(client, config, embedder)
            details = index.describe()
            print(json.dumps(details, indent=2))
            if args.query is None:
                return 0 if details["exists"] else 1
            if not args.fake_embeddings and not args.confirm_paid_calls:
                print("no query run: embedding the query is a paid request; add --confirm-paid-calls")
                return 0
            hits = index.search(args.query, top_k=args.top_k, asset_code=args.asset_code,
                                include_general=not args.no_general)
    except (VectorIndexError, EmbeddingError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    for rank, hit in enumerate(hits, start=1):
        print(f"{rank}. [{hit.score:.3f}] {hit.chunk_id} ({hit.asset_code or hit.applies_to})")
        print(f"   {hit.citation}")
    if not hits:
        print("no hits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
