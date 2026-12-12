"""M3 Step 6.1/6.2 (scratch tool, not a repository file): audit a COPY of the real Qdrant index and replay real
retrieval with the cached real Gemini query vectors (replay only: a cache miss raises, nothing is embedded).

Usage (run from the repository clone, under the offline guard):
    python <this> <out_dir> <audit_index_copy> <pristine_index_copy> <cache_dir> <golden_reference_per_case.jsonl>
                  <dev_reference_metrics.json>
Writes only into <out_dir>. Question text is never written (case IDs and document slugs only)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, embedding_text, load_corpus_chunks, load_index_config, open_client, point_id
from evaluation import rag_eval as r
from evaluation.p6 import cp3_retrieval as cp3
from evaluation.p6 import harness as h
from evaluation.p6.query_cache import CachedQueryEmbedder, QueryEmbeddingCache

ROOT = Path.cwd()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def folder_hashes(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): sha(p) for p in sorted(folder.rglob("*")) if p.is_file()}


@dataclasses.dataclass
class _NoEmbed:
    """Declares the real model for validation; embedding is never allowed here."""
    model: str
    dimension: int

    def embed_query(self, text):
        raise AssertionError("audit must not embed")

    def embed_documents(self, texts):
        raise AssertionError("audit must not embed")


def audit(index_path: Path, out: dict) -> None:
    config = dataclasses.replace(load_index_config(root=ROOT), path=index_path)
    emb = load_embedding_config(root=ROOT)
    chunks, corpus_sha = load_corpus_chunks(config)
    by_id = {c.chunk_id: c for c in chunks}
    # raw SQLite view first (immutable read; no Qdrant client)
    db = index_path / "collection" / config.collection / "storage.sqlite"
    with sqlite3.connect(f"file:{db.as_posix()}?immutable=1", uri=True) as con:
        tables = [t for (t,) in con.execute("select name from sqlite_master where type='table'")]
        raw_rows = con.execute(f"select count(*) from {tables[0]}").fetchone()[0] if tables else None
    fake = FakeEmbedder(dimension=emb.dimension)
    with open_client(index_path) as client:
        try:  # a fake embedder must be rejected: the index records the real embedding model
            CorpusIndex(client, config, fake).validate_collection()
            fake_rejected = False
        except Exception as error:
            fake_rejected = type(error).__name__
        index = CorpusIndex(client, config, _NoEmbed(emb.model, emb.dimension))
        describe = index.describe()
        index.validate_collection()
        points, offset = [], None
        while True:
            batch, offset = client.scroll(config.collection, limit=256, offset=offset, with_payload=True,
                                          with_vectors=True)
            points.extend(batch)
            if offset is None:
                break
    dims = Counter(len(p.vector) for p in points)
    norms = [math.sqrt(sum(x * x for x in p.vector)) for p in points]
    finite = all(math.isfinite(x) for p in points for x in p.vector)
    payload_keys = Counter(k for p in points for k in (p.payload or {}))
    ids = [p.payload["chunk_id"] for p in points]
    id_ok = all(str(p.id) == point_id(p.payload["chunk_id"]) for p in points)
    text_ok = all(by_id[p.payload["chunk_id"]].text == p.payload["text"] for p in points if p.payload["chunk_id"] in by_id)
    sample = [p for p in points if p.payload["chunk_id"] in by_id][:20]
    fake_vectors = fake.embed_documents([embedding_text(by_id[p.payload["chunk_id"]]) for p in sample])
    fake_match = sum(1 for p, v in zip(sample, fake_vectors)
                     if max(abs(a - b) for a, b in zip(p.vector, v)) < 1e-6)
    distinct = len({tuple(round(x, 6) for x in p.vector[:16]) for p in points})
    out["audit"] = {
        "fake_embedder_rejected_by_validation": fake_rejected, "describe": describe, "sqlite_tables": tables, "sqlite_rows_first_table": raw_rows,
        "points_scrolled": len(points), "vector_dims": dict(dims), "all_finite": finite,
        "norm_min": round(min(norms), 6), "norm_max": round(max(norms), 6),
        "distinct_vector_prefixes": distinct, "payload_keys": dict(payload_keys),
        "unique_chunk_ids": len(set(ids)), "chunks_jsonl": len(chunks), "corpus_sha256": corpus_sha,
        "corpus_sha_matches_build": corpus_sha == describe["metadata"].get("build_corpus_sha256"),
        "index_ids_equal_chunks_jsonl": set(ids) == set(by_id), "point_ids_derived_from_chunk_ids": id_ok,
        "payload_text_equals_chunk_text": text_ok,
        "fake_embedder_matches_of_20_sampled": fake_match,
        "source_ids": dict(Counter(p.payload["source_id"] for p in points)),
        "applies_to": dict(Counter(p.payload["applies_to"] for p in points)),
    }


def golden_replay(index_path: Path, cache_file: Path, reference: Path, out: dict) -> None:
    config = dataclasses.replace(load_index_config(root=ROOT), path=index_path)
    emb = load_embedding_config(root=ROOT)
    cases = r.load_golden(root=ROOT)
    title_to_slug = r.load_corpus(root=ROOT).title_to_slug
    cache = QueryEmbeddingCache(cache_file, "golden", emb.model, emb.query_task_type, emb.dimension, fake=False)
    embedder = CachedQueryEmbedder(cache)
    ref = {json.loads(line)["case_id"]: json.loads(line) for line in reference.read_text(encoding="utf-8").splitlines()
           if line.strip()}
    rows = []
    with open_client(index_path) as client:
        index = CorpusIndex(client, config, embedder)
        retrievers = h._retrievers(index, ROOT)
        for case in cases:
            q = r.system_input(case)
            relevant = [title_to_slug[t] for t in case.key.must_cite]
            hits = index.search(q, top_k=8, score_threshold=0.0)
            dense = [e.chunk_id for e in retrievers["dense"].retrieve(q, top_k=8)]
            hybrid = [e.chunk_id for e in retrievers["hybrid"].retrieve(q, top_k=8)]
            docs = [c.split("#")[0] for c in dense]
            first = next((i + 1 for i, d in enumerate(docs) if d in relevant), None)
            asset = case.key.expected_asset_code
            filtered = None
            if asset and case.key.asset_variant != "invalid_tag":
                fh = index.search(q, top_k=8, asset_code=asset, score_threshold=0.0)
                filtered = {"asset_code": asset, "hits": len(fh),
                            "all_match_asset_or_general": all(x.asset_code == asset or x.applies_to == "general"
                                                              for x in fh),
                            "top": [x.chunk_id for x in fh[:3]]}
            rows.append({
                "case_id": case.key.case_id, "category": case.key.category, "expected_sources": relevant,
                "dense_top8": dense, "hybrid_top8": hybrid,
                "dense_equals_2026_11_22": dense == ref.get(case.key.case_id, {}).get("dense"),
                "hybrid_equals_2026_11_22": hybrid == ref.get(case.key.case_id, {}).get("hybrid"),
                "first_relevant_rank_dense": first,
                "verdict": ("no expected source" if not relevant else
                            "RELEVANT@1" if first == 1 else f"RELEVANT@{first}" if first else "MISS@8"),
                "top3_metadata": [{"chunk_id": x.chunk_id, "source_id": x.source_id, "title": x.title,
                                   "doc_ref": x.doc_ref, "section": x.section_heading, "asset_code": x.asset_code,
                                   "applies_to": x.applies_to, "pages": [x.page_start, x.page_end],
                                   "score": round(x.score, 4)} for x in hits[:3]],
                "asset_filter": filtered,
            })
    with_rel = [x for x in rows if x["expected_sources"]]
    out["golden_replay"] = {
        "cases": len(rows), "cache_hits": embedder.hits, "cache_misses": embedder.misses,
        "cases_with_expected_sources": len(with_rel),
        "dense_hit@1": sum(x["first_relevant_rank_dense"] == 1 for x in with_rel),
        "dense_hit@5": sum(bool(x["first_relevant_rank_dense"]) and x["first_relevant_rank_dense"] <= 5 for x in with_rel),
        "dense_identical_to_2026_11_22": sum(x["dense_equals_2026_11_22"] for x in rows),
        "hybrid_identical_to_2026_11_22": sum(x["hybrid_equals_2026_11_22"] for x in rows),
        "asset_filter_cases": sum(x["asset_filter"] is not None for x in rows),
        "asset_filter_all_ok": all(x["asset_filter"]["all_match_asset_or_general"] for x in rows if x["asset_filter"]),
        "rows": rows,
    }


def main() -> int:
    out_dir, audit_copy, pristine, cache_dir, golden_ref, dev_ref = map(Path, sys.argv[1:7])
    out_dir.mkdir(parents=True, exist_ok=False)
    out: dict = {"pristine_copy_before": folder_hashes(pristine)}
    audit(audit_copy, out)
    golden_replay(audit_copy, cache_dir / "golden__gemini-gemini-embedding-001.jsonl", golden_ref, out)
    cache_before = folder_hashes(cache_dir)
    manifest = cp3.run(root=ROOT, reports_root=out_dir / "cp3", runtime_index=pristine,
                       cache_path=cache_dir / "dev__gemini-gemini-embedding-001.jsonl")
    out["cp3_dev_replay"] = {"returned": {k: manifest.get(k) for k in ("run_id", "status", "error", "paid_requests",
                                                                        "network_attempts", "query_cache",
                                                                        "runtime_index_unchanged")}}
    run_dirs = sorted((out_dir / "cp3").glob("*_R-dev-CP3"))
    if run_dirs:
        new = json.loads((run_dirs[-1] / "metrics.json").read_text(encoding="utf-8"))
        old = json.loads(dev_ref.read_text(encoding="utf-8"))
        out["cp3_dev_replay"]["configs_now"] = new.get("configs")
        out["cp3_dev_replay"]["configs_identical_to_2026_11_18"] = new.get("configs") == old.get("configs")
    out["pristine_copy_after"] = folder_hashes(pristine)
    out["pristine_copy_unchanged"] = out["pristine_copy_before"] == out["pristine_copy_after"]
    out["cache_unchanged"] = cache_before == folder_hashes(cache_dir)
    (out_dir / "real_retrieval.json").write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    g, a = out["golden_replay"], out["audit"]
    print(json.dumps({"points": a["points_scrolled"], "dims": a["vector_dims"], "fake_matches": a["fake_embedder_matches_of_20_sampled"],
                      "ids_equal": a["index_ids_equal_chunks_jsonl"], "corpus_sha_ok": a["corpus_sha_matches_build"],
                      "golden": {k: v for k, v in g.items() if k != "rows"},
                      "cp3": {k: v for k, v in out["cp3_dev_replay"].items() if k != "configs_now"},
                      "pristine_unchanged": out["pristine_copy_unchanged"], "cache_unchanged": out["cache_unchanged"]},
                     indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
