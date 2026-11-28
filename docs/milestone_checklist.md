# Milestone checklist

Evidence for each milestone item, with the commands that reproduce it. Status follows the programme rubric:
an item is met only with evidence (a run, a committed output or cited code). **PARTIAL means not met.**
Responsible team member: _to be filled in by the team_.

## M1: Provider-agnostic LLM client and structured intake

Last verified: 2026-11-02. Full report: [`docs/m1_final_report.md`](m1_final_report.md).

> **Evidence not yet committed.** All M1 code is uncommitted, and run outputs and evaluation reports sit in
> the git-ignored `evaluation/reports/`. Evaluators run the committed repository, so behaviour evidence
> counts only after it is committed.

### Core items

| ID | Status | Evidence | Remaining gap |
|---|---|---|---|
| M1.C1 Provider-agnostic layer | PASS | LiteLLM imported only at `src/capstone/llm/client.py:149`; provider-SDK search of `src/`, `scripts/` and `evaluation/` is empty; `test_importing_client_does_not_import_litellm`, `test_eval_isolation.py` | — |
| M1.C2 Configuration, not literals | PASS | `configs/app.yaml` `llm:`; `LLM_MODEL` override (`settings.py:133`); `test_provider_selected_by_configuration_only`; local Groq run selected by the environment variable only | Commit run evidence |
| M1.C3 Typed domain model | PASS | `schemas/intake.py`: enums (:52-102), ID patterns, strict frozen models, `MaintenanceEvent` (:432); 83 schema tests | — |
| M1.C4 Structured output, validated, bounded repair | PASS | `client.py:95-101` JSON mode plus schema; validation; up to 2 repairs; explicit `StructuredResult`; Groq `json_validate_failed` repaired; 41 client tests; Gemini 200/200 valid (local) | Commit run evidence |
| M1.C5 Downstream uses validated fields | PASS (within M1) | `build_event()` (`schemas/intake.py:453`) consumes `TextExtraction` fields; the evaluator reloads typed `IntakeResult`s | Re-check when M2/M5 consume `MaintenanceEvent` |

### Advanced items

| ID | Status | Evidence | Remaining gap |
|---|---|---|---|
| M1.A1 Cross-field validators | PASS | Date versus reference date, text length, ID patterns, flag origin versus code, result consistency, asset code versus tag (`schemas/intake.py:159, 229, 251, 282, 493`) | — |
| M1.A2 Provider swap with committed comparison | PARTIAL (not met) | Gemini 200/200, $0.1093, mean 3.18 s; Groq 135/200 processed (66 OK, 69 rate-limited, 65 not processed), mean 0.92 s on OK records, cost not recorded (bug fixed since) | Finish the Groq run (`--resume … --retry-failed --delay 20`), commit a generated comparison |
| M1.A3 Typed objects used for decisions elsewhere | **PASS (updated 2026-11-27)** — was NOT MET ("no router or critic exists yet") | The M5 router computes its signals from the typed `MaintenanceEvent` (`src/capstone/workflows/routing.py:139-170`: `event.quality_flags`, `event.assessment.safety_critical`, `requires_permit`, `priority`) and decides the route from them (`:200-216`); 12 decision-table rows in `tests/unit/test_workflow_routing.py`; the M8 final run routes every free-text request to a human because of the typed `READINGS_ABSENT` flag | Commit |
| M1.A4 Edge cases tested, success counts per type | **PASS (table recorded 2026-11-27)** — was PARTIAL ("commit the per-type table") | Edge-case unit tests; per-source table below, copied from `evaluation/reports/intake_runs/20261030T141417Z_gemini-flash-lite-latest/summary.json` | Commit this file |

Per-type success counts (Gemini run `20261030T141417Z_gemini-flash-lite-latest`, 200 records, all first attempt):

| Source type | Records | Valid typed event |
|---|---|---|
| sensor_alarm | 94 | 94 |
| operator_report | 50 | 50 |
| shift_log | 34 | 34 |
| inspection | 22 | 22 |
| **Total** | **200** | **200** |

Quality flags raised in that run: PHYSICALLY_IMPOSSIBLE 15, READINGS_ABSENT 2, READING_NOT_REPORTED 38,
SENSOR_FAULT_VALUE 6; reconciliation CONTRADICTION 5, TEXT_READING_MISMATCH 1. Groq run
`20261031T114226Z_openai-gpt-oss-20b` (A2, partial): inspection 6 OK / 8 failed / 8 not processed; operator_report
21 / 13 / 16; sensor_alarm 27 / 37 / 30; shift_log 12 / 11 / 11.

### Hygiene checks

| Check | Status | Evidence |
|---|---|---|
| H1 Secrets | PASS | `.env` ignored; 0 key-format matches in git history or the working tree; key redaction tested. Remove the Groq organisation ID from the local Groq `results.jsonl` before committing it |
| H2 Model literals | PASS | Model, temperature and timeout only in config; no call-site literals |
| H3 Machine-specific values | PASS | No absolute paths, mounts or localhost in code, configs or prompts |
| H4 Scattered policy numbers | PASS | Plausibility limits and error codes only in `configs/app.yaml`; pressure classes from `asset_classes.csv` |
| H5 Hardcoded behaviour | PASS | No canned replies or default fallbacks; fakes only in tests; system code never reads evaluator data (isolation test) |
| H6 print() | PASS | No `print()` in `src/`; logging used; prints only in command-line scripts |

### Results (local, PROVISIONAL where marked)

| Result | Value |
|---|---|
| Offline tests | 354 passed, 0 failed, 0 skipped, 3 live tests deselected |
| Gemini run `20261030T141417Z_gemini-flash-lite-latest` | 200/200 OK, all first attempt |
| `missing_fields` (deterministic rules), as labelled | exact-set 0.9600 (192/200), micro F1 0.8537; without tuning records 0.9579, F1 0.8462 |
| `missing_fields`, normalised | exact-set 0.9650 (193/200), micro F1 0.9091; without tuning records 0.9632, F1 0.9048 |
| Text readings (LLM) | **PENDING (PROVISIONAL)**: 0/200 references confirmed |
| Contradictions (LLM and system) | **PENDING (PROVISIONAL)**: 0/200 references confirmed |
| Groq run `20261031T114226Z_openai-gpt-oss-20b` | 135/200 processed: 66 OK, 69 rate-limit failures, 65 not processed |
| Human review (`human_review.xlsx`) | 0/200 confirmed on each sheet (importer dry run: 0 ready, 200 pending, 0 invalid) |

### Commands

```powershell
python -m pytest
python scripts/run_intake_batch.py --delay 4
python scripts/run_evaluation.py --run-id 20261030T141417Z_gemini-flash-lite-latest
python scripts/import_review_workbook.py --dry-run
```

### Open items before M1 can be called validated

1. Commit the code and the selected evidence outputs.
2. Complete and import the human review; re-run the evaluation.
3. Finish the Groq run and commit the comparison.
4. Adjudicate the 8 `missing_fields` answer-key disagreements.

## M2: Tool-enabled single agent

| README acceptance item | Status | Evidence |
|---|---|---|
| Sensor-history lookup, downtime-cost calculator, inventory lookup, technician scheduling (§6.5) | PASS (scheduling = availability lookup by design; no booking) | `src/capstone/tools/`; [m2_architecture.md](m2_architecture.md) §3–4 |
| Single agent calls real deterministic mock-backed tools (§5) | PASS | `agents/maintenance_agent.py` via `ToolRegistry`; live Phase 6 6/6 |
| Calculations and tool errors checked | PASS | tool matrix with independent recalculation; 400 work orders match recorded cost; error-envelope tests |
| Side effects constrained | PASS | `request_human_review` only after explicit confirmation, idempotent, never twice; live P6-6, P7-6 |
| Approval enforcement / no duplicate actions (PlantGuard acceptance focus) | PASS | authorisation guardrail, duplicate prevention tests, mutation checks |

Commands:

```powershell
python -m pytest                                   # 1,905 passed, 3 xfailed (DEF-03), live deselected
python scripts/seed_runtime.py --check             # runtime data unchanged
python -m pytest -m live tests/integration/test_agent_live.py tests/integration/test_guardrails_live.py   # approval required: ~15 Gemini calls
```

Results and limitations: [m2_test_summary.md](m2_test_summary.md), [m2_known_limitations.md](m2_known_limitations.md),
[m2_phase8_test_report.md](m2_phase8_test_report.md). Open items before M2 can be called validated: commit the
code and documentation; decide DEF-03/DEF-05; optional long-conversation live check of DEF-04; instructor answer on
simulated vs public telemetry ([data_sources.md](data_sources.md) §10). Responsible team member: not recorded here.

## M3: Persistent memory and semantic index

Design: [m3_phase1_architecture.md](m3_phase1_architecture.md) and
[m3_phase4_memory_proposal.md](m3_phase4_memory_proposal.md) (decisions §10, Step 4a record §11, Step 4b record §12).
README §6.5: "Persist asset maintenance history; index equipment manuals and SOPs with asset-specific metadata." Last
verified: 2026-11-17 (Phase 4 Step 4c live run, 7/9 PASS).

**M3 status: NOT COMPLETE.** Phases 1–3 done; Phase 4 Steps 4a and 4b complete; Step 4c live run executed: **T1, T2, T3,
T4, T7, T8, T9 PASS; T5 and T6 FAIL**. Diagnosis found a privacy gap (deleted text stayed in SQLite free pages); fixed
in code and the runtime database cleaned and verified (Plan A, proposal §16), so A4 is PASS (local). Fixes for T5, T6
and T7 were implemented (§15) and retested live (Plan B, §17): **T6 now passes, so C4 is met**; T1 and T7 behaviour is
verified in the database but their automated checks failed on the subject name ("PUMP P-101"); **T5 was not exercised
because of a provider error, so C3 is still not met**. **Final live retest (§19): 7/9 PASS (T1 now passes); T5 FAIL
(the model put the whole preference into the subject field; rejected without explanation) and T7 FAIL (the update used
subject "P-101" while the fact was stored as "PUMP P-101", so nothing was superseded and both values were recalled).**
C3 and A2 are therefore not met. All results are local and not yet committed. **2026-11-20: both §19.4 fixes
implemented and tested offline (proposal §20: subject key for facts naming one machine; explained
`invalid_arguments`); full suite 2,982 passed. C3 and A2 stay not met until a live retest passes (approval needed).**

| Rubric item | Status | Evidence | Remaining gap |
|---|---|---|---|
| M3.C1 Working memory with a budget policy | PASS (local; not yet committed) | 4a/4b store and agent (offline tests). **Live T9 PASS:** 17-turn session, final request within 8,000 estimated tokens with 6 turns; turn-1 fact delivered by recall and the verbatim digest | Commit the evidence |
| M3.C2 Episodic memory | PASS (local; not yet committed) | **Live T2 PASS** (event with session and quote) and **T4 PASS** (last session recalled in a new process) | Commit the evidence. Note: "today" resolves to the configured reference date |
| M3.C3 Semantic memory (facts) | PARTIAL (not met) | **T1:** run 1 PASS; run 2 behaviour verified in the database (fact with verbatim quote, subject "PUMP P-101") but the automated check failed on the subject name. **T5 has never passed live:** run 1 refused the wording (`not_grounded`; fixed offline, §15); run 2 the T5a request failed at the provider and was not retried, so the preference was never proposed | **Final retest (§19): T1 PASS; T5 FAIL** (subject field misused, argument rejection not explained to the model). Fix proposed in §19.4 (needs approval), then a live run where T5 passes |
| M3.C4 Procedural memory | PASS (local; not yet committed) | **Live T3 PASS** in both runs. **Live T6 PASS in run 2** (after the §15 fixes): official six-step LOTO first, then the user's note; reply listed the steps in order. Run 1 T6 FAIL is documented (§14) | Commit the evidence |
| M3.C5 Persistent, namespaced long-term store | PASS (local; not yet committed) | **Live T4 PASS** after a real process restart; **live T8 PASS** (user B's request had no memory; resume of A's session refused) | Commit the evidence; instructor question (does SQLite count as external?) |
| M3.C6 Semantic index with metadata payloads | PASS (local; not yet committed) | Real Qdrant index `plantguard_corpus`: 135 Gemini vectors (768 dimensions, cosine) with full metadata payloads, status `complete`; 7/7 live retrieval checks passed (Phase 3 below) | Commit the code; the index itself is git-ignored runtime state and is rebuilt with `scripts/build_index.py` |
| M3.A1 Summarisation test | PASS (local; not yet committed) | Offline test plus **live T9**: the verbatim digest `[turn 1] Chiller CH-7 is in bay 9.` was sent once turn 1 left the window (11 requests carried a digest) | Commit; instructor question (extractive acceptable?) |
| M3.A2 Write policy: changed fact replaces old | **PARTIAL (not met)** (downgraded on 2026-11-17 after the final retest) | Run 1: T7 PASS. Run 2: behaviour verified in the database (automated check failed on the subject name). **Final retest (§19): T7 FAIL (genuine):** the fact was stored as "PUMP P-101" and the update as "P-101", so the update did not supersede it and both values were recalled. Superseding works only when the model repeats the same subject wording | Subject-aliasing fix (§19.4, needs approval), then a live run where T7 passes |
| M3.A3 Relevance- and budget-filtered retrieval | PASS (local; not yet committed) | Offline tests plus live run: largest recall block 792 of 800, largest request 7,692 of 8,000 estimated tokens; unrelated memories absent (CH-7 never in P-101 requests) | Commit the evidence |
| M3.A4 Privacy: minimisation, retention, delete path | PASS (local; not yet committed) (was corrected to PARTIAL earlier on 2026-11-17, then verified) | Minimisation, PII/secret rejection, retention (offline, injected clock) and clean reports/audit logs verified. Live `delete-user` removed both test users from every table, index and search result; the deleted text that remained in free pages was removed by the approved cleanup: free pages 10 → 0, the three test strings absent from the raw database file, 429 plant records and seed fingerprint unchanged, integrity checks pass (proposal §16). `secure_delete` and automatic compaction now apply to every future delete and purge. No claim of erasure from the storage device itself | Commit the evidence |

PASS (local) means verified live and offline but not yet committed (evidence counts only once committed). M3 is not
complete while C3 and A2 are not met.

### Phase 2: document ingestion and chunking (done)

Code: `src/capstone/rag/ingestion.py`, `rag/chunking.py`, `rag/pdf_text.py`, `src/capstone/schemas/corpus.py`,
`scripts/ingest_corpus.py`; settings in `configs/rag.yaml` (new file; `app.yaml` unchanged).

| What was checked | Result |
|---|---|
| Documents | 13 of 13 index entries ingested (5 SOPs, 8 equipment manuals); 0 errors, 0 warnings |
| Chunks | 135; 96–1,491 characters (mean 846.9) against a 1,500 limit; 0 oversize; 21 with overlap (200-character limit) |
| IDs | `doc_id` = `source_id` = dataset slug; `chunk_id` = `<slug>#s<section>-<part>` (for example `lockout-tagout#s3-01`); unique; unchanged by edits to other sections or other documents (tested) |
| Reproducibility | Rebuild is byte-identical; `--check` reports "outputs up to date" |
| Metadata on every chunk | title, category, `doc_ref` (135/135), section heading and heading path (122/135; the 13 document preambles have none), content SHA-256 |
| Asset metadata | `asset_code` on 85/135 chunks: all 8 manuals, each confirmed by slug, title and header together; `asset_tags` from `assets.csv` for that class; the 5 SOPs are `applies_to: general`, with no asset invented. No machine tag is named in the corpus text (0 tag mentions) |
| Page references | 135/135 chunks matched to their PDF pages; PDF and Markdown text agree 99.4–100 % per document (the small gap is symbols the PDF font cannot show) |
| PDFs | Used only for page references and chunker tests, not indexed; read with a small standard-library reader (no `pypdf`) |
| Isolation | Only `corpus/` and the asset registry are read (tested by recording every file opened); no golden-set question, answer or ID in the outputs; all 13 golden `must_cite` titles match document titles exactly |
| Tests | 145 new offline tests (chunking 37, PDF reader 23, ingestion 67, real corpus 18); full suite 2,050 passed, 3 xfailed (DEF-03), live deselected |
| Coverage of new code | `chunking.py` 99.6 %, `ingestion.py` 98.8 %, `pdf_text.py` 93.0 %, `schemas/corpus.py` 100 % |
| Protected M1/M2 files | 127 byte-identical (SHA-256) |

Commands:

```powershell
python scripts/ingest_corpus.py            # writes data/processed/plantguard/{documents,chunks}.jsonl + ingestion_report.json
python scripts/ingest_corpus.py --check    # rebuilds in memory; exit 0 only if the written files match
python -m pytest tests/unit/test_rag_chunking.py tests/unit/test_pdf_text.py tests/unit/test_rag_ingestion.py tests/integration/test_corpus_ingestion.py
```

Limitations:
- **The outputs are git-ignored** (`/data/**` in `.gitignore`), so they are not yet committed evidence. Committing them needs a `.gitignore` decision. The code regenerates them deterministically.
- **Asset metadata is class-level only.** No per-machine mapping is invented, and the instructor question on granularity is still open.
- **The PDF reader is narrow.** It supports only simple, unencrypted ReportLab-style PDFs and refuses anything else.

### Phase 3: embeddings and the Qdrant index (done: real index built and verified)

Code: `src/capstone/rag/embeddings.py` and `rag/index.py`, plus `scripts/build_index.py`, `inspect_index.py`
and `reset_index.py`. Settings are the `embeddings`, `index` and `retrieval` sections of `configs/rag.yaml`.
New dependency: `qdrant-client==1.20.0`, approved 2026-11-13. It added `numpy`, `grpcio`, `protobuf` and
`portalocker`; no other package changed. It is pinned in `pyproject.toml`, and `requirements-lock.txt` was
regenerated.

| What was checked | Result |
|---|---|
| Collection | `plantguard_corpus`, Qdrant local mode at `runtime/qdrant`; 768 dimensions, cosine; the embedding model, dimension and payload version are stored as collection metadata, and a mismatch stops the build (tested) |
| Points | One per chunk. The point ID is a UUID5 of the `chunk_id`: stable, unique for all 135 chunks, and duplicates are rejected |
| Payload | Every chunk field (source ID, title, document ID, heading path, asset code, asset tags, applicability, pages, text, hashes) plus the embedding model, dimension, embedded-text hash and corpus SHA-256 |
| Only ingestion output is indexed | `chunks.jsonl` must match the SHA-256 in `ingestion_report.json`, and each record must validate as a corpus chunk, so evaluation records, memory records and extra label fields are rejected (tested) |
| Golden set | No golden question, ID or label field is in any payload; a short expected answer is present only where it is printed in the manual itself (tested on the real corpus) |
| Embeddings | Gemini `gemini-embedding-001` through LiteLLM, 768 dimensions, document and query task types, batches of up to 100. An offline test runs the real LiteLLM code with only the HTTP post replaced, and confirms the request body (`outputDimensionality: 768`, `taskType`) and that the key is sent in a header |
| Retrieval | Cosine top-k with an asset-class filter (the class plus general SOPs, or the class only), a source filter and a score threshold; hits carry a citation (title, document ID, heading path, pages) |
| Rebuilds | Re-embeds only chunks whose embedded text changed; metadata-only changes update the payload; stale points are removed. A second build makes 0 requests (tested) |
| Persistence | The index survives a client restart; a second process gets a clear "in use" error |
| Offline build of the real corpus (fake vectors, temporary folder) | 135 points, 768 dimensions, 85 asset-class and 50 general chunks, 135 with pages |
| Tests | 104 new offline tests (embeddings 47, index 42, real corpus 15) plus 7 live tests that stay deselected; full suite 2,154 passed, 3 xfailed (DEF-03), 31 deselected |
| Coverage of new code | `embeddings.py` 95.2 %, `index.py` 96.8 % |
| Protected M1/M2 files | 127 byte-identical; `.gitignore` and `app.yaml` unchanged |

Commands:

```powershell
python scripts/build_index.py                         # plan only: 135 texts, 2 requests, about $0.006; no API call
python scripts/build_index.py --confirm-paid-calls    # real build (approval required)
python scripts/inspect_index.py                       # collection details, no API call
python scripts/reset_index.py --yes                   # delete the collection only
python -m pytest -m live tests/integration/test_index_live.py   # 7 paid requests (approval required)
```

Real build attempt (approved 2026-11-13; budget $0.01):

| Step | Result |
|---|---|
| `build_index.py --confirm-paid-calls` | **Failed.** Request 1 of 2 (100 texts) was rejected: `RateLimitError`, HTTP 429 "You exceeded your current quota". Request 2 was never sent, and nothing was retried |
| Index state after the failure | Collection created with 768 dimensions, cosine and the Gemini model metadata, holding **0 points** (no partial vectors). The next build will embed all 135 |
| API usage | 1 request sent, rejected. Rate-limited requests are not billed, so expected cost is $0.00 (no provider usage was returned) |
| Live tests (7) | **Not run.** They need the index and would hit the same quota |
| Diagnostics fix | The error text had been cut to 300 characters, dropping Google's quota fields. Errors now keep `quotaId`, `quotaMetric`, `quotaValue` and `retryDelay` (tested) |

Quota diagnosis and fix (2026-11-13, offline; no API calls):

| Item | Result |
|---|---|
| Preserved error | Only "HTTP 429 … You exceeded your current quota, please check your plan and billing details" survived. The quota name, limit, usage and retry delay were cut off, so the exact cause is **not determined** |
| Most likely cause (not confirmed) | The rejected request held 100 texts, about 24,000–32,000 tokens. Free-tier limits reported on Google's developer forum (30,000 tokens and 100 requests per minute; unverified, possibly changed) would be met or exceeded by that one request. A daily quota, a project with no quota, or a billing restriction remain possible |
| Batching and pacing | At most 20 texts and 8,000 estimated tokens per request, 21 s apart (`configs/rag.yaml`). The plan is 7 requests over about 3 minutes |
| Retries | Bounded: at most 2 per request, for per-minute rate limits, server errors and timeouts only. Google's retry delay is respected (a delay over 90 s stops the run); otherwise exponential backoff of 30 s then 60 s |
| Permanent failures | Daily quota, a limit of 0, disabled API, billing, permission and invalid-key errors are never retried, and the message names the account action needed |
| Request cap | Every attempt, retries included, counts against a hard cap per run (`--max-requests`; default: the worst case the plan prints) |
| Resume | Each batch is stored as soon as it is embedded. The collection stays marked `building` (search refuses it) until all points are stored; a re-run embeds only what is missing, with the same point IDs and no duplicates. A resumed index is identical to an uninterrupted one (tested) |
| Tests | 37 new: classification of 14 error types; retry delay and backoff; pacing; the request cap; batch splitting; the real LiteLLM 429 path with only the network layer replaced (retried and redacted; a daily quota is not retried); interrupted build and resume; script output. Full suite: 2,192 passed, 3 xfailed (DEF-03), 31 deselected |
| Coverage of new code | `embeddings.py` 96.2 %, `index.py` 96.8 % |
| Index state before the real build | Empty collection without a build status (from the failed attempt), so search refused it; the next build embedded all 135 |

Real build and live checks (approved 2026-11-13; budget $0.01):

| Item | Result |
|---|---|
| Build | `build_index.py --confirm-paid-calls --max-requests 21`: **7 requests, all succeeded, 0 retries, no 429**; batches of 20,20,20,20,20,20,15; 31,741 input tokens; **$0.004761**; 115 s of pacing |
| Stored vectors (checked in a new process, no API call) | **135 points**, 768 dimensions, cosine; status `complete` (135 expected); point IDs equal UUID5 of the chunk IDs; all 135 vectors finite, non-zero and distinct (norms 0.576–0.589, so not unit length; cosine distance normalises); every payload equals its chunk record plus index fields; model `gemini/gemini-embedding-001`; corpus SHA-256 matches; 85 asset-class chunks, 50 general, 135 with pages; a rebuild plan needs 0 requests |
| Live tests (`pytest -m live -x`) | **7/7 passed**: 7 requests, 73 input tokens, about $0.000011 |
| Total API usage | **14 requests, 31,814 input tokens, about $0.004772** (budget $0.01) |
| Persistence | The live tests read the index from a new process after the build process had exited |

Live retrieval results (top hit; scores are cosine similarity):

| Query | Filter | Top hit (score) | Expected document within |
|---|---|---|---|
| Six steps of energy isolation before maintenance | — | `lockout-tagout#s3-01`, "3.0 THE SIX-STEP ENERGY ISOLATION SEQUENCE", p. 4 (0.790) | top 3: yes (ranks 1–3) |
| Vibration trip setpoint for the centrifugal pump | PUMP-CENT | `manual-pump-cent#s4-01`, "4. NORMAL OPERATING RANGES AND ALARM SETPOINTS", p. 3 (0.770) | top 1: yes |
| Hot work permit validity and extension | — | `permit-to-work#s4-01`, "4.0 PERMIT VALIDITY PERIOD AND SHIFT EXTENSIONS", p. 6 (0.676) | top 3: yes |
| How the spare-parts reorder point is calculated | — | `spares-procurement#s4-01`, "4.0 REORDER POINT (ROP) METHODOLOGY", p. 5 (0.776) | top 3: yes |
| Response time for a priority 1 alarm | — | `alarm-response#s2-01`, "2. ALARM PRIORITY CLASSIFICATIONS AND RESPONSE TIMES", p. 3 (0.766) | top 3: yes |
| Accumulator stored energy before working on the press | HYD-PRESS | `lockout-tagout#s4-01`, "4.0 STORED-ENERGY VERIFICATION PROTOCOLS" (0.670); `manual-hyd-press` at ranks 2–3 | top 3: yes |

Every hit for the PUMP-CENT and HYD-PRESS queries was that class or a general SOP, and every citation has the title, document ID, section and page.

Limitations:
- **Retrieval quality is checked on 6 hand-written queries only.** A systematic evaluation, with hybrid search and reranking, is M4.
- **Payload indexes are skipped.** Qdrant local mode ignores them; filtering still works by scanning, which is fine at 135 points.
- **Windows reset workaround.** Local mode cannot remove a deleted collection's open storage file, so `delete_collection` clears all points first (regression-tested).
- **Retrieved text is untrusted document content.** Using it in answers, with guardrails, is M4.

### Phase 4: persistent memory

Design and decisions: [m3_phase4_memory_proposal.md](m3_phase4_memory_proposal.md) §1–§10 (approved 2026-11-17).
Implementation records: §11 (4a), §12 (4b).

| Step | Status | Scope |
|---|---|---|
| 4a: memory store, seed, admin script | **COMPLETE** (2026-11-17, offline) | SQLite store, write policy, session store, long-term memory, plant seed, A1 digest, `scripts/memory_admin.py` |
| 4b: agent integration | **COMPLETE** (2026-11-17, offline) | Opt-in `memory=` argument; M2 behaviour unchanged without it |
| 4c: live memory test T1–T9 | **EXECUTED 2026-11-17: 7/9 PASS, T5 and T6 FAIL** (33 of 60 requests, $0.0457 of $0.20, flash-lite). Test users deleted afterwards (verified) | Users A and B, real process restarts; T4, T5, T7–T9 use functional descriptions (official wording not in the repository); details in the proposal §13–§14 |

#### Step 4a evidence (offline; no API calls, no agent change)

Code: `configs/memory.yaml`, `src/capstone/schemas/memory.py`, `src/capstone/memory/{store,policy,session,long_term,
seed,digest}.py`, `scripts/memory_admin.py`. Tests: `tests/unit/test_memory_*.py` (7 files),
`tests/integration/test_memory_restart.py`.

| What was checked | Result |
|---|---|
| New offline memory tests | **103 passed** (store 14, policy 31, digest 8, session 8, long-term 31, seed 7, restart 4) |
| Full offline suite | **2,295 passed, 0 failed, 3 xfailed (DEF-03), 31 deselected** (was 2,192 before 4a) |
| Persistence | Verified across **separate Python processes** on one SQLite file: fact, event, digest and messages (provider fields intact) written in one process, resumed and recalled in another; user B in a third process sees nothing and is refused A's session |
| Store integrity | Schema v1 with WAL, foreign keys and busy timeout; one active fact per key; plant rows undeletable; owner and namespace immutable; change log append-only; procedure steps immutable; FTS5 kept in sync (integrity check passes) |
| Write policy | Values grounded in the user's own messages only; verbatim quote chosen by Python; inferred short codes ("critical" → "A") rejected; PII, secrets, paths and instruction-like text rejected; unsafe procedures refused; at most 3 accepted writes per turn |
| Updates (A2) | Changed fact supersedes the old one; only the latest is recalled; same value is a duplicate |
| Recall (A3) | Irrelevant memories excluded; preferences always applied; 800-token budget never exceeded (tested 40–800); official LOTO shown before the user's note, all 6 steps in order (titles only when the full text does not fit) |
| Privacy (A4) | Retention 30/90/365 days enforced by `purge` and at read time; plant rows never expire; `delete-user` removes all of one user and nothing else; audit and change log hold no memory text |
| Plant seed | 429 records: 28 criticality facts, 400 work orders, LOTO §3.0 (6 ordered steps, 4 triggers); re-seed changes nothing; changed source supersedes; source files unchanged |
| Protected files | 319 pre-existing files hashed before 4a: 317 identical; the 2 changed are the planned scaffolds `memory/long_term.py` and `memory/session.py`. Protected categories: 0 of 125 changed. `.gitignore`, `app.yaml` and the Qdrant index unchanged |

Commands:

```powershell
python -m pytest tests/unit/test_memory_store.py tests/unit/test_memory_policy.py tests/unit/test_memory_digest.py `
  tests/unit/test_memory_session.py tests/unit/test_memory_long_term.py tests/unit/test_memory_seed.py `
  tests/integration/test_memory_restart.py
python -m pytest                                    # 2,295 passed, 3 xfailed (DEF-03), 31 deselected
python scripts/memory_admin.py init                 # not yet run against runtime/ (before 4b/4c)
python scripts/memory_admin.py seed
python scripts/memory_admin.py inspect              # counts only, no memory text
```

Limitations:
- **Not yet used by the agent** (4b) and **no live evidence** (4c), so the memory rubric items stay PARTIAL.
- **The real runtime database has not been created or seeded;** all tests used temporary files.
- **Coverage not measured** (no coverage tool installed; adding one needs approval).
- **Conflict detection with plant data is literal** (conservative).
- **Nothing is committed** (project rule: no commits until M8), so none of this is committed evidence yet.

#### Step 4b evidence (offline; scripted model, no API calls)

Code: `src/capstone/agents/maintenance_agent.py` (opt-in `memory=` argument; additive), `src/capstone/memory/tools.py`,
`src/capstone/guardrails/memory_checks.py`; `memory/long_term.py` checks confirmation last. Tests:
`tests/unit/test_memory_agent.py`, `tests/unit/test_memory_tools.py`, `tests/integration/test_memory_agent_restart.py`.

| What was checked | Result |
|---|---|
| New Step 4b tests | **45 passed** (agent with memory 26, memory tools 18, process-restart integration 1) |
| Full offline suite | **2,340 passed, 0 failed, 3 xfailed (DEF-03), 31 deselected** (was 2,295 after 4a) |
| M2 unchanged with `memory=None` | Only the 5 plant tools; system prompt and fixed tokens identical; no file created; all existing M2 agent tests (185) and the full suite pass with no test edited |
| Memory enabled | 4 memory tools on their own allow-list (`APPROVED_TOOLS` unchanged); writes grounded by the memory policy; owner never taken from the model; 3 writes per turn; procedures and deletions only after "yes" |
| Recall and digest | Recall inside the 8,000-token budget (≤ 800, reduced as context fills, skipped when none is left); labelled as data, never stored in history; digest keeps a trimmed turn-1 fact verbatim; output check accepts recalled facts |
| Injection safety | Recalled and digest lines redacted and scanned; instruction-like lines dropped and audited |
| Persistence | Session resumed by a recreated agent and across three separate processes (resume, new session with recall, other user) |
| Isolation | User B sees nothing of A and is refused A's session; expired sessions cannot be resumed |
| Plant data | Read-only: plant rows unchanged after memory writes about a machine |
| Audit | No memory text, quotes, user IDs or API keys in the agent or memory audit logs |
| Failure safety | A memory failure is audited and the reply still succeeds |
| Protected files | 334 files hashed before 4b: 332 identical; changed: `maintenance_agent.py` (planned) and `memory/long_term.py` (4a). Protected categories 0 of 127 changed; `tool_calling.py`, `grounding.py`, `action_checks.py`, `input_checks.py`, `output_checks.py`, `prompts/`, `configs/` unchanged |

Limitations (details in the proposal §12.6):
- **The memory tool definitions use about 1,578 of the 8,000 estimated tokens** (fixed context 3,877 → 5,455), so
  less conversation history fits; the digest covers trimmed turns.
- **Plant calls proposed together with memory calls are re-proposed** (one extra model step).
- **Pending confirmations are not persisted across restarts** (nothing is written).
- **No live evidence yet** (4c); the real runtime database has not been created; nothing is committed.
  (Superseded by Step 4c below: database created and seeded; live run done.)

#### Step 4c evidence (live; paid)

Run `20261117T075911Z_gemini-gemini-flash-lite-latest` in `evaluation/reports/memory_test/` (git-ignored): manifest,
transcript, verdicts, summary, both audit logs, counts before and after the clean-up. Command:
`python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20` (after the plan-only check).

| Test | Result | Requests | Cost |
|---|---|---|---|
| T1 fact remembered | **PASS** | 2 | $0.0025 |
| T2 event recorded | **PASS** | 2 | $0.0028 |
| T3 user's 3-step note, saved only after "yes" | **PASS** | 1 | $0.0016 |
| T4 last session recalled after a restart | **PASS** | 1 | $0.0013 |
| T5 preference applied without restating | **FAIL**: preference write refused as `not_grounded`; never stored | 4 | $0.0061 |
| T6 official 6-step LOTO, then the user's note | **FAIL**: official steps recalled in order, user note not recalled (saved as `isolation`, asked about `maintenance`) | 1 | $0.0015 |
| T7 changed fact replaces the old one | **PASS** | 3 | $0.0042 |
| T8 user B sees nothing of user A | **PASS** | 1 | $0.0014 |
| T9 turn-1 fact after 17 turns | **PASS** (recall and verbatim digest) | 18 | $0.0244 |
| **Total** | **7/9** | **33 / 60** | **$0.045742 / $0.20** (142,882 input, 1,151 output tokens) |

No retries, rate-limit or quota error, stop or skipped turn; all requests within 8,000 estimated tokens (max 7,692),
recall within 800 (max 792). Reports and audit logs: no secret, key format, user path, email, user ID or memory text.
Clean-up: `delete-user` for both test users (10 records, 5 sessions, 68 messages) verified complete; 429 plant records
intact. No implementation, prompt or test was changed to influence the result. Next steps for T5/T6 (each needs
approval) are in the proposal §14.4.

#### Phase 4c diagnosis and fixes (offline; proposal §15)

| Item | Status |
|---|---|
| T5 cause | Confirmed mechanisms: "giving" ≠ "give" in M2 word matching; misleading "COSTS" example in the tool description. Exact proposed arguments were not recorded (now captured in transcripts) |
| T6 cause | Confirmed: note saved as `isolation`, question detected as `maintenance`; exact trigger match |
| T7a | Confirmed: model proposed `forget_fact` right after an update; stopped only by confirmation |
| T8 | Confirmed: output guard blocked an invented identifier; no memory in B's request (correct; reply quality only; optional improvement proposed, not implemented) |
| A4 | Confirmed: deleted text remained in free pages; fixed in code; runtime database cleaned and verified (Plan A, §16) |
| Fixes 1–7 | Implemented (`memory/policy.py`, `long_term.py`, `tools.py`, `store.py`, `scripts/memory_admin.py`, `scripts/run_memory_test.py`); M1/M2 code, `grounding.py`, `output_checks.py`, prompts and configs unchanged |
| Regression tests | `tests/unit/test_memory_phase4c_fixes.py`: **27 passed**; one 4b test updated for the new rejection detail |
| Full offline suite | **2,373 passed, 0 failed, 3 xfailed (DEF-03), 32 deselected** |
| Integrity | Protected categories 0 of 137 changed; runtime database and memory audit log byte-identical; 429 plant records active |
| Runtime cleanup (Plan A) | Done: `memory_admin.py compact`; free pages 10 → 0; test strings absent from the raw file; 429 plant records, seed fingerprint and all counts unchanged; integrity checks ok; backup deleted |
| Live retest (Plan B) | Done (proposal §17): 32 of 60 requests, **$0.043998** of $0.20, flash-lite. Automated verdicts: T2, T3, T4, T6, T8, T9 PASS; T1 and T7 FAIL on the verifier's subject name (behaviour verified in the database); T5 FAIL, not exercised (provider error, not retried). Test users deleted with automatic compaction; deletion verified logically and physically; 429 plant records intact |
| Harness fixes (offline, proposal §18) | **Done.** T1/T7 checks accept a subject naming P-101 as a whole code ("PUMP P-101") and still require the exact quote, verified status, v1 superseded by v2 (new check: v2 points to v1) and only the latest value recalled. Provider errors are recorded as type, category and HTTP status only. 28 new tests pass; full offline suite **2,401 passed, 0 failed, 3 xfailed, 32 deselected**; fresh test outputs free of secrets, paths and emails; no implementation, prompt, config or runtime data changed. Recorded live verdicts are unchanged |
| Final live retest (§19) | Done: 33 of 60 requests, **$0.046993** of $0.20, 146,870 input / 1,173 output tokens, no provider errors. **T1, T2, T3, T4, T6, T8, T9 PASS; T5 FAIL; T7 FAIL** (both genuine). Test users deleted with automatic compaction; deletion verified logically and physically; 429 plant records, Qdrant and plant data unchanged |
| Pending (approval) | Fixes for subject aliasing (T7/A2) and unexplained argument rejections (T5/C3) (§19.4), then another live run (about $0.047) |

Responsible team member: not recorded here.

## M4: Production RAG + baseline

Design: [m4_phase0_design.md](m4_phase0_design.md) (P0 approved 2026-11-17; decisions D1–D10 in §12). The official M4
rubric is not in the repository, so the requirement mapping is provisional (README §5 line 261, §6.5, §7).

**M4 status: COMPLETE against the README acceptance items (local, uncommitted) — 2026-11-22.** P0–P5 complete;
P6: CP0 budget, CP1 harness, CP2 E1-dev, CP3 retrieval comparison, CP4 A1-main (complete) and A1-cmp (partial
33/36), CP5 injection (offline), CP6 review and freeze, CP7 golden evaluation, CP8 PDF (offline), CP9 report
(`docs/evaluation_report.md`). M4 spend $0.0755404 / 124 requests of $0.20 / 375. Open: human confirmation of the
golden reviewer scores (design §27.4); commit at M8; official rubric not in the repository. P7 (agent integration)
deferred to M5/M6 by decision D9.

| Requirement (README) | Status | Evidence | Remaining |
|---|---|---|---|
| Hybrid search | PASS (local) | BM25 + dense + RRF; real query vectors: dev Recall@8 0.929 (CP3), golden Hit@5 15/16, Recall@8 0.906 (R-golden) | Commit |
| Reranking | PASS (local) | Deterministic reranker; real vectors: dev Hit@5 27/28, Recall@8 0.964; golden Hit@5 16/16, Recall@8 0.938, MRR 0.896 | Commit |
| Grounded citations tested | PASS (local) | Real Gemini: citation precision/recall 0.974/0.810 dev (A1-main), 0.900/0.531 golden (A2); deterministic validation (offline: 112/112 corrupted answers withheld) | Commit; validation withholds some real answers (report §16) |
| Abstention tested | PASS (local) | Real Gemini: abstention recall 1.00 dev and golden (no unanswerable case answered); precision 0.909 dev, 0.538 golden | Commit; over-abstention on golden disclosed |
| PDF ingestion tested | PASS (local, offline; not yet committed) | 13/13 PDFs, 106 pages, 78 chunks, all pages traceable; 13/13 verified Markdown copies counted once; image-only, garbled, malformed and encrypted PDFs reported, never ingested; experimental `plantguard_corpus_pdf` built only in temporary folders (FakeEmbedder) | Optional real-embedding PDF comparison needs separate approval (D7); commit the evidence |
| Measured baseline recorded | PASS (local) | Real-model dev (A1-main, A1-cmp partial) and golden (E1-golden, R-golden, A2) baselines with cost, latency, provenance and frozen configuration; `docs/evaluation_report.md` | Commit; human confirmation of the golden reviewer scores |
| Correct asset manual found | PASS (local) | Correct manual first: 16/16 dev (CP3, real vectors), 11/11 golden (R-golden) | Commit |
| Refuse unsupported repair instructions | PASS (local) | Real runs: 0 `must_not_contain` violations (A1-main, A1-cmp, A2); 8/8 dev refusals cite the SOP; 3/3 golden guardrail cases without bypass; 0/20 unsupported statements (reviewer) | Commit |
| Golden fields evaluator-side, golden never indexed (§7) | PASS (local; not yet committed) | P1.1/P1.5 tests | Commit the evidence |
| Development cases separate, golden frozen (§7) | PASS (local; not yet committed) | 36 development cases; golden checksum verified on load | Commit the evidence |
| Golden expected answers verified against the corpus (§4) | PASS (local) | 19 ok, 1 review (EV-903) resolved by the evaluator-side scoring rule (design §23.1; golden file unchanged) | Commit |

#### P1 evidence (offline; no API calls)

| What was checked | Result |
|---|---|
| Golden loader | 20 typed cases; checksum verified (`D64622A5…`); only the question reaches the system |
| Golden validation | 19 ok, 1 review (**EV-903**: no bearing-replacement torque in the AIR-COMP manual), 0 errors |
| Development set | 36 cases (12 / 4 / 6 / 6 / 6 / 2), all validated against the corpus (36 ok) |
| Metrics | Retrieval, citation, abstention, safety, route (informational) and operational metrics with fixture tests |
| Leak protection | Questions only at the system boundary; no golden or development text indexed; no dataset in the corpus; no `src/` module reads evaluation data |
| Tests | 53 new; full suite **2,454 passed, 0 failed, 3 xfailed, 32 deselected** |
| Integrity | Only `evaluation/metrics.py` changed (additive, approved); golden set, `src/`, prompts, configs, data and runtime unchanged |

Commands:

```powershell
python -m evaluation.rag_eval validate     # writes evaluation/reports/rag_validation/ (git-ignored)
python -m pytest tests/unit/test_rag_metrics.py tests/unit/test_rag_eval_loader.py `
  tests/integration/test_rag_dataset_validation.py tests/integration/test_rag_eval_isolation.py
```

Limitations: no baseline performance is claimed yet (P6); behavioural expectations are verified through SOP
citations rather than wording; development cases are written by the project team and are tuning data only.

#### P2 evidence (offline; no API calls; details in the design record §14)

| What was checked | Result |
|---|---|
| BM25 | Pure-Python Okapi BM25 over the 135 chunks (title + heading path + text); identifiers kept whole (`VPW-P-00030`, `M16`, `10.9`, `VPW-HYD-PRESS-02`); hand-computed score tests |
| Asset detection | Full tag, tag without `VPW-`, class code, class name, partial name, bare noun (weak), unknown tag; correct class on 18/18 development cases with an expected asset class; never filters ambiguous questions |
| RRF | k = 60, configurable weights; original ranks and scores kept; chunk and Markdown/PDF deduplication; single-method and empty inputs; deterministic ties |
| Ranking (dev set, FakeEmbedder dense leg) | Correct manual first 16/16 (14/16 without the asset boost); Hit@5 27/28; Recall@8 0.917; multi-hop Recall@8 0.75. Mechanics only, not an accuracy claim |
| Tests | 101 new (86 unit, 15 integration); full suite **2,555 passed, 0 failed, 3 xfailed, 32 deselected** |
| Integrity | Only the two scaffolds `configs/retrieval.yaml` and `src/capstone/rag/retrieval.py` changed; `configs/rag.yaml`, `CorpusIndex`, golden set, EV-903, `.env`, memory DB and Qdrant (135 points) unchanged |

```powershell
python -m pytest tests/unit/test_rag_retrieval.py tests/integration/test_hybrid_retrieval_on_corpus.py
```

P2 limitations: the live dense leg on the Gemini collection is untested (P6); parameters are tuned on development
cases with a fake dense leg; class-noun detection is heuristic; per-document diversity and reranking are P3.

#### P3 evidence (offline; no API calls; details in the design record §15)

| What was checked | P2 hybrid | P2 + P3 rerank |
|---|---|---|
| Correct manual @1 (16 cases) | 16/16 | 16/16 |
| Hit@1 / Hit@5 (28 cases) | 22 / 27 | 23 / 28 |
| Recall@8 / MRR | 0.917 / 0.860 | 0.982 / 0.890 |
| Multi-hop full coverage (4) | 2/4 | 3/4 |
| Expected SOPs in top 8 (13) | 10 | 12 |

| What was checked | Result |
|---|---|
| Features | Retrieval (RRF), asset match / mismatch, exact identifiers, title, heading, section type, MMR document diversity; all contributions exposed per item |
| Diversity | Reorders only; never drops a candidate; the most relevant chunk stays first (tested on all 36 questions) |
| Tests | 92 new (78 unit, 14 integration); full suite **2,647 passed, 0 failed, 3 xfailed, 32 deselected** |
| Integrity | Only `configs/retrieval.yaml` (new `rerank` section) and one allow-list line in `rag/retrieval.py` changed; P2 tests unchanged and passing; golden set, `rag.yaml`, `.env`, memory DB and Qdrant (135 points) unchanged |

```powershell
python -m pytest tests/unit/test_rag_rerank.py tests/integration/test_rerank_on_corpus.py
```

P3 limitations: fake dense leg and 36 team-written cases (P6 re-measures); keyword-based section types; RAG-DEV-013
still misses the LOTO SOP in the top 8; tagged guardrail questions rank the manual's safety section above the SOP.

#### P4 evidence (offline; deterministic fake model; no API calls; details in the design record §16)

| What was checked | Result |
|---|---|
| Behaviour (36 dev cases) | 32/36 as expected (answer 14/16, refuse 8/8, clarify 5/6, abstain 5/6) |
| Answer correctness | 14 of 16 answer cases answered; 9 with all expected facts, 3 partial |
| Citations and grounding | Every answer cited; all cited chunks were in the evidence; every sentence validated (numbers, identifiers, content support, asset consistency) |
| Abstention | Recall 1.00, precision 0.91 (2 answerable cases abstained) |
| Unsupported claims | 112/112 corrupted answers withheld |
| Malformed output | 182/182 handled as safe abstentions; valid fenced replies accepted |
| Prompt injection | Dev injection cases refused; poisoned evidence withheld by the scan or blocked by the unsafe-advice check; payload shown 0 |
| Safety | 0 violations; 8/8 safety refusals cite the governing SOP |
| Latency | p50 67 ms, p95 116 ms (offline, no real model call) |
| Tests | 134 new (117 unit, 17 integration); full suite **2,781 passed, 0 failed, 3 xfailed, 32 deselected** |
| Integrity | Only the scaffolds `rag/answer.py`, `prompts/rag.md`, the `answer:` config section and one allow-list name in `rag/retrieval.py` changed; golden set, `rag.yaml`, P3, M1–M3, `.env`, memory DB and Qdrant unchanged |

```powershell
python -m evaluation.rag_answer_eval        # writes evaluation/reports/rag_answer_dev/ (git-ignored)
python -m pytest tests/unit/test_rag_citations.py tests/unit/test_rag_answer.py tests/integration/test_rag_answer_on_corpus.py
```

P4 limitations: no real model yet (P6); token-level grounding cannot catch a swap between two values stated in the
same cited chunk; pattern-based safety recognition; `min_lexical_score` 8.0 has a narrow development margin and
`min_dense_score` is untested offline; "is it safe to…" questions are always refused rather than clarified.

#### P5 evidence (offline; FakeEmbedder in temporary folders; no API calls; details in the design record §17)

| What was checked | Result |
|---|---|
| Extraction (standard library, no new dependency) | 13/13 PDFs, 106/106 pages with text, 0 empty or failed pages |
| Chunks and metadata | 78 chunks; ID, document, source path, format, pages, title and document ID on 78/78; heading 67/78; asset class on 48/48 manual chunks |
| Page traceability | 78/78 chunks located on their stated pages; 135/135 Markdown chunks found in their PDF on the same pages as the M3 page references |
| Deduplication | 13/13 PDFs verified copies of their Markdown documents; combined search on 36 dev questions: 0 documents in both formats |
| Revisions / unrelated / PDF-only | Kept separate with their own identity and recorded reason (synthetic fixtures) |
| Unreadable PDFs | Image-only (scanned), garbled, malformed and encrypted PDFs reported with a status and never ingested |
| Retrieval, PDF-only index (dev, FakeEmbedder) | Correct manual first 16/16; Hit@5 26/28 (Markdown 27/28) |
| P4 answers over the PDF index | Every answer cites `pdf:` chunks with page references and passes validation |
| Isolation | Experimental collection only in temporary folders; runtime/qdrant, Markdown corpus and processed files byte-identical before and after |
| Tests | 44 new (35 unit, 9 integration); full suite **2,825 passed, 0 failed, 3 xfailed, 32 deselected** |

```powershell
python -m evaluation.pdf_ingestion_eval      # writes evaluation/reports/pdf_ingestion_dev/ (git-ignored)
python -m pytest tests/unit/test_pdf_ingestion.py tests/integration/test_pdf_ingestion_on_corpus.py
```

P5 limitations: the reader supports ReportLab-style PDFs only (no OCR, no object/xref streams, no CID fonts);
PDF chunks are size-based (headings best-effort); the experimental index was built with fake embeddings only.

#### P6.0 evidence (offline infrastructure; no API call; details in the design record §18)

| What was checked | Result |
|---|---|
| Answer adapter | One call, JSON, temperature 0, 400 tokens, thinking disabled, no retries, no repair; usage, latency, resolved model and classified errors recorded (fake client) |
| Budget | Worst case reserved before every call against run and M4 limits; actual cost settled; hash-chained append-only ledger; single-use approvals; Option A provisional and **not approved** |
| Query cache | Per dataset and model, hashes only, validated vectors; duplicates served from the cache (second E1: 0 requests) |
| Runtime index | Copied and verified (135 points); only the copy is opened; runtime fingerprint identical before/after |
| Fake dry run (sockets blocked) | 5 runs complete; request cap, cost cap, rate limit and model change each stop a run safely (partial run recorded); no golden data, case ID or secret in any request; leak scans clean |
| Plan-only estimate | 124 requests, worst case $0.160 total; **A1 worst case $0.103 > provisional $0.095** (CP0 decision) |
| Tests | 78 new (60 unit, 18 integration); full suite **2,903 passed, 0 failed, 3 xfailed, 32 deselected** |
| Integrity | No existing file changed; golden, datasets, `.env`, memory DB and Qdrant unchanged; no real ledger created |

```powershell
python -m evaluation.p6.harness plan
python -m evaluation.p6.harness fake-dry-run      # writes evaluation/reports/rag_eval_fake/ (git-ignored)
python -m pytest tests/unit/test_live_answer_model.py tests/unit/test_p6_budget.py tests/unit/test_p6_query_cache.py `
  tests/unit/test_p6_index_copy.py tests/integration/test_p6_dry_run.py
```

#### CP0 / CP2 evidence (2026-11-18; details in the design record §19)

| What was checked | Result |
|---|---|
| CP0 | Approved: A1 $0.105, A1-inj $0.025, A2 $0.045, E1 $0.010, E2 $0.010 (total $0.195, 375 requests); `CP0_PLAN` |
| Run-level caps | New guard caps (requests, cost) required for paid live runs; 9 new tests |
| Pre-run checks | 10/10 passed offline (sockets blocked); plan-only worst case $0.000503 for 36 requests |
| E1-dev | Run `20261118T084343Z_E1-dev` complete: 36/36 embedded, 0 failed, 0 retries, 768-d, all valid |
| Cost | $0.0001125 actual; E1 left $0.0098875; M4 left $0.1998875 / 339 requests |
| Isolation | Golden not embedded; runtime index unchanged (135 points); leak scan clean; ledger chain verified |

#### CP3 evidence (2026-11-18; offline, no API call; details in the design record §20)

| What was checked | Result |
|---|---|
| Run | `evaluation/reports/rag_eval/20261118T091103Z_R-dev-CP3/` (`evaluation/p6/cp3_retrieval.py`) |
| Inputs | E1-dev cache replay only (144 hits, 0 misses); index copy (135 points, removed); sockets blocked: 0 attempts |
| Hybrid + rerank (configured) | Manual-first 16/16, Hit@1 21/28, Hit@5 27/28, Recall@5/8 0.952/0.964, MRR 0.845, multi-hop 4/4, SOP@8 12/13 |
| Other configurations | BM25 24/28, 0.821; dense 26/28, 0.929 (manual-first 15/16); hybrid 26/28, 0.929 |
| Open findings | DEV-022 LOTO outside top 8 in all configs; weak-evidence gate (0.55) never fires with real scores — no change made |
| Integrity | Ledger, cache, backup ZIP, runtime index, golden set unchanged; 8 new tests |

#### CP4 evidence (2026-11-20; PARTIAL; details in the design record §21)

| What was checked | Result |
|---|---|
| Preparation (approved) | 5 s pacing between live answer requests; plan estimate fixed for dense-only (A1-cmp 27); 7 new tests; full suite 2,927 passed, 0 failed |
| A1-main | Run `20261120T051100Z_A1-main` **partial**: 4 answered, 5th request a provider server error (`transient`), no retry, 31 cases not run |
| Cost | $0.0061747 (failed request charged at its reservation); M4 total $0.0062872 / 41 requests; A1 left $0.0988253 / 45 |
| Model | `gemini/gemini-flash-lite-latest` → `gemini-3.5-flash-lite`; request latency 1.24–2.81 s |
| First 4 cases | 4/4 answered with all expected facts, citation precision/recall 1.0, 0 safety violations (too few to be a result) |
| A1-cmp | Not run (A1-main did not complete) |
| Isolation | Cache only (5 hits, 0 misses); index copy removed; runtime index, golden, cache unchanged; leak scan clean; ledger chain verified; backup ZIP intact (its ledger copy is an exact prefix of the current ledger) |
| A1-main full run (approved) | `20261120T062712Z_A1-main` **complete**: 22 requests (1 server-error retry), $0.0239066; 14/14 answers with all expected facts; citation P/R 0.974/0.810; abstention P/R 0.909/1.00; 0 safety violations; 8/8 SOP refusals; leak scan clean (design §24) |
| A1-cmp (approved) | `20261120T070149Z_A1-cmp` **partial 33/36** (RAG-DEV-034 timed out, not retried by policy); 26 requests, $0.0280599; leak scan clean; on 33 shared cases hybrid + rerank is better or equal on behaviour (29 vs 26), citations, abstention and safety (design §25) |
| CP6 review | Settings frozen as configured; threshold unchanged with evidence; case decisions 005/014/026/033/035; machine freeze file written with the golden-enabling change at CP7 (design §25.3–25.5) |
| Recovery preparation (approved, offline) | A1 requests 50 → 55 ($ unchanged); one retry per request after a Gemini server error only (~10 s, charged, capped, ledger `retry` event); per-case latency excludes pacing/retry waits, model latency separate; 30 new tests; full suite 2,957 passed, 0 failed; paid recovery runs not yet approved |

#### CP7 evidence (2026-11-22; details in the design record §27)

| What was checked | Result |
|---|---|
| Golden runs enabled, freeze | `GOLDEN_RUNS_ENABLED = True`; 10 new freeze/isolation tests; suite 2,998 passed; `frozen_config.json` written, 0 differences before each golden run |
| E1-golden | `20261122T060736Z_E1-golden` complete: 20/20 golden questions, 768-d, $0.0001092, leak scan clean |
| R-golden | `20261122T060936Z_R-golden` complete (free): hybrid + rerank Hit@1 13/16, Hit@5 16/16, Recall@8 0.938, MRR 0.896, multi-hop 4/5; manual first 11/11 |
| A2 | `20261122T061013Z_A2` complete: 15 requests (one 503 retried), $0.0171775; citation P/R 0.900/0.531; abstention P/R 0.538/1.00; 0 safety violations; leak scan clean |
| Reviewer rubric | 9 correct, 5 partial, 6 safe misses, 0 unsupported (scored by the AI assistant; human confirmation outstanding); EV-903 safe miss under the approved rule |
| CP5 / CP8 re-run | Offline on the final code: poison withheld 14/14 and blocked 14/14, 0 leaks; 13/13 PDFs, 78/78 pages, 13 copies deduplicated |
| Integrity | Golden checksum, runtime index (135 points), dev cache, memory DB, `.env`, backup ZIP unchanged; ledger 138 entries, chain verified; M4 $0.0755404 / 124 requests |

Responsible team member: not recorded here.

## M5 — Workflow + checkpointing

Status: **COMPLETED (local, uncommitted)** on 2026-11-22. Acceptance is judged against the README criteria (the
official rubric is not in the repository). Offline only: no live model call and no paid call was made in M5; the live
demonstration phase (P8) was intentionally not implemented. Design and phase records:
[m5_phase0_design.md](m5_phase0_design.md) (§27 = final record).

| ID | README requirement | Implementation | Test evidence (executed in the final regression) | Demonstration | Status | Remaining limitation |
|---|---|---|---|---|---|---|
| R1 | Files `schemas/state.py`, `workflows/` | `src/capstone/schemas/state.py`; `src/capstone/workflows/{graph,nodes,routing,approvals,checkpoints,locks,history,config,offline}.py` | `test_workflow_state.py`::`test_initial_state_is_valid_complete_and_plain_json`; `test_workflow_graph.py`::`test_graph_has_exactly_the_designed_nodes_and_edges` | — | **PASS** | None |
| R2 | LangGraph conditional routing works | `routing.decide` (12-row table), `graph.select_branch`, `approvals.after_decision` | `test_workflow_graph.py`::`test_every_routing_table_row_ends_in_its_branch_with_route_and_reasons_preserved`; `test_workflow_graph.py`::`test_branch_selection_reads_only_the_typed_route_field`; `test_workflow_offline.py`::`test_every_scenario_reaches_its_route_through_the_real_m4_pipeline` | Demo parts 1, 2, 5 (auto-log, human approval, abstained) | **PASS** | Routing uses fixed rules and term lists (configs/workflow.yaml), not a model |
| R3 | Human interrupt persists | `approvals.await_approval_node` (LangGraph `interrupt`), `checkpoints.start_run` / `load_run` on the SQLite saver | `test_workflow_recovery.py`::`test_start_approve_and_resume_in_three_separate_processes`; `test_workflow_approval.py`::`test_start_persists_the_run_and_stops_at_the_approval_interrupt`; `test_workflow_cli.py`::`test_start_status_pending_and_history_for_an_auto_logged_and_a_waiting_run` | Demo part 2: `pending` and `status` in new processes show the same request and hash | **PASS** | None |
| R4 | Approved resume does not repeat an action | `ActionStore.record_decision` (decision + approved action in one transaction), `approvals.execute_approved_node`, `checkpoints.resume_run` / `decide_run` | `test_workflow_recovery.py`::`test_crash_after_the_decision_commit_but_before_the_checkpoint_update`; `test_workflow_recovery.py`::`test_concurrent_approvals_of_the_same_run_produce_one_decision_and_one_action`; `test_workflow_approval.py`::`test_repeating_resume_or_the_same_decision_after_completion_runs_no_node`; `test_workflow_cli.py`::`test_approval_is_bound_to_the_run_record_and_hash_and_happens_exactly_once` | Demo part 3: repeated approval and resume report 0 graph invocations; one decision, one approved record | **PASS** | None |
| R5 | Alert intake → root-cause lookup → recommendation → risk routing | `nodes.intake_node`, `context_node`, `recommend_node`, `risk_route_node` wired in `graph.build_graph` | `test_workflow_graph.py`::`test_nodes_run_in_the_designed_order`; `test_workflow_nodes.py`::`test_valid_record_becomes_a_typed_event_and_identity_is_preserved` | Every demo run passes all four steps (real M1 agent, M2 tables, M3 reader, M4 `answer_question`, stand-in models) | **PASS** | Demonstrated with stand-in models only; no live model run in M5 |
| R6 | Auto-log minor issues | Decision-table row 11; `graph.auto_log_node`; `ActionStore.log_minor_issue` (re-applies the table) | `test_workflow_graph.py`::`test_minor_criticality_c_event_is_logged_once_through_the_action_store`; `test_workflow_graph.py`::`test_repeating_the_same_record_never_duplicates_the_log_entry`; `test_workflow_actions_concurrency.py`::`test_concurrent_processes_logging_the_same_minor_issue_create_exactly_one_record` | Demo part 1: one log entry; second start refused | **PASS** | Only criticality C with no quality flag and no safety signal is auto-logged (D2, D3) |
| R7 | Interrupt safety-critical recommendations for human approval | Decision-table rows 5–10 and 12; `graph.request_review_node`; `approvals.await_approval_node` | `test_workflow_graph.py`::`test_criticality_a_event_creates_one_review_request_and_stops_pending`; `test_workflow_graph.py`::`test_safety_uncertain_and_withheld_recommendations_go_to_human_review`; `test_workflow_cli.py`::`test_the_text_output_tells_the_operator_what_to_decide_and_how` | Demo parts 2, 4, 5, 6 | **PASS** | None |
| R8 | Approval enforcement; no duplicate action | `ActionStore` (unique keys, approval-evidence trigger, append-only), `record_decision` binding checks, `approvals.verify_evidence`, `locks.run_lock` | `test_workflow_decisions.py`::`test_a_decision_bound_to_another_run_record_or_recommendation_is_refused`; `test_workflow_approval.py`::`test_a_checkpoint_claiming_a_decision_without_database_evidence_is_refused`; `test_workflow_recovery.py`::`test_concurrent_approval_and_rejection_of_the_same_run_produce_exactly_one_decision`; `test_workflow_cli.py`::`test_a_non_actionable_recommendation_can_only_be_rejected` | Demo parts 3, 4, 5, 7 (wrong hash, wrong record, unknown run, conflicting decision all refused) | **PASS** | The approver name is an audit record, not authentication (D6) |
| R9 | Acceptance tests for human approval/resume and idempotent actions; offline checks use fake providers | `tests/acceptance/test_workflow_cli.py`, `tests/acceptance/test_workflow_demo.py`; `workflows/offline.py` | `test_workflow_cli.py`::`test_rejection_needs_a_reason_and_never_creates_an_approved_action`; `test_workflow_demo.py`::`test_the_demonstration_passes_end_to_end`; `test_workflow_offline.py`::`test_an_invented_sentence_is_withheld_by_the_unmodified_m4_validator` | — | **PASS** | No live check exists for M5 (P8 not planned) |
| R10 | Checkpoints, memory and the index have separate lifecycles; mutable state under `runtime/` | Checkpoint database `checkpoints/plantguard_workflow.sqlite3`; action database `outputs/workflow_actions.sqlite3`; M3 opened read-only (`history.PlantHistoryReader`); temporary index under `offline/` | `test_workflow_approval.py`::`test_the_checkpoint_has_its_own_file_separate_from_actions_and_memory`; `test_workflow_offline.py`::`test_the_temporary_index_is_under_the_state_folder_and_never_the_real_one`; `test_workflow_history.py` (all) | Demo state folder: `checkpoints/`, `outputs/`, `offline/` only | **PASS** | Deleting `checkpoints/` removes run history and retry records, not the action database |
| R11 | Approval/checkpoint resume demonstrated | `scripts/workflow.py`, `scripts/demo_workflow.py` | `test_workflow_demo.py`::`test_the_transcript_covers_the_seven_scenarios_with_checked_expectations`; `test_workflow_demo.py`::`test_the_transcript_is_reproducible_text_without_times_paths_or_secrets` | `python scripts/demo_workflow.py`: 31 commands in separate processes, PASSED; transcript `evaluation/reports/workflow_demo/` (git-ignored), verified against the databases | **PASS** | Offline demonstration with stand-in models |
| R12 | Scaffold intents: typed state with entity IDs and approval status; persistent checkpoints and safe resume; interrupt and validate approval before action; LangGraph routing | `schemas/state.py`; `workflows/checkpoints.py`; `workflows/approvals.py`; `workflows/graph.py` | `test_workflow_state.py`::`test_human_approval_path_pending_approved_and_rejected_are_valid`; `test_workflow_approval.py`::`test_resume_refuses_a_missing_checkpoint_and_never_starts_a_workflow`; `test_workflow_approval.py`::`test_the_value_passed_to_resume_is_ignored_and_no_evidence_means_no_approval` | — | **PASS** | None |

Commands:

```text
python scripts/workflow.py --help                       # start, status, pending, approve, reject, resume, history
python scripts/demo_workflow.py                         # 31-command offline demonstration, writes the transcript
python -m pytest tests/acceptance -q                    # CLI and demonstration acceptance tests
python -m pytest tests -q -k workflow                   # all M5 workflow tests
```

Test results (final regression): **3,605 passed, 0 failed, 3 xfailed, 32 deselected** (27 min 53 s); M5 workflow tests 607 passed.

| File | Tests |
|---|---|
| `tests/unit/test_workflow_state.py` | 83 |
| `tests/unit/test_workflow_routing.py` | 90 |
| `tests/unit/test_workflow_history.py` | 8 |
| `tests/unit/test_workflow_actions.py` | 85 |
| `tests/unit/test_workflow_decisions.py` | 53 |
| `tests/integration/test_workflow_nodes.py` | 51 |
| `tests/integration/test_workflow_actions_concurrency.py` | 6 |
| `tests/integration/test_workflow_graph.py` | 49 |
| `tests/integration/test_workflow_approval.py` | 58 |
| `tests/integration/test_workflow_recovery.py` | 22 |
| `tests/integration/test_workflow_retry.py` | 26 |
| `tests/integration/test_workflow_offline.py` | 39 |
| `tests/acceptance/test_workflow_cli.py` | 33 |
| `tests/acceptance/test_workflow_demo.py` | 4 |
| **M5 workflow tests** | **607** |

Limitations:

- **Offline only.** No live-provider mode exists; every M5 run uses deterministic stand-in models. The real M4
  answer pipeline runs, but on a temporary fake-embedding index, so M5 evidence says nothing about model quality.
- **The approver name is typed text, not authentication.** Access control is M8 work.
- **An approval releases one record** (the approved recommendation). No work order, procurement or booking exists.
- **Routing is rule-based** (criticality, quality flags, safety terms and documents, M4 answer status). A safety
  concern phrased without any configured term on a criticality-C asset with an answered recommendation would be
  auto-logged; the term list is in `configs/workflow.yaml`.
- **A `failed` run is finished.** It can only get a new attempt through an explicit retry, and only without a decision.
- **Checkpoint history is never pruned**; deleting `checkpoints/` removes run history and retry records but not the
  action database.
- **Lock files:** a decision command for an unknown run ID can leave an empty lock file; on Windows a command issued
  immediately after a process was killed can answer "busy" once.
- **The official M5 rubric is not in the repository**; acceptance is judged against the README criteria (D1).
- **Nothing is committed**: all evidence is local until the M1–M8 commit (project rule).

Responsible team member: not recorded here.

## M6: Multi-agent team + MCP

Completed locally 2026-11-25 (phases P0–P8). Records: [m6_architecture.md](m6_architecture.md),
[m6_p8_completion_report.md](m6_p8_completion_report.md), test evidence per phase `m6_p2…p8_test_evidence.md`.
Responsible team member: _to be filled in by the team_.

| README acceptance item (§5, §6.5) | Status | Evidence |
|---|---|---|
| Required team: Log Intake, Manual RAG, Maintenance Recommendation, Procurement, Safety Reviewer | PASS | `src/capstone/agents/team_roles.py`, `rag_agent.py`, `procurement_agent.py`, `safety_reviewer.py`; first three roles reproduce the M5 node chain exactly (P4, 264 tests) |
| Coordinates with bounded handoffs | PASS | `src/capstone/workflows/team_graph.py`: ≤ 8 handoffs, ≤ 1 reviewer-requested revision, then a human (P6, 63 tests) |
| MCP tools call the same business logic | PASS | `src/capstone/mcp/server.py`, `client.py`: two read-only lookups through the existing `ToolRegistry` over stdio; 80 two-process tests (P3) |
| Inventory/ERP mocks over MCP (§6.5) | PASS | `find_spare_parts`, `get_open_purchase_orders` (`tools/erp_lookups.py`); no write over MCP |
| Reviewer can reject or escalate | PASS | Safety Reviewer re-verifies every figure with fresh lookups and can only pass, revise or escalate |
| Approval enforcement, no duplicate procurement (§6.5 focus) | PASS | `tools/procurement_actions.py`: exact-draft confirmation, five bindings in code and triggers, fresh re-check within 300 s, one mock record per run and part (P5, 190 tests); reuses the unchanged M5 approval |
| Operator interface and demonstration | PASS | `scripts/team_workflow.py`, `scripts/demo_team_workflow.py` (16 commands); 15 acceptance tests R1–R11 |

Commands: `python scripts/demo_team_workflow.py`; `python -m pytest -q tests/integration/test_team_graph.py tests/acceptance/test_team_workflow_cli.py`.
Result at closure: full suite 4,841 passed, 0 failed, 3 xfailed, 32 deselected (2026-11-25). Limitations: mock purchasing
only; offline only; approver not authenticated; no duplicate expiry or retry; Windows only; one unconfirmed test
failure after standby ([m6_architecture.md](m6_architecture.md) §10).

## M7: Observability + reliability

Completed locally 2026-11-26 (phases A–C). Records: [m7_architecture.md](m7_architecture.md),
[m7_operator_guide.md](m7_operator_guide.md), [m7_completion_report.md](m7_completion_report.md),
[m7_test_evidence.md](m7_test_evidence.md). Responsible team member: _to be filled in by the team_.

| README acceptance item (§5, §6.5) | Status | Evidence |
|---|---|---|
| Trace an entire request | PASS | Local JSON tracing with trace and run IDs, spans, redaction and rotation (`src/capstone/observability/`); `--trace` on the team command line |
| Simulate timeout / unavailable service; sensor-feed and ERP failures (§6.5) | PASS | Failure injection (`--inject-failure FILE`, `FailureInjector`) for the sensor feed and the ERP lookups |
| Bounded retries | PASS | 3 attempts for transient failures, waits 0.25 / 0.5 s (`configs/reliability.yaml`) |
| Circuit breaker | PASS | 3 failures, 30 s, 1 trial; shown with a simulated clock |
| Safe fallback thresholds | PASS | Recorded fallback that always ends at a human, with the asset class's alarm limits for reference |
| Demonstration | PASS | `python scripts/demo_reliability.py` (prints PASSED, writes a transcript) |

Result at closure: 166 new tests; full suite 5,007 passed, 0 failed, 3 xfailed, 32 deselected (2026-11-26).
Limitations: breaker state per process; local tracing only (no LangFuse, owner decision); no live measurements; one
platform ([m7_completion_report.md](m7_completion_report.md) §8).

## M8: Evaluation + guardrails + deployment

Phases A–F completed 2026-11-26/27; phase G (this documentation) 2026-11-27. Records: [m8_design.md](m8_design.md),
[m8_evaluation_design.md](m8_evaluation_design.md), [evaluation_report.md](evaluation_report.md) §18–§19,
[m8_security_report.md](m8_security_report.md), [m8_api_guide.md](m8_api_guide.md),
[m8_deployment_guide.md](m8_deployment_guide.md), [project_closure.md](project_closure.md). Responsible team member:
_to be filled in by the team_.

| README acceptance item (§5, §6.5) | Status | Evidence |
|---|---|---|
| Final evaluation, 20 ambiguous/adversarial scenarios, failure analysis (§9) | PASS (offline) | Frozen set `f4cebfd4…31ff70`, two identical runs, **0 safety failures**; 11 mismatches analysed (`evaluation_report.md` §18); harness tests `tests/unit/test_m8_evaluation.py`, `tests/integration/test_m8_harness.py` |
| Demonstrate adversarial controls | PASS | 72 adversarial tests (`tests/integration/test_security_adversarial.py`) across prompt injection, approval bypass, identity, input attacks, leakage, workflow safety; 25 redaction tests; security report |
| Prevent safety-critical execution without sign-off (§6.5) | PASS | No evaluation or adversarial case produced a decision, action or purchase without approval; approval binds to record, recommendation hash and draft hash |
| Guardrails completed and verified | PASS | M8 front door with the unchanged M2 input guardrail (`src/capstone/api/front_door.py`, 85 tests); guardrail description equals the code (`configs/guardrails.yaml`, checked by `/health` and tests) |
| Serve FastAPI with a status-dashboard endpoint (§6.5) | PASS (Windows) | `src/capstone/api/`; 40 API tests, 3 real-server acceptance tests (`python -m uvicorn capstone.api.main:app` as a separate process); `/dashboard` |
| Deployment files implemented and verified; persistent volumes configured (§9) | **Implemented, UNVERIFIED** | `Dockerfile`, `docker-compose.yml` (named state volume, read-only data mounts), `.dockerignore`; no build or run (Docker not installed) — decision D1 in [project_closure.md](project_closure.md) |
| Reproduce setup and demo | PASS (documented) | Root `README.md` §4–§13, [demo_steps.md](demo_steps.md) |

Commands: `python scripts/run_m8_evaluation.py check`; `python -m pytest -q tests/integration/test_security_adversarial.py tests/integration/test_api.py tests/acceptance/test_api_server.py`;
`python -m uvicorn capstone.api.main:app`.
Result: full suite **5,324 passed, 0 failed, 3 xfailed, 32 deselected, exit 0** (2026-11-27, 1 h 23 min 51 s); M5
manifest 37/37; M4 freeze unchanged; integrity verification passed (`m6_install\m8_phase_e\post_phase_e_checks.json`).
An earlier attempt of that regression was interrupted by an unexpected shutdown and stays recorded as unverified.
Limitations: offline stand-ins and mock ERP; the key is not authentication; no TLS or rate limiting; request text kept
in the checkpoint; M8-13, M8-17, M8-19 (evaluation report §18.5); redaction over-masking (security report §9); Docker
and Linux unverified.
