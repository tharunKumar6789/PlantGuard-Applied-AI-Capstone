# PlantGuard — Maintenance & Supply Chain Operations Assistant

**Applied AI Professional Certification Program · IIT Hyderabad · Applied AI Capstone (M1–M8)**

PlantGuard turns raw plant maintenance messages (sensor alarms, operator reports, shift logs, inspections) into
validated maintenance events, looks up the right equipment manual and plant data, recommends a grounded next step with
citations, drafts spare-part procurement, and stops every safety-relevant action at a recorded human approval. It runs
as a five-role agent team behind a LangGraph workflow, with local tracing, bounded retries, a circuit breaker and safe
fallbacks, and is served through a FastAPI API with a status dashboard.

**Model usage, stated plainly.** The M1 intake, the M2 tool-using agent and the M4 answer model call a real LLM
through LiteLLM when a provider key is configured (the approved live runs are recorded in the evaluation reports). The
M5–M8 workflow, the five-role agent team, the API, the demonstrations and the frozen M8 evaluation run on
**deterministic offline stand-ins** (a scripted intake that extracts nothing from free text and an extractive answer
model); no live model is used there, so those results measure control logic (routing, approval, refusal, fallback), not
live-model quality.

> **Status (2026-12-13): implementation complete for M1–M8.** The officially assessed version is commit `d7f369b`
> (2026-11-28) on [github.com/tharunKumar6789/PlantGuard-Applied-AI-Capstone](https://github.com/tharunKumar6789/PlantGuard-Applied-AI-Capstone).
> The post-feedback remediation (2026-12-10 to 2026-12-13) follows it on `main`; it has not been officially reassessed.
> Feedback item by item, with evidence and remaining limitations: [docs/independent_audit_20261213.md](docs/independent_audit_20261213.md).
> Everything was built
> and tested **offline** on one Windows 11 laptop with deterministic stand-in models, mock plant data and **mock
> purchasing only** — nothing is ordered, no supplier is contacted, nothing is paid. Some milestone items are partial or
> await a human decision; the **Docker deployment was verified locally on 2026-12-13** (image built and run in Docker Desktop;
> full test suite passed on Linux in a container). See [Status](#2-status-m1m8) and [docs/project_closure.md](docs/project_closure.md).

This repository started from the programme's empty capstone scaffold. The generic scaffold guidance (all five problem
statements, the acceptance map, evaluation rules and submission checklist) is kept unchanged in
[docs/scaffold_reference.md](docs/scaffold_reference.md).

## Contents

1. [Overview](#1-overview) · 2. [Status M1–M8](#2-status-m1m8) · 3. [Architecture](#3-architecture) ·
4. [Prerequisites](#4-prerequisites) · 5. [Installation](#5-installation) · 6. [Data](#6-data) ·
7. [Configuration](#7-configuration) · 8. [Running PlantGuard](#8-running-plantguard) · 9. [API and dashboard](#9-api-and-dashboard) ·
10. [Evaluation](#10-evaluation) · 11. [Tests](#11-tests) · 12. [Demonstrations](#12-demonstrations) ·
13. [Docker](#13-docker-deployment) · 14. [Known limitations](#14-known-limitations) ·
15. [Repository structure](#15-repository-structure) · 16. [Documentation index](#16-documentation-index)

## 1. Overview

| Capability | Milestone | What it does |
|---|---|---|
| Structured intake | M1 | LLM extraction (LiteLLM, provider chosen by configuration) into a typed `MaintenanceEvent`; deterministic checks for missing fields, units, impossible readings and text/sensor contradictions |
| Tool-using agent | M2 | Sensor history, downtime cost, spare parts, technician availability and a human-review request as deterministic, mock-backed tools; input/output/action guardrails |
| Memory and index | M3 | Persistent, namespaced plant memory (SQLite); Qdrant index of manuals and SOPs with asset metadata |
| Grounded answers | M4 | Hybrid search with reranking, citation validation, abstention, safety refusals with the governing SOP, PDF ingestion |
| Workflow | M5 | LangGraph flow intake → root cause → recommendation → risk routing; minor criticality-C issues auto-logged, everything else interrupted for a persisted human approval; no repeated action on resume |
| Agent team and MCP | M6 | Log Intake, Manual RAG, Maintenance Recommendation, Procurement and Safety Reviewer roles (≤ 8 handoffs, ≤ 1 revision); read-only ERP lookups over a local MCP server; procurement drafts approved only by their exact hash; at most one mock purchase record per run and part |
| Observability and reliability | M7 | Local JSON tracing with run and trace IDs and redaction; bounded retries, circuit breaker and safe fallback (always ends at a human) for the sensor feed and ERP; failure injection |
| Evaluation, guardrails, API | M8 | Front door with the M2 input guardrail; frozen 20-scenario evaluation (0 safety failures); adversarial security tests; FastAPI API with a demonstration key and a read-only dashboard; Docker deployment (verified locally 2026-12-13) |

## 2. Status M1–M8

> **Update 2026-12-12 (completion pass, not officially reassessed).** The evaluator feedback items for M3–M8 were worked on locally: M3.C4 reply fix and committed A1 evidence; M5.C1 audit-list reducers; M5/M6 process-level kill-and-resume transcripts with MCP lookups (exactly one purchase record); the `erp://suppliers` MCP resource read by Procurement; M6 team rationale; M7 model spans with tokens and cost, pseudonymous user and session IDs, a per-run KPI table and a seeded with/without-wrappers comparison; an M8 LLM-judge metric (implemented and tested offline; run live on 2026-12-13, next note) and a reproducibility re-run of the frozen evaluation. The official marks are unchanged. One matrix with official status, local status, tests, evidence and remaining limitations: [docs/final_status_20261212.md](docs/final_status_20261212.md).

> **Update 2026-12-13 (validation, local only).** Full test suite from fresh clones with no API key and no network: without the data package 4,670 passed, 0 failed, 0 errors (skips with reasons); with the data package 5,735 passed, 0 failed, 0 errors; on Linux in a container 5,735 passed, 0 failed, 0 errors. Two pre-existing defects found by the clean clones were fixed (test skip markers; a missing committed transcript). The Docker image was built and the 11 deployment checks were run. Evidence: `evaluation/reports/final_validation_20261213/`. The 32 paid live tests were not run. **Final regression at the last code commit `24d09de`:** without the package 4,678 passed, with it 5,744 passed on Windows and 5,744 on Linux, 0 failed, 0 errors in all three; Docker image rebuilt at `24d09de`, checks 1–10 PASS (details: `docs/independent_audit_20261213.md` §9).

> **Update 2026-12-13, paid validations (owner-approved, $0.218084 of a $0.30 cap, including the M7 live trace).** M3 T1–T9 on `gemini-flash-lite-latest`: run 1 8/9 PASS, T6 FAIL on the note's label (fixed in `6ed045b`); T6 PASS on the real model in runs 2 and 3; run 3 (with a new output check, `24d09de`) T1–T7 and T9 PASS, T8 INCONCLUSIVE without any leak. M8 LLM judge on the 20 golden cases: 20/20 judged (EV-011 hit a provider 503 in part 1, was not retried automatically, and was judged by one separate call in part 3). M8 re-score after one change: both runs 36/36 judged (behaviour appropriate 33/36 baseline, 29/36 dense-only). Independent re-check of all 77 checklist items, revised after an independent evaluator re-check: 66 PASS, 0 PARTIAL, 11 BLOCKED (no stated reason), 0 FAIL (local; not officially reassessed): [docs/independent_audit_20261213.md](docs/independent_audit_20261213.md).

| Milestone | Status | Open items |
|---|---|---|
| M1 Provider-agnostic intake | Core items PASS; A1 PASS; **A3 met** (typed events drive M5/M6 routing); **A4** per-type table now recorded in the checklist | **A2 met (2026-12-10)**: same-20-record Gemini vs Groq comparison with latency, tokens and cost in `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/comparison.md` (`scripts/compare_intake_providers.py`); both 20/20 OK; end-to-end latency per record (every call summed, 4 Gemini 503 retries included) mean 1.94 s vs 1.17 s, latest-result latency 1.48 s vs 1.17 s; human review of reference labels pending (0/200; sheet prepared) |
| M2 Tool-enabled agent | PASS (offline, and approved live runs 6/6); **C1 clean clone met (2026-12-10)**: the 14 mock JSON tables are tracked and `scripts/demo_agent.py` records a transcript of the agent choosing tools for a pump alarm (§12) | DEF-03, DEF-05 (low); live Gemini transcript of 2026-12-10 tracked in `evaluation/reports/agent_demo/20261210T132751Z_live/` |
| M3 Memory + index | **Official evaluation 2026-12-08: Level 1 (Beginning)** (assessed at `d7f369b`; C1, C6, A2, A3, A4 PASS; C2–C5, A1 FAIL); later commits not officially reassessed. Later local evidence: live Gemini T1–T9 9/9 PASS on 2026-12-11 (`gemini/gemini-flash-lite-latest`, committed in `bcbe25e`); offline clean-clone verification of `bcbe25e` PASS (Windows 11, CPython 3.13.14); 2026-12-12: per-call live cost guard with tests, real Qdrant index audit and real-vector retrieval replay PASS (rankings identical to the November live runs), A4 offline lifecycle evidence PASS, isolated A1 digest check PASS (scripted model); a second live run (`gemini/gemini-3.6-flash`, $0.082783) was not a validation: 18 of 41 requests were rejected with HTTP 429 ([m3_evaluation_status.md](docs/m3_evaluation_status.md) §10) | Local status (2026-12-13): C1–C6 and A1–A4 PASS; live T1–T9 runs of 2026-12-13 and the fixes between them in [docs/independent_audit_20261213.md](docs/independent_audit_20261213.md) §3, §10 (latest run: T1–T7, T9 PASS, T8 INCONCLUSIVE without a leak); official wording of T4, T5 and T7–T9 not in the repository |
| M4 Production RAG | PASS (real-model baseline recorded) | Golden reviewer scores await **human confirmation** |
| M5 Workflow + checkpointing | COMPLETED | — (rule-based routing is a documented limitation) |
| M6 Multi-agent + MCP | COMPLETED | One unconfirmed one-off test failure recorded |
| M7 Observability + reliability | COMPLETED | Breaker state is per process |
| M8 Evaluation, guardrails, API | Phases A–E COMPLETED; phase F Docker verified locally 2026-12-13; phase G documentation done | Decisions listed in [docs/project_closure.md](docs/project_closure.md) |

Latest full regressions (2026-12-13, fresh clones, offline; counts in the update note above and in
[docs/final_status_20261212.md](docs/final_status_20261212.md) §3). Earlier full regression (2026-11-28): **5,344 passed, 0 failed, 3 xfailed (known defect DEF-03), 32 deselected (live
tests), exit 0, 42 min 31 s** (JUnit and console output are held in the team archive outside Git,
`final_completion/final_audit_20261128T040616Z/`). Detailed status: [docs/milestone_tracker.md](docs/milestone_tracker.md); evidence per item:
[docs/milestone_checklist.md](docs/milestone_checklist.md).

## 3. Architecture

```text
 request text ──► M8 front door (M2 input guardrail, exactly one registered asset tag) ──► clarify / refuse
                         │ valid record
                         ▼
 M6 team graph (embeds the M5 workflow state; ≤ 8 handoffs, ≤ 1 revision)
   Log Intake (M1)  ──► Manual RAG (M4 retrieval + answer, M3 index) ──► Maintenance Recommendation
        │                                                                   │
        │          M5 routing table: auto_log | human_approval | refuse     │
        ▼                                                                   ▼
   Procurement (read-only ERP lookups, in process or over MCP) ──► Safety Reviewer (re-verifies; pass/revise/escalate)
                         │
                         ▼
 M5 action store (SQLite): auto-log record, human-review request, approval interrupt (LangGraph checkpoint)
                         │ human decision (record ID + recommendation hash [+ draft hash])
                         ▼
 approved record · P5 procurement store: exact-draft confirmation, fresh stock re-check, one mock purchase record
 M7 around it all: tracing (JSON lines), retries, circuit breaker, safe fallback, failure injection
 M8 API (FastAPI) and dashboard over the same runner · M8 evaluation harness over the same front door and runner
```

Full description: [docs/architecture.md](docs/architecture.md).

## 4. Prerequisites

- **Tested:** Windows 11 Pro, CPython **3.13.14**, PowerShell. `pyproject.toml` allows Python ≥ 3.12, < 3.15, but only
  3.13.14 was tested. Linux and macOS were **not** tested.
- About 0.4 GB of disk for the virtual environment (measured); no GPU.
- No API key for any offline command, test, demonstration, the API or the evaluation. A Gemini or Groq key is needed
  only for the explicitly approved live runs (M1–M4), placed in a local `.env` that is never committed (see
  `.env.example`).
- Docker is **not** needed for local use.

## 5. Installation

From the project root:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1                     # Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt     # the exact 107 pinned versions (pywin32 only on Windows)
python -m pip install --no-deps -e .           # the project itself, without changing any pin
python -m pip check                            # expected: "No broken requirements found."
```

`requirements.txt` contains exactly the 107 pin lines of `requirements-lock.txt`, the authoritative lock (resolved on
Windows/CPython 3.13); either file can be used and they must stay identical. Do not upgrade pins individually.

## 6. Data

`.gitignore` excludes `/data/**` and `/runtime/**`, with two force-added exceptions: the 14 mock JSON tables (since
2026-12-10) and, since the Phase 1 data-packaging commit (2026-12-11), the rest of the synthetic Data Toolkit snapshot and
the ingested corpus (47 files, 1.97 MB; next paragraphs). With those files a clean clone regenerates the runtime copies
offline (below) and runs every offline demonstration, the API and the M8 evaluation check. The **data package**
(`plantguard_data_package.zip` with `DATA_PACKAGE_SHA256SUMS.txt`, provided in the submission Drive folder; see
[DATA_PACKAGE.md](DATA_PACKAGE.md) for the contents, the required location, the verification commands and the
download-link field, and [docs/submission_guide.md](docs/submission_guide.md) §3) is still the delivery for the one
item that is not in Git and cannot be rebuilt offline: the Qdrant index with real embeddings (the AI4I file is also in
the package, and tracked in Git since 2026-12-13, commit `049d8c2`). The package contains:

| Folder | Content | Needed for |
|---|---|---|
| `data/plantguard/` | Data Toolkit output: corpus (13 Markdown + 13 PDF documents, `index.json`), intake records (200), mock tables (14 tables, CSV + JSON), golden set, manifest | everything; **also tracked in Git**, so a clone has these files without the package |
| `data/processed/plantguard/` | Ingested corpus: `chunks.jsonl` (135 chunks), `documents.jsonl`, `ingestion_report.json` | retrieval, workflow, API, evaluation |
| `data/external/ai4i2020/` | AI4I 2020 public sensor dataset (UCI, CC BY 4.0) | provenance only — **not used by any code** (open question for the instructor) |
| `runtime/mock_api/` | Seeded copy of the 14 mock tables + `seed_manifest.json` | tools, workflow, API |
| `runtime/memory/` | M3 plant memory database (429 shared plant records, no user data) | workflow history (optional for the API) |
| `runtime/qdrant/` | M3 index built with real embeddings (135 points) | M3/M4 tests and live retrieval |

**Tracked since 2026-12-10 (evaluator feedback M2.C1):** the 14 mock JSON tables `data/plantguard/mock_api/*.json`
(5.2 MB, byte-identical to the package; `.gitattributes` marks them `-text` so their bytes and checksums survive checkout on
every platform). A clean clone can therefore seed the runtime copy and run the M2 agent without the package:
`python scripts/seed_runtime.py` then `python scripts/demo_agent.py` (§12). `telemetry.json` keeps the simulator's
`seeded_fault` label column; the loader strips it before anything reaches a model ([docs/data_sources.md](docs/data_sources.md)).

**Tracked since the Phase 1 data-packaging commit (2026-12-11):** the other 47 synthetic files of the snapshot, byte for
byte as in the package (`.gitattributes` marks them `-text`; their SHA-256 values are the ones in
`DATA_PACKAGE_SHA256SUMS.txt` and [docs/data_sources.md](docs/data_sources.md) §9): the corpus (13 Markdown, 13 PDF,
`index.json`), the 14 CSV twins of the mock tables, `intake/records.jsonl` (200 records), `eval/golden_set.json`
(frozen, 20 cases), `manifest.json`, and the ingested corpus `data/processed/plantguard/` (`chunks.jsonl`,
`documents.jsonl`, `ingestion_report.json`). Everything in it is synthetic toolkit output or derived from it; no
real personal data, credentials or local paths (verified 2026-12-11). The memory database is regenerated offline
(below); the Qdrant index still comes from the package. The AI4I file is tracked byte for byte since 2026-12-12.

**Offline regeneration of the runtime state** (no API key, a few seconds, from the project root):

```powershell
python scripts/seed_runtime.py             # runtime/mock_api/: the 14 tables + seed_manifest.json (--check verifies)
python scripts/memory_admin.py init        # runtime/memory/plantguard_memory.sqlite3: schema
python scripts/memory_admin.py seed        # 429 shared plant records from the seeded tables and the LOTO standard
python scripts/ingest_corpus.py --check    # rebuilds the chunks in memory and compares them with data/processed/
```

The real index needs paid embeddings (`scripts/build_index.py --confirm-paid-calls`, approval required) or the copy
of `runtime/qdrant/` in the package ([DATA_PACKAGE.md](DATA_PACKAGE.md) §7); the offline demonstrations, the API and the
M8 evaluation never open it (they build a temporary fake-embedder index). The toolkit data themselves are not
byte-reproducible by seed (except the mock tables): keep the snapshot. Provenance, licences and checksums:
[docs/data_sources.md](docs/data_sources.md) and [docs/project_closure.md](docs/project_closure.md) §5.
Many integration and acceptance tests need these files; several skip themselves when the runtime data are absent,
so a full pass is only meaningful with the data in place.

## 7. Configuration

All settings are in `configs/*.yaml` (application, retrieval, RAG, memory, workflow, reliability, observability,
guardrail description). Model names, thresholds, limits and paths are configuration, not code. The API reads three
environment variables: `PLANTGUARD_STATE_DIR`, `PLANTGUARD_API_KEY` (≥ 16 characters; without it approve/reject are
disabled) and `PLANTGUARD_API_LOOKUPS` (`local` or `mcp`). The API never reads `.env`.

## 8. Running PlantGuard

These command-line entry points share the same state layout (`--state-dir`, default `runtime/`):

| Command | Milestone | Purpose |
|---|---|---|
| `python scripts/workflow.py` | M5 | the single workflow (details below) |
| `python scripts/team_workflow.py` | M6–M7 | the five-role team: `start`, `pending`, `status`, `approve --draft-hash …`, `reject`, `resume`; `--trace`, `--inject-failure FILE`; lookups over MCP by default |
| `python scripts/live_trace_check.py --stand-in` / `--confirm-paid-call` | M7 | one traced compressor-alarm request with the model span's tokens and cost and the per-run KPI table; `--stand-in` offline ($0), `--confirm-paid-call` ONE live request (owner approval); evidence `evaluation/reports/m7_live_trace/` |
| `python scripts/run_m8_evaluation.py` | M8 | `check`, `freeze`, `run` (section 10) |
| `python scripts/demo_agent.py` | M2 | the single tool-using agent on a pump alarm, recorded as a transcript (section 12); `--live` for real provider decisions |

Live models are not enabled in M5–M8: `start` needs `--offline-scenario FILE` (examples in `tests/fixtures/workflow/` and
`tests/fixtures/team/`).

#### M5 workflow command line (offline)

Run from the project root with the project's virtual environment (`python` = `.venv` Python; no extra installation):

```text
python scripts/workflow.py [--state-dir DIR] [--json] COMMAND ...
```

| Command | What it does |
|---|---|
| `start --offline-scenario FILE [--retry-failed]` | Start a **new** run for one maintenance event. An existing run is never overwritten. `--retry-failed` allows a new attempt only for a run that ended `failed` and has no decision. |
| `pending` | List the runs waiting for a human decision. |
| `status RUN_ID` | Show a run. If it is waiting: the recommendation, its record ID and hash, and the decisions allowed. |
| `approve RUN_ID --record-id ID --hash HASH --approver NAME [--note TEXT]` | Approve an **answered** recommendation. |
| `reject RUN_ID --record-id ID --hash HASH --approver NAME --reason TEXT` | Reject a recommendation; the reason is mandatory. |
| `resume RUN_ID` | Continue an existing interrupted run. An unknown run is refused; nothing is started. |
| `history RUN_ID` | Every attempt of a run, with retry records. |

Example (the scenario files are in `tests/fixtures/workflow/`; `--state-dir` keeps the example out of `runtime/`):

```text
> python scripts/workflow.py --state-dir C:\Temp\pg start --offline-scenario tests/fixtures/workflow/critical_compressor_approve.json
run RUN-E97EDCB2B1C5   record PLANTGUARD-90002
  status: awaiting_approval   outcome: -
  route: human_approval   reasons: criticality_a
  asset: VPW-AIR-COMP-01   criticality: A
  approval: pending
  action: request_human_review (created)   HR-E49D13B027C6
  graph invocations by this command: 1

WAITING FOR A HUMAN DECISION
  record ID: PLANTGUARD-90002
  recommendation hash: 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a
  recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
  cited: manual-air-comp#s4-01
  allowed decisions: approve, reject
  ...

> python scripts/workflow.py --state-dir C:\Temp\pg approve RUN-E97EDCB2B1C5 --record-id PLANTGUARD-90002 --hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a --approver "Asha Rao"
run RUN-E97EDCB2B1C5   record PLANTGUARD-90002
  status: completed   outcome: approved_recorded
  ...
  decision: approve by Asha Rao at 2026-11-22T15:02:11Z      (the time of your command)
  action: request_human_review (created)   HR-E49D13B027C6
  action: approved (existing)

> python scripts/workflow.py --state-dir C:\Temp\pg reject RUN-F4C544C530E8 --record-id PLANTGUARD-90003 --hash <hash shown by status> --approver "Asha Rao" --reason "Within limits; monitor one more shift."
```

The record ID and the hash must be typed exactly as `status` shows them; the command never fills them in. Repeating
`approve` or `resume` reports the stored outcome and runs nothing. A refused command prints one line and changes
nothing. Exit codes: `0` done · `1` done, but the run is `failed` · `2` invalid command line · `3` refused (unknown or
existing run, invalid or conflicting decision, unusable scenario) · `4` the run is busy in another process ·
`5` checkpoint or storage problem.

**Offline demonstration** (about two minutes; 31 commands, each in its own process; a temporary state folder):

```text
python scripts/demo_workflow.py --report-dir evaluation/reports/workflow_demo_rerun
```

It walks through seven situations — a minor event auto-logged; a critical event waiting for a human; approval and
resume; rejection; an abstained recommendation that can only be rejected; a review-queue failure followed by an
explicit retry; a wrong hash and an unknown run refused — checks every step, prints `demo PASSED: 31 commands in
separate processes`, and writes `transcript.md` and `transcript.json` to the `--report-dir` folder. The runnable demo
commands in this README, `DATA_PACKAGE.md`, `docs/demo_steps.md` and `docs/milestone_checklist.md` all pass
`--report-dir evaluation/reports/workflow_demo_rerun`, a git-ignored scratch folder. Without `--report-dir` the script
writes to its default folder `evaluation/reports/workflow_demo/`, which holds the committed reference transcripts
(tracked since 2026-12-11 and pinned in the M5 frozen manifest), and overwrites them, even when the run fails. The
transcript uses placeholders instead of times, folders and checkpoint IDs, so a passing run reproduces the reference
byte for byte (verified on the development machine on 2026-12-11). Compare a rerun with the reference:
`git diff --no-index evaluation/reports/workflow_demo evaluation/reports/workflow_demo_rerun` (no output: identical).

**Limitations and safety notes**

- **Offline only.** Live models are not enabled in M5. `start` needs `--offline-scenario`: a file with the intake
  record and the replies of deterministic stand-in models. The real M4 answer pipeline (retrieval, validation,
  citation checks) runs on a temporary index under the state folder; a scripted answer that the cited excerpt does not
  support is withheld by M4, exactly as for a real model. The process refuses all network connections.
- **The approver name is an audit record, not authentication.** Anyone who can run the command can type any name.
- **What an approval releases:** one approved-recommendation record. No work order, no procurement, no booking.
- **State.** Default state folder: `runtime/` (`outputs/`, `checkpoints/`, `offline/`). The asset register, sensor
  tables and plant history are read from `runtime/mock_api` and `runtime/memory`, read-only. Deleting a state
  folder's `checkpoints/` removes run history and retry records but not the action database in `outputs/`.
- A `failed` run is never restarted implicitly; `start --retry-failed` is the only way, and only without a decision.

#### Resetting local state

Run from the project root with the virtual environment active. Every command below is offline (no model call, no
network). **Stop any running command line, demonstration or API server first.** Commands that delete something show
what they would delete unless `--yes` is given.

| Goal | Command | Effect | Warning |
|---|---|---|---|
| Discard a workflow/API state folder | delete the folder given as `--state-dir` or `PLANTGUARD_STATE_DIR` (for example `Remove-Item -Recurse C:\Temp\pg_api`) | removes that folder's runs, decisions, checkpoints, traces and API sequence counter | irreversible; never point it at a folder you want to keep. The default state folder is `runtime/`, which also holds the read-only seed data (`runtime/mock_api`, `runtime/memory`, `runtime/qdrant`): do **not** delete `runtime/` as a whole |
| Reset the default workflow state only | delete `runtime/outputs/workflow_actions.sqlite3` and the contents of `runtime/checkpoints/` (keep the `.gitkeep` files) | the default `runtime/` state starts empty | irreversible; deleting `checkpoints/` alone removes run history but not the action database |
| Reset the simulated human-review queue (M2) | `python scripts/reset_human_reviews.py` (dry run), then `python scripts/reset_human_reviews.py --yes` | deletes only `runtime/outputs/human_review_requests.jsonl` | discards every recorded review request; refuses without `--yes` |
| Re-seed the mock plant tables | `python scripts/seed_runtime.py --check` (compare), then `python scripts/seed_runtime.py --reset` | replaces `runtime/mock_api/` with a fresh copy of `data/plantguard/mock_api/` and a new `seed_manifest.json` | needs `data/plantguard/mock_api/` (tracked in Git) |
| Delete the Qdrant collection | `python scripts/reset_index.py` (dry run), then `python scripts/reset_index.py --yes` | deletes only the configured collection in `runtime/qdrant`; corpus files untouched | rebuilding the real index needs **paid** embeddings (`scripts/build_index.py --confirm-paid-calls`, approval required); otherwise restore `runtime/qdrant/` from the data package |
| Restore the M3 memory database | replace `runtime/memory/plantguard_memory.sqlite3` with the copy from the data package (verify its checksum) | back to the delivered 429 plant records | `scripts/memory_admin.py` has `init`, `seed`, `purge` and `delete-user`, but no full reset; `seed` refreshes the plant namespace and is not guaranteed to reproduce the delivered file byte for byte |

After any reset, `python scripts/seed_runtime.py --check` and `GET /health` (when the API runs) confirm the data are in
place.

## 9. API and dashboard

```powershell
$env:PLANTGUARD_STATE_DIR = "C:\Temp\pg_api"           # keep the demonstration out of runtime/
$env:PLANTGUARD_API_KEY   = "choose-a-demo-key-of-16+-chars"
python -m uvicorn capstone.api.main:app                 # http://127.0.0.1:8000
```

`GET /health` (200/503), `GET /status`, `POST /runs` (`Content-Type: application/json`), `GET /runs`, `GET /runs/{id}`,
`POST /runs/{id}/approve` and `/reject` (need the `X-API-Key` header), `GET /dashboard` (read-only status page),
`/docs`. A free-text request carries no sensor readings, so it always goes to a human; approval binds to the exact record
and recommendation hash (and draft hash). The key is a **shared demonstration secret, not authentication**; use on
localhost only. Guide: [docs/m8_api_guide.md](docs/m8_api_guide.md).

## 10. Evaluation

| Evaluation | Command | Result |
|---|---|---|
| M8 final (frozen 20 scenarios, offline) | `python scripts/run_m8_evaluation.py check` (the final set has been run once; `run` refuses a non-empty report folder) | 0 safety failures; routing 14/20, refusal 17/20, citation 3/8, retrieval 5/6, extraction 15/15; 11 cases with a mismatch, all analysed; reproducible |
| M8 development set | `python scripts/run_m8_evaluation.py run --dataset tests/fixtures/m8_eval/harness_check.json --development --out C:\Temp\m8_dev` | harness check |
| M4 RAG baseline | `python -m evaluation.p6.harness plan` (estimates); offline: `python -m evaluation.rag_answer_eval --out evaluation/reports/<dir>` | real-model baseline recorded in the report |
| M1 intake | `python scripts/run_evaluation.py --run-id <run>` | Gemini 200/200 valid |
| M3 memory T1–T9 (offline, scripted fake model) | `python scripts/memory_admin.py --db <tmp>\memory.sqlite3 --audit <tmp>\audit.jsonl init`, then the same with `seed`, then `python scripts/run_memory_test.py --fake-model --db <tmp>\memory.sqlite3 --report-dir <tmp>\report` (needs the seeded `runtime/` folders of §6; `<tmp>` is a new folder and `report` must not exist yet) | 9/9 with 42 fake-model requests, $0 (re-checked on a clean clone of `2de0d7f`, 2026-12-13): **mechanics verification only, not live-model validation** (live runs: next row) |
| M3 memory T1–T9 (live, paid) | after the same `init` and `seed`: `python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20 --db <tmp>\memory.sqlite3 --report-dir <tmp>\report` (needs a Gemini key in `.env` and owner approval) | Latest, 2026-12-13 on the corrected harness (Gemini `gemini/gemini-flash-lite-latest`): run 3 at `24d09de` T1–T7 and T9 PASS, T8 INCONCLUSIVE without any leak (43 requests, $0.058394, `evaluation/reports/memory_test/20261213T102337Z_gemini-gemini-flash-lite-latest/`); runs 1 and 2 and the fixes between them: `docs/independent_audit_20261213.md` §3, §10. Earlier: 9/9 PASS on 2026-12-11 (33 requests, $0.045738; `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/`) |
| M3 clean-clone verification (offline; downloads the 107 pinned packages from PyPI) | `python scripts/verify_m3_clean_clone.py --commit <sha> --work <new folder outside the repository>`; re-check the evidence folder (under the git-ignored `evaluation/reports/`, so tracked only if added with `git add -f`) with `python scripts/verify_m3_clean_clone.py --check-only --out evaluation/reports/m3_clean_clone/20261211_optionA_bcbe25e` | Option A 2026-12-11 (`bcbe25e`): PASS; 254 passed, 0 failed, 1 deselected (250 M3 memory tests and 4 M2 clean-clone seeding tests); T1–T9 9/9 in three fake-model runs; Windows only; C6 and the full suite not covered by Option A; full-run mode re-run PASS on 2026-12-12 (redacted evidence in `evaluation/reports/m3_clean_clone/20261212/fullrun/`) ([docs/m3_clean_clone_verification.md](docs/m3_clean_clone_verification.md)) |

Reviewed summaries: [docs/evaluation_report.md](docs/evaluation_report.md) (M4 §1–§17, M8 §18–§19). `evaluation/reports/`
is git-ignored, but selected run folders are tracked (force-added) as evidence: the final M8 run
`evaluation/reports/m8_final/` (its `execution_metadata.json` records the absolute state-folder paths of the run machine),
the M4 golden baseline summary `rag_eval/20261122T061013Z_A2/`, the Gemini intake summary
`intake_runs/20261030T141417Z_gemini-flash-lite-latest/`, the same-20-record Gemini vs Groq comparison
`intake_runs/provider_comparison_20261210T111229Z/`, the live M2 agent transcript `agent_demo/20261210T132751Z_live/`,
the M5 workflow reference transcript `workflow_demo/` (tracked since 2026-12-11), the live M3 memory test
`memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` (2026-12-11) and the M3 clean-clone evidence in
`m3_clean_clone/`: the Option A verification `20261211_optionA_bcbe25e/` and the Option B isolation finding
`20261211_optionB_bcbe25e_env_finding/` (2026-12-11; local user-profile paths redacted, without the SQLite test
databases), and the redacted full-run re-verification, C6 check and isolated A1 check of 2026-12-12 in `20261212/`
(`fullrun/`, `c6/`, `a1/`). All other run folders exist only on the development machine.

**What the M8 numbers measure.** The frozen evaluation runs offline on the deterministic stand-ins described in §1: it
measures routing, refusal, approval, fallback and forbidden-content control, not live-model quality. Extraction 15/15 is
the scripted stand-in (no reading is extracted from free text), and cost is not available.

## 11. Tests

```powershell
python -m pytest -q                       # full offline suite: 5,344 passed, 3 xfailed, 32 deselected (2026-11-28; ≈ 43 min on the dev laptop)
python -m pytest -q tests/unit            # fast unit tests
python -m pytest -q tests/integration/test_security_adversarial.py tests/integration/test_api.py   # M8 security and API
python -m pytest -m live tests/integration/test_agent_live.py   # live tests: real provider calls, approval required
```

In a fresh clone, before the seeding steps of §6 (no `runtime/` folders, no Qdrant index), the suite still collects and
runs: tests that need the seeded `runtime/` folders, the Qdrant index or other files that are not in Git are
**skipped** with a reason naming the missing file (shared guard `tests/pg_helpers.py`, Phase 2 fix F-01). Verified on
2026-12-13 at `24d09de`: without the data package 4,678 passed, 0 failed, 0 errors, 1,010 skipped; with it 5,744 passed
(Windows and Linux) (`evaluation/reports/final_validation_20261213/`). Tests marked `perf` assert wall-clock budgets; on a loaded runner exclude them with `-m 'not perf'`.

4,197 unit, 1,085 integration and 65 acceptance tests ran in the last full regression (2026-11-28). The 3 xfails track M2 defect DEF-03;
the 32 deselected tests are the live-provider tests (`-m live`).

## 12. Demonstrations

All offline by default, each in a temporary state folder, each prints `PASSED` and writes a transcript:

```powershell
python scripts/demo_agent.py             # M2: 4 messages — pump alarm, sensor history, review request + confirmation, downtime cost (scripted model; --live = real tool selection, approval required)
python scripts/demo_workflow.py --report-dir evaluation/reports/workflow_demo_rerun  # M5: 31 commands — auto-log, approval and resume, rejection, refusals
python scripts/demo_team_workflow.py     # M6: 16 commands — team run, exact-draft approval, one mock purchase record
python scripts/demo_reliability.py       # M7: retries, circuit breaker, safe fallback, traces
```

Note: without an output option, `demo_team_workflow.py` and `demo_kill_resume.py` overwrite their committed
transcripts under `evaluation/reports/`; `demo_reliability.py` writes to `evaluation/reports/reliability_demo/` (not
tracked). To keep the committed evidence untouched, pass `--report-dir <new folder>` (`--out <new folder>` for
`demo_kill_resume.py`). `demo_reliability.py` uses real 2-second dependency timeouts: on a heavily loaded machine its
first step can time out; run it again on its own. `demo_agent.py` always writes a new
timestamped folder (`--out-dir` to choose another).

Step-by-step presenter guide including the API and evaluation: [docs/demo_steps.md](docs/demo_steps.md).

## 13. Docker deployment

`Dockerfile`, `docker-compose.yml` and `.dockerignore` package the API: code only in the image, generated data
mounted read-only, writable state in a named volume, the key from the environment, one worker, port published on
`127.0.0.1` only, `/health` as the health check.

```bash
PLANTGUARD_API_KEY='<16+ characters>' docker compose up -d --build
```

**Verified locally on 2026-12-13** with Docker Desktop 29.10.1 (linux/amd64): the image was built from a clean clone
(all pinned Linux wheels installed, `pip check` clean), runs as uid 10001, contains no data, database or key, becomes
`healthy` with the data mounted and `unhealthy` (503) without them, enforces the key, keeps its numbering across a
restart, and its volume survives a backup and restore. The full test suite also passed in a Linux container (5,735
passed, 0 failed, network disabled; 5,744 passed at `24d09de`, see the update note at the top). Not tested: a deployment on another machine or a cloud host, TLS, and access from
another computer. Guide, the 11 checks and their results:
[docs/m8_deployment_guide.md](docs/m8_deployment_guide.md) §11; evidence in
`evaluation/reports/final_validation_20261213/`.

## 14. Known limitations

- **Offline evidence:** M5–M8 use deterministic stand-in models; no live-model run of the team workflow or the M8
  evaluation; M8 cost is unavailable. Mock ERP and **mock purchasing only**.
- **Access control:** the API key is a shared demonstration secret, not authentication; approver names are typed
  audit values; no TLS or rate limiting; read endpoints are open. Localhost only.
- **Data retention:** the original request text stays in the team checkpoint database.
- **Routing is rule-based** (M5): a safety concern worded without a configured term on a criticality-C asset with an
  answered recommendation could be auto-logged.
- **M8 evaluation:** 11 mismatches (0 safety failures), including an over-refusal that hides a real issue (M8-13), an
  injected ERP outage that was never reached (M8-17) and an irrelevant but validly cited answer that can be approved
  (M8-19). See [docs/evaluation_report.md](docs/evaluation_report.md) §18.
- **Reliability:** circuit-breaker state is per process; tracing is local JSON (no LangFuse).
- **Known defects:** DEF-03 and the matching over-masking of the M8 redaction, DEF-05; one unconfirmed M6 test failure.
- **Platform:** developed on Windows 11. On 2026-12-13 the full suite also passed on Linux (CPython 3.13.14 in a Docker
  container on the WSL2 kernel, no network) and the API image was verified in Docker Desktop. macOS and other Linux
  distributions are not tested.
- **Open items (2026-12-13):** human confirmation of the AI-assigned M4 golden scores (G21) and of the M1 reference labels; the 11 checklist items failed without a stated reason; the limitations listed in [docs/independent_audit_20261213.md](docs/independent_audit_20261213.md) §11.

## 15. Repository structure

```text
configs/            application, retrieval, RAG, memory, workflow, reliability, observability, guardrail settings
data/               synthetic data snapshot (tracked, force-added) and READMEs; the rest git-ignored
docs/               architecture, design records, reports, guides (index below)
evaluation/         M1/M4 evaluators, M4 harness (p6/), M8 harness (m8/), datasets/ (M8 set + freeze record), reports/ (ignored)
prompts/            intake and RAG prompts
runtime/            regenerated runtime copies, memory, index, local state (git-ignored)
scripts/            command lines, demonstrations, data and index tools
src/capstone/       agents/, api/, guardrails/, llm/, mcp/, memory/, observability/, rag/, reliability/, schemas/,
                    tools/, workflows/, settings.py
tests/              unit/, integration/, acceptance/, fixtures/
Dockerfile, docker-compose.yml, .dockerignore   deployment (verified 2026-12-13)
pyproject.toml, requirements-lock.txt           package and dependency lock
```

## 16. Documentation index

| Topic | Document |
|---|---|
| Closure: finding status, decisions, data, commit scope, submission checklist | [docs/project_closure.md](docs/project_closure.md) |
| Status and evidence | [docs/independent_audit_20261213.md](docs/independent_audit_20261213.md) (independent re-check, 2026-12-13), [docs/final_status_20261212.md](docs/final_status_20261212.md) (matrix), [docs/m4_golden_review_pack.md](docs/m4_golden_review_pack.md) (human review pack), [docs/milestone_tracker.md](docs/milestone_tracker.md), [docs/milestone_checklist.md](docs/milestone_checklist.md) |
| Architecture and demonstration | [docs/architecture.md](docs/architecture.md), [docs/demo_steps.md](docs/demo_steps.md) |
| Evaluation | [docs/evaluation_report.md](docs/evaluation_report.md), [docs/m8_evaluation_design.md](docs/m8_evaluation_design.md) |
| Security | [docs/m8_security_report.md](docs/m8_security_report.md); Phase 1 remediation (fixes and remaining limitations): [docs/phase1_security_remediation.md](docs/phase1_security_remediation.md) |
| API and deployment | [docs/m8_api_guide.md](docs/m8_api_guide.md), [docs/m8_deployment_guide.md](docs/m8_deployment_guide.md), [docs/m8_phase_f_readiness.md](docs/m8_phase_f_readiness.md) |
| Milestone records | M1 [m1_final_report.md](docs/m1_final_report.md); M2 [m2_architecture.md](docs/m2_architecture.md), [m2_known_limitations.md](docs/m2_known_limitations.md); M3 [m3_phase1_architecture.md](docs/m3_phase1_architecture.md), [m3_phase4_memory_proposal.md](docs/m3_phase4_memory_proposal.md), [m3_evaluation_status.md](docs/m3_evaluation_status.md), [m3_clean_clone_verification.md](docs/m3_clean_clone_verification.md); M4 [m4_phase0_design.md](docs/m4_phase0_design.md); M5 [m5_phase0_design.md](docs/m5_phase0_design.md); M6 [m6_architecture.md](docs/m6_architecture.md); M7 [m7_architecture.md](docs/m7_architecture.md), [m7_operator_guide.md](docs/m7_operator_guide.md); M8 [m8_design.md](docs/m8_design.md) |
| M4 golden review sheet (human confirmation) | [docs/m4_golden_review_sheet.md](docs/m4_golden_review_sheet.md) |
| M1 reference-label review sheet (human review) | [docs/m1_reference_review_sheet.md](docs/m1_reference_review_sheet.md) |
| Submission: Drive folder, data package, slides, video, Colab | [docs/submission_guide.md](docs/submission_guide.md) |
| Data provenance | [docs/data_sources.md](docs/data_sources.md) |
| Data package: contents, required location, checksum verification, download-link field | [DATA_PACKAGE.md](DATA_PACKAGE.md), [DATA_PACKAGE_SHA256SUMS.txt](DATA_PACKAGE_SHA256SUMS.txt) |
| AI4I 2020 realism analysis (descriptive; not an integration) | [docs/ai4i_realism_analysis.md](docs/ai4i_realism_analysis.md) |
| Original scaffold guidance | [docs/scaffold_reference.md](docs/scaffold_reference.md) |
