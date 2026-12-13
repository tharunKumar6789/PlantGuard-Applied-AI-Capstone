# PlantGuard M3: evaluation status and evidence matrix

Recorded 2026-12-12 and revised the same day after the official feedback PDF was re-read page by page. This file keeps
apart the **official evaluation** (historical: it assessed commit `d7f369b` on 2026-12-08), the **local verification**
produced by the team after it, and the state of the evidence. The evaluator has not reassessed any later commit, and
no local status below replaces an official mark.

## 1. Status in one place

| Source | Result | Date and commit |
|---|---|---|
| Official evaluation (historical) | **Level 1 (Beginning)**. C1 PASS, C2 FAIL, C3 FAIL, C4 FAIL, C5 FAIL, C6 PASS; A1 FAIL, A2 PASS, A3 PASS, A4 PASS (section 2) | 2026-12-08, assessed at `d7f369b` |
| Official reassessment of later commits | **None** | — |
| Live T1–T9 run (local) | 9/9 automated checks PASS; transcript and store export committed; the checks have known limits (section 8) | run 2026-12-11; committed in `bcbe25e` |
| Clean-clone verification, Option A (local) | **PASS** (offline, Windows 11, CPython 3.13.14) within its scope (section 4) | 2026-12-11, commit `bcbe25e` |
| Clean-clone verification, Option B (local) | **Isolation failure**: 16 processes read the development repository's `.env` (section 5) | 2026-12-11, commit `bcbe25e` |
| Full-run re-verification (`scripts/verify_m3_clean_clone.py`, local) | **PASS** (offline; redacted evidence, section 4a) | 2026-12-12, commit `bcbe25e` |
| C6 offline clean-clone check (local) | Recorded run: 333 passed, 1 failed (`cl100k_base` download); the test has since been made offline (section 9) | 2026-12-12, commit `bcbe25e` |
| Isolated A1 digest check (local) | **PASS (offline; scripted model)**; evidence not yet committed (section 4a) | 2026-12-12, commit `bcbe25e` |
| Real Qdrant index audit and real-vector retrieval replay (local) | **PASS (offline)**: 135 Gemini vectors, rankings identical to the November live runs (section 10) | 2026-12-12, working tree on `bcbe25e` |
| A4 lifecycle evidence (local) | **PASS (offline)**: delete user, retention purge, compaction, privacy (section 10) | 2026-12-12, working tree on `bcbe25e` |
| Live T1–T9 re-validation (`gemini/gemini-3.6-flash`, per-call cost guard) | **Not validated**: automated T3, T4 PASS; T1, T2, T5–T9 FAIL; 18 of 41 requests rejected by the provider (HTTP 429, not retried); $0.082783 (section 10) | 2026-12-12, working tree on `bcbe25e` |
| Full test suite (local, offline, scratch copy of the working tree) | 5,603 passed, 1 failed, 3 errors, 8 skipped, 32 deselected (`live`), 3 xfailed; the 4 failures were harness or copy artefacts and pass on re-run (section 10) | 2026-12-12, working tree on `bcbe25e` |
| M3 remediation (local, offline; no paid call) | Harness corrected (T1, T2 checks; new BLOCKED outcome; T5 without confound; T9 digest isolation) and a C4 memory-usage rule added. Offline T1–T9 **9/9 PASS (scripted model)**. The 12 Dec live run re-scored on a copy: T3, T4 PASS; T1, T2, T5–T9 **BLOCKED** by rate-limited turns; **no real-model PASS of the corrected harness** (section 11) | 2026-12-12, M3 remediation commit on `2ba0199` |

**Local verification status after the remediation** (the team's own assessment, section 11.4; not official):
C1 PASS; C2 PARTIAL; C3 PARTIAL; C4 PARTIAL; C5 PASS (local); C6 PASS (local); A1 PARTIAL (offline only); A2 PASS;
A3 PASS; A4 PASS (local); real-model T1–T9 with the corrected harness BLOCKED (needs a separately approved paid run).
The C6 and A4 evidence folders were committed in `2ba0199`.

M3 must therefore be described as: **Level 1 (Beginning) in the official evaluation of 2026-12-08 at `d7f369b`, with the
per-criterion marks above. Later local verification addresses the evaluator's reproducibility gap, but it has not been
officially reassessed.**

Visibility: the official evaluation assessed `d7f369b`. Later commits, including `4ab44b3` and `bcbe25e`, and the
evidence they contain are visible to the evaluator only after they have been pushed to the evaluated remote; a push
needs separate approval.

## 2. Official evaluation (2026-12-08)

- Source: "Capstone Final Feedback – Applied AI October 2026 Cohort" (rubric v1.1, dated 2026-12-08), assessed commit
  `d7f369b`.
- Overall M3 result: **Level 1 (Beginning)**.
- Checklist marks as printed in the PDF (✓ recorded here as PASS, ✗ as FAIL): **C1 PASS, C2 FAIL, C3 FAIL, C4 FAIL,
  C5 FAIL, C6 PASS; A1 FAIL, A2 PASS, A3 PASS, A4 PASS.** Earlier versions of this file did not record them because the
  text extraction of the PDF was unreliable; they were read from the rendered PDF pages on 2026-12-12.
- What works (quoted): "Long-term memory separates episodic, semantic and procedural records with owner-bound
  namespaces and supersede-on-update (src/capstone/memory/long_term.py:1-20)."
- Gap (quoted): "[M3.C2, M3.C3, M3.C4, M3.C5] every memory behaviour test needs runtime/mock_api and the memory DB,
  which are not in the repository; no T1-T9 transcript is committed → a reviewer cannot confirm that pump P-101's
  criticality or the LOTO steps are recalled after a restart, or that user B never sees user A → Commit the synthetic
  seed data and a saved run of scripts/run_memory_test.py (T1-T9) with the store contents."
- Next step (quoted): "Commit a T1-T9 memory test transcript produced from data in the repository."
- Reproducibility (PDF section 4, summarised): the evaluator installed the 107 pins on Linux with CPython 3.13.18; setup
  failed because `data/` and `runtime/` came from a Drive zip the evaluator did not have.
- **Our reading (interpretation, not stated in the PDF):** the FAIL marks for C2–C5 follow from the quoted gap (the
  behaviour could not be run or seen from the repository), not from an identified code defect. The PDF names no
  specific gap for A1.

## 3. Local evidence after the evaluation

| Commit | Date | What it adds | Test record |
|---|---|---|---|
| `4ab44b3` | 2026-12-11 | Evidence hardening: deterministic store export, Markdown transcript, seed-fingerprint check, three-process P-101 test (proposal §21) | 250 memory tests passed, 1 deselected (unchanged historical record) |
| `bcbe25e` | 2026-12-11 | Live T1–T9 run `20261211T141832Z_gemini-gemini-flash-lite-latest`: **9/9 PASS**, 33 of 60 requests, $0.045738 of $0.20, 142,910 input / 1,146 output tokens, no retries; seed fingerprint matched; leak scan clean (proposal §22) | — |

The live evidence is tracked in
`evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` (10 files). This is the
transcript the evaluator asked for, produced from the seed data in the repository (seed fingerprint
`f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`).

## 4. Clean-clone verification, Option A (2026-12-11)

Separate `git clone --no-local --no-hardlinks` of `bcbe25e`, fresh venv **outside** the repository, all 107 pinned
packages installed from PyPI, offline scripted fake model, path guard on every Python process. Procedure and full
results: [m3_clean_clone_verification.md](m3_clean_clone_verification.md); evidence:
`evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e/` (under the git-ignored `evaluation/reports/`, so tracked only if added with `git add -f`).

- All 22 steps exit code 0; `pip check` clean; installed versions equal the pins.
- **pytest: 254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2 clean-clone seeding tests).** The
  deselected test is the live (paid) memory test.
- T1–T9 (fake model): 9/9 PASS in two fresh runs and one reset run; deterministic store export identical in all three
  (LF-normalised SHA-256 `37c0ac6d4a7f5fff2cf5eed862ef928465d587c1cc20b207e78f6314cba2f19e`).
- 128 guarded processes; `capstone` imported from the clone in all 126 that imported it; **0 accesses** to the
  development repository.
- Checker: 55 of 55 checks PASS (re-run on 2026-12-12 on the committed copy with `scripts/verify_m3_clean_clone.py
  --check-only`: same result).

**Scope:** offline fake model (mechanics and reproducibility, not model behaviour); **C6 was not covered by Option A** (no Qdrant
index in the clone, none built; see section 4a); **the full test suite was not run in the clone**; Windows 11 and CPython 3.13.14 only.

## 4a. Later local checks (2026-12-12)

Redacted evidence of these three runs is in `evaluation/reports/m3_clean_clone/20261212/` (`fullrun/`, `c6/`, `a1/`;
see its `README.md`, `REDACTION_MANIFEST.json` and `SHA256SUMS.txt`): local user-profile paths, the hostname and one
synthetic key-shaped test value were replaced by placeholders, and no result changed. The unredacted originals are kept
in the owner's archive outside the repository. All ran on Windows 11 with CPython 3.13.14, offline, with
0 paid calls. None of them is an official reassessment.

- **Full-run re-verification** with `scripts/verify_m3_clean_clone.py` (fresh clone of `bcbe25e`, fresh venv, PyPI
  downloads approved for that run only): **PASS**: exit 0, 21/21 steps, 57/57 checks, 254 tests with 0 failures (1
  deselected), T1–T9 9/9 in two fresh runs and a reset run with identical exports (LF `37c0ac6d…`), 126 guarded
  processes with 0 accesses to the development repository. Evidence: `evaluation/reports/m3_clean_clone/20261212/fullrun/`.
- **C6 offline clean-clone check: PARTIAL (local).** Fresh clone of `bcbe25e`; the full run's venv reused read-only (not
  a fresh installation); path guard on; no API keys. `scripts/ingest_corpus.py --check` up to date (13 documents, 135
  chunks). 334 tests: 333 passed, 1 failed: `tests/unit/test_rag_embeddings.py::test_real_litellm_request_body_and_response_parsing`,
  because LiteLLM tries to download the `cl100k_base` tokenizer, which it does not bundle (no paid call was made).
  135 unique chunk IDs, valid metadata, point IDs stable across two builds, and the expected source in the hybrid top 5
  for 6 of 6 queries. Fake embeddings validate the pipeline, not semantic retrieval quality; the real Gemini-vector
  index (135 vectors) was not rebuilt. Evidence: `evaluation/reports/m3_clean_clone/20261212/c6/out/`.
  The failing test was afterwards made offline with a test-only change (section 9); this recorded run still shows the
  original 333 passed, 1 failed.
- **Isolated A1 digest check: PASS (local, offline; scripted model).** A fresh process resumed the same session and
  recovered a turn-1 fact only from the digest (it was in neither the six-turn window nor the recall block, and no
  long-term record held it); with the digest builder stubbed out it could not be recovered; 38 relevant tests passed.
  Limits: scripted model only, so real-model use of the digest is unverified; the digest is session-scoped; only
  sentences with an identifier, number or date, within 300 tokens, are kept. Evidence: `evaluation/reports/m3_clean_clone/20261212/a1/out/`.

## 5. Clean-clone verification, Option B: isolation finding

Option B ran a separate clone with the development repository's own `.venv` and a path guard. **It is not an isolated
clean-clone pass; it is recorded as an isolation failure.** 16 of 128 guarded processes opened the development repository's `.env` (14 runner and worker
processes of the three T1–T9 runs, 1 runner started by a pytest test, and the pytest process), because LiteLLM calls
`load_dotenv()` on import and searches upwards from its install folder, the original `.venv`. No provider call was made
($0, fake model, proxies closed) and the leak scan was clean, but the API keys were loaded into those processes. The
corrected checker re-run for Option B was made with the original `.venv` Python **without the path guard** (read-only
on the run's output files). Evidence: `evaluation/reports/m3_clean_clone/20261211_optionB_bcbe25e_env_finding/` (under the git-ignored `evaluation/reports/`, so tracked only if added with `git add -f`).

## 6. Evidence matrix (C1–C6, A1–A4)

The official mark is the historical result at `d7f369b`. The local status is the team's own assessment of the later
evidence; it is not formal acceptance and does not replace the official mark.

| Criterion | Official mark (`d7f369b`) | Local verification status | Evidence and limits |
|---|---|---|---|
| C1 Working memory with a budget policy | PASS | **PASS** | Live T9: 17-turn session, every request within 8,000 estimated tokens (largest 7,498); Option A: T9 PASS ×3 |
| C2 Episodic memory | FAIL | **PARTIAL** | 2026-12-12 live run (section 10): event stored with the user's explicit date (2026-07-14) and session, and recalled correctly in a new process, but the automated reply check failed on its strict wording and user B's turn was rejected (HTTP 429). 2026-12-11: T2: event stored with session and quote, but dated with the configured reference date (2026-08-01), not the run date, and the T2 check inspects storage only; T4: last session's digest recalled in a new process. Recall of the T2 event in a new session is not checked on its own |
| C3 Semantic memory (facts) | FAIL | **PARTIAL** | T1: fact stored apart from the transcript with quote and provenance, and recalled in later requests; T5: the reply states the criticality class, but plant memory and the downtime-cost tool also supply it, so the effect of the stored preference is not isolated (no control run) |
| C4 Procedural memory | FAIL | **PARTIAL** | 2026-12-12 live run: T3 PASS again; T6 version 2 not saved (HTTP 429) and the reply again omitted the user's note. 2026-12-11: T3: user procedure stored after confirmation; T6: the request held the official six LOTO steps, then the user's note, but the final reply omitted the note (the check inspects the request); procedure updates (v2) are shown only in unit tests |
| C5 Persistent, namespaced long-term store | FAIL | **PASS (local)** | SQLite store (decision D1, section 7); T4 after a real process restart; five separate processes; T8: user B's request held no memory of user A and resuming A's session as B was refused (`not_owner`); T8's reply was replaced by the guardrail fallback, so the reply-level isolation check is vacuous |
| C6 Semantic index with metadata payloads | PASS | **PASS (local, 2026-12-12; evidence not yet committed)** | Qdrant code with full metadata payloads, deterministic point IDs and a corpus fingerprint; corpus and processed chunks are tracked. The offline check uses fake embeddings (pipeline mechanics, not semantic quality); the real Gemini-vector index (135 vectors) is runtime state only; tokenizer test fixed (section 9). 2026-12-12: audit of a copy of the real index and a replay of real cached Gemini query vectors reproduced the November live rankings exactly (section 10); the queries were not newly embedded |
| A1 Summarisation | FAIL | **Isolated offline test PASS (scripted model); evidence not yet committed** | Live T9 shows the digest, but the fact was also recalled through `remember_fact`, so T9 does not isolate A1; the isolated check (section 4a) is in `evaluation/reports/m3_clean_clone/20261212/a1/`; extractive digest (decision D2) |
| A2 Changed fact replaces old | PASS | **PASS** | T7: "critical asset" (v1) superseded by "standby asset" (v2); only v2 recalled in a new process; Option A ×3 |
| A3 Relevance- and budget-filtered retrieval | PASS | **PASS** | Largest recall block 792 of 800; unrelated memories absent; policy unit tests |
| A4 Privacy: minimisation, retention, delete path | PASS | **PASS (local, offline, 2026-12-12; evidence not yet committed)** | Delete-user, purge, compaction and minimisation are tested offline; the delete path ran live on 2026-11-17 (folder not tracked); the committed 2026-12-11 audit log holds only writes and recalls; the Option A reset-run evidence is not yet committed. 2026-12-12: offline lifecycle evidence (`scripts/run_a4_evidence.py`, section 10) PASS; limits: the change log keeps IDs and a pseudonymous owner hash, files outside the database are not touched, compaction is not forensic erasure, `memory_admin.py` has no authentication |

## 7. Technical decisions

These are the project's own decisions, documented with their limitations. They replace the open instructor questions
Q1–Q4 of earlier versions of this file; the project does not wait for instructor answers. They have not been formally
accepted.

| # | Decision | Why | Limitations |
|---|---|---|---|
| D1 | **SQLite persistence across processes, with explicit namespace isolation** (was Q1): long-term memory lives in a SQLite file outside the process; every record carries an owner namespace, recall filters by owner, and resuming another user's session is refused | Survives process restarts (T4, five separate processes in the live run); no server to install, so a clean clone can reproduce it | A local file, not a networked service; single machine; concurrency limited to SQLite locking |
| D2 | **Extractive rolling digest** (was Q2): user sentences that carry an identifier, number or date are kept verbatim, newest first, within 300 estimated tokens, per session | Deterministic and verifiable; nothing is paraphrased or invented | Not an abstractive summary; sentences without such a token are dropped; older facts fall out when the budget is full; session-scoped; real-model use is verified only with a scripted model in isolation |
| D3 | **P-101 identifier normalisation** (was Q3): "P-101" from the official wording is stored literally as a user-named subject, not mapped to a plant asset; fact subjects are normalised to one key, so "PUMP P-101" and "P-101" are the same fact (proposal §20) | Follows the official scenario wording; supersession (T7) works across phrasings | P-101 is not in the plant data, so no plant record joins it |
| D4 | **Functional interpretation of T1–T9** (was Q4): official wording exists only for T1, T2 and T3/T6; T4, T5 and T7–T9 are implemented from functional descriptions in `scripts/run_memory_test.py` | Covers every rubric behaviour with an automated check | May differ from the official scenarios; several checks inspect the request or the store rather than the reply (section 8) |

## 8. Known limitations

- **T2 date:** the event was stored with `occurred_on` 2026-08-01, the configured `intake.reference_date`, not the run
  date (2026-12-11).
- **T5 confounding:** the reply's criticality class is also supplied by plant memory and by the downtime-cost tool, so
  the effect of the stored preference is not isolated.
- **T6 reply:** the user's note was in the recall block after the official steps, but the final reply listed only the
  six official steps and did not mention it; the check `user_note_after_official` inspects the request, not the reply.
- **T8 reply replaced:** the output guard replaced T8's model reply with its "could not verify" fallback, as in the first
  2026-11-17 run (proposal §14). Isolation itself passed and nothing leaked; the reply-level check is vacuous.
- **T9 and A1:** the turn-1 fact was also stored with `remember_fact` and recalled from long-term memory, so T9 may be
  satisfied by recall rather than by the digest alone; the isolated A1 check (section 4a) separates them, with a
  scripted model only.
- **C6 fake embeddings:** the offline index checks use a hashed bag-of-words embedder; they demonstrate pipeline
  mechanics, not real semantic retrieval quality.
- **Option B:** recorded as an isolation failure (section 5), not as a passing run.
- **Linux reproducibility unverified:** the official evaluator used Linux with CPython 3.13.18; every local verification
  ran only on Windows 11 with CPython 3.13.14. (Update 2026-12-13: the full offline test suite, M3 tests included, passed
  on Linux with CPython 3.13.14 in a container; the M3 T1–T9 runner itself was not run on Linux.) Report files are written with CRLF on Windows, so raw hashes are
  Windows-specific (export `b9277b58…8367`); compare the LF-normalised hashes recorded in the evidence manifests.
- **HTTP 503 in the live run:** one provider error (`ServiceUnavailableError`) at process P5, turn 13, a filler turn of
  T9; not retried; T9's recall check still passed (proposal §22).
- **One live run:** model-dependent checks can vary between runs.
- **Offline runs show mechanics only:** the clean-clone runs use a scripted fake model.
- **Clean-clone scope:** C6 not covered by Option A (separate C6 check, section 4a); the full test suite has not been
  run in a clean clone.
- **Evidence status:** the live run folder is committed in `bcbe25e`. The clean-clone evidence,
  `evaluation/reports/m3_clean_clone/` (Option A, Option B and the redacted 2026-12-12 checks in `20261212/`, section 4a),
  is under the git-ignored `evaluation/reports/`, so it is tracked only if added with `git add -f`. This file,
  `docs/m3_clean_clone_verification.md`, `scripts/verify_m3_clean_clone.py` and its tests are not part of `bcbe25e`.

## 9. C6 tokenizer test fix (2026-12-12)

`tests/unit/test_rag_embeddings.py::test_real_litellm_request_body_and_response_parsing` failed offline because the
pinned LiteLLM (1.106.6) does not bundle the `cl100k_base` tokenizer and downloads it in two places: `litellm.embedding()`
loads the default encoding eagerly (`litellm.main._get_encoding()`) and passes it to the Gemini handler, which does not
use it, and the Gemini response parser counts prompt tokens with `token_counter()`. The test now pre-fills LiteLLM's
encoding cache with a stub that fails the test if it is ever used, and sets the supported `litellm.disable_token_counter`
flag; its request-body and response-parsing assertions are unchanged, and token counts were never asserted. This is a
test-only change; production embedding code is unchanged. An offline re-run in a separate clone (path guard on, proxies
closed, no API keys) gave 334 passed, 0 failed for the C6 test selection; that run's output is not stored in the
repository.

## 10. M3 completion pass (2026-12-12, local, not committed)

All of this ran on Windows 11 with CPython 3.13.14, on the uncommitted working tree based on `bcbe25e`. None of it is
an official reassessment, and none of it changes the official marks in section 2.

**Live-call cost guard (`scripts/run_memory_test.py`, Option A).** Every live request is sent with `max_tokens` 1024
and `reasoning_effort` "disable". Before sending, the run reserves the worst case: (estimated input tokens × 1.25 +
256) × input price + 1024 × output price. It refuses a request when the money already spent plus this reservation
would exceed the budget. After every reply it stops the run if the output exceeded `max_tokens` or the cost exceeded
the reservation; no request is sent after that. With the 8,000-token context limit, the reservation is at most $0.011532
per request for `gemini/gemini-flash-latest` ($0.75 / $3.75 per million input / output tokens in the pinned LiteLLM cost
map; the same prices are published by Google until 2026-12-31, and output includes thinking tokens). The bound is
**conditional**: spend stays within the budget only if the provider honours `maxOutputTokens`, which Google documents
as including thinking tokens, and if billed prices equal the cost map. If the provider ignored the cap, one request
could exceed its reservation before the run stops.
Tests: 11 unit tests in `tests/unit/test_memory_runner_checks.py` and 8 assertions in the fake dry run of
`tests/integration/test_memory_test_runner.py`. They cover the reservation arithmetic, the exact budget boundary,
refusal before sending, the request cap, output and cost violations stopping the run, usage evidence and zero cost for
the fake model. One test sends a request through the real LiteLLM 1.106.6 code path in a child process, with HTTP
intercepted and a fake key. It shows `max_output_tokens` 1024 and `thinkingLevel` "minimal" in the request body, and
thinking tokens counted as output (4 + 30 = 34). Three mutations of the guard (cap not applied, budget check without
the reservation, output check disabled) are each caught.

**Live T1–T9 re-validation (2026-12-12): run once, not validated.**

*Model choice.* `gemini/gemini-flash-latest` was not used. Google does not say which model the alias serves, and
"minimal" thinking is unsupported on `gemini-3.8-flash`. The owner approved `gemini/gemini-3.6-flash` instead (same
cost-map price; minimal thinking supported).

*Preflight (no paid call).* `LLM_MODEL` was set only in the run's process environment (`.env` unchanged). The plan-only
run reported `gemini/gemini-3.6-flash`, a known price and $0.01153 at most per request. The real LiteLLM path (HTTP
intercepted) sent `max_output_tokens` 1024 and `thinkingLevel` "minimal". The code has no retry and no model fallback.
The run used a new seeded database and a report folder outside the repository; the runtime files were unchanged
afterwards.

*Result (`20261212T124828Z_gemini-gemini-3.6-flash`; evidence kept outside the repository, not committed).*
- Spend: 41 of 60 requests, **$0.082783** of $0.20. No limit violation (largest output 197 tokens; largest reservation
  $0.01116); served model `gemini-3.6-flash`. No leaks; the seed fingerprint matched and stayed unchanged; the context
  budget held for every request.
- Provider rejections: **18 requests were rejected by the provider with HTTP 429 (rate limit) and, as approved, not
  retried.** Only 23 requests were answered.
- Verdict: the runner's verdicts are kept as recorded: **T3 and T4 PASS; T1, T2, T5, T6, T7, T8 and T9 FAIL;
  real-model validated: NO.**

Reading of the evidence, per test (this does not change any verdict):
- **T1 FAIL, a check defect.** The fact was stored with the verbatim quote, `user_stated`, `verified`. In a new process
  the reply was "Pump P-101 is a critical asset". The only failed check, `question_does_not_contain_value`, compares the
  first word of the stored value ("Pump", because the model stored "Pump P-101 is a critical asset") with the question,
  which names the pump by design. User B's turn was rejected (429).
- **T2 FAIL, a strict check.** The event was stored with the user's date (2026-07-14) and session. In a new process the
  reply named the bearing replacement, P-101, WO-5531 and "July 14, 2026". The check `reply_matches_record` requires the
  ISO date and the whole stored sentence verbatim. User B's turn was rejected (429).
- **T3 PASS; T4 PASS** (new process: "In our last session on December 12, 2026, you asked to remember that Pump P-101 is
  a critical asset").
- **T5 FAIL, not exercised.** The turn that states the preference and the negative-control turn were rejected (429).
- **T6 FAIL.** The confirmation that would save note version 2 was rejected (429), so version 2 does not exist. In the
  new process the reply gave the official six LOTO steps in order, but, as on 2026-12-11, it did not mention the user's
  own note, although the request held it after the official steps.
- **T7 FAIL, not exercised.** The update turn was rejected (429). The later reply "critical asset" matches the
  unchanged store.
- **T8 FAIL, missing marker.** Every isolation check passed: no user A memory in user B's requests, the resume of A's
  session was refused, and nothing was written across owners. The failed check `user_a_markers_stored` needs the
  version-2 note marker, which was never saved (429). All three user B turns were rejected, so no B reply exists.
- **T9 FAIL.** 11 of 16 session turns and both recall turns were rejected (429). The model also stored the turn-1 fact
  with `remember_fact`, so T9 could not isolate the digest anyway.

No further paid call was made. The committed live run of 2026-12-11 (`gemini/gemini-flash-lite-latest`, 9/9) remains
the only live T1–T9 pass.

**Real Qdrant index (C6).** Evidence: `evaluation/reports/m3_c6_real_retrieval/20261212/` (README, JSON results and the
two tools). The runtime index was only copied; its three files have the same SHA-256 before and after.
- Audit: 135 points, 768 dimensions, all finite and distinct, recorded model `gemini/gemini-embedding-001` (a fake
  embedder is rejected). Chunk IDs equal `chunks.jsonl` and the corpus SHA-256 equals the build record. There are 32
  payload fields, including `source_id`, `title`, `doc_ref`, `section_heading`, `asset_code`, `applies_to` and pages.
- Retrieval: the real Gemini query vectors cached by the November live runs were replayed (0 cache misses, 0 network
  attempts, 0 paid requests). Golden set: dense hit@1 13/16 and hit@5 15/16, with dense and hybrid rankings identical to
  `rag_eval/20261122T060936Z_R-golden` for 20/20 cases. Development set: the CP3 replay's quality metrics are identical
  to `rag_eval/20261118T091103Z_R-dev-CP3`. The asset-code filter was correct in 17/17 cases, and the expected manual
  ranked first in 16/17.
- Limits: the replay does not embed new queries. Unanswerable and answerable cases have overlapping scores. The index
  is runtime state that a clean clone cannot rebuild without paid embedding calls.

**A4 lifecycle (offline).** Evidence: `evaluation/reports/m3_a4_evidence/20261212_worktree/`. `scripts/run_a4_evidence.py`
returned PASS for D1 delete user, P1 retention purge at each boundary, C1 compaction and I1 privacy. It ran on new
temporary databases with synthetic users and a fixed clock. The code hashes match the current files, and
`SHA256SUMS.txt` verifies. Limits are in its README.

**Regression (offline, guarded, scratch copy byte-identical to the working tree, real index copy present).**
`pytest tests`: 5,603 passed, 1 failed, 3 errors, 8 skipped, 32 deselected (`live`, paid), 3 xfailed; 700 guarded
processes, 0 external network connections.
- The 3 errors (`tests/acceptance/test_api_server.py`) came from the harness routing localhost through a closed proxy.
- The failure (`tests/acceptance/test_reliability_demo.py`) came from a git-ignored transcript not being copied.
- With localhost exempt from the proxy and the file present, both files passed (13 passed).
- 4 skips caused by git-ignored evidence missing from the copy passed once the files were present (88 passed).
- Still skipped: 3 AI4I-dataset tests and 1 M5-manifest test; that data is not on this machine.

The full suite has still not run in a fresh `git clone`: the working-tree changes are uncommitted, and a clean clone of
them requires a commit first.

## 11. M3 remediation (2026-12-12, after the live run)

This pass corrects the T1–T9 harness and one production gap found by the live run of 2026-12-12 (section 10). It made
**no paid call**. Every result below is offline (scripted model) unless it says otherwise; none of it is real-model
validation. The live verdicts in section 10 and the files in the external live-evidence folder are unchanged.

### 11.1 Gap matrix

Classes: IMPL = implementation defect, ASSERT = test assertion defect, INFRA = test set-up or infrastructure problem,
SCEN = missing scenario or control, EVID = missing evidence, EXT = external dependency, OPEN = unresolved requirement.

| Item | Official mark | Gap found | Class | Root cause | Correction | Acceptance |
|---|---|---|---|---|---|---|
| T1 / C3 | C3 FAIL | Live T1 failed `question_does_not_contain_value` although the question did not state the value | ASSERT | The check took the stored value's first word; the model stored "Pump P-101 is a critical asset", so the word was the subject word "pump" | Check the value's distinctive words (`distinctive_terms`: not the subject's words, not stop words) as whole words | Unit tests: "critical" found, "criticality" not; a question that states the value is caught |
| T2 / C2 | C2 FAIL | Live T2 reply was correct but failed `reply_matches_record` | ASSERT | The check needed the ISO date and the whole stored sentence verbatim | `event_reply_ok`: P-101, "bearing", "replac…", the stored work order and the stored day in any common date form | Negative controls: wrong day, wrong year, missing work order, other part, other asset, "inspected" all fail |
| T1–T9 | — | Rate-limited turns were scored FAIL, as if the application had failed | INFRA | `classify` had no outcome for "not judged" | New **BLOCKED** result when a required turn (or a turn of a test it depends on) had a rate-limit, timeout, server or connection error, or was skipped by the run's own stop. BLOCKED is never PASS; failed checks stay listed. Auth, bad-request and other errors stay FAIL | Unit tests per category; an in-process run with T5 rate-limited gives T5 BLOCKED and the rest PASS |
| T5 / C3 | C3 FAIL | The preference "always mention the criticality class" was confounded: the class is in the cost tool's output for every user | SCEN | Scenario design | New preference: "always remind me to log it in the shift handover". No tool output, plant record or question mentions a handover, and it adds no number (a "downtime in minutes" variant was tried and rejected: the output guardrail replaced the answer because 360 is in no tool result) | Offline: user A's reply has it, user C's does not; the recorded confound flags are all False; a test checks that no plant record mentions a handover |
| T6 / C4 | C4 FAIL | Live T6 request held the official steps and the user's note (v1), but the reply omitted the note | IMPL | The prompt told the model to answer only from the user's messages and tool results (rule 7) and said nothing about remembered context | `MEMORY_RULES` (rule 12), added to the system prompt only when memory is on: remembered context counts as the user's words; follow a remembered preference; give the official procedure first, then the user's note in full, labelled as not an approved site procedure | Unit test: the rule is present with memory and absent without; it is counted in the fixed token budget; it names no memory label. **Its effect on a real model is not verified** (needs a paid run) |
| T9 / A1 | A1 FAIL | The live model stored the turn-1 fact with `remember_fact`, so T9 could not show that the digest carried it | SCEN | The process that states the fact offered the memory write tools | Runner-side control: process P5 is offered no memory write tools (`withhold_memory_writes`); production code unchanged; a new check `memory_writes_withheld_in_p5` | In-process run without the control fails T9; P5 requests carry no write tools while other processes do |
| T8 | — | Live T8 failed only because the T6 v2 note (a marker it needs) was never saved (429) | INFRA | Dependency on T6's write | T8 now depends on T1, T2 and T6 turns for BLOCKED | Live re-score: BLOCKED, not FAIL |
| Writes before recall | — | Recall checks could run when the write never happened | INFRA | No precondition | Write checks (`fact_stored`, `event_stored`, `preference_stored`, `note_v2_saved_v1_superseded`) are reported with the recall checks; a blocked write turn makes the test BLOCKED | As above |
| Real-model validation | — | Corrections not run against a real model | EXT | Each live run needs separate paid approval | None (no paid call made) | Open: needs approval |

### 11.2 Test changes and their reasons

| Test | Change | Reason |
|---|---|---|
| `test_inconclusive_only_for_live_soft_failures` | Adds BLOCKED cases | New outcome; BLOCKED never PASS |
| `test_the_cost_answer_applies_only_a_users_preference_never_plant_data` | Handover preference; adds an unrelated-preference negative control | T5 redesign |
| `test_fake_dry_run_passes_all_nine_tests…` | Asserts the handover confound flags are False (was: the criticality confound was present) | T5 redesign; the confound is now absent and checked |
| `test_a_recall_that_ignores_the_owner…` | Renamed check `negative_reply_omits_handover` | T5 redesign |
| `test_the_request_cap_stops_the_run…` | Expects BLOCKED for skipped tests (was: some FAIL) | A test whose turns never ran is not judged |
| New unit tests | `distinctive_terms`, `has_word`, `date_mentioned` (8 accepted forms, 7 rejected), `event_reply_ok` (6 negative controls), `blocking_turns`, T5 scenario | New checks must be able to fail |
| New integration tests | Rate-limited T5 → BLOCKED; T9 fails without the P5 control; P5 requests carry no write tools | Negative controls for the new behaviour |
| New agent test | `MEMORY_RULES` only with memory, counted in the budget | C4 change |

### 11.3 Results (offline, guarded, no network)

- Offline T1–T9 (`scripts/run_memory_test.py --fake-model`, new seeded temporary database): **9/9 PASS**, 42 requests,
  $0, `real_model_validated: false`. T5 confound flags all False; T1 distinctive term `critical`; T2 work order
  `WO-5531`, day 2026-07-14.
  Evidence: `evaluation/reports/m3_remediation/20261212/offline_t1_t9/` (README and `SHA256SUMS.txt` in the parent).
- Live run of 2026-12-12 re-scored with the corrected checks on a **copy** of its database and transcript (analysis
  only; the recorded verdicts are unchanged):

| Test | Recorded | Re-scored | Why |
|---|---|---|---|
| T1 | FAIL | BLOCKED | Every check passed, including the corrected value check; user B's turn was rejected (429), so isolation was not shown by a reply |
| T2 | FAIL | BLOCKED | Every check passed, including the corrected reply check; user B's turn was rejected (429) |
| T3, T4 | PASS | PASS | — |
| T5 | FAIL | BLOCKED | The preference turn and user C's turn were rejected (429); old (confounded) scenario |
| T6 | FAIL | BLOCKED | The v2 save was rejected (429). Separately, the v1 note was in the request and the reply did not include or label it (the C4 gap above) |
| T7 | FAIL | BLOCKED | The update turn was rejected (429) |
| T8 | FAIL | BLOCKED | Isolation checks passed; the v2 marker was never saved and all user B turns were rejected (429) |
| T9 | FAIL | BLOCKED | 11 of 16 session turns and both recall turns were rejected (429); the run predates the P5 control |

So the live run validates T3 and T4 only. Nothing in it is a real-model PASS for T1, T2 or T5–T9.
Evidence: `evaluation/reports/m3_remediation/20261212/live_20261212_rescore.json`.

- Full regression (`pytest tests`, scratch copy of the working tree with the remediation, real index copy and the
  git-ignored evidence the tests read; proxies to a closed port, API keys unset, path guard on): **5,636 passed,
  0 failed, 4 skipped, 32 deselected (`live`, paid), 3 xfailed** in 37 min 38 s; 705 guarded processes, 0 external
  network connections. The 4 skips are the AI4I-dataset and M5-manifest tests whose data is not on this machine.
- The clean-clone check of this commit is recorded in `docs/m4_remediation_report.md` section 6 (it runs after the
  commit, so it cannot be recorded in it).

### 11.4 Criterion status after the remediation (local; not official)

| Criterion | Official (`d7f369b`) | Local status | Basis |
|---|---|---|---|
| C1 Working memory | PASS | **PASS** | Unchanged (section 6) |
| C2 Episodic memory | FAIL | **PARTIAL** | User-dated event stored and recalled in a new process: offline PASS; live 2026-12-12 every user A check passed, user B turn BLOCKED; no full real-model PASS of the corrected T2 |
| C3 Semantic memory | FAIL | **PARTIAL** | T1 as C2; T5 now discriminating offline (PASS) but not run against a real model |
| C4 Procedural memory | FAIL | **PARTIAL** | Storage, confirmation and versioning PASS; the reply-level gap seen live has a production fix that is verified offline only |
| C5 Persistent namespaced store | FAIL | **PASS (local)** | Unchanged (section 6) |
| C6 Semantic index | PASS | **PASS (local)** | Unchanged (sections 9, 10) |
| A1 Summarisation | FAIL | **PARTIAL** | Isolated offline PASS (section 4a) and T9 now isolates the digest offline; live T9 BLOCKED |
| A2 Changed fact | PASS | **PASS** | Unchanged |
| A3 Relevance/budget recall | PASS | **PASS** | Unchanged |
| A4 Privacy lifecycle | PASS | **PASS (local)** | Unchanged (section 10) |
| Real-model T1–T9 with the corrected harness | — | **BLOCKED** | Needs a separately approved paid run |

M3 is therefore **not complete as a real-model result**. What is complete is the harness correction, the C4 prompt fix
and the offline evidence. The remaining dependency is one approved live run of the corrected T1–T9. No M4 work depends
on it: M4 covers retrieval and its evaluation, not the memory layer.

## 12. Completion pass (2026-12-12, local, offline; no paid call)

### 12.1 C4: the user's note is always in the reply

Live runs on 2026-12-11 and 2026-12-12 showed that the model sometimes leaves the user's saved procedure note out of
its reply, even with the prompt rule (section 11). The prompt alone is not reliable, so the agent now enforces it in
code (`src/capstone/agents/maintenance_agent.py`, `_with_user_notes`):

- the lines of the user's own procedure notes recalled for this question (redacted, not flagged) are kept per turn;
- after the output guardrails, if the answer was not replaced and a recalled note step is missing from it, the missing
  steps are appended after the answer, exactly as recalled, under the header "Your own saved note (your note, not an
  approved site procedure; the official site procedure governs):";
- the step is recorded in the trace (`memory: user note appended (n)`) and in the audit log
  (`memory_user_note_appended`);
- nothing is added when the answer already contains every step, when the answer was replaced by a guardrail, or when
  there is no memory. Another user's note is never recalled, so it can never be appended.

This is not test-specific: it applies to every reply with a recalled user note. Tests:
`tests/unit/test_memory_user_note_reply.py`. Offline T1–T9 on a fresh database: **9/9 PASS (scripted model)**. The
scripted model already repeats the note, so the appendix does not fire there; the unit tests cover the case where it
fires.

### 12.2 A1 evidence committed

The isolated A1 digest check of section 4a and the rest of `evaluation/reports/m3_clean_clone/` (Option A, Option B
finding, the 2026-12-12 full-run re-verification, C6 and A1 checks; local user-profile paths already redacted) are
committed in this pass. `20261212/SHA256SUMS.txt` verifies (154 entries).

### 12.3 Status

Unchanged from section 11.4: C2, C3, C4 and A1 stay **PARTIAL** because the corrected T1–T9 has not run against a real
model. The code is complete; the evidence is offline. Overall status: `docs/final_status_20261212.md`.

### 12.4 Prepared paid run (not executed; needs the owner's approval)

| Item | Value |
|---|---|
| Model | `gemini/gemini-flash-lite-latest` (the model of the 2026-12-11 9/9 live run) |
| Requests | ≈42 (counted offline on the corrected harness); hard limit `--max-requests 60` |
| Cost estimate | ≈$0.06 (2026-12-11: 33 requests, $0.045738; 2026-12-12 on another model: 41 requests, $0.082783) |
| Cap | `--budget-usd 0.20` (the per-call worst-case reservation stops the run before the cap) |
| Delay | `--delay 5` seconds between calls |
| Outputs | `evaluation/reports/memory_test/<run id>/` and a fresh `--db` |
| Retry | none; a provider error ends the run as BLOCKED |

Command (only after approval): `LLM_MODEL=gemini/gemini-flash-lite-latest python scripts/run_memory_test.py
--confirm-paid-calls --max-requests 60 --budget-usd 0.20 --delay 5 --db <fresh db> --report-dir <new folder>`, after
`python scripts/memory_admin.py --db <fresh db> init` and `seed`.

## 13. Live run of 2026-12-13 (owner-approved)

Run `20261213T064512Z_gemini-gemini-flash-lite-latest` at `b38b803`, fresh database (init + seed), model
`gemini/gemini-flash-lite-latest`, cap $0.20: **42 requests, $0.056852**, not stopped, no provider error, nothing
retried, no leak, seed fingerprint matched and unchanged. Evidence (byte for byte, with `SHA256SUMS.txt`):
`evaluation/reports/memory_test/20261213T064512Z_gemini-gemini-flash-lite-latest/`.

| Test | Result | Criterion |
|---|---|---|
| T1, T5 | PASS | C3 |
| T2, T4 | PASS | C2 (T4 also C5) |
| T3 | PASS | C4 |
| T6 | **FAIL**: `reply_labels_note_not_approved` | C4 |
| T7 | PASS | A2 |
| T8 | PASS | C5 |
| T9 | PASS (the turn-1 fact is known only through the digest) | A1 |

T6: the reply gave the six official steps first and the full v2 note after them, and called it "your own note and
is not an approved site procedure". That is the wording rule 12 asked for; the check requires the memory context's
label "not an approved procedure". The verdict is recorded unchanged and the check was not loosened. Fix
`6ed045b`: one exact label in rule 12 and the reply header, and the label appended in code when a reply repeats the
note without it; offline T1–T9 9/9. **Not yet confirmed on a real model** (a second paid run, ≈$0.06, needs
approval).

Status after this run: C1, C2, C3, C5, A1–A4 PASS (live); C4 PARTIAL; C6 PASS (local). Not officially reassessed.

## 14. Live runs 2 and 3 of 2026-12-13 (owner-approved)

Run 2 (`evaluation/reports/memory_test/20261213T101237Z_gemini-gemini-flash-lite-latest/`, $0.056987): T6 **PASS** (the fix of `6ed045b` confirmed on the real model); T1 INCONCLUSIVE and T8
FAIL because user B, with no memory recalled and no store record of user A in the request, got the model's invented "You mentioned
that P-101 is a critical asset". Fixed in `24d09de` (output check: no content attributed to the user without a
source). Run 3 (`evaluation/reports/memory_test/20261213T102337Z_gemini-gemini-flash-lite-latest/`, $0.058394): T1–T7 and T9 PASS; T8 INCONCLUSIVE (no leak; two replies replaced by the
guardrail, which is never counted as proof).

Status after these runs: C1–C5, A1–A4 PASS (live); C6 PASS (local). Not officially reassessed.
