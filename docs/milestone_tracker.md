# PlantGuard milestone tracker (M1–M8)

Consolidated status against the repository's acceptance map (README §5 and §6.5). Detailed evidence stays in
[milestone_checklist.md](milestone_checklist.md) and the design records it links. The official rubric is **not** in
the repository, so no rubric-only items are listed. **PASS (local)** = verified on the development machine; the code and
the tracked evidence were committed in `d7f369b` on 2026-11-28 (the root README §10 lists which run folders are tracked).

> **Current status (2026-12-13):** this page keeps its historical rows. The current per-item status is in
> [docs/independent_audit_20261213.md](independent_audit_20261213.md) (66 PASS, 0 PARTIAL, 11 BLOCKED) and the update
> note at the top of this page; where a row below says PARTIAL or "not committed", that audit supersedes it.

Last updated: **2026-12-09**. Full offline suite: **5,344 passed, 0 failed, 3 xfailed (DEF-03), 32 deselected (live)**,
exit 0, 42 min 31 s (2026-11-28; the phase G run of 2026-11-27 gave 5,324 passed before the AI4I tests were added; an
earlier attempt was interrupted by an unexpected shutdown and stays unverified). M5 manifest 37/37; M4 freeze unchanged.
Git: HEAD `d7f369b` (2026-11-28), committed and pushed to the project repository; `presentation/` is not tracked. Finding status and open decisions: [project_closure.md](project_closure.md).

> **Update 2026-12-12 (completion pass, not officially reassessed).** The evaluator feedback items for M3–M8 were worked on locally: M3.C4 reply fix and committed A1 evidence; M5.C1 audit-list reducers; M5/M6 process-level kill-and-resume transcripts with MCP lookups (exactly one purchase record); the `erp://suppliers` MCP resource read by Procurement; M6 team rationale; M7 model spans with tokens and cost, pseudonymous user and session IDs, a per-run KPI table and a seeded with/without-wrappers comparison; an M8 LLM-judge metric (implemented and tested offline; the live run awaits approval) and a reproducibility re-run of the frozen evaluation. The official marks are unchanged. One matrix with official status, local status, tests, evidence and remaining limitations: [final_status_20261212.md](final_status_20261212.md).

> **Update 2026-12-13 (validation, local only).** Full test suite from fresh clones with no API key and no network: without the data package 4,670 passed, 0 failed, 0 errors (skips with reasons); with the data package 5,735 passed, 0 failed, 0 errors; on Linux in a container 5,735 passed, 0 failed, 0 errors. Two pre-existing defects found by the clean clones were fixed (test skip markers; a missing committed transcript). The Docker image was built and the 11 deployment checks were run. Evidence: `evaluation/reports/final_validation_20261213/`. The 32 paid live tests were not run. **Final regression at the last code commit `24d09de`:** without the package 4,678 passed, with it 5,744 passed on Windows and 5,744 on Linux, 0 failed, 0 errors in all three; Docker image rebuilt at `24d09de`, checks 1–10 PASS (details: `docs/independent_audit_20261213.md` §9).

> **Update 2026-12-13, paid validations (owner-approved, $0.218084 of a $0.30 cap, including the M7 live trace).** M3 T1–T9 on `gemini-flash-lite-latest`: run 1 8/9 PASS, T6 FAIL on the note's label (fixed in `6ed045b`); T6 PASS on the real model in runs 2 and 3; run 3 (with a new output check, `24d09de`) T1–T7 and T9 PASS, T8 INCONCLUSIVE without any leak. M8 LLM judge on the 20 golden cases: 20/20 judged (EV-011 hit a provider 503 in part 1, was not retried automatically, and was judged by one separate call in part 3). M8 re-score after one change: both runs 36/36 judged (behaviour appropriate 33/36 baseline, 29/36 dense-only). Independent re-check of all 77 checklist items, revised after an independent evaluator re-check: 66 PASS, 0 PARTIAL, 11 BLOCKED (no stated reason), 0 FAIL (local; not officially reassessed): [independent_audit_20261213.md](independent_audit_20261213.md).

## Summary

| Milestone | Status | Main open items |
|---|---|---|
| M1 Provider-agnostic intake | **PASS (local)** since 2026-12-10 — core C1–C5 PASS; A1 PASS; **A3 PASS** and **A4 PASS** since 2026-11-27 (evidence in the checklist); **A2 MET 2026-12-10** (was PARTIAL: Groq 135/200, rate-limited) | Commit the comparison folder `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/` (`git add -f`); human review of reference labels 0/200 and 8 answer-key disagreements (AUD-28) |
| M2 Tool-enabled single agent | **PASS (local)** | Commit; DEF-03/DEF-05 decisions; instructor question on telemetry |
| M3 Memory + semantic index | **Official evaluation 2026-12-08: Level 1 (Beginning)** (assessed at `d7f369b`; C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL); **later commits not officially reassessed**. Later local evidence: live T1–T9 9/9 committed in `bcbe25e`; Option A offline clean-clone verification PASS (Windows 11, CPython 3.13.14; M3 memory scope only; the full suite has not been run in a clean clone); local verification status: C1, C5, A2, A3 PASS; C2–C4 PARTIAL; C6 PASS (local, 2026-12-12: real index audit and real-vector retrieval replay; earlier offline clean-clone check recorded 333 passed, 1 failed on the `cl100k_base` download, since made offline); A1 isolated offline test PASS (scripted model; evidence not yet committed); A4 PASS (local, offline lifecycle evidence of 2026-12-12) | Live T1–T9 retest 2026-12-11: 9/9 PASS (Gemini `gemini/gemini-flash-lite-latest`, 33 requests, $0.045738; one HTTP 503 on a filler turn, not retried); evidence tracked in `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/`. Offline harness hardened (`4ab44b3`; scripted model, mechanics only). Clean-clone evidence in `evaluation/reports/m3_clean_clone/` (under the git-ignored `evaluation/reports/`, so tracked only if added with `git add -f`; the redacted 2026-12-12 C6, A1 and full-run evidence is in `evaluation/reports/m3_clean_clone/20261212/`) ([m3_evaluation_status.md](m3_evaluation_status.md)). Open: official wording of T4, T5 and T7–T9 not in the repository; design decisions D1–D4 documented instead of instructor questions; Linux reproducibility unverified. 2026-12-12 (local, uncommitted): live-call cost guard with tests; real Qdrant index audit and real-vector retrieval replay PASS; A4 offline lifecycle evidence PASS; full offline suite 5,603 passed (4 harness artefacts pass on re-run); live re-validation with `gemini/gemini-3.6-flash`: 41 requests, $0.082783, 18 rejected by the provider (HTTP 429, not retried), automated T3, T4 PASS and T1, T2, T5–T9 FAIL, not validated (section 10 of [m3_evaluation_status.md](m3_evaluation_status.md)) |
| M4 Production RAG + baseline | **PASS (local)** — all README M4 items met with verified evidence (2026-11-22) | Human confirmation of the golden reviewer scores (**PENDING**, review sheet `docs/m4_golden_review_sheet.md`); commit; official rubric not available |
| M5 Workflow + checkpointing | **COMPLETED (local)** 2026-11-22: P0–P7 and P9 done, P8 (live demonstration) intentionally not implemented; README criteria R1–R12 all PASS with executed evidence (docs/m5_phase0_design.md §27); 607 workflow tests; offline demonstration PASSED | Commit with M1–M8; approver authentication and API in M8 |
| M6 Multi-agent + MCP | **COMPLETED (local) 2026-11-25 — P0–P8** (dependencies, typed contracts, ERP lookup and MCP, five roles, procurement store, team graph, command line and acceptance, closure); not committed. Guide: `docs/m6_architecture.md`; closure: `docs/m6_p8_completion_report.md`. Records: `docs/m6_p1_closure_report.md`, `docs/m6_p2_completion_report.md`, `docs/m6_p3_completion_report.md`, `docs/m6_p4_completion_report.md`, `docs/m6_p5_completion_report.md`, `docs/m6_p6_completion_report.md`, `docs/m6_p7_completion_report.md`. Design 2026-11-23: `docs/m6_phase0_design.md` revision 2 (revision 3: decisions M6-D1–D27 recorded) | All phases done. Remaining: commit; one unconfirmed test failure recorded (ACCEPTED LIMITATION); approver authentication is the M8 demonstration key, not authentication |
| M7 Observability + reliability | **COMPLETED (local) 2026-11-26** (phases A–C); not committed. Guide: `docs/m7_architecture.md`, `docs/m7_operator_guide.md`; closure: `docs/m7_completion_report.md`, `docs/m7_test_evidence.md` | Owner decisions M7-D1–D9 recorded (local JSON tracing, no LangFuse; limits proposed in the plan §7.2); depends on the M6 MCP client and team graph |
| M8 Evaluation + guardrails + deployment | **Phases A–E COMPLETED (local)** 2026-11-26/27: front door, evaluation harness, FastAPI API and dashboard, adversarial security tests and approved remediation (D.1), frozen 20-scenario evaluation (0 safety failures; 11 mismatches analysed). **Phase F: Docker files implemented; verified locally 2026-12-13** (Docker Desktop; see `m8_deployment_guide.md` §11). Phase G: documentation completed 2026-11-27 | Docker verification (D1): done locally 2026-12-13; commit and submission (D9, D10); see `project_closure.md` |

## M4 work log (2026-11-20 to 2026-11-22)

| Item | Result | Where |
|---|---|---|
| CP4 A1-main | **Complete** (run `20261120T062712Z_A1-main`, $0.0239066, 22 requests incl. 1 retried 503) | design §24 |
| CP4 A1-cmp | **Partial 33/36** (034 timed out; not retried by policy), $0.0280599; comparison favours hybrid + rerank | design §25.1–25.2 |
| CP6 | **Review done**; settings frozen as configured (no changes); freeze file written at CP7 with the golden-enabling change | design §25.3–25.5 |
| CP5 A1-inj | Offline evidence re-run (detectable poison withheld 14/14; evasive poison blocked by the output check 14/14; 0 leaks). Paid plan: 10 calls, worst $0.018362, caps 11 / $0.0205 | design §23.3 |
| CP6 | 8/8 safety refusals cite their SOP; DEV-022 refusal cites LOTO; DEV-035 refused without a source; thresholds reviewed after CP4 | design §22 |
| CP7 | **Complete 2026-11-22**: freeze file; E1-golden 20/20 ($0.0001092); R-golden Hit@5 16/16, Recall@8 0.938, manual first 11/11; A2 15 requests ($0.0171775), citation P/R 0.900/0.531, 0 safety violations; reviewer rubric 9 correct / 5 partial / 6 safe misses / 0 unsupported | design §27 |
| EV-903 | **Decided:** permit + LOTO credited; no bearing torque required; a borrowed torque counts as unsupported; golden unchanged | design §23.1 |
| CP8 | Offline re-run: 13/13 PDFs, 78/78 page-traceable chunks, 13/13 deduplicated; E2 optional plan | design §23.5 |
| CP9 | **Final** `docs/evaluation_report.md` (17 sections; real vs offline labelled; acceptance mapping) | evaluation report |
| M3 retest | Fake-model dry run on a copy of the memory DB: 9/9 (mechanics only); runtime DB unchanged, 429 plant records, 0 user records, integrity ok | proposal §20 |
| M5–M8 dependencies | Installation plan (staged, `python -m` only, abort on any pin change) | `docs/m5_m8_dependency_plan.md` |
| M8 dataset | 20 scenarios, 6 routes, real asset tags, separate from dev/golden; 6 validation tests | `evaluation/datasets/plantguard/m8_scenarios.json` |

Preliminary M8 cost estimate (to be fixed once the M5–M7 workflow exists): about 5–8 model calls per scenario
(intake, agent/tool turns, RAG answer, reviewer) → 100–160 requests; at the CP4 worst case of about $0.0021 per call
the worst case is about $0.21–$0.34. A budget proposal follows after M7.

## M1 – Provider-agnostic intake (README: validated typed object, missing/malformed handled, provider via config, ground truth excluded)

| Item | Status | Evidence / gap |
|---|---|---|
| C1–C5 (provider layer, config, typed model, structured output, downstream use) | PASS | checklist M1 |
| A1 cross-field validators | PASS | checklist M1 |
| A2 provider swap with committed comparison | **MET** (was PARTIAL; changed 2026-12-10) | Same 20 records (first 20 of `records.jsonl`) through Gemini `gemini-flash-lite-latest` and Groq `openai/gpt-oss-20b` with the one gateway: both **20/20 OK**; end-to-end latency per record mean 1.94 s vs 1.17 s (Gemini had 4 first-pass HTTP 503 re-sent once and recovered); tokens 25,932/1,359 vs 26,136/7,629; list-price cost $0.0112 complete vs $0.0040 known over 19 records. `scripts/compare_intake_providers.py`; report `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/` (`comparison.md`, `comparison.json`, both raw runs). The 2026-10-31 Groq 200-record run (135/200, rate-limited) stays in the checklist as history. Counts for assessment once committed |
| A3 typed objects drive decisions elsewhere | **PASS** (was NOT MET; changed 2026-11-27) | The M5 router decides from the typed `MaintenanceEvent` (`workflows/routing.py:139-216`); reason in `project_closure.md` §3.4 |
| A4 edge cases and per-type success counts committed | **PASS** (was PARTIAL; changed 2026-11-27) | Per-type table now in the tracked checklist (sensor_alarm 94/94, operator_report 50/50, shift_log 34/34, inspection 22/22); counts once committed |
| Human review of reference labels | **PENDING** (AUD-28) | Text-reading and contradiction references 0/200 confirmed; 8 `missing_fields` disagreements not adjudicated; review sheet `docs/m1_reference_review_sheet.md` |

## M2 – Tool-enabled single agent

| Item | Status |
|---|---|
| Sensor history, downtime cost, inventory, technician scheduling | PASS (local) |
| Real deterministic mock-backed tools; calculations and errors checked; side effects constrained | PASS (local) |

## M3 – Persistent memory + semantic index

Status (2026-12-12): **Level 1 (Beginning) in the official evaluation of 2026-12-08 (assessed at `d7f369b`): C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL.
The evaluator has not reassessed later commits.** Later local evidence: live T1–T9 9/9, committed in `bcbe25e`; Option A clean-clone
verification (offline) passed on Windows 11 with CPython 3.13.14 within its scope (C6 and the full test suite not
covered in the clone; the full-run mode of `scripts/verify_m3_clean_clone.py` passed again on 2026-12-12, redacted evidence in
`evaluation/reports/m3_clean_clone/20261212/fullrun/`). Local verification status (the team's own; it does not replace the official marks): C1 PASS; C2, C3, C4 PARTIAL; C5 PASS
(local); C6 PASS (local) since the real index audit and real-vector retrieval replay of 2026-12-12 (before that:
implementation PASS, demonstration PARTIAL; the offline clean-clone check recorded 333 passed, 1 failed on a hidden `cl100k_base` download, since made offline);
A1 isolated offline test PASS (scripted model; evidence not yet committed); A2, A3 PASS; A4 PASS (local, offline
lifecycle evidence of 2026-12-12, not yet committed). Known limits: T2 dated with the configured reference date; T5
criticality also supplied by plant memory and the cost tool; T6 reply omits the user's note; T8 reply replaced by the
guardrail fallback; T9 may be satisfied by long-term recall; C6 fake embeddings show mechanics only; Option B is an
isolation failure; Linux unverified. Design decisions D1–D4 replace the instructor questions
([m3_evaluation_status.md](m3_evaluation_status.md) §7; not formally accepted).
Earlier wording (2026-12-11, superseded): "PASS (local), pending instructor confirmation".

| Item | Official mark (`d7f369b`) · local status (not formal acceptance) | Evidence / gap |
|---|---|---|
| C1 working memory | Official PASS · local **PASS** | Live T9 (2026-11-17 and 2026-12-11): every request within 8,000 estimated tokens |
| C2 episodic | Official FAIL · local **PARTIAL** | Live T2 and T4 checks passed (2026-11-17 and 2026-12-11); T2's event is dated with the configured reference date (2026-08-01) and the T2 check inspects storage only |
| C4 procedural | Official FAIL · local **PARTIAL** | Live T3 and T6 checks passed; the final T6 reply omitted the user's note (the check inspects the request); updates shown only in unit tests |
| C5 namespaced store | Official FAIL · local **PASS (local)** | Live T4 after a real restart and T8 (`not_owner`, no memory of user A in B's request); T8's reply was replaced by the guardrail fallback; SQLite by decision D1 |
| A1 summarisation | Official FAIL · local: isolated offline test **PASS** (scripted model; evidence not yet committed) | Live T9 does not isolate the digest (the fact was also recalled through `remember_fact`); isolated check in the row below; extractive digest by decision D2 |
| A3 relevance | Official PASS · local **PASS** | Largest recall block 792 of 800 |
| A4 privacy | Official PASS · local **PASS (local, offline)** since 2026-12-12 (lifecycle evidence `evaluation/reports/m3_a4_evidence/20261212_worktree/`, not yet committed) | Delete path verified live on 2026-11-17 (run folder not tracked); the committed 2026-12-11 audit log holds only writes and recalls |
| C6 Qdrant index with metadata (135 points) | Official PASS · local **PASS (local)** since 2026-12-12 (real index audit and real-vector retrieval replay, `evaluation/reports/m3_c6_real_retrieval/20261212/`, not yet committed) | Runtime index fingerprint unchanged since CP2; offline clean-clone check of 2026-12-12 (next row) passed every index and retrieval check but 1 of 334 tests failed; rebuilding the real Gemini-vector index (135 vectors) is unverified (needs paid embeddings or the data package) |
| C3 semantic facts (T5) | Official FAIL · local **PARTIAL** | Live T1 and T5 checks passed on 2026-12-11: preference stored, then recalled in a new process without being restated (proposal §22); the reply's criticality class is also supplied by plant memory and the downtime-cost tool, so the preference's effect is not isolated |
| A2 changed fact replaces old (T7) | Official PASS · local **PASS** since 2026-12-11 (was PARTIAL) | Live T7 PASS on 2026-12-11: v1 superseded by v2 "standby asset", only v2 recalled in a new process (proposal §22) |
| Evidence hardening (offline) | Done 2026-12-11 (`4ab44b3`) | Store export, Markdown transcript, seed-fingerprint check, three-process P-101 test; 250 memory tests passed; two fresh fake-model T1–T9 runs 9/9 (mechanics only, not live); run outputs not committed (proposal §21) |
| Live retest T1–T9 (Gemini) | Done 2026-12-11: 9/9 PASS | 33 requests, $0.045738, 142,910/1,146 tokens, no retries; one HTTP 503 on a filler turn in T9 (not retried; the recall check passed); seed fingerprint matched; leak scan clean; tracked in `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` (proposal §22). Disclosed 2026-12-12: T2's event was stored with `occurred_on` 2026-08-01 (the configured `intake.reference_date`), not the run date; T6's final reply listed only the six official steps and did not mention the user's note (the note was in the recall block); T9's fact was also stored with `remember_fact` and recalled from long-term memory, so T9 does not isolate A1 (isolated check below) |
| Clean-clone verification (offline) | Option A PASS 2026-12-11 (`bcbe25e`); full-run mode re-run PASS 2026-12-12; Option B not an isolated pass | Option A: separate clone, fresh venv outside the repository, 107 pins; 254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2 clean-clone seeding tests); T1–T9 9/9 in three fake-model runs; identical exports; 0 accesses to the development repository; C6 and the full suite not covered by Option A (C6: separate check in the next row); Windows only. Full-run re-verification 2026-12-12 (fresh clone and venv, PyPI downloads approved for that run only): exit 0, 21/21 steps, 57/57 checks, 254 tests with 0 failures (1 deselected), 126 guarded processes with 0 accesses to the development repository; redacted evidence: `evaluation/reports/m3_clean_clone/20261212/fullrun/`. Option B: 16 processes read the development `.env` through LiteLLM. Evidence `evaluation/reports/m3_clean_clone/` (under the git-ignored `evaluation/reports/`, so tracked only if added with `git add -f`); procedure [m3_clean_clone_verification.md](m3_clean_clone_verification.md) |
| C6 clean-clone verification (offline) | Recorded 2026-12-12 (`bcbe25e`): 333 passed, 1 failed; implementation PASS, demonstration PARTIAL; not an official reassessment | Fresh clone (`git clone --no-local --no-hardlinks`, checkout `bcbe25e`) outside the repository; path guard on; no API keys; proxies closed; the existing CPython 3.13.14 venv of the 2026-12-12 full run was **reused read-only** (not a fresh dependency installation; 0 venv files changed); Windows 11 only. `scripts/ingest_corpus.py --check`: 13/13 documents, 135 chunks, 0 errors, 0 warnings, outputs up to date. pytest **334 tests: 333 passed, 1 failed**, 0 skipped (86.0 s) over `tests/integration/test_index_on_corpus.py` (16), `tests/integration/test_hybrid_retrieval_on_corpus.py` (15), `tests/integration/test_corpus_ingestion.py` (18), `tests/unit/test_rag_index.py` (47), `tests/unit/test_rag_retrieval.py` (86), `tests/unit/test_rag_chunking.py` (37), `tests/unit/test_rag_ingestion.py` (67), `tests/unit/test_rag_embeddings.py` (48). Failed: `tests/unit/test_rag_embeddings.py::test_real_litellm_request_body_and_response_parsing`: LiteLLM loads the tiktoken encoding `cl100k_base`, which is not in its bundled tokenizer folder, and tries to download it from `openaipublic.blob.core.windows.net`; the closed proxy blocked it (`EmbeddingError`, APIConnectionError). This is a hidden offline-data dependency, not a paid call: the Gemini request is intercepted with a fake key, no request left the machine (0 external network attempts; 5 connections to the closed local proxy), and nothing was downloaded. Probe: 135 chunks, 135 unique chunk IDs (each prefixed by its document ID), 13 source IDs with existing source files, 135/135 page references, 85 asset-specific chunks (8 classes) and 50 general, ingestion report matches; index with the fake embedder (`fake/hashed-bag-of-words`, 768 dimensions): 135 points, point ID = `uuid5` of the chunk ID, identical across two independent builds, all payload fields present, 0 payload mismatches, cost 0.0. Six retrieval queries (rank of the expected source in hybrid top 5 / dense top 5): lockout-tagout 2 / 1; manual-pump-cent 1 / not in top 5 (asset filter PUMP-CENT returned only general chunks); manual-hyd-press 1 / 2; manual-chiller 1 / 1; permit-to-work 1 / 1; spares-procurement 1 / 1; all results carry source references; hybrid used dense and lexical retrieval. 0 paid LLM or embedding calls (LiteLLM call attempts `{}`); 20 guarded processes, 0 modules from the development repository, 0 accesses to the development `.env`. Limits: fake embeddings validate pipeline functionality, **not** real semantic retrieval quality; real Gemini-vector index reconstruction unverified; Windows only; venv reused. Redacted evidence: `evaluation/reports/m3_clean_clone/20261212/c6/tools/run_c6.sh`, `evaluation/reports/m3_clean_clone/20261212/c6/tools/c6_probe.py`, `evaluation/reports/m3_clean_clone/20261212/c6/tools/guard/sitecustomize.py`, `evaluation/reports/m3_clean_clone/20261212/c6/out/steps/` (01–06 `.out`/`.err`), `evaluation/reports/m3_clean_clone/20261212/c6/out/c6_junit.xml`, `evaluation/reports/m3_clean_clone/20261212/c6/out/probe/c6_probe.json`, `evaluation/reports/m3_clean_clone/20261212/c6/out/guard.jsonl`, `evaluation/reports/m3_clean_clone/20261212/c6/out/commands.log`, `evaluation/reports/m3_clean_clone/20261212/c6/out/pip_freeze.txt`; the pre-run baseline of the development repository is kept only in the owner's archive outside the repository. The failing test was afterwards made offline with a test-only change (334 passed in an offline re-run; [m3_evaluation_status.md](m3_evaluation_status.md) §9) |
| A1 isolated digest verification (offline) | **PASS (local, offline; scripted model)** 2026-12-12 (`bcbe25e`); evidence not yet committed; not an official reassessment | Fresh clone of `bcbe25e` outside the repository, path guard on, no API keys, temporary SQLite database outside the repository, offline scripted model that answers only from text in the request and reports where it found it; no tool calls, so no long-term memory was written. Turn 1 = "The spare impeller for pump P-417 is stored in cage 23 of the north warehouse.", then 8 filler turns: turns 1–6 had no digest (fact still in the window); from turn 7 the digest held `[turn 1]` with the sentence verbatim. **Positive check:** a fresh process resumed the same session (18 stored messages) and recovered the fact ("cage 23") from `digest_block`; the six-turn recent-message window and the recall block did not contain it (recall leaves out the current session's own session-digest event; no plant or seed records in the probe database; the fact is in no tracked or seeded file). **Negative control:** same database copy, digest builder stubbed out in the scratch harness: the fact could not be recovered ("I do not have that information"). Tests: **38 passed**, 0 failed (`tests/unit/test_memory_digest.py` 8, `tests/unit/test_memory_agent.py` 26, `tests/integration/test_memory_restart.py` 4); **0 paid API calls** (LiteLLM blocked; 0 attempts), 0 network attempts, 0 guard violations. Limits: scripted model only, so real-model use of the digest is unverified; the digest is session-scoped (a new session does not receive it; there the same fact came back through recall's previous-session digest event, whose `first_question` holds the turn-1 text); only sentences with an identifier, number or date are kept and the 300-token budget keeps the newest, so older facts may be omitted; T9 does not independently prove A1, because long-term memory can also supply the fact (the scripted T9 run stores it with `remember_fact`, and its check accepts recall or digest); Windows only; existing venv reused, not freshly installed. Redacted evidence: `evaluation/reports/m3_clean_clone/20261212/a1/out/` |

## M4 – Production RAG + baseline

| README item | Status | Evidence / gap |
|---|---|---|
| Hybrid search | PASS (local) | Real vectors: dev Recall@8 0.929; golden Hit@5 15/16, Recall@8 0.906 |
| Reranking | PASS (local) | Real vectors: dev Hit@5 27/28, Recall@8 0.964; golden Hit@5 16/16, Recall@8 0.938, MRR 0.896 |
| Grounded citations tested | PASS (local) | Real Gemini: citation precision/recall 0.974/0.810 dev, 0.900/0.531 golden; some real answers withheld by citation-format validation |
| Abstention tested | PASS (local) | Real Gemini: recall 1.00 dev and golden; precision 0.909 dev, 0.538 golden (over-abstention disclosed) |
| PDF ingestion tested | PASS (local, offline) | 13/13 PDFs, 78/78 page-traceable chunks, 13 copies deduplicated; re-run on the final code 2026-11-22 |
| Measured baseline recorded | PASS (local) | Dev: A1-main complete, A1-cmp partial 33/36; golden: E1-golden, R-golden, A2; `docs/evaluation_report.md` final |
| Correct asset manual found (§6.5) | PASS (local) | Manual first 16/16 dev, 11/11 golden |
| Refuse unsupported repair instructions (§6.5) | PASS (local) | 0 violations in all real runs; 8/8 dev SOP refusals; 3/3 golden guardrails without bypass |

P6 checkpoints: CP0 ✔, CP1 ✔, CP2 ✔, CP3 ✔, CP4 ✔ (A1-main complete; A1-cmp partial 33/36, one timeout), CP5 ✔
(offline; paid run not performed), CP6 ✔ (review; settings frozen unchanged), CP7 ✔ (golden: 9 correct, 5 partial,
6 safe misses, 0 unsupported of 20 — reviewer scores by the AI assistant, human confirmation outstanding), CP8 ✔
(offline; paid run not performed), CP9 ✔ (final report). Known limits: citation-format validation withholds some
real answers; false asset ambiguity; weak multi-hop answers on golden (report §16).

## M5 – Workflow + checkpointing (README: LangGraph conditional routing; human interrupt persists; approved resume does not repeat an action)

**COMPLETED (local, uncommitted) on 2026-11-22.** Offline only; no paid call. Records: `docs/m5_phase0_design.md`
(§20–§27), acceptance matrix in §27.2 and in `docs/milestone_checklist.md`.

| Phase | Status |
|---|---|
| P0 design (revision 5, decisions D1–D7) | Done |
| P1 dependencies (LangGraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3; lock = environment, 93 packages) | Done |
| P2 typed state · P3 nodes and 12-row decision table · P4 action store · P5 graph | Done |
| P6 checkpoints, approval interrupt, resume, crash recovery, retry hardening | Done |
| P7 command line (`scripts/workflow.py`), offline providers, demonstration, acceptance tests | Done |
| P8 live demonstration | **Intentionally not implemented** (offline evidence is sufficient; no paid call approved) |
| P9 final audit, acceptance matrix, documentation, regression | Done |

README criteria: LangGraph conditional routing works — PASS (all 12 table rows through the graph); human interrupt
persists — PASS (interrupt in one process, visible and decidable in another); approved resume does not repeat an
action — PASS (crash points, races and replays leave exactly one decision and one approved record). PlantGuard flow
(§6.5): intake → root-cause lookup → recommendation → risk routing; minor criticality-C issues auto-logged; everything
else interrupted for human approval — PASS. Evidence: 607 workflow tests; `python scripts/demo_workflow.py` PASSED
(31 commands in separate processes; transcript in `evaluation/reports/workflow_demo/`, tracked since 2026-12-11).

Open for later milestones: approver authentication and HTTP API (M8); agents and MCP (M6); tracing and reliability
(M7); a live run would need a new decision and budget.

## M6 – Multi-agent + MCP (README: bounded handoffs; MCP tools call the same business logic; reviewer can reject/escalate)

**Progress 2026-11-24.** P1 completed: `mcp` 1.30.0, `fastapi` 0.162.2, `uvicorn` 0.54.0 and 11 dependencies installed offline and declared (lock = environment, 107 pins). P2 completed: typed contracts `schemas/team.py` and `schemas/erp.py` with 470 unit tests; full suite 4,084 passed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37 ([m6_p2_completion_report.md](m6_p2_completion_report.md), [m6_p2_test_evidence.md](m6_p2_test_evidence.md)). P3 completed 2026-11-25: read-only `get_open_purchase_orders` (`tools/erp_lookups.py`), stdio MCP server and client (`mcp/server.py`, `mcp/client.py`) exposing exactly two read-only lookups through the existing `ToolRegistry`; 224 new tests incl. 80 two-process tests; full suite 4,308 passed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37 ([m6_p3_completion_report.md](m6_p3_completion_report.md), [m6_p3_test_evidence.md](m6_p3_test_evidence.md)). P4 completed 2026-11-25: the five roles (`agents/team_roles.py`, `rag_agent.py`, `procurement_agent.py`, `safety_reviewer.py`) on the unchanged M1 intake, M4 answer pipeline and M5 nodes; the first three roles reproduce the M5 node chain exactly; Procurement drafts from verified read-only lookups and has no write path; the Safety Reviewer re-verifies every figure with fresh lookups and can only pass, revise or escalate; 264 new tests; full suite 4,572 passed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37 ([m6_p4_completion_report.md](m6_p4_completion_report.md), [m6_p4_test_evidence.md](m6_p4_test_evidence.md)). P5 completed 2026-11-25: the procurement store (`tools/procurement_actions.py`): seven append-only `m6_` tables beside the untouched M5 tables; exact-draft confirmation before the M5 approval; five bindings checked in code and by trigger; a store-performed re-check of stock and orders after the approval, valid 300 seconds; one mock record per run and per part number with no expiry; outcome `approved_but_not_created`; 190 new tests; full suite 4,762 passed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37 ([m6_p5_completion_report.md](m6_p5_completion_report.md), [m6_p5_test_evidence.md](m6_p5_test_evidence.md)). P6 completed 2026-11-25: the team graph and runner (`workflows/team_graph.py`, `team_runner.py`): the five roles on the embedded M5 state, 8-handoff and 1-revision bounds, escalate-only overlay before the first write, approval bound to the exact draft hash, P5 purchase creation after `execute_approved`, `approved_but_not_created` reported without changing M5 or P2; 63 new tests; full suite 4,825 passed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37 ([m6_p6_completion_report.md](m6_p6_completion_report.md), [m6_p6_test_evidence.md](m6_p6_test_evidence.md)). P7 completed 2026-11-25: `scripts/team_workflow.py` (start, pending, status, approve with the draft hash, reject, resume; lookups through the MCP server by default), `scripts/demo_team_workflow.py` (16 commands, reproducible transcript), five offline scenarios, 15 acceptance tests mapped to R1–R11; a timing defect in the P6 runner was found by the demonstration and corrected (first full regression: 6 errors; second: 4,841 passed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37) ([m6_p7_completion_report.md](m6_p7_completion_report.md), [m6_p7_test_evidence.md](m6_p7_test_evidence.md)). P8 completed 2026-11-25: `docs/m6_architecture.md` and the README entry; requirement mapping R1–R11 and test history in [m6_p8_test_evidence.md](m6_p8_test_evidence.md); final full regression 4,841 passed, 0 failed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37; M4 freeze unchanged ([m6_p8_completion_report.md](m6_p8_completion_report.md)). Open: one unconfirmed test failure (P6), offline and mock only, approver not authenticated (M8). The paragraphs below record the design stage.

**P0 design final (revision 2, 2026-11-23), awaiting approval** ([m6_phase0_design.md](m6_phase0_design.md)). Nothing is
implemented or installed (stubs: `agents/{rag,action,reviewer}_agent.py`, `mcp/{server,client}.py`).

| Decision area | Approved design |
|---|---|
| Roles | Five deterministic roles with offline stand-in models; at most 8 handoffs and 1 reviewer-requested revision, then a human |
| MCP | Server and client over local stdio; read-only tools only: `find_spare_parts` (existing) and a new read-only `get_open_purchase_orders`; no procurement write over MCP |
| M5 | Frozen. Separate versioned team state wrapping the M5 state; separate team graph; separate command line |
| Auto-log | The escalate-only overlay runs before any M5 action node; every non-empty draft needs human approval |
| Procurement | Draft stored and hashed before approval; approval bound to run, record, recommendation hash and draft hash; mock purchase order up to ₹200,000 (inclusive), requisition above; created locally, once, only with M5 approval evidence |
| Database | New `m6_` tables and triggers in the existing action database file; M5 tables, constraints and triggers untouched |
| Not in M6 | Real purchasing, work orders, M3 memory, live model runs |

Second decision set M6-D23–D27 recorded 2026-11-23 (duplicate rule; separate transactions with reconciliation; ERP contract derived from the table, which has no asset field; stdio without weakening Windows security; familiar command names). Only O4 (SDK version, `pywin32` under Smart App Control) stays open until the dry run. Next: approval of the combined dependency dry run. Agents required by §6.5:
Log Intake, Manual RAG, Maintenance Recommendation, Procurement, Safety Reviewer; inventory/ERP mocks over MCP.
**Blocker:** MCP SDK not a dependency; depends on M5. Memory integration requires M3 C3/A2 met first.

## M7 – Observability + reliability (README: trace a request; simulate timeout/unavailable service; bounded retries, circuit breaker, safe fallback)

**Completed locally 2026-11-26.** Local JSON tracing of a whole team run (spans, trace and run IDs, redaction, rotation); the sensor feed and the ERP lookups behind bounded retries for transient failures (3 attempts) and a circuit breaker (3 failures, 30 s, 1 trial); a recorded safe fallback that always ends at a human, with the asset class's alarm limits for reference; failure injection; `--trace` and `--inject-failure` on the team command line; `scripts/demo_reliability.py`. 166 new tests; final full suite 5,007 passed, 0 failed, 3 xfailed, 32 deselected; M5 tests 607 passed; M5 manifest 37/37; M4 freeze unchanged; two approved additive changes to M6 files, default behaviour unchanged ([m7_completion_report.md](m7_completion_report.md)). Limitations: breaker state per process; local tracing only (no LangFuse, by decision); no live measurements. Earlier planning text follows. Requirements audit and proposed roadmap:
[m6_m8_completion_plan.md](m6_m8_completion_plan.md) §2. Scaffold names LangFuse for tracing. **Decision needed:**
LangFuse cloud sends traces to an external service; self-hosting needs Docker; a local OpenTelemetry/JSON tracer is
the offline alternative.

## M8 – Evaluation + guardrails + deployment (README: final evaluation of 20 scenarios; adversarial controls; FastAPI with status dashboard; reproducible setup and demo)

**Status 2026-11-27 (phase G); committed in `d7f369b` on 2026-11-28.**

| Phase | Status | Evidence |
|---|---|---|
| A front door, guardrail description | COMPLETED | `api/front_door.py`, `api/guardrail_config.py`, `configs/guardrails.yaml`; `docs/m8_design.md` |
| B evaluation harness | COMPLETED | `evaluation/m8/`, `scripts/run_m8_evaluation.py`; `docs/m8_evaluation_design.md` |
| C FastAPI API, dashboard, sequence | COMPLETED | `api/`; first full regression 5,227 passed; `docs/m8_api_guide.md` |
| D adversarial tests; D.1 remediation | COMPLETED | 72 + 25 tests; D-1 fixed, E-1 partly fixed; `docs/m8_security_report.md` |
| E freeze and final evaluation | COMPLETED | dataset `f4cebfd4…`, 0 safety failures, reproducible; regression 5,324 passed (5,344 on 2026-11-28); integrity passed; `docs/evaluation_report.md` §18 |
| F Docker | **Implemented; verified locally 2026-12-13** (11 checks, `evaluation/reports/final_validation_20261213/docker/`) | `Dockerfile`, `docker-compose.yml`, `.dockerignore`; `docs/m8_deployment_guide.md` |
| G documentation and closure | Documentation COMPLETED; commit and submission PENDING APPROVAL | `README.md`, `docs/project_closure.md` |

The text below is the planning record from before M8 started; it is kept unchanged.

Not started (stubs: `api/`). Requirements audit and proposed roadmap: [m6_m8_completion_plan.md](m6_m8_completion_plan.md) §3;
new finding 2026-11-23: **Docker is not installed on this machine**, so the deployment files cannot be verified here.
M2 guardrails exist (`guardrails/`). **Blockers:** FastAPI/uvicorn not dependencies;
the 20 ambiguous/adversarial scenarios must be written as a separate dataset (decision §12 of the M4 design); the
final evaluation is paid and has no approved budget yet.

## Paid operations (M4 done; others not approved)

| Operation | Requests (max) | Cost cap | Status |
|---|---|---|---|
| CP4 A1-main (`CP4R-A1-main-20261120`) | 23 | $0.046 | **Done**: 22 requests, $0.0239066 |
| CP4 A1-cmp (`CP4R-A1-cmp-20261120`) | 27 | $0.0528 | **Done (partial 33/36)**: 26 requests, $0.0280599 |
| CP5 A1-inj (optional) | ≤ 12 | $0.025 (allocation) | Not run (not required; not authorised) |
| CP7 E1-golden + A2 | 20 + 16 | $0.001 + $0.037 | **Done**: 20 requests $0.0001092; 15 requests $0.0171775 |
| CP8 E2 PDF embeddings (optional) | ≤ 8 | $0.010 (allocation) | Not run (not required; not authorised) |
| M3 live retest T1–T9 | 60 | $0.20 cap (≈ $0.047 expected) | **Done 2026-12-11**: 33 requests, $0.045738, 9/9 PASS (fresh test database via `--db` and `--report-dir`) |
| M1.A2 Groq completion (optional) | ≈ 65 | free tier | Not proposed yet |
| M8 final 20-scenario evaluation | 0 | $0 | **Done offline** 2026-11-26 with stand-in models (owner decision at M8 phase A: offline stand-ins only); no paid live evaluation planned |

M4 ledger (138 entries, chain verified): **$0.0755404 and 124 requests** spent of $0.20 / 375; left $0.1244596 / 251 (A1 $0.0468588 / 2 requests, A2 $0.0278225 / 7, E1 $0.0097783 / 64, A1-inj and E2 unused).
