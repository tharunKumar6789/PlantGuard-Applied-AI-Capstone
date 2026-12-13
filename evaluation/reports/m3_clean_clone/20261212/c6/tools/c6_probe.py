"""Independent C6 probe (read-only on the clone; writes only to <out>). Run with cwd = clone root.

Usage: python c6_probe.py <out folder>
Blocks every LiteLLM model and embedding call (counts attempts), then checks the tracked corpus, builds two
offline indexes with FakeEmbedder in <out>, compares them, and runs dense and hybrid retrieval probes.
"""
import collections
import dataclasses
import json
import sys
import uuid
from pathlib import Path

import litellm

CALLS = collections.Counter()


def _blocked(name):
    def call(*args, **kwargs):
        CALLS[name] += 1
        raise RuntimeError(f"paid call blocked by the C6 probe: {name}")
    return call


for _name in ("completion", "acompletion", "embedding", "aembedding", "text_completion"):
    setattr(litellm, _name, _blocked(_name))

import capstone  # noqa: E402
from capstone import settings  # noqa: E402
from capstone.rag import retrieval as rt  # noqa: E402
from capstone.rag.embeddings import FakeEmbedder, load_embedding_config  # noqa: E402
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client, point_id  # noqa: E402

out = Path(sys.argv[1]).resolve()
clone = Path.cwd().resolve()
results, checks = {}, {}


def check(name, ok, detail=""):
    checks[name] = {"ok": bool(ok), "detail": detail}


# --- 0. where the code comes from
check("capstone_imported_from_clone", Path(capstone.__file__).resolve().is_relative_to(clone / "src"), capstone.__file__)
check("project_root_is_clone", Path(settings.PROJECT_ROOT).resolve() == clone, str(settings.PROJECT_ROOT))

# --- 1. tracked corpus (load_corpus_chunks validates every record as CorpusChunk and the file hash against the report)
config = load_index_config()
check("config_points_into_clone", Path(config.chunks_path).resolve().is_relative_to(clone), str(config.chunks_path))
chunks, corpus_sha = load_corpus_chunks(config)
report = json.loads(Path(config.report_path).read_text(encoding="utf-8"))
ids = [c.chunk_id for c in chunks]
check("chunk_count_135", len(chunks) == 135, len(chunks))
check("chunk_ids_unique", len(set(ids)) == len(ids), f"{len(set(ids))} unique of {len(ids)}")
check("chunk_ids_prefixed_by_doc_id", all(c.chunk_id.startswith(c.doc_id + "#") for c in chunks))
check("source_ids_present", all(c.source_id and c.doc_id for c in chunks), sorted({c.source_id for c in chunks}))
missing_src = sorted({c.source_path for c in chunks if not (clone / c.source_path).is_file()})
check("source_files_exist_in_clone", not missing_src, missing_src or "all present")
check("titles_and_categories_present", all(c.title and c.category for c in chunks))
with_pages = sum(c.page_start is not None and c.page_end is not None for c in chunks)
check("page_references_present", with_pages == len(chunks), f"{with_pages}/{len(chunks)}")
with_ref = sum(bool(c.doc_ref) for c in chunks)
asset_specific = [c for c in chunks if c.asset_code]
applies = collections.Counter(c.applies_to for c in chunks)
check("asset_metadata_present", len(asset_specific) > 0 and all(c.asset_tags for c in asset_specific),
      f"{len(asset_specific)} asset-specific chunks over {len({c.asset_code for c in asset_specific})} classes; "
      f"applies_to {dict(applies)}")
results["corpus"] = {"chunks": len(chunks), "documents": len({c.doc_id for c in chunks}), "corpus_sha256": corpus_sha,
                     "chunks_with_doc_ref": with_ref, "report_counts": report.get("counts"),
                     "report_metadata_coverage": report.get("metadata_coverage"),
                     "report_issues": report.get("issues"), "report_duplicates": report.get("duplicates")}
check("ingestion_report_clean", not report.get("issues") and not report.get("duplicates"))

# --- 2. offline index: build twice in separate folders, compare
dim = load_embedding_config().dimension
builds = {}
for name in ("qdrant_a", "qdrant_b"):
    cfg = dataclasses.replace(config, path=out / name)
    with open_client(cfg.path) as client:
        index = CorpusIndex(client, cfg, FakeEmbedder(dimension=dim))
        res = index.build(chunks, corpus_sha)
        points, offset = [], None
        while True:
            batch, offset = client.scroll(cfg.collection, limit=256, offset=offset, with_payload=True, with_vectors=True)
            points.extend(batch)
            if offset is None:
                break
        builds[name] = {"result": dataclasses.asdict(res),
                        "ids": sorted(str(p.id) for p in points),
                        "dims": sorted({len(p.vector) for p in points}),
                        "payloads": {str(p.id): p.payload for p in points}}
a, b = builds["qdrant_a"], builds["qdrant_b"]
check("index_points_135", len(a["ids"]) == 135 and a["result"]["points"] == 135, a["result"])
check("vectors_768_dimensions", a["dims"] == [dim] == [768], a["dims"])
check("point_ids_derived_from_chunk_ids", set(a["ids"]) == {point_id(i) for i in ids})
check("point_ids_stable_across_builds", a["ids"] == b["ids"])
required = {"chunk_id", "source_id", "doc_id", "doc_ref", "title", "category", "asset_code", "asset_tags",
            "applies_to", "page_start", "page_end", "source_path", "text", "embedding_model", "embedding_dim",
            "corpus_sha256"}
missing_fields = sorted({f for p in a["payloads"].values() for f in required if f not in p})
check("payload_fields_present", not missing_fields, missing_fields or sorted(required))
by_chunk = {c.chunk_id: c for c in chunks}
mismatch = [pid for pid, p in a["payloads"].items()
            if p["source_id"] != by_chunk[p["chunk_id"]].source_id or p["corpus_sha256"] != corpus_sha
            or uuid.UUID(pid) != uuid.UUID(point_id(p["chunk_id"]))]
check("payloads_match_chunks", not mismatch, f"{len(mismatch)} mismatches")
check("fake_embedder_only", {p["embedding_model"] for p in a["payloads"].values()} == {FakeEmbedder(dimension=dim).model},
      sorted({p["embedding_model"] for p in a["payloads"].values()}))

# --- 3. retrieval probes (dense = fake hashed bag of words; hybrid = BM25 + dense + RRF + asset boost)
PROBES = [
    ("What are the lockout/tagout steps before pump maintenance?", "lockout-tagout", None),
    ("How do I replace the bearing on the centrifugal pump?", "manual-pump-cent", "PUMP-CENT"),
    ("The hydraulic press ram drifts down when it is stopped. What should I check?", "manual-hyd-press", "HYD-PRESS"),
    ("The chiller shows a low refrigerant pressure alarm. What does it mean?", "manual-chiller", "CHILLER"),
    ("What does a permit to work need before hot work starts?", "permit-to-work", None),
    ("How are spare parts reordered and who approves the purchase?", "spares-procurement", None),
]
cfg = dataclasses.replace(config, path=out / "qdrant_a")
probe_rows = []
with open_client(cfg.path) as client:
    index = CorpusIndex(client, cfg, FakeEmbedder(dimension=dim))
    retriever = rt.HybridRetriever.from_config(index=index)
    for question, expected, asset in PROBES:
        hyb = retriever.search(question, top_k=5)
        dense = index.search(question, top_k=5)
        filtered = index.search(question, top_k=5, asset_code=asset) if asset else []
        row = {"question": question, "expected_source": expected,
               "hybrid_top5": [{"rank": e.rank, "source_id": e.source_id, "chunk_id": e.chunk_id, "doc_ref": e.doc_ref,
                                "pages": [e.page_start, e.page_end]} for e in hyb.evidence],
               "hybrid_methods": list(hyb.methods), "detected_asset": hyb.detection.filter_code,
               "dense_top5": [{"source_id": h.source_id, "citation": h.citation, "score": round(h.score, 4)} for h in dense],
               "asset_filter": asset,
               "asset_filtered_sources": sorted({(h.asset_code, h.applies_to) for h in filtered}, key=str)}
        row["hybrid_expected_rank"] = next((e.rank for e in hyb.evidence if e.source_id == expected), None)
        row["dense_expected_rank"] = next((i + 1 for i, h in enumerate(dense) if h.source_id == expected), None)
        probe_rows.append(row)
        check(f"hybrid_top3::{expected}", row["hybrid_expected_rank"] is not None and row["hybrid_expected_rank"] <= 3,
              f"rank {row['hybrid_expected_rank']}")
        check(f"hits_carry_source_refs::{expected}", all(e.source_id and e.chunk_id and e.page_start is not None
                                                          for e in hyb.evidence) and all(h.citation for h in dense))
        if asset:
            check(f"asset_filter_only_class_or_general::{asset}",
                  filtered and all(h.asset_code in (asset, None) and (h.asset_code == asset or h.applies_to == "general")
                                   for h in filtered), row["asset_filtered_sources"])
results["retrieval"] = probe_rows
check("hybrid_uses_dense_and_lexical", all(set(r["hybrid_methods"]) >= {"dense", "lexical"} for r in probe_rows),
      sorted({m for r in probe_rows for m in r["hybrid_methods"]}))

# --- 4. paid calls
check("no_litellm_model_or_embedding_calls", sum(CALLS.values()) == 0, dict(CALLS))
results["litellm_call_attempts"] = dict(CALLS)

summary = {"ok": all(c["ok"] for c in checks.values()), "checks": checks, "results": results,
           "build_results": {k: v["result"] for k, v in builds.items()}}
(out / "c6_probe.json").write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")
for name, c in checks.items():
    print(("PASS " if c["ok"] else "FAIL ") + name + (f"  [{c['detail']}]" if c["detail"] not in ("", None) else ""))
print("OVERALL:", "PASS" if summary["ok"] else "FAIL")
sys.exit(0 if summary["ok"] else 1)
