"""Scratch tool: asset-code metadata filter on the real index copy, real cached dev query vectors (replay only)."""
import dataclasses, json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from capstone.rag.embeddings import load_embedding_config
from capstone.rag.index import CorpusIndex, load_index_config, open_client
from evaluation import rag_eval as r
from evaluation.p6.query_cache import CachedQueryEmbedder, QueryEmbeddingCache
index_path, cache_file, out_file = map(Path, sys.argv[1:4])
root = Path.cwd(); emb = load_embedding_config(root=root)
config = dataclasses.replace(load_index_config(root=root), path=index_path)
golden = r.load_golden(root=root); cases = r.load_dev(golden=golden, root=root)
embedder = CachedQueryEmbedder(QueryEmbeddingCache(cache_file, "dev", emb.model, emb.query_task_type, emb.dimension))
rows = []
with open_client(index_path) as client:
    index = CorpusIndex(client, config, embedder)
    for case in cases:
        code = case.key.expected_asset_code
        if not code or case.key.asset_variant == "invalid_tag":
            continue
        q = r.system_input(case)
        own = index.search(q, top_k=8, asset_code=code, score_threshold=0.0)
        only = index.search(q, top_k=8, asset_code=code, include_general=False, score_threshold=0.0)
        expected_manual = r.manual_slug(code)
        rows.append({"case_id": case.key.case_id, "asset_code": code,
                     "with_general_ok": all(h.asset_code == code or h.applies_to == "general" for h in own),
                     "own_only_ok": bool(only) and all(h.asset_code == code for h in only),
                     "top1_source": own[0].source_id if own else None, "expected_manual": expected_manual,
                     "top1_is_manual": bool(own) and own[0].source_id == expected_manual,
                     "top1_citation": own[0].citation if own else None, "top1_score": round(own[0].score, 4) if own else None})
summary = {"cases": len(rows), "with_general_ok": sum(x["with_general_ok"] for x in rows),
           "own_only_ok": sum(x["own_only_ok"] for x in rows), "top1_is_manual": sum(x["top1_is_manual"] for x in rows),
           "cache_hits": embedder.hits, "cache_misses": embedder.misses}
out_file.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
print(json.dumps(summary)); print(json.dumps(rows[:3], indent=1))
