# M3 remediation evidence (2026-12-12)

Offline evidence for `docs/m3_evaluation_status.md` section 11. **No paid call was made, and nothing here is a
real-model result.**

## `offline_t1_t9/`

`scripts/run_memory_test.py --fake-model` on a newly initialised and seeded temporary database, run from a scratch
copy of the working tree with the network blocked (proxies set to a closed local port, API-key variables unset, a path
guard that refuses reads of the development repository). The model is the runner's deterministic scripted model: it
extracts answers from the request text only and records where each came from (`answer_source`). This validates the
memory pipeline and the corrected checks, not a model.

Result: T1–T9 all PASS, 42 requests, $0, `real_model_validated: false`; T5 confound flags all false; T9
`memory_writes_withheld_in_p5` true. The files are the runner's standard report, converted to LF line endings.

`manifest.json` `code_sha256_16` holds the first 16 hex digits of each code file's SHA-256 as read during the run. All
are over LF bytes except `src/capstone/agents/maintenance_agent.py`, which was read with CRLF line endings
(`c5c8e0dbb27ec6e3`); over LF bytes, as committed, it is `e92b672c0effcfb3`.

## `live_20261212_rescore.json`

The live run of 2026-12-12 (`gemini/gemini-3.6-flash`; its files stay outside the repository and are unchanged)
re-scored with the corrected checks on a **copy** of its database and transcript. Analysis only: the recorded live
verdicts stand. For each test: the recorded result, the result under the corrected checks, the failed checks and the
turns that blocked it. T3 and T4 PASS; T1, T2 and T5–T9 BLOCKED by rate-limited (HTTP 429) turns. T5 there still used
the old, confounded preference.

`SHA256SUMS.txt` lists every file in this folder except itself (LF bytes).
