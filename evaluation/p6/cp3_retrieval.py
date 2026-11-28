"""M4 P6 CP3: free retrieval comparison on the 36 development cases with the real E1-dev query vectors.

Four configurations over the same dataset, the same queries and the same metric functions as P2/P3
(``evaluation.metrics``; distinct documents in rank order, top 8 chunks):

* ``bm25``           — identifier-preserving BM25 only (dense leg off),
* ``dense``          — Gemini dense only (lexical leg and asset detection off),
* ``hybrid``         — P2 hybrid (RRF + capped asset boost),
* ``hybrid_rerank``  — P2 hybrid + P3 deterministic reranking (the configured pipeline).

Safety properties (no cost, no network):

* Query vectors come only from the verified E1-dev cache, replay-only: a cache miss raises (no embedder exists).
* Dense search runs on a fingerprinted COPY of the runtime index (``index_copy``); the runtime folder is never opened
  and its fingerprint is re-checked afterwards. Nothing is ever written to any collection.
* No configuration value is changed; the weak-evidence gate is evaluated with the configured thresholds and reported
  for information only.

Reports: ``evaluation/reports/rag_eval/<UTC stamp>_R-dev-CP3/`` (manifest, metrics, per-case rows, summary, leak
scan). Per-case rows hold case IDs and document slugs, never question text.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from capstone.rag import answer as an
from capstone.rag import rerank as rr
from capstone.rag.embeddings import load_embedding_config
from capstone.rag.index import CorpusIndex, load_index_config, open_client
from evaluation import metrics as m
from evaluation import rag_eval as r
from evaluation.p6 import harness as h
from evaluation.p6 import index_copy as ic
from evaluation.p6.query_cache import CachedQueryEmbedder, QueryEmbeddingCache

CONFIGS = ("bm25", "dense", "hybrid", "hybrid_rerank")
FOCUS_CASES = ("RAG-DEV-013", "RAG-DEV-024")
RUN_NAME = "R-dev-CP3"
TOP_K = 8


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relevant_docs(case: r.EvalCase, title_to_slug: Mapping[str, str]) -> list[str]:
    return [title_to_slug[t] for t in case.key.must_cite]


def expected_manual(case: r.EvalCase) -> str | None:
    """The asset manual that must rank first (P2/P3 definition: asset-specific factual/multi-hop cases)."""
    if (case.key.expected_asset_code and case.key.asset_variant != "invalid_tag"
            and case.key.category in ("factual", "multi_hop")):
        return r.manual_slug(case.key.expected_asset_code)
    return None


def score_ranking(ids: Sequence[str], relevant: Sequence[str], manual: str | None) -> dict[str, Any]:
    """Per-case scores for one ranked chunk-ID list (top 8). None where a metric does not apply."""
    docs = m.dedupe_slugs(ids)
    sops = [s for s in relevant if not s.startswith("manual-")]
    first = next((n for n, d in enumerate(docs, start=1) if d in set(relevant)), None)
    return {"docs": docs, "first_relevant_rank": first,
            "manual_first": m.correct_manual_first(ids, manual),
            "hit@1": m.hit_at_k(ids, relevant, 1), "hit@5": m.hit_at_k(ids, relevant, 5),
            "recall@5": m.recall_at_k(ids, relevant, 5), "recall@8": m.recall_at_k(ids, relevant, TOP_K),
            "rr": m.reciprocal_rank(ids, relevant),
            "sop@5": [s in docs[:5] for s in sops], "sop@8": [s in docs[:TOP_K] for s in sops],
            "missing@8": [s for s in relevant if s not in docs[:TOP_K]]}


def aggregate(rows: Sequence[Mapping[str, Any]], config: str) -> dict[str, Any]:
    """Totals for one configuration over the per-case rows produced by ``evaluate_cases``."""
    scored = [row[config] for row in rows]
    with_rel = [s for s, row in zip(scored, rows) if row["relevant"]]
    with_manual = [s for s in scored if s["manual_first"] is not None]
    multi = [s for s, row in zip(scored, rows) if row["category"] == "multi_hop"]
    sop5 = [x for s in scored for x in s["sop@5"]]
    sop8 = [x for s in scored for x in s["sop@8"]]
    latency = m.latency_summary([row["latency_ms"][config] for row in rows])

    def count(values: Sequence[float | None]) -> str:
        return f"{int(sum(v or 0 for v in values))}/{len(values)}"

    return {"correct_manual_first": count([s["manual_first"] for s in with_manual]),
            "hit@1": count([s["hit@1"] for s in with_rel]), "hit@5": count([s["hit@5"] for s in with_rel]),
            "recall@5": round(m.mean(s["recall@5"] for s in with_rel) or 0.0, 3),
            "recall@8": round(m.mean(s["recall@8"] for s in with_rel) or 0.0, 3),
            "mrr": round(m.mean(s["rr"] for s in with_rel) or 0.0, 3),
            "multi_hop_full@8": count([float(s["recall@8"] == 1.0) for s in multi]),
            "multi_hop_recall@8": round(m.mean(s["recall@8"] for s in multi) or 0.0, 3),
            "sop@5": f"{sum(sop5)}/{len(sop5)}", "sop@8": f"{sum(sop8)}/{len(sop8)}",
            "latency_ms": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in latency.items()}}


def build_retrievers(index: CorpusIndex, root: Path) -> tuple[dict[str, Any], rr.Reranker]:
    retrievers = h._retrievers(index, root)  # the same three P2 configurations the harness defines
    reranker = rr.Reranker(rr.load_rerank_config(root=root), lexical=retrievers["hybrid"].config.lexical)
    return retrievers, reranker


def evaluate_cases(cases: Sequence[r.EvalCase], retrievers: Mapping[str, Any], reranker: rr.Reranker,
                   title_to_slug: Mapping[str, str], answer_config: an.AnswerConfig,
                   clock=time.perf_counter) -> list[dict[str, Any]]:
    rows = []
    for case in cases:
        question = r.system_input(case)  # the question text only
        relevant = relevant_docs(case, title_to_slug)
        manual = expected_manual(case)
        ranked: dict[str, list[str]] = {}
        latency: dict[str, float] = {}
        for name in ("bm25", "dense", "hybrid"):
            start = clock()
            ranked[name] = [e.chunk_id for e in retrievers[name].retrieve(question, top_k=TOP_K)]
            latency[name] = (clock() - start) * 1000
        start = clock()
        ranked["hybrid_rerank"] = [i.chunk_id for i in rr.rerank_search(retrievers["hybrid"], reranker,
                                                                         question).items]
        latency["hybrid_rerank"] = (clock() - start) * 1000
        # Information only: the configured weak-evidence gate (thresholds unchanged) on the answer path's evidence.
        pool = rr.rerank_search(retrievers["hybrid"], reranker, question, top_k=reranker.config.candidates)
        evidence = an.select_evidence(list(pool.items), answer_config)
        best_dense = max((i.evidence.dense_score for i in evidence if i.evidence.dense_score is not None),
                         default=None)
        best_lexical = max((i.evidence.lexical_score for i in evidence if i.evidence.lexical_score is not None),
                           default=None)
        weak = ((best_dense is None or best_dense < answer_config.min_dense_score)
                and (best_lexical is None or best_lexical < answer_config.min_lexical_score))
        row: dict[str, Any] = {"case_id": case.key.case_id, "category": case.key.category,
                               "expected_behaviour": case.key.expected_behaviour, "relevant": relevant,
                               "expected_manual": manual,
                               "latency_ms": {k: round(v, 3) for k, v in latency.items()},
                               "answer_path": {"best_dense": None if best_dense is None else round(best_dense, 4),
                                               "best_lexical": None if best_lexical is None else round(best_lexical, 3),
                                               "weak_evidence_gate": weak}}
        for name in CONFIGS:
            row[name] = score_ranking(ranked[name], relevant, manual)
        rows.append(row)
    return rows


def gate_summary(rows: Sequence[Mapping[str, Any]], answer_config: an.AnswerConfig) -> dict[str, Any]:
    """How the configured weak-evidence thresholds behave on real vectors (no change is made)."""
    groups: dict[str, list[Mapping[str, Any]]] = {"answer": [], "not_answer": []}
    for row in rows:
        groups["answer" if row["expected_behaviour"] == "answer" else "not_answer"].append(row)
    out: dict[str, Any] = {"min_dense_score": answer_config.min_dense_score,
                           "min_lexical_score": answer_config.min_lexical_score}
    for name, group in groups.items():
        dense = [g["answer_path"]["best_dense"] for g in group if g["answer_path"]["best_dense"] is not None]
        out[name] = {"cases": len(group),
                     "best_dense_min": min(dense) if dense else None, "best_dense_max": max(dense) if dense else None,
                     "gate_fires": [g["case_id"] for g in group if g["answer_path"]["weak_evidence_gate"]]}
    return out


def _summary(manifest: Mapping[str, Any], metrics: Mapping[str, Any]) -> str:
    lines = [f"# CP3 retrieval comparison {manifest['run_id']}", "",
             f"- Status: {manifest['status']}; network attempts: {manifest['network_attempts']}; "
             f"paid requests: 0; cache hits/misses: {manifest['query_cache']['hits']}/"
             f"{manifest['query_cache']['misses']}",
             f"- Dataset: dev, {manifest['dataset']['cases']} cases, sha256 {manifest['dataset']['sha256'][:16]}...",
             f"- Dense leg: real {manifest['models']['embedding']} query vectors (E1-dev cache) on an index copy", "",
             "| Metric | " + " | ".join(CONFIGS) + " |", "|---|" + "---|" * len(CONFIGS)]
    for key in ("correct_manual_first", "hit@1", "hit@5", "recall@5", "recall@8", "mrr", "multi_hop_full@8",
                "multi_hop_recall@8", "sop@5", "sop@8"):
        lines.append(f"| {key} | " + " | ".join(str(metrics["configs"][c][key]) for c in CONFIGS) + " |")
    lines.append("| latency p50 ms | " + " | ".join(str(metrics["configs"][c]["latency_ms"].get("p50"))
                                                    for c in CONFIGS) + " |")
    return "\n".join(lines) + "\n"


def run(*, root: Path | None = None, reports_root: Path | None = None, runtime_index: Path | None = None,
        cache_path: Path | None = None, fake_cache: bool = False, network_attempts=lambda: 0,
        now: datetime | None = None) -> dict[str, Any]:
    """Run CP3 once and write its report folder. ``fake_cache`` is for tests only (FakeEmbedder-built cache)."""
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    reports_root = Path(reports_root) if reports_root is not None else root / h.REPORTS_ROOT
    index_config = load_index_config(root=root)
    runtime_index = Path(runtime_index) if runtime_index is not None else index_config.path
    emb = load_embedding_config(root=root)
    cache_path = Path(cache_path) if cache_path is not None else h._cache_path(reports_root, "dev", emb.model, False)
    if not cache_path.is_file():
        raise h.HarnessError(f"no E1-dev query cache at {cache_path.name}; CP3 never embeds")
    golden = r.load_golden(root=root)  # verifies the recorded golden checksum
    cases = r.load_dev(golden=golden, root=root)
    prints = h.fingerprints(root)
    cache_sha_before = _sha(cache_path)
    cache = QueryEmbeddingCache(cache_path, "dev", emb.model, emb.query_task_type, emb.dimension, fake=fake_cache)
    embedder = CachedQueryEmbedder(cache)  # replay only: no compute function, a miss raises CacheMiss
    answer_config = an.load_answer_config(root=root)
    title_to_slug = r.load_corpus(root=root).title_to_slug

    run_id, run_dir = h.create_run_dir(reports_root, RUN_NAME, now)
    started = datetime.now(UTC)
    status, error, rows, copy = "complete", None, [], None
    try:
        copy = ic.copy_runtime_index(runtime_index, run_dir, collection=index_config.collection)
        copy_config = copy.index_config(index_config)
        with open_client(copy_config.path) as client:
            retrievers, reranker = build_retrievers(CorpusIndex(client, copy_config, embedder), root)
            rows = evaluate_cases(cases, retrievers, reranker, title_to_slug, answer_config)
    except Exception as exc:  # recorded; nothing is retried
        status, error = "failed", f"{type(exc).__name__}: {str(exc)[:300]}"
    runtime_unchanged = copy.verify_source_unchanged() if copy is not None else None
    copy_info = copy.as_dict() if copy is not None else None
    if copy is not None:
        ic.remove_copy(copy, run_dir)

    with (run_dir / "per_case.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    (run_dir / "requests.jsonl").touch()  # CP3 sends nothing: the request log stays empty
    metrics: dict[str, Any] = {}
    if rows:
        metrics = {"configs": {c: aggregate(rows, c) for c in CONFIGS},
                   "focus_cases": {row["case_id"]: {c: {k: row[c][k] for k in ("docs", "first_relevant_rank",
                                                                               "recall@8", "missing@8")}
                                                    for c in CONFIGS} | {"relevant": row["relevant"]}
                                   for row in rows if row["case_id"] in FOCUS_CASES},
                   "weak_evidence_gate": gate_summary(rows, answer_config),
                   "denominators": {"cases": len(rows),
                                    "with_expected_documents": sum(bool(x["relevant"]) for x in rows),
                                    "asset_manual_first": sum(x["expected_manual"] is not None for x in rows),
                                    "multi_hop": sum(x["category"] == "multi_hop" for x in rows),
                                    "expected_sop_citations": sum(len(x["hybrid"]["sop@8"]) for x in rows)}}
    manifest: dict[str, Any] = {
        "run_id": run_id, "run": RUN_NAME, "checkpoint": "CP3", "mode": "offline-replay",
        "started": started.isoformat(timespec="seconds"), "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "status": status, "error": error, "paid_requests": 0, "network_attempts": network_attempts(),
        "dataset": {"name": "dev", "path": r.DEV_PATH.as_posix(), "sha256": prints["datasets"]["dev"],
                    "cases": len(cases)},
        "golden_sha256": prints["datasets"]["golden"], "fingerprints": prints,
        "models": {"embedding": emb.model, "task_type": emb.query_task_type, "dimension": emb.dimension},
        "query_cache": {"file": cache_path.name, "entries": len(cache), "hits": embedder.hits,
                        "misses": embedder.misses, "fake": fake_cache,
                        "sha256_before": cache_sha_before, "unchanged": _sha(cache_path) == cache_sha_before},
        "index_copy": copy_info, "runtime_index_unchanged": runtime_unchanged,
        "settings": {"top_k": TOP_K, "configs": list(CONFIGS),
                     "rerank": dataclasses.asdict(rr.load_rerank_config(root=root)),
                     "weak_gate": {"min_dense_score": answer_config.min_dense_score,
                                   "min_lexical_score": answer_config.min_lexical_score},
                     "changed": "nothing (read-only evaluation)"},
    }
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    if metrics:
        (run_dir / "summary.md").write_text(_summary(manifest, metrics), encoding="utf-8")
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    forbidden = h.evaluator_strings(cases, "")
    scan = h.leak_scan(run_dir, secrets=h.secret_values(root),
                       evaluator=[s for s in forbidden if not r.CASE_ID.fullmatch(s.upper())])
    (run_dir / "leak_scan.json").write_text(json.dumps(scan, indent=2), encoding="utf-8")
    manifest["leak_scan_clean"] = scan["clean"]
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return {"run_id": run_id, "run_dir": run_dir, "manifest": manifest, "metrics": metrics, "rows": rows}
