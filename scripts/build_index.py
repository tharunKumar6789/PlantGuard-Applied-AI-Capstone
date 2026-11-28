"""Build the local Qdrant index (plantguard_corpus) from the ingested corpus (M3 Phase 3).

Usage:
    python scripts/build_index.py                       # plan only: requests, tokens, estimated cost; no API call
    python scripts/build_index.py --confirm-paid-calls  # embed with the configured model and write the index
    python scripts/build_index.py --recreate --confirm-paid-calls   # drop and rebuild the collection
    python scripts/build_index.py --fake-embeddings --path <dir>    # offline smoke build in another folder

Only chunks.jsonl written by scripts/ingest_corpus.py (matching ingestion_report.json) is indexed. Chunks
whose embedded text and model are unchanged keep their vectors, so a rebuild usually needs no API calls.
"""

from __future__ import annotations

import argparse
import dataclasses
import math
import sys
from pathlib import Path

from capstone.rag.embeddings import EmbeddingError, FakeEmbedder, LiteLLMEmbedder, estimate_tokens, load_embedding_config
from capstone.rag.index import (
    BuildInterrupted,
    CorpusIndex,
    VectorIndexError,
    embedding_text,
    load_corpus_chunks,
    load_index_config,
    open_client,
)


def _price_per_token(model: str) -> float | None:
    from capstone.llm.client import _load_litellm  # loads the local price map; makes no request

    price = _load_litellm().model_cost.get(model, {}).get("input_cost_per_token")
    return float(price) if isinstance(price, (int, float)) else None


def _usage(embedder: object) -> None:
    attempts = getattr(embedder, "attempts", None)
    if attempts is not None:
        usage = embedder.usage
        print(f"API usage: {attempts} request(s) sent ({usage.requests} succeeded, {embedder.retries} retried), "
              f"{usage.input_tokens} input tokens reported, cost "
              f"{'unknown' if usage.cost_usd is None else f'${usage.cost_usd:.6f}'}, waited {embedder.waited_seconds:.0f}s")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=Path("configs/rag.yaml"))
    parser.add_argument("--confirm-paid-calls", action="store_true", help="allow embedding API requests")
    parser.add_argument("--recreate", action="store_true", help="delete and rebuild the collection")
    parser.add_argument("--fake-embeddings", action="store_true", help="offline vectors; requires --path")
    parser.add_argument("--path", type=Path, help="index folder (default: index.path in the config)")
    parser.add_argument("--max-requests", type=int, help="hard cap on API requests this run, retries included "
                        "(default: the worst case printed by the plan)")
    args = parser.parse_args(argv)

    try:
        config = load_index_config(args.config)
        embedding_config = load_embedding_config(args.config)
        if args.path is not None:
            config = dataclasses.replace(config, path=args.path.resolve())
        if args.fake_embeddings and (args.path is None or config.path == load_index_config(args.config).path):
            print("ERROR: --fake-embeddings needs --path to a folder other than the configured index", file=sys.stderr)
            return 2
        chunks, corpus_sha = load_corpus_chunks(config)
        if args.fake_embeddings:
            embedder = FakeEmbedder(dimension=embedding_config.dimension,
                                    max_input_chars=embedding_config.max_input_chars)
        else:
            embedder = LiteLLMEmbedder(embedding_config)  # the request cap is set after planning

        if not config.path.exists():
            texts = [embedding_text(c) for c in chunks]
            plan = {"to_embed": len(chunks), "reused": 0, "to_remove": 0, "texts": texts,
                    "requests": len(embedder.batches(texts))}
        else:
            with open_client(config.path) as client:
                plan = CorpusIndex(client, config, embedder).plan(chunks, corpus_sha, recreate=args.recreate)
        tokens = estimate_tokens(plan["texts"])
        requests = plan["requests"]
        worst_case = requests * (1 + embedding_config.max_retries)
        print(f"corpus: {len(chunks)} chunks (sha256 {corpus_sha[:12]}...), collection '{config.collection}'")
        print(f"embedder: {embedder.model}, dimension {embedder.dimension}")
        print(f"plan: embed {plan['to_embed']}, keep {plan['reused']}, remove {plan['to_remove']}; "
              f"{requests} request(s), about {tokens:,} input tokens (high estimate)")
        if requests and not args.fake_embeddings:
            pace = embedding_config.min_seconds_between_requests
            print(f"pacing: up to {embedding_config.batch_size} texts / {embedding_config.max_batch_tokens:,} "
                  f"estimated tokens per request, {pace:g}s apart (about {math.ceil((requests - 1) * pace / 60)} min); "
                  f"worst case {worst_case} attempt(s) with {embedding_config.max_retries} retries each")
        if not args.fake_embeddings and requests:
            price = _price_per_token(embedder.model)
            print(f"estimated cost: {'unknown' if price is None else f'${tokens * price:.4f}'}")
            if not args.confirm_paid_calls:
                print("no API call made: re-run with --confirm-paid-calls to build")
                return 0

        if isinstance(embedder, LiteLLMEmbedder):
            embedder.max_requests = worst_case if args.max_requests is None else args.max_requests
            print(f"request cap this run: {embedder.max_requests}")
        with open_client(config.path) as client:
            result = CorpusIndex(client, config, embedder).build(chunks, corpus_sha, recreate=args.recreate)
    except BuildInterrupted as error:
        print(f"ERROR: {error}", file=sys.stderr)
        cause = error.cause
        print(f"stored {error.stored}, remaining {error.remaining}; failure kind: {getattr(cause, 'kind', 'unknown')}"
              f"{'' if getattr(cause, 'retryable', False) or getattr(cause, 'kind', '') == 'budget' else ' (permanent: retrying will not help)'}",
              file=sys.stderr)
        _usage(embedder)
        return 1
    except (VectorIndexError, EmbeddingError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    _usage(embedder)
    cost = "n/a" if result.cost_usd is None else f"${result.cost_usd:.6f}"
    print(f"built '{result.collection}': {result.points} points ({'created' if result.created else 'updated'}); "
          f"embedded {result.embedded}, kept {result.reused}, removed {result.removed}; "
          f"{result.requests} request(s), {result.input_tokens} input tokens reported, cost {cost}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
