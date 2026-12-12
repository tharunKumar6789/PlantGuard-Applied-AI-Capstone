# M3 C6: real Qdrant index audit and real-vector retrieval replay (offline, 2026-12-12)

No paid call and no network access: the guard recorded 0 external connections. The runtime index `runtime/qdrant`
was never opened. It was copied byte for byte (SHA-256 of all three files equal before and after), and only copies
were queried. Queries used the **real Gemini query vectors** (`gemini/gemini-embedding-001`, RETRIEVAL_QUERY, 768
dimensions) cached by the 2026-11-18 and 2026-11-22 live evaluation runs (`evaluation/reports/rag_eval/query_cache/`).
The replay embeds nothing: a cache miss raises an error, and there were 0 misses. The tools are in `tooling/`
(run from the repository root as the working folder).

## Index audit (`real_retrieval.json` → `audit`)

- Collection `plantguard_corpus`: 135 points (SQLite `points` table: 135 rows), build status `complete`, expected
  points 135, distance Cosine.
- 135 vectors, all 768-dimensional, all finite, 135 distinct. Norms are 0.576 to 0.589: the vectors are truncated
  768-dimensional Gemini vectors and are not unit-normalised; Qdrant's cosine distance handles this.
- The collection validation rejects a fake embedder (`VectorIndexError`: the recorded model is
  `gemini/gemini-embedding-001`). The project's fake embedder reproduces 0 of 20 sampled stored vectors.
- Chunk IDs equal `data/processed/plantguard/chunks.jsonl` (135). Every point ID is derived from its chunk ID. The
  payload text equals the chunk text. The corpus SHA-256 equals the build's recorded `build_corpus_sha256`
  (`31507f07…afb3`).
- 32 payload fields on every point, including `source_id`, `title`, `doc_ref`, `section_heading`, `heading_path`,
  `asset_code`, `asset_tags`, `applies_to`, `page_start`, `page_end`, `content_sha256`, `embedding_model`,
  `embedding_dim` and `corpus_sha256`. 13 documents, 8 asset codes, 85 asset-class chunks and 50 general chunks.

## Retrieval (`real_retrieval.json` → `golden_replay`; `cp3/`; `asset_filter.json`)

- Golden set (20 cases, 16 with expected sources): dense hit@1 13/16, hit@5 15/16. Dense and hybrid top-8 rankings are
  **identical for 20/20 cases** to the live run `rag_eval/20261122T060936Z_R-golden`. Per-case rows hold case IDs,
  expected source slugs, top-8 chunk IDs, top-3 metadata and scores, with no question text. One miss: EV-901 (the
  lockout and permit standards are not in the dense top 8).
- Development set (36 cases) with the project's CP3 replay (`evaluation/p6/cp3_retrieval.py`): status complete,
  0 paid requests, 0 network attempts, 144 cache hits and 0 misses, runtime index unchanged, leak scan clean. Every
  quality metric for bm25, dense, hybrid and hybrid+rerank is identical to `rag_eval/20261118T091103Z_R-dev-CP3`; only
  latency differs.
- Asset-code metadata filter (17 dev cases with a valid asset code): with general SOPs, 17/17 return only that asset
  class or general chunks; own class only, 17/17. The expected equipment manual ranks first in 16/17.

## Limits

- The queries were embedded by Gemini in November and replayed here. This run shows the stored index and the
  retrieval code reproduce the recorded results; it is not a new live embedding call.
- The scores of unanswerable golden cases (0.69–0.75) overlap those of answerable cases, so a score threshold alone
  does not separate them.
- The real index is git-ignored runtime state, so a clean clone cannot rebuild it without paid embedding calls.
- Windows 11, CPython 3.13.14. Not an official reassessment. The folder is under the git-ignored `evaluation/reports/`,
  so it is tracked only if added with `git add -f`.
