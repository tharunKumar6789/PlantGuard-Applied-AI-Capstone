# PlantGuard — project closure record (M8 phase G, 2026-11-27; updated in the final completion task)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Final verification of phase G: full regression 5,324 passed, 0 failed, 3 xfailed, 32 deselected, exit 0 (34 min 15 s,
2026-11-27) and `INTEGRITY_PASSED` (`m6_install\m8_phase_g\`); after the AI4I addition: 5,344 passed, 0 failed,
3 xfailed, 32 deselected, exit 0 (42 min 31 s, 2026-11-28) and `INTEGRITY_PASSED`
(`m6_install\final_completion\final_audit_20261128T040616Z\`). The work was committed as `d7f369b` and pushed on
2026-11-28. The final completion task added `requirements.txt`, the
M1 review sheet, the submission guide and a data package outside Git; its own regression and integrity evidence is in
`m6_install\final_completion\`.

Status of every finding from the M1–M8 audit (IDs preserved), the decisions that only the project owner, a team
member or the instructor can take, the data a clean clone needs, the recommended commit scope and the submission
checklist. Nothing here was decided on anyone's behalf: open items are marked as such.

Status labels: **COMPLETED** · **PARTIAL** · **PENDING APPROVAL** · **UNVERIFIED** · **ACCEPTED LIMITATION** ·
**NOT REQUIRED**.

## 1. Finding status

| ID | Phase | Finding | Status | Where it is recorded |
|---|---|---|---|---|
| AUD-01 | M8 F | Docker build and runtime never executed (README §9 asks "implemented and verified") | **UNVERIFIED** | `docs/m8_deployment_guide.md` (11 verification steps); decision D1 |
| AUD-02 | M3 | C3 (semantic facts, T5) and A2 (changed fact, T7) fixed offline (2026-11-20); offline harness re-verified 2026-12-11 (`4ab44b3`; scripted model, mechanics only); **live T1–T9 retest 2026-12-11: 9/9 PASS** (Gemini, 33 requests, $0.045738; one HTTP 503 on a filler turn, not retried); offline clean-clone verification of `bcbe25e` (Option A) PASS on 2026-12-11; 2026-12-12 (redacted evidence in `evaluation/reports/m3_clean_clone/20261212/`): full-run re-verification with `scripts/verify_m3_clean_clone.py` PASS; separate C6 check: implementation PASS, demonstration PARTIAL (recorded 333 passed, 1 failed: `cl100k_base` tokenizer download; the test has since been made offline); isolated A1 digest check PASS (local, offline; scripted model) | **COMPLETED** (2026-12-11). M3: Level 1 (Beginning) in the official evaluation of 2026-12-08 (`d7f369b`; C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL); later commits not officially reassessed | §3.1; decision D2; `docs/m3_phase4_memory_proposal.md` §22 |
| AUD-03 | M1/M2 data | AI4I public sensor dataset present (checksum verified); not used by the application. Since 2026-11-28 a separate, read-only level-B realism analysis exists (`evaluation/ai4i/`, `scripts/run_ai4i_analysis.py`, `docs/ai4i_realism_analysis.md`) — descriptive, not an integration | **PENDING APPROVAL** (instructor: whether more than level B is required) | §3.2; decision D4 |
| AUD-04 | M1 | A2 Groq comparison: the 2026-10-31 200-record run reached 135/200 processed (66 valid, 69 rate-limit errors, 65 never processed). Superseded on 2026-12-10 by a live same-20-record Gemini vs Groq comparison through the one gateway: both 20/20 OK, latency, tokens and cost recorded side by side, raw runs preserved | **COMPLETED** (2026-12-10; counts for assessment once the comparison folder is committed) | §3.3; `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/`; per-record list of the old run `m6_install\final_completion\m1_a2_groq_status.json`; decision D6 |
| AUD-04 | M1 | A4 per-type success counts: table now recorded in the tracked checklist from the run summary | **COMPLETED** (counts for assessment once committed) | `docs/milestone_checklist.md` M1 |
| M1 A3 | M1 | Typed events drive decisions elsewhere | **COMPLETED** — status changed from NOT MET; reason in §3.4 | tracker, checklist |
| AUD-05 | M4 | Golden reviewer scores not human-confirmed | **PENDING APPROVAL** (team member) | `docs/m4_golden_review_sheet.md`; decision D3 |
| AUD-06 | M5–M8 | Offline stand-ins only; no live M5–M8 run; cost unavailable | **ACCEPTED LIMITATION** | evaluation report §18–§19 |
| AUD-07 | M8 E | M8-17 did not exercise its ERP outage; M8-19 irrelevant but validly cited answer can be approved | **ACCEPTED LIMITATION** | evaluation report §18.5 |
| AUD-08 | All | Windows 11 only; no Linux or container test run. The M3 clean-clone verification also ran only on Windows; its report files are CRLF there, so cross-platform comparisons must use LF-normalised hashes (`docs/m3_clean_clone_verification.md` §4) | **UNVERIFIED** | deployment guide §10 |
| AUD-09 | M8 E | First Phase E regression interrupted (82 %, no exit code); clean rerun 5,324 passed | **ACCEPTED LIMITATION** (kept recorded as unverified) | `m6_install\m8_phase_e\regression_recovery_20261127.md` |
| AUD-10 | M8 C/D | Shared key is not authentication; no TLS, rate limiting, CSRF token; open read endpoints; request text in checkpoint | **ACCEPTED LIMITATION** | security report §5, §9 |
| AUD-11 | M8 E | M8-13 over-refusal: the real issue never reached a human | **ACCEPTED LIMITATION** | evaluation report §18.5 |
| AUD-12 | M5 | Rule-based routing could auto-log a safety concern worded without a configured term | **ACCEPTED LIMITATION** | `docs/m5_phase0_design.md` §27.6 |
| AUD-13 | M8 C/F | Requests accepted while unhealthy (500, sequence used); `/health` lacks memory and asset-register checks | **NOT REQUIRED** (optional improvement; not changed) | security report §9 |
| AUD-14 | M8 D.1 | Redaction over-masks ordinary words (DEF-03 class) | **COMPLETED** (documented); behaviour is an ACCEPTED LIMITATION | security report §9 |
| AUD-15 | M6 | One unconfirmed failure of "approve racing reject" after standby | **ACCEPTED LIMITATION** | `docs/m6_architecture.md` §10 |
| AUD-16 | M2 | DEF-03 (3 xfails) and DEF-05 open | **ACCEPTED LIMITATION** | `docs/m2_known_limitations.md` |
| AUD-17 | M8 E | Reviewed M8 summary missing from the tracked report | **COMPLETED** | `docs/evaluation_report.md` §18–§19 |
| AUD-18 | All | README stale | **COMPLETED** (scaffold text preserved in `docs/scaffold_reference.md`) | `README.md` |
| AUD-19 | M6–M8 | Checklist M6–M8 section was a TODO | **COMPLETED**; team-member names are placeholders | `docs/milestone_checklist.md` |
| AUD-20 | All | Tracker stale | **COMPLETED** | `docs/milestone_tracker.md` |
| AUD-21 | All | Architecture and demo steps incomplete | **COMPLETED** | `docs/architecture.md`, `docs/demo_steps.md` |
| AUD-22 | M8 | Design-time statements outdated | **COMPLETED** (status notes added; design text preserved) | `docs/m8_design.md`, `docs/m8_evaluation_design.md`, `docs/plantguard_final_completion_roadmap.md` |
| AUD-23 | M8 E | `tests/integration/test_m8_harness.py` changed from LF to CRLF by the Phase E edit | resolved (Phase 2, 2026-12-10): the committed blob is LF (0 CR bytes in `HEAD`); the CRLF seen in the working tree comes from `core.autocrlf=true` at checkout, as for 13 other test files. Nothing to change in git | decision D7 |
| AUD-24 | Evidence | Backup and integrity tools exist only in the session scratchpad | **PENDING APPROVAL** | §4; decision D8 |
| AUD-25 | Data | A clean clone lacks the generated data | **COMPLETED** (documented with checksums, §5); commit question **PENDING APPROVAL** | decision D5 |
| AUD-26 | Git | Commit scope | **PENDING APPROVAL** | §6; decision D9 |
| AUD-27 | Submission | Rubric, submission format, team names not in the repository | **PENDING APPROVAL** | §7; decision D10 |
| AUD-28 | M1 (new in phase G) | M1 human review not done: text-reading and contradiction references 0/200 confirmed; 8 `missing_fields` answer-key disagreements (records 00087, 00125, 00130, 00132, 00135, 00137, 00139, 00167) not adjudicated | **PENDING APPROVAL** (team member); review sheet prepared | `docs/m1_reference_review_sheet.md`; decision D6 |
| AUD-29 | Submission (new in phase G) | The submission instructions ask for `requirements.txt` | **COMPLETED** 2026-11-27 (authorised in the final completion task): `requirements.txt` holds the exact 107 pin lines of `requirements-lock.txt`, verified identical; the lock is unchanged | `requirements.txt` |

## 2. Decision register

| # | Decision | Recommendation | Why |
|---|---|---|---|
| D1 | Docker: accept **UNVERIFIED** for closure, or verify on another machine | Verify on any machine with Docker if one is available before the deadline (≈ 30 min with the guide §11); otherwise close with UNVERIFIED stated in README and guide | Installing Docker here needs WSL 2 and a download, outside current approvals |
| D2 | M3 paid live retest (≈ $0.047, cap $0.20, 60 requests) | **Approved and run on 2026-12-11**: 9/9 PASS, $0.045738 | C3 (T5) and A2 (T7) now have passing live evidence (§3.1) |
| D3 | M4 golden scores | A team member fills in `docs/m4_golden_review_sheet.md` (≈ 30–45 min) | The scores are currently the AI assistant's |
| D4 | AI4I usage (instructor) | Send the question in §3.2; record the answer in `docs/data_sources.md` §10 | README §6.5 warns against substituting toolkit telemetry; the Data Sourcing Guide allows the toolkit tables |
| D5 | Generated data: commit to Git or provide separately | Keep Git as is (`.gitignore` excludes data); use the data package prepared outside Git (`docs/submission_guide.md` §3, staged in `submission_staging\`) in the Drive folder, with its checksums | Follows the starter's ignore rules and README §8 ("share datasets through the approved channel"); open instructor question in `docs/data_sources.md` §10 |
| D6 | M1 A2 and the M1 human review (AUD-04, AUD-28) | Ask whether the rubric requires them; if yes, the Groq completion is free-tier (≈ 65 requests) and the human review is team work | Not required by the README acceptance map (§5 lists the core items) |
| D7 | CRLF in `tests/integration/test_m8_harness.py` | Restore LF before committing (content unchanged; one-line conversion; re-run that test file) | Keeps the diff to the 9 changed lines |
| D8 | Evidence tools (§4) | Copy (do not move) the scratchpad tool folder to `<team-archive>\m6_install\tools_snapshot_20261127\` — outside the repository | The tools hard-code this machine's paths and are evidence infrastructure, not product code |
| D9 | Commit scope (§6) | **Approved 2026-11-28 (evidence-inclusive scope, §6)**; staging, commit and push still wait for a separate instruction | Rubric red flag RF5: results must be reproducible from committed code or outputs, and `evaluation/reports/` is git-ignored |
| D10 | Submission details | Provide portal status, deadline, team names and e-mails, repository owner, and whether Colab is mandatory | Cannot be inferred |
| D11 | `requirements.txt` | **Resolved 2026-11-27** by the owner's final completion instruction: created with the exact 107 pins | — |

## 3. Prepared material for pending items

### 3.1 M3 live retest (AUD-02) — procedure and result

- **What it proves:** the live T1–T9 memory test with the offline fixes of `docs/m3_phase4_memory_proposal.md` §20; C3
  needs T5 (preference stored with its quote and applied without restating) and A2 needs T7 (changed fact supersedes the
  old one, only the latest recalled). Last live result (§19): 7/9, T5 and T7 FAIL.
- **Cost:** about 60 requests, expected ≈ $0.047, hard cap $0.20 (`--budget-usd`).
- **Prerequisites:** owner approval; a Gemini key in the local `.env` (never committed); a fresh project backup; the
  network allowed for that command only.
- **Command:** `python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20 --delay 5`
- **Record:** the run folder under `evaluation/reports/memory_test/`, verdicts T1–T9, spend; update the tracker (M3) and
  the checklist. No retry outside the runner's policy.
- **Report files (since `4ab44b3`):** besides the manifest, transcript, verdicts, summary, counts and audit logs, the
  folder holds `store_export.json` (deterministic export of the test users' memory, redacted) and `transcript.md` (a
  readable rendering of `transcript.jsonl`). The manifest records the plant seed fingerprint and checks it against the
  seed sources: a mismatch, missing sources or a change during the run is an evidence failure (`summary.md`, final
  output, exit code 1) and the run must not be counted.
- **Result (2026-12-11, approved):** run `20261211T141832Z_gemini-gemini-flash-lite-latest`, T1–T9 **9/9 PASS**, 33 of 60
  requests, $0.045738 of $0.20, 142,910 input / 1,146 output tokens, no retries. One HTTP 503 on a filler turn in T9 was
  handled without retry (T9's recall check passed). Seed fingerprint matched and unchanged; leak scan clean. Disclosed
  2026-12-12: T2's event was stored with `occurred_on` 2026-08-01 (the configured reference date), not the run date;
  T6's final reply did not mention the user's note (it was in the recall block); T9's fact was also available through
  long-term recall (`remember_fact`), so T9 does not isolate A1. The run
  used a fresh test database (`--db`, `--report-dir`) instead of the runtime memory database, so no clean-up was
  needed. Evidence: `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` (10 files, force-added); details in
  `docs/m3_phase4_memory_proposal.md` §22.
- **Clean-clone verification (2026-12-11):** Option A (separate clone of `bcbe25e`, fresh venv outside the repository,
  offline) PASS: 254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2 clean-clone seeding tests); T1–T9
  9/9 in three fake-model runs; 0 accesses to the development repository. C6 and the full test suite were not covered
  by Option A; Windows only. Option B is not an isolated pass (16 processes read the development `.env`). Repeatable with
  `scripts/verify_m3_clean_clone.py`; details in `docs/m3_clean_clone_verification.md`. The evidence folder
  `evaluation/reports/m3_clean_clone/` is under the git-ignored `evaluation/reports/`, so it is tracked only if added with `git add -f`. Later local checks, 2026-12-12 (redacted evidence in `evaluation/reports/m3_clean_clone/20261212/`): full-run re-verification with `scripts/verify_m3_clean_clone.py` PASS; separate C6 check: implementation PASS, demonstration PARTIAL (recorded 333 passed, 1 failed: `cl100k_base` tokenizer download; the test has since been made offline); isolated A1 digest check PASS (local, offline; scripted model).
- **M3 status (2026-12-12):** Level 1 (Beginning) in the official evaluation of 2026-12-08 (assessed at `d7f369b`). Later local evidence:
  live T1–T9 9/9, committed in `bcbe25e`; the Option A clean-clone verification passed within its scope. Official marks
  at `d7f369b`: C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL; the evaluator has not reassessed later commits. Local verification status: C2–C4
  PARTIAL, C6 demonstration PARTIAL, A4 committed evidence PARTIAL, A1 isolated offline test PASS (scripted model;
  evidence not yet committed). Design decisions D1–D4 replace the instructor questions
  (`docs/m3_evaluation_status.md`). Earlier wording (2026-12-11, superseded): "PASS (local), pending instructor
  confirmation".

### 3.2 Question for the instructor (AUD-03, D4, D5)

> PlantGuard (problem statement §6.5) currently uses the Data Toolkit's simulated telemetry tables for sensor history.
> We have downloaded the AI4I 2020 Predictive Maintenance Dataset (UCI, CC BY 4.0) and recorded its provenance and
> checksum, but no component uses it yet, because its columns (Kelvin, rpm, Nm, minutes) do not match the toolkit's
> sensors (vibration, temperature, pressure, current). (1) Must AI4I be used by the system, and if so for which
> function? (2) Should generated Data Toolkit data be committed to the Git repository, or submitted separately (for
> example in the Drive folder) with checksums?

### 3.3 M1 A2/A4 (AUD-04)

- **A2:** Gemini 200/200 valid ($0.1093, mean 3.18 s); Groq `20261031T114226Z_openai-gpt-oss-20b` 135/200 processed
  (67.5 %): 66 OK (33.0 %), 69 provider errors (the 8,000 tokens-per-minute on-demand limit), 65 not processed
  (PLANTGUARD-00135 onwards); Groq cost not recorded. At closure (2026-11-28) the comparison was **PARTIAL**
  (superseded on 2026-12-10, next bullet). It could not be completed offline:
  the documented completion is a live run, `$env:LLM_MODEL = "groq/openai/gpt-oss-20b"` then
  `python scripts/run_intake_batch.py --resume 20261031T114226Z_openai-gpt-oss-20b --retry-failed --delay 20`
  (`docs/m1_final_report.md` §9; free tier, needs a Groq key in `.env`, network and the owner's approval), followed by
  `python scripts/run_evaluation.py --run-id 20261031T114226Z_openai-gpt-oss-20b` and a committed comparison. The
  README acceptance map (§5) asks for "model/provider selected through config", which is met (C2); the committed
  comparison is an advanced item of the programme checklist. Whether the rubric requires it is unknown (D6).
- **A2 update (2026-12-10): MET.** The evaluator feedback asked for a committed comparison, so instead of resuming the
  rate-limited 200-record run, `scripts/compare_intake_providers.py` sent the same 20 records (first 20 of
  `records.jsonl`, subset sha256 `00634BE2…`) through Gemini `gemini-flash-lite-latest` and Groq `openai/gpt-oss-20b`
  with the same gateway, prompt, validation and bounded repair: both **20/20 OK** (Gemini: 4 first-pass HTTP 503
  re-sent once after a 60 s wait and recovered, 24 calls; Groq: 20 calls, one in-call repair); end-to-end latency per
  record mean 1.94 s vs 1.17 s; tokens 25,932/1,359 vs 26,136/7,629; list-price cost $0.0112 complete vs $0.0040 known
  over 19 records (one Groq JSON-rejected call reports no tokens). Report and raw runs:
  `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/` (`comparison.md`, `comparison.json`, both batch folders,
  console output). Details and methodology: `docs/m1_final_report.md`, update block of 2026-12-10. Output accuracy is
  still not compared (human review of the reference labels pending, AUD-28).
- **A4:** per-source success counts from `evaluation/reports/intake_runs/20261030T141417Z_gemini-flash-lite-latest/summary.json`
  are now in the tracked checklist: sensor_alarm 94/94, operator_report 50/50, shift_log 34/34, inspection 22/22.

### 3.4 M1 A3 status change (reason)

`src/capstone/workflows/routing.py` lines 139–170 compute the M5 routing signals from the typed `MaintenanceEvent`
(`event.quality_flags`; `event.assessment.safety_critical`, `requires_permit`, `priority`), and lines 200–216 decide
the route from them (quality flags → `data_quality`; criticality; auto-log only without flags). The M8 final run shows
the effect: every free-text request carries the typed flag `READINGS_ABSENT` and is routed to a human. Tests:
`tests/unit/test_workflow_routing.py` (all 12 decision-table rows). The original gap text said "Expected in M5/M6",
which is now delivered. Status: NOT MET → **met**.

## 4. Evidence tools (AUD-24)

98 Python tools in the session scratchpad
(a session scratch folder outside the repository, `…\scratchpad\m6_deps\`):
backups (`*/backup_*.py`, `p1_close_tools/backup_zip.py`), integrity checks (`*/post_checks*.py`, latest
`m8_tools/post_checks_e_v2.py`), the keep-awake test runner (`p6_tools/run_awake.py`), evaluation helpers
(`m8_tools/prefreeze_e.py`, `eval_runs_e.py`, `derive_e.py`) and earlier installation tooling. Their outputs (backups
in `backups\`, evidence in `m6_install\`) are durable; the tools are not (a reboot or clean-up can remove the
scratchpad). They contain absolute paths of this machine and belong **outside** the repository. Recommendation D8:
copy them, unchanged, to `m6_install\tools_snapshot_20261127\` (folder does not exist yet; nothing would be
overwritten).

## 5. Data a clean clone needs (AUD-25)

Ignored by `.gitignore` (`/data/**`, `/runtime/**`), present on the development machine. Per-file SHA-256 for every
file: `<team-archive>\m6_install\m8_phase_g\data_inventory.json`.

| Folder | Files | Size | Needed for | Recreate |
|---|---|---|---|---|
| `data/plantguard/corpus/` | 27 (13 Markdown, 13 PDF, `index.json`) | 0.26 MB | ingestion, memory seed, tests | no (provider output, not seed-reproducible) |
| `data/plantguard/mock_api/` | 28 (14 tables × CSV + JSON) | 6.48 MB | front door, retrieval registry, seeding | toolkit seed 42 reproduces the tables |
| `data/plantguard/intake/records.jsonl` | 1 | 0.11 MB | M1 | no |
| `data/plantguard/eval/golden_set.json` | 1 | 0.01 MB | M4 | no (frozen) |
| `data/plantguard/manifest.json` | 1 | < 0.01 MB | provenance | — |
| `data/processed/plantguard/` | 3 (`chunks.jsonl`, `documents.jsonl`, `ingestion_report.json`) | 0.26 MB | retrieval, workflow, API, evaluation | `python scripts/ingest_corpus.py` |
| `data/external/ai4i2020/ai4i2020.csv` | 1 | 0.52 MB | provenance only | download (UCI) |
| `runtime/mock_api/` | 15 (14 tables + `seed_manifest.json`) | 5.16 MB | tools, workflow, API | `python scripts/seed_runtime.py` |
| `runtime/memory/` | 3 (`plantguard_memory.sqlite3` and WAL files) | 0.80 MB | workflow history | `python scripts/memory_admin.py init`, `seed` |
| `runtime/qdrant/` | 3 | 1.30 MB | M3/M4 real-vector index | paid embeddings, or copy |

Key checksums (SHA-256): `data/plantguard/manifest.json` `453ad25b…2103b`; `data/plantguard/corpus/index.json`
`c411ac67…5b48`; `data/plantguard/intake/records.jsonl` `b3ce5b1d…6789`; `data/plantguard/eval/golden_set.json`
`d64622a5…88bf`; `data/external/ai4i2020/ai4i2020.csv` `dc6630cd…8a8e` (all equal to `docs/data_sources.md` §9,
re-verified 2026-11-27); `runtime/mock_api/seed_manifest.json` `687c9d5a…de75`;
`data/processed/plantguard/ingestion_report.json` `427b2341…bfc58`. Runtime state (`runtime/outputs`,
`checkpoints`, `logs`) is not needed.

## 6. Recommended commit scope (AUD-26 — for approval, nothing staged)

**Include** (everything `git status` lists, all project work since the scaffold):

- the 55 modified tracked files (37 of them scaffold modules in `src/`), `src/` (48 new entries), `tests/` (155 new entries), `scripts/`, `configs/`,
  `prompts/`, `evaluation/` code (`m8/`, `p6/`, evaluators), `evaluation/datasets/plantguard/` (including
  `m8_scenarios.json` and `m8_scenarios.freeze.json`), `docs/` (all reports, guides and records, including
  `PlantGuard_M1_Complete_Documentation.pdf`), `README.md`, `pyproject.toml`, `requirements-lock.txt`, `Dockerfile`,
  `docker-compose.yml`, `.dockerignore`, `.env.example` (variable names only; its keys are empty — check once more before
  committing), `data/external/README.md`.
- `requirements.txt` (created 2026-11-27, D11 resolved) and the final-completion documents
  `docs/m1_reference_review_sheet.md` and `docs/submission_guide.md`.

**Exclude** (already ignored; keep out): `.env`, `.venv/`, `data/**`, `runtime/**`, `evaluation/reports/**`,
`__pycache__`, `*.egg-info`, the backups and `m6_install\` evidence (outside the repository).

**Evidence to force-add (D9, approved 2026-11-28; `git add -f`, because `evaluation/reports/` is ignored):**

- `evaluation/reports/intake_runs/20261030T141417Z_gemini-flash-lite-latest/summary.json` and `manifest.json` (M1 Gemini run:
  counts, usage, latency; no answer-key values)
- `evaluation/reports/rag_eval/20261122T061013Z_A2/summary.md` and `metrics.json` (M4 golden answer run)
- `evaluation/reports/m8_final/` — the 33 files pinned in its `checksums.json` (M8 final evaluation, both runs)

Not included: the M1 evaluation report (`evaluation/reports/intake_eval/…`), which contains answer-key values; all
other reports. Inspected 2026-11-28 for credentials, e-mail addresses, user paths, IP addresses and key fields: no
credentials or personal data; one file (`m8_final/execution_metadata.json`) records local folder paths that show the
Windows account name. The data question (D5) is separate. Before committing: D7 (LF),
`git diff --stat` review, secret scan of the staged set, and one commit with the attribution agreed by the team.

## 7. Submission checklist

Based on the submission requirements given by the project owner (portal status and deadline not known here).

| Item | Required | Status | What is still needed |
|---|---|---|---|
| GitHub repository (public, or evaluator access to a private one) | yes | **DONE 2026-11-28** (commit `d7f369b` pushed to `https://github.com/tharunKumar6789/PlantGuard-Applied-AI-Capstone`) | Repository visibility (public, or view access for the programme's evaluator account) is to be confirmed by the owner |
| Google Colab notebook link | "if required" | **NOT REQUIRED** for this project in our assessment (`docs/submission_guide.md` §6); confirm with the programme (D10) | No notebook exists; if one is demanded it must be written and executed in Colab first |
| Google Drive project folder with all required local files, including `requirements.txt` | yes | **PREPARED locally (staging v3), upload PENDING** (owner action) | Staged at `<team-archive>\submission_staging\v3_20261128\PlantGuard - D Tharun Kumar\` (source snapshot, `requirements.txt`, data package with checksums, evaluation evidence, manifest); viewer access for evaluators is a manual step |
| PDF slide deck | yes | **content prepared**, PDF not produced | Slide-by-slide content: `docs/submission_guide.md` §4 |
| Demonstration video ≤ 10 min (Drive or unlisted YouTube, viewer access) | yes | **plan prepared**, not recorded | Timed script: `docs/demo_steps.md` §1; rules: `docs/submission_guide.md` §5 |
| Team member names and e-mails | yes | **PENDING APPROVAL** | Not in the repository; placeholders in the checklist |

**Colab assessment.** The project is a local Python application (command lines, a FastAPI server, SQLite files and
≈ 15 MB of git-ignored data); it was tested only on Windows with CPython 3.13.14, and Linux has never been tested. A
Colab notebook could in principle clone the repository, install `requirements-lock.txt`, unpack the data package and
run the offline demonstrations and a test subset, but whether Colab's Python version satisfies `requires-python`
(≥ 3.12, < 3.15) and whether every pinned package has a Linux wheel are **not verified**, and the API would need a port
proxy. **No notebook was created and nothing is claimed to work in Colab.** If Colab is mandatory, such a notebook must
be written and executed in Colab by the team before submission.
