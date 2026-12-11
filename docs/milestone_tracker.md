# PlantGuard milestone tracker (M1–M8)

Consolidated status against the repository's acceptance map (README §5 and §6.5). Detailed evidence stays in
[milestone_checklist.md](milestone_checklist.md) and the design records it links. The official rubric is **not** in
the repository, so no rubric-only items are listed. **PASS (local)** = verified but not yet committed; evidence
counts for assessment only once committed (commits are postponed until M8 by project rule).

Last updated: **2026-11-27 (M8 phase G)**. Full offline suite: **5,324 passed, 0 failed, 3 xfailed (DEF-03), 32
deselected (live)**, exit 0, 1 h 23 min 51 s (Phase E rerun; an earlier attempt was interrupted by an unexpected
shutdown and stays unverified). M5 manifest 37/37; M4 freeze unchanged. Git: HEAD `7e43b8b` (scaffold), nothing
staged or committed since; all work is uncommitted. Finding status and open decisions: [project_closure.md](project_closure.md).

## Summary

| Milestone | Status | Main open items |
|---|---|---|
| M1 Provider-agnostic intake | **PASS (local)** since 2026-12-10 — core C1–C5 PASS; A1 PASS; **A3 PASS** and **A4 PASS** since 2026-11-27 (evidence in the checklist); **A2 MET 2026-12-10** (was PARTIAL: Groq 135/200, rate-limited) | Commit the comparison folder `evaluation/reports/intake_runs/provider_comparison_20261210T111229Z/` (`git add -f`); human review of reference labels 0/200 and 8 answer-key disagreements (AUD-28) |
| M2 Tool-enabled single agent | **PASS (local)** | Commit; DEF-03/DEF-05 decisions; instructor question on telemetry |
| M3 Memory + semantic index | **PASS (local), pending instructor confirmation** (since 2026-12-11). All C1–C6 and A1–A4 criteria have passing local evidence. The live Gemini T1–T9 validation passed. Official rubric wording and instructor clarification remain pending. Final course acceptance is subject to instructor confirmation. | Live T1–T9 retest 2026-12-11: 9/9 PASS (Gemini `gemini/gemini-flash-lite-latest`, 33 requests, $0.045738; one HTTP 503 on a filler turn, not retried); evidence tracked in `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/`. Offline harness hardened (`4ab44b3`; scripted model, mechanics only). Open: official wording of T4, T5 and T7–T9 not in the repository; instructor questions (checklist M3) |
| M4 Production RAG + baseline | **PASS (local)** — all README M4 items met with verified evidence (2026-11-22) | Human confirmation of the golden reviewer scores (**PENDING**, review sheet `docs/m4_golden_review_sheet.md`); commit; official rubric not available |
| M5 Workflow + checkpointing | **COMPLETED (local)** 2026-11-22: P0–P7 and P9 done, P8 (live demonstration) intentionally not implemented; README criteria R1–R12 all PASS with executed evidence (docs/m5_phase0_design.md §27); 607 workflow tests; offline demonstration PASSED | Commit with M1–M8; approver authentication and API in M8 |
| M6 Multi-agent + MCP | **COMPLETED (local) 2026-11-25 — P0–P8** (dependencies, typed contracts, ERP lookup and MCP, five roles, procurement store, team graph, command line and acceptance, closure); not committed. Guide: `docs/m6_architecture.md`; closure: `docs/m6_p8_completion_report.md`. Records: `docs/m6_p1_closure_report.md`, `docs/m6_p2_completion_report.md`, `docs/m6_p3_completion_report.md`, `docs/m6_p4_completion_report.md`, `docs/m6_p5_completion_report.md`, `docs/m6_p6_completion_report.md`, `docs/m6_p7_completion_report.md`. Design 2026-11-23: `docs/m6_phase0_design.md` revision 2 (revision 3: decisions M6-D1–D27 recorded) | All phases done. Remaining: commit; one unconfirmed test failure recorded (ACCEPTED LIMITATION); approver authentication is the M8 demonstration key, not authentication |
| M7 Observability + reliability | **COMPLETED (local) 2026-11-26** (phases A–C); not committed. Guide: `docs/m7_architecture.md`, `docs/m7_operator_guide.md`; closure: `docs/m7_completion_report.md`, `docs/m7_test_evidence.md` | Owner decisions M7-D1–D9 recorded (local JSON tracing, no LangFuse; limits proposed in the plan §7.2); depends on the M6 MCP client and team graph |
| M8 Evaluation + guardrails + deployment | **Phases A–E COMPLETED (local)** 2026-11-26/27: front door, evaluation harness, FastAPI API and dashboard, adversarial security tests and approved remediation (D.1), frozen 20-scenario evaluation (0 safety failures; 11 mismatches analysed). **Phase F: Docker files implemented, UNVERIFIED.** Phase G: documentation completed 2026-11-27 | Docker verification or acceptance as UNVERIFIED (D1); commit and submission (D9, D10); see `project_closure.md` |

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

Status: **PASS (local), pending instructor confirmation** (since 2026-12-11). All C1–C6 and A1–A4 criteria have
passing local evidence. The live Gemini T1–T9 validation passed. Official rubric wording and instructor clarification
remain pending. Final course acceptance is subject to instructor confirmation.

| Item | Status | Evidence / gap |
|---|---|---|
| C1 working memory, C2 episodic, C4 procedural, C5 namespaced store, A1 summarisation, A3 relevance, A4 privacy | PASS (local) | Live T1–T4, T6, T8, T9 (2026-11-17; all PASS again on 2026-12-11); A4 delete path verified live on 2026-11-17 |
| C6 Qdrant index with metadata (135 points) | PASS (local) | Runtime index fingerprint unchanged since CP2 |
| C3 semantic facts (T5) | PASS (local) since 2026-12-11 (was PARTIAL) | Live T1 and T5 PASS on 2026-12-11: preference stored, then applied in a new process without being restated (proposal §22) |
| A2 changed fact replaces old (T7) | PASS (local) since 2026-12-11 (was PARTIAL) | Live T7 PASS on 2026-12-11: v1 superseded by v2 "standby asset", only v2 recalled in a new process (proposal §22) |
| Evidence hardening (offline) | Done 2026-12-11 (`4ab44b3`) | Store export, Markdown transcript, seed-fingerprint check, three-process P-101 test; 250 memory tests passed; two fresh fake-model T1–T9 runs 9/9 (mechanics only, not live); run outputs not committed (proposal §21) |
| Live retest T1–T9 (Gemini) | Done 2026-12-11: 9/9 PASS | 33 requests, $0.045738, 142,910/1,146 tokens, no retries; one HTTP 503 on a filler turn in T9 (not retried; the recall check passed); seed fingerprint matched; leak scan clean; tracked in `evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live/` (proposal §22) |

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

**Status 2026-11-27 (phase G).** Completed locally, uncommitted:

| Phase | Status | Evidence |
|---|---|---|
| A front door, guardrail description | COMPLETED | `api/front_door.py`, `api/guardrail_config.py`, `configs/guardrails.yaml`; `docs/m8_design.md` |
| B evaluation harness | COMPLETED | `evaluation/m8/`, `scripts/run_m8_evaluation.py`; `docs/m8_evaluation_design.md` |
| C FastAPI API, dashboard, sequence | COMPLETED | `api/`; first full regression 5,227 passed; `docs/m8_api_guide.md` |
| D adversarial tests; D.1 remediation | COMPLETED | 72 + 25 tests; D-1 fixed, E-1 partly fixed; `docs/m8_security_report.md` |
| E freeze and final evaluation | COMPLETED | dataset `f4cebfd4…`, 0 safety failures, reproducible; regression 5,324 passed; integrity passed; `docs/evaluation_report.md` §18 |
| F Docker | **Implemented, UNVERIFIED** | `Dockerfile`, `docker-compose.yml`, `.dockerignore`; `docs/m8_deployment_guide.md` |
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
