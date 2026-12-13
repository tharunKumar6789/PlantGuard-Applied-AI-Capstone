# M3 clean-clone evidence of 2026-12-12 (redacted copies)

Three local, offline verifications of commit `bcbe25e9e17d30c91a417dcc82083da4f5cc612e`, run on 2026-12-12 on Windows 11
with CPython 3.13.14. **They are local evidence, not formal evaluator acceptance.** The official M3 result is
**Level 1 (Beginning)** (evaluation of 2026-12-08, assessed at `d7f369b`); formal acceptance is pending for every
criterion, and the instructor questions Q1–Q4 are unanswered (`docs/m3_evaluation_status.md`).

The files here are redacted copies of the owner's local archive of these runs (byte-identical originals, kept outside
the repository). Only the redactions in section 4 were made; no result, count or verdict was changed.
`REDACTION_MANIFEST.json` lists every file with its source in the archive, both SHA-256 values and the number of
redactions; `SHA256SUMS.txt` covers every file in this folder (`sha256sum -c SHA256SUMS.txt`).

Common conditions: separate `git clone --no-local --no-hardlinks` of `bcbe25e` outside the development repository; API-key
variables unset and proxies pointed at a closed local port; a path guard (`guard/sitecustomize.py`) in every Python
process recording module origins, file access and network attempts; **0 paid API calls**.

## 1. `fullrun/`: full-run mode of `scripts/verify_m3_clean_clone.py`

- Command: `fullrun/command.txt`; result: `fullrun/exit.txt` (exit=0), `fullrun/console.log` (every check and
  `OVERALL: PASS`), `fullrun/timing.txt` (09:00:12 to 09:14:59).
- Fresh venv: the 107 pinned packages installed from PyPI (`out/steps/05_pip_install_requirements.out`); `pip check`
  clean (`out/steps/07_pip_check.out`); installed = pinned (`out/pins_vs_installed.txt` is empty: 0 differences);
  `out/pip_freeze.txt`.
- **21/21 steps exit 0** (`out/steps/`), **57/57 checks PASS** (`out/check_results.json`).
- pytest (`out/memory_junit.xml`): **254 tests, 0 failures, 0 errors** (1 deselected: the live, paid memory test).
- T1–T9 with the offline scripted model: **9/9 PASS** in run 1, run 2 and the reset run (`out/run1/report/`,
  `out/run2/report/`, `out/run1/report_reset/` `verdicts.json` and `summary.md`); the deterministic store export is
  identical in all three (LF-normalised SHA-256 `37c0ac6d4a7f5fff2cf5eed862ef928465d587c1cc20b207e78f6314cba2f19e`).
  `out/run1/report/` is complete (transcript, audits, manifest); for run 2 and the reset run only the manifest,
  verdicts, summary and store export are included (the rest is identical in kind).
- Isolation: 126 guarded processes, all importing `capstone` from the clone, **0 accesses** to the development
  repository (`out/guard_imports.jsonl`).
- **Limitations:** selected M3 tests only (250 M3 memory tests and 4 M2 clean-clone seeding tests), **not the entire
  project suite**; the scripted model shows mechanics and reproducibility, not model behaviour; Windows only.

## 2. `c6/`: C6 semantic index, offline clean-clone check

- Scripts: `tools/run_c6.sh`, `tools/c6_probe.py`, `tools/guard/sitecustomize.py`; console `console.log`, `timing.txt`.
- The venv of the full run was **reused read-only** (not a fresh dependency installation; `out/pip_freeze.txt`).
- `scripts/ingest_corpus.py --check` (`out/steps/04_ingest_check.out`): 13/13 documents, 135 chunks, 0 errors, outputs up
  to date.
- pytest (`out/c6_junit.xml`, `out/steps/05_pytest_c6.out`): **334 tests: 333 passed, 1 failed**. The failure is
  `tests/unit/test_rag_embeddings.py::test_real_litellm_request_body_and_response_parsing`: LiteLLM tries to download the
  tokenizer **`cl100k_base`**, which its bundled tokenizer folder does not contain, and the closed proxy blocked it. It is
  a hidden offline-data dependency of the test, **not a paid call**: the Gemini request is intercepted with a fake key,
  there were 0 external network attempts, and nothing was downloaded.
- Probe (`out/probe/c6_probe.json`, `ok: true`): 135 chunks with 135 unique IDs, 13 source IDs, valid metadata; index
  built twice with **fake embeddings** (`fake/hashed-bag-of-words`, 768 dimensions): 135 points, point IDs derived from
  chunk IDs and identical across both builds, all payload fields present; the expected source in the hybrid top 5 for
  6 of 6 queries (ranks 2, 1, 1, 1, 1, 1); LiteLLM call attempts: none.
- **Result: PARTIAL (local). Limitations:** one test fails offline (`cl100k_base`); fake embeddings validate the pipeline,
  not semantic retrieval quality; **rebuilding the real Gemini-vector index (135 vectors) is unverified** (it needs paid
  embeddings or the data package); Windows only; venv reused.

## 3. `a1/`: isolated A1 (session digest) check

- Scripts: `tools/run_a1.sh`, `tools/a1_probe.py` (offline scripted model that answers only from text present in the
  request and reports which part held the fact), `tools/guard/sitecustomize.py`; console `console.log`.
- pytest (`out/a1_junit.xml`): **38 passed** (`test_memory_digest.py` 8, `test_memory_agent.py` 26,
  `test_memory_restart.py` 4).
- `out/converse/a1_converse.json`: turn 1 = a synthetic fact ("The spare impeller for pump P-417 is stored in cage 23 of
  the north warehouse."), then 8 filler turns; turns 1–6 carry no digest; from turn 7 the digest holds `[turn 1]` with
  the sentence verbatim. No long-term fact was written (the scripted model calls no tools).
- **Positive** (`out/positive/`): a fresh process resumed the same session; the six-turn window and the recall block did
  not contain the fact; the answer ("cage 23") came from the digest block.
- **Negative control** (`out/negative/`): the same database copy with the digest builder stubbed out in the probe: "I do
  not have that information".
- **New session** (`out/newsession/`, for information): the fact came back through recall's previous-session digest event
  (its `first_question` is the turn-1 text), not through A1.
- `out/fact_absence_grep.txt`: the fact text occurs in no tracked or seeded file of the clone.
- **Result: PASS (local, offline; scripted model). Limitations:** a scripted model, so **real-model use of the digest is
  unverified**; **same-session** verification only (the digest is session-scoped); only sentences with an identifier,
  number or date, within 300 tokens, are kept; Windows only; venv reused.
- A first attempt failed because the probe imported LiteLLM before `get_settings()` (refused by the application by
  design); the probe was fixed and the run repeated. That attempt is not included here (it is in the local archive).

## 4. Redactions (copies only)

| Placeholder | Replaces | Count |
|---|---|---|
| `[REDACTED_PATH]` | the local user-profile part of paths (`<drive>:\Users\<name>`, `/<drive>/Users/<name>`, in plain and JSON-escaped form) and pytest's per-user temp folder name `pytest-of-<name>`; the rest of each path is kept, so clone, venv and repository locations stay distinguishable | 737 |
| `[REDACTED_HOST]` | the machine hostname (`hostname=` attribute of the three JUnit files) | 3 |
| `[REDACTED_SYNTHETIC_KEY]` | a synthetic key-shaped test value (`AIza` followed by one repeated character) in a test parameter name in `fullrun/out/memory_junit.xml` | 1 |

Because of the path redaction, `tools/run_c6.sh`, `tools/run_a1.sh` and `fullrun/command.txt` are records, not runnable
as they are. JSON, JSONL and XML files still parse; test counts, verdicts and the store-export hashes are unchanged.

## 5. Not included

- All databases: the T1–T9 run databases (`run1`, `run2` `memory.sqlite3`), the A1 SQLite test databases, and the two
  fake-embedding Qdrant stores of the C6 probe (`probe/qdrant_a`, `probe/qdrant_b`).
- `.env` files (none existed in the clones), credentials, and environment-derived values: the SHA-256 and the file
  status of the development `.env` were not copied.
- The local preservation baselines of the development repository (`pre/` folders), the doc-edit records, the venv, the
  clones, pytest temporary files, the failed A1 attempt, and an `ls -la` listing of the excluded A1 databases.
