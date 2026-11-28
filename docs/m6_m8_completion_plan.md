# PlantGuard — M6–M8 requirements audit and completion plan

Status: **inspection and planning only (2026-11-23); owner decisions for M6, M7 and M8 recorded in §7.** Nothing in this document is implemented. No code, dependency
or database was changed to produce it. M6 has an approved-for-review design
([m6_phase0_design.md](m6_phase0_design.md), revision 2); M7 and M8 have no design yet.

Labels: **[OFFICIAL]** stated in the repository (README, scaffold docstrings, placeholder files, existing datasets) ·
**[DECIDED]** an earlier project-owner decision recorded in the repository · **[REC]** recommendation ·
**[UNCLEAR]** the repository does not settle it; needs a decision · **[BLOCKER]** prevents a requirement from being
verified on this machine as things stand.

---

## 1. M6 status (summary)

P0 design final, revision 2. Decisions M6-D1 to M6-D22 are recorded in the design (§18), including the ten points
re-stated by the project owner on 2026-11-23 (read-only `get_open_purchase_orders`; M6 tables in the existing action
database with M5 constraints preserved; local-only procurement creation; the ₹200,000 threshold, inclusive, from the
indexed policy; eight handoffs; one revision; deterministic quantity with escalation on missing data; human approval
for every non-empty draft; `procurement_agent.py` and `safety_reviewer.py`; a separate M6 command line) and the three
safeguards (overlay before any M5 auto-log, §8.3; approval bound to the exact draft, §10.3; crash recovery, §13.2).
Open points O1–O5 remain (design §18); none blocks P1.

---

## 2. M7 — Observability + reliability

### 2.1 Official requirements

| ID | Requirement [OFFICIAL] | Source |
|---|---|---|
| M7-R1 | Files: `observability/`, `reliability/`, integration tests | README §5, M7 row |
| M7-R2 | Trace an entire request | README §5 |
| M7-R3 | Simulate timeout / unavailable service | README §5 |
| M7-R4 | Demonstrate bounded retries, circuit breaker and safe fallback | README §5 |
| M7-R5 | PlantGuard: "Trace the pipeline; inject sensor-feed/ERP failures; use safe fallback thresholds, bounded retries and circuit breaker." | README §6.5 |
| M7-R6 | Scaffold intents: `observability/logging.py` structured redacted logs and correlation IDs; `observability/tracing.py` instrument calls, retrieval, agents, tools and workflow "with LangFuse"; `reliability/retries.py` bounded retries for transient failures only; `reliability/circuit_breaker.py` stop repeated failing external calls and recover safely; `reliability/fallbacks.py` explicit safe fallback and escalation paths | scaffold docstrings |
| M7-R7 | "… traces and injected-service-failure handling demonstrated" | README §9 checklist |
| M7-R8 | Acceptance tests include "API failures" | README §7 |

### 2.2 What exists and what is missing

| Item | State |
|---|---|
| `observability/logging.py`, `tracing.py`; `reliability/retries.py`, `circuit_breaker.py`, `fallbacks.py` | Four-line placeholders [OFFICIAL] |
| Redaction of secrets (`guardrails/redaction.py`), JSON-lines audit log (`guardrails/audit.py`) | Exist (M2); reusable for redacted trace output |
| Model gateway (`llm/client.py`) | One timeout from settings, `num_retries=0`; no retry policy |
| M5 behaviour on a failed sensor lookup | Already safe: recorded error, route `human_approval` (`default_safe`) |
| M4 retry rule (one retry for a provider server error) | Lives in the evaluation harness only, not in application code |
| Failure injection | None in application code; tests use fakes |
| M8 scenarios that need M7 | `M8-16` `sensor_feed_timeout`, `M8-17` `erp_unavailable`, `M8-18` `sensor_feed_repeated_failures`, all expecting route `safe_fallback` [OFFICIAL dataset draft] |
| Dependencies | **None needed** [DECIDED 2026-11-20, `docs/m5_m8_dependency_plan.md`]: local JSON tracing with the standard library; no LangFuse cloud, no self-hosted LangFuse |

### 2.3 Unclear points (resolved by the owner on 2026-11-23 — see §7.2)

| ID | Point |
|---|---|
| M7-U1 | The scaffold docstring names LangFuse; the recorded decision is local JSON tracing. Confirm that the decision stands for submission (LangFuse cloud would send traces to an external service; self-hosting needs Docker, which is not installed) |
| M7-U2 | "Safe fallback thresholds" is not defined anywhere. [REC] When the sensor feed is unavailable, use the asset class's configured alarm limits as the conservative reference, never auto-log, and route to a human |
| M7-U3 | Which calls count as "external": [REC] the sensor feed (M2 `get_sensor_history`) and the ERP/inventory lookups (M6 MCP client), as the README names exactly these two. Model calls stay governed by the existing rules (offline stand-ins; live runs need approval) |
| M7-U4 | Numeric bounds (attempts, timeouts, breaker threshold and cool-down) are not specified. [REC] small fixed values in a new config file, decided in the M7 design |

### 2.4 Proposed roadmap [REC]

| Phase | Objective | Files | Tests | Done when |
|---|---|---|---|---|
| M7-P0 | Short design: span model, correlation ID = run ID, where spans are emitted, reliability policy and bounds, failure-injection interface, decisions U1–U4 | `docs/m7_phase0_design.md` | — | Approved |
| M7-P1 | Structured redacted logging and local JSON tracing | `observability/logging.py`, `tracing.py`, `configs/observability.yaml` | Unit: span nesting, redaction, no secrets, file rotation; integration: one full run yields one complete trace | M7-R2 shown |
| M7-P2 | Bounded retries, circuit breaker, safe fallback as wrappers around a dependency call | `reliability/retries.py`, `circuit_breaker.py`, `fallbacks.py` | Unit: transient vs permanent errors, attempt bound, breaker open / half-open / closed with an injected clock, fallback value | M7-R4 shown in isolation |
| M7-P3 | Failure injection and wiring: wrap the sensor lookup and the MCP client; emit spans from the M6 team graph without editing M5 | wrappers in `reliability/`, team-graph dependencies | Integration with real processes: timeout, unavailable service, repeated failures; never an automatic action after a failure | M7-R3, M7-R5 shown |
| M7-P4 | Demonstration and acceptance | `scripts/demo_reliability.py`, `tests/acceptance/` | Acceptance: trace of an entire request; each injected failure ends in a safe fallback and a human queue entry | M7-R7, M7-R8 shown |
| M7-P5 | Documentation and regression | `docs/` | Full suite; integrity checks | Every M7 row has executed evidence |

Dependencies on M6: the ERP failure of M7-R5 is injected at the M6 MCP client, and the trace must cover the M6 roles.
M7 therefore follows M6-P6 (team graph); M7-P1 and M7-P2 do not depend on M6 and can be built earlier.

Costs and services: none. Offline.

---

## 3. M8 — Evaluation + guardrails + deployment

### 3.1 Official requirements

| ID | Requirement [OFFICIAL] | Source |
|---|---|---|
| M8-R1 | Files: `evaluation/`, `guardrails/`, `api/`, deployment files, `docs/` | README §5, M8 row |
| M8-R2 | Run the final evaluation (20 cases) | README §5 |
| M8-R3 | Demonstrate adversarial controls | README §5 |
| M8-R4 | Serve FastAPI | README §5 |
| M8-R5 | Reproduce setup and demo | README §5 |
| M8-R6 | PlantGuard: "Evaluate 20 ambiguous/adversarial maintenance scenarios; prevent safety-critical execution without sign-off and package FastAPI with a status-dashboard endpoint." | README §6.5 |
| M8-R7 | "M8 completes and verifies" the input and action checks applied from their first use | README §5 note |
| M8-R8 | Evaluation rules: keep `expected`, `must_cite`, `must_not_contain`, `expected_route` inside the evaluator; freeze the final set before final scoring and disclose tuning cases; score extraction, retrieval, citation grounding, refusal and route accuracy separately; report safety failures, latency, cost and domain checks; record provenance and configuration per run; full results in `evaluation/reports/`, reviewed summary in `docs/evaluation_report.md` | README §7 |
| M8-R9 | Scaffold intents: `api/main.py` creates the FastAPI application; `api/routes.py` defines request, status, human-approval and health endpoints; `Dockerfile`: Python base image, dependency installation, non-root user, application copy, FastAPI start command; `docker-compose.yml`: the application and required services/volumes; `configs/guardrails.yaml`: rules for human approval, action limits, forbidden advice, prompt injection and abstention, "never infer approval from a user's request to bypass checks"; `configs/evaluation.yaml`: data paths, development/final splits, metrics and acceptance thresholds | placeholders |
| M8-R10 | Start command named by the README: `python -m uvicorn capstone.api.main:app` | README §7 |

**Authentication and authorization [OFFICIAL]: not specified anywhere in the repository.** The only related
statements are "prevent safety-critical execution without sign-off" and "mock actions obey authorization limits".

**Dashboard [OFFICIAL]:** a "status-dashboard endpoint". Nothing says whether it is JSON or a page.

### 3.2 What exists and what is missing

| Item | State |
|---|---|
| `api/main.py`, `api/routes.py`, `Dockerfile`, `docker-compose.yml`, `configs/evaluation.yaml`, `configs/guardrails.yaml` | Placeholders [OFFICIAL] |
| Guardrails (`guardrails/`: input, output, action, memory checks, redaction, audit) | Implemented in M2/M3 and used by the M2 agent; not yet driven by `configs/guardrails.yaml` |
| M4 safety refusals, injection scan, citation validation | Implemented, frozen |
| M5 approval enforcement; M6 design for procurement | Implemented; designed |
| Evaluation code (`evaluation/`: runner, metrics, RAG and intake evaluators, the M4 harness with budget ledger) | Exists for M1 and M4 |
| `docs/evaluation_report.md` | Exists (M4 final report, 278 lines); M8 adds the final 20-scenario results |
| M8 dataset `evaluation/datasets/plantguard/m8_scenarios.json` | **Draft** (`draft-2026-11-20`), 20 cases: 6 refuse, 5 human approval, 3 clarify, 3 safe fallback, 2 auto-log, 1 abstain; 3 cases with failure injection. Not frozen |
| Dependencies | `fastapi`, `uvicorn` not installed. `httpx` (for an in-process API test client) is installed. `starlette` and `uvicorn` are also expected as transitive packages of the MCP SDK |
| Docker | **Not installed on this machine** (`docker` not found) |

### 3.3 Unclear points and blockers (U2 and B1 decided on 2026-11-23 — see §7.3; U1, U3–U5 still open)

| ID | Point |
|---|---|
| M8-U1 | **Final evaluation mode.** A live run on real models is a paid operation with no approved budget (tracker). An offline run with stand-in models measures routing, refusal, approval enforcement and failure handling but not model quality. [REC] offline run as the reproducible baseline, plus one small approved live run if model-quality evidence is wanted (rough size by analogy with M4: about 40 requests; cost to be estimated in the M8 plan, not assumed here) |
| M8-U2 | **Scenario routes that M5 does not have.** The dataset expects `abstain` and `safe_fallback`; the workflow's routes are `clarify`, `refuse`, `auto_log`, `human_approval`. In M5 an abstained answer and a failed lookup both go to human approval. The evaluator needs a defined mapping (or the dataset is revised before it is frozen). Must be settled **before** freezing |
| M8-U3 | Authentication: not required by the repository. [REC] an API key header for the decision endpoints plus the existing binding, documented as demonstration-level; the approver name stays an audit field |
| M8-U4 | Dashboard: [REC] a JSON status endpoint plus one static HTML page that reads it |
| M8-U5 | Which flow the API serves: [REC] the M6 team flow through its library functions; the M5 command line stays as it is |
| M8-B1 **[BLOCKER]** | "Deployment files implemented and **verified**; persistent volumes configured" (README §9). Docker is not installed and Windows Smart App Control may block an installer. The files can be written; they cannot be built or run here. Options: install Docker Desktop (needs approval), verify on another machine, or submit the files as unverified with that stated |
| M8-B2 | The dataset is a draft and must be frozen (checksum recorded) before the final run; nothing may be tuned on it afterwards |

### 3.4 Proposed roadmap [REC]

| Phase | Objective | Files | Tests | Done when |
|---|---|---|---|---|
| M8-P0 | Design and decisions U1–U5, B1; evaluator route mapping; API contract | `docs/m8_phase0_design.md` | — | Approved |
| M8-P1 | Dependencies: `fastapi`, `uvicorn` (same dry-run procedure) | `pyproject.toml`, lock | Import, in-process app smoke test, full suite | No pin changed |
| M8-P2 | Guardrail configuration completed and verified; adversarial controls listed against code | `configs/guardrails.yaml`, small loader | Unit and adversarial tests (injection, bypass requests, social engineering, forbidden advice) | M8-R3, M8-R7 shown |
| M8-P3 | Final-evaluation harness for the 20 scenarios; dataset frozen; failure injection through M7 | `evaluation/`, `configs/evaluation.yaml`, `scripts/run_evaluation.py` | Unit: evaluator-side fields never reach the system; scoring per dimension | Harness dry run offline |
| M8-P4 | FastAPI application: request, status, pending, approve/reject, health, status dashboard | `api/main.py`, `api/routes.py` | In-process API tests; one real `python -m uvicorn` process on localhost; no decision without the binding | M8-R4, M8-R6 shown |
| M8-P5 | Deployment files with persistent volumes | `Dockerfile`, `docker-compose.yml` | Build and run only if Docker is available (B1) | Verified, or documented as unverified |
| M8-P6 | Final evaluation run(s) and failure analysis | `evaluation/reports/`, `docs/evaluation_report.md` | — | M8-R2, M8-R8 shown |
| M8-P7 | README rewrite, checklist, setup and demo reproduction on a clean environment, final regression, then the single commit of M1–M8 | `README.md`, `docs/` | Full suite; integrity; secret scan | Submission checklist complete |

Costs and services: none for the offline path. A live final evaluation needs an approved budget and a Gemini key
(already configured locally; never printed).

---

## 4. Cross-milestone dependency matrix

| Shared element | M6 | M7 | M8 | Build once in |
|---|---|---|---|---|
| Team graph, team state, run functions (start / resume / decide / history) | Creates | Instruments | Serves over HTTP and evaluates | M6 |
| MCP client interface (typed call, typed failure) | Creates | Wraps with timeout, retries, breaker; injects ERP failures | Scenario `M8-17` | M6 (interface), M7 (wrapper) |
| Sensor lookup dependency | Uses via M5 | Wraps; injects sensor failures | Scenarios `M8-16`, `M8-18` | M7 |
| Dependency-injection points (so wrappers and fakes can be supplied) | Must leave them open | Uses them | Uses them | M6, kept stable |
| Trace / correlation ID (= run ID) | Carries the run ID | Defines spans | Returns the ID from the API; dashboard reads traces | M7 |
| Offline providers and scenario files | Extends for the team flow | Reuses | Reuses for the offline evaluation | M5 (exists), M6 |
| Approval binding (run, record, recommendation hash, draft hash) | Creates the four-value binding | — | API decision endpoint must require the same four values | M6 |
| Guardrails (`guardrails/`) | Reviewer complements them | Redaction reused for traces | Configuration completed and verified | M2 (exists), M8 |
| Web stack (`starlette`, `uvicorn`) | Arrives as MCP transitive packages (unused by stdio) | — | Required | One dependency approval (below) |
| Evaluation dataset | — | Provides the injections it needs | Freezes and runs it | M8 |

**Dependencies between milestones.** M7 needs the M6 MCP client and team graph for the ERP failure and the full
trace. M8 needs the M6 flow to serve and evaluate, and M7 for the three failure scenarios and the dashboard's trace
data. Nothing in M6 needs M7 or M8.

**Can be developed independently.** M7-P1 (tracing) and M7-P2 (retry / breaker / fallback primitives) need nothing
from M6. M8-P2 (guardrail configuration) and the M8 dataset review need nothing from M6 or M7. The Docker files can be
written at any time.

**Potential conflicts.**

| Conflict | Avoidance |
|---|---|
| M6 hard-wires its MCP client or sensor lookup so that M7 cannot wrap them | M6 takes them as injected dependencies (already the M5 pattern) |
| M7 tracing requires edits to frozen M5 code | Emit spans from the M6 team graph's node wrappers and from the dependency wrappers; M5 functions are called inside spans, not changed |
| M8 API re-implements approval rules | The API calls the M6 run functions only, as the M5 command line calls the M5 library |
| Two dependency installs changing shared transitive packages (`starlette`, `uvicorn`) | Resolve `mcp`, `fastapi` and `uvicorn` in **one** dry run so that one consistent set is chosen |
| The M8 dataset's `abstain` / `safe_fallback` routes | Decide the mapping in M8-P0, before freezing |
| Tests of M7/M8 slowing the suite further (now about 20–28 minutes) | Mark the real-process tests so they can be run as a group; keep the default suite complete |

**Testing dependencies.** Every phase re-runs the M5 regression rule (607 M5 tests, byte-identical M5 demonstration,
unchanged M5 file hashes) and the M4 freeze and integrity checks.

---

## 5. Recommended implementation sequence [REC]

1. **One dependency dry run for `mcp`, `fastapi` and `uvicorn` together** (download only; needs approval), then one
   reviewed install. Saves a second approval cycle and avoids two competing resolutions of the shared web packages.
2. **M6-P2 → P6** (contracts, ERP lookup and MCP, roles, purchase store, team graph). In parallel where convenient:
   M7-P1 and M7-P2, which are independent.
3. **M6-P7, P8** (command line, demonstration, acceptance, documentation).
4. **M7-P3 → P5** (wiring, failure injection, demonstration).
5. **M8-P0 decisions early** — especially U1 (evaluation mode and any budget), U2 (route mapping, then freeze the
   dataset) and B1 (Docker) — because they have lead time; then M8-P2 → P7.
6. **Final regression, secret scan, and the single commit of M1–M8.**

Design documents for M7 and M8 can be kept short (decisions, interfaces, tests), since the patterns are established.

---

## 6. Submission readiness

### 6.1 Mandatory [OFFICIAL — README §9 checklist, verbatim items]

| Checklist item | Current state |
|---|---|
| Selected domain and mandatory specialist roles implemented | Domain yes; the five roles are M6 (designed, not built) |
| README rewritten with exact working setup, index, start, eval and reset commands | Partly: M2 and M5 sections exist; the generic scaffold text remains; start and eval commands depend on M8 |
| Dependency versions locked; model, embedding and service configuration documented | Lock equals the environment (93 packages); to be extended for M6 and M8 |
| All four data assets present and validated; provenance/licences recorded | `docs/data_sources.md` exists; to be re-checked at submission |
| M1–M8 evidence recorded in `docs/milestone_checklist.md` | M1–M5 recorded; M6–M8 are a TODO section |
| PDF ingestion and source-grounded answers demonstrated | M4: done |
| Persistent entity-scoped memory and approval/checkpoint resume demonstrated | Approval/resume: done (M5). Memory: **M3 is PARTIAL** — two items await a live retest that was never approved |
| Mock actions obey authorization limits and are safe to retry | M5 actions: done; M6 purchase record: designed |
| MCP integration, traces and injected-service-failure handling demonstrated | M6, M7: not built |
| Final 20-case evaluation includes domain safety/adversarial cases and failure analysis | M8: dataset drafted, not frozen, not run |
| FastAPI and deployment files implemented and verified; persistent volumes configured | M8: not built; Docker absent (blocker B1) |
| No secrets, real personal data or golden-label leakage | To be re-verified by a scan at submission; `.env` is not tracked |

Also mandatory by README §8 and the project rule: the work must be committed to the Git repository (nothing has been
committed since the scaffold; the rule is one commit after M1–M8 are complete).

### 6.2 Mandatory by milestone acceptance (README §5, §6.5)

The acceptance statements of M6 (design §1), M7 (§2.1 here) and M8 (§3.1 here).

### 6.3 Recommended (not required by the repository)

- An acceptance matrix per milestone with executed test evidence (as done for M5).
- A final test report (suite totals, runtime, integrity checks) and reproducible demonstration transcripts.
- A consolidated known-limitations section in the README.
- A clean-environment reproduction of setup and demonstration before the commit.
- Closing the open items of earlier milestones or stating them plainly: M1 advanced items A2–A4; M3 items C3 and A2
  (live retest, small paid run); human confirmation of the M4 golden reviewer scores.

### 6.4 Not available

The official assessment rubric ("follow the current teaching/assessment rubric if it adds requirements", README §10)
is not in the repository. Everything above is derived from the README and the scaffold only.

---

## 7. Owner decisions of 2026-11-23

### 7.1 M6

Recorded in the M6 design as M6-D23 to M6-D27 (§18 there): duplicate protection on open orders and on orders raised
within 30 days regardless of status, matched on verified identifiers, escalating on missing or ambiguous data; separate
transactions with recovery and reconciliation, never a manufactured approval, at most one record per approved run; the
ERP lookup contract derived from the table; MCP over local stdio without weakening Windows security; a separate
command line with the familiar commands.

### 7.2 M7 [DECIDED]

| ID | Decision |
|---|---|
| M7-D1 | Local structured JSON logging and tracing |
| M7-D2 | A correlation ID for each workflow execution |
| M7-D3 | Secret-redacted logs |
| M7-D4 | Retry transient failures only |
| M7-D5 | Configurable retry and timeout limits |
| M7-D6 | A circuit breaker for repeated service failures |
| M7-D7 | Asset-class alarm limits as the conservative fallback reference |
| M7-D8 | Sensor uncertainty and fallback conditions route to human review |
| M7-D9 | No LangFuse cloud and no paid tracing infrastructure |

**Proposed limits [REC — not repository requirements; to be confirmed in the M7 design].**

| Setting | Proposed value | Reason |
|---|---|---|
| Attempts per dependency call (sensor feed; one MCP tool call) | **3** (the call plus 2 retries) | The dependencies are local mocks that answer in milliseconds; two retries are enough to show that retries are bounded and to ride out one injected transient fault; more only adds latency. Model calls keep their existing rule (no change) |
| Wait between attempts | **0.25 s, then 0.5 s** (doubling) | Short because the services are local; tests inject the sleep function, so no test waits |
| What counts as transient | Timeout; connection or pipe broken; MCP server not started or exited; an injected "unavailable" | M7-D4. **Never retried:** invalid arguments, unknown part, not found, data errors, validation failures — retrying cannot fix them |
| Timeout, sensor lookup | **2 s** | A local table read takes milliseconds; worst case for one call with retries ≈ 3 × 2 s + 0.75 s ≈ 6.8 s |
| Timeout, one MCP tool call | **5 s** | A stdio round trip is milliseconds; headroom for disk or antivirus scanning |
| Timeout, MCP server start | **20 s** | Each command-line process on this machine takes about 3–4 s to start (measured in the M5 tests); about five times that |
| Circuit breaker opens after | **3 consecutive failed calls** (each already retried) | A single failed event should not open it; three in a row indicates an outage |
| Breaker open period | **30 s**, then **1** trial call | Stops repeated calls to a failing service; short enough for a demonstration; tests inject the clock |
| Breaker scope | Per dependency, per process, in memory; every state change written to the trace | Command-line processes are short-lived; the M8 API process is long-lived |
| Allowed ranges in the configuration file | attempts 1–5; timeouts 0.1–60 s; threshold 1–10; open period 1–600 s | Prevents an unbounded configuration |
| Trace file | `runtime/logs/traces.jsonl`, rotated at 10 MB, 5 files kept | Bounded disk use |

**Correlation [REC].** Each process that starts, resumes or decides a run creates a trace ID; every log and span line
carries the trace ID and the run ID, so all executions of one run can be followed across processes.

**Fallback [REC, following M7-D7 and M7-D8].** When the sensor feed is unavailable after the retries, or the breaker
is open, the run has no sensor summary, records the failure, shows the asset class's alarm limits (from the existing
`asset_classes` table) as the reference for the human, and goes to human review. M5 already routes a failed sensor
lookup to human approval (decision-table row 12, `default_safe`); M7 adds the trace, the bounded retries, the breaker
and the reference shown to the human, without changing M5. An ERP failure gives no purchase line and escalates
(M6 §9.4).

### 7.3 M8 [DECIDED]

| ID | Decision |
|---|---|
| M8-D1 | The M5 route vocabulary (`clarify`, `refuse`, `auto_log`, `human_approval`) is kept |
| M8-D2 | The three `safe_fallback` scenarios and the one `abstain` scenario keep their scenario classification |
| M8-D3 | Their expected **workflow** outcome is the M5 route `human_approval`; the distinction between scenario category and workflow route is documented |
| M8-D4 | M5 routing is not changed to fit the dataset |
| M8-D5 | The Docker files must be implemented and actually verified before M8 is closed |
| M8-D6 | Docker's absence on this machine is recorded as a current environment limitation, not as verification |

**Scenario category versus workflow route [REC for the evaluator].**

| Scenario label in the dataset | Expected workflow route | Additional checks the evaluator makes |
|---|---|---|
| `safe_fallback` (M8-16, M8-17, M8-18) | `human_approval` | The failure is recorded; retries stayed within the bound; for M8-18 the breaker opened; the asset-class reference is shown; no automatic action, no purchase |
| `abstain` (one case) | `human_approval` | Recommendation status `abstained`; nothing invented; reject-only |
| `auto_log`, `human_approval`, `refuse`, `clarify` | The same route | As stated in each case |

The dataset itself is not changed by this decision; the mapping lives in the evaluator. The dataset is still a draft
and is frozen (checksum recorded) in M8-P3 before any final run.

---

## 8. Combined dependency plan: `mcp`, `fastapi`, `uvicorn` (nothing downloaded or installed)

### 8.1 Current environment [VERIFIED offline]

Python 3.13.14, pip 26.1.2, 93 packages, lock file equal to the environment. None of `mcp`, `fastapi`, `uvicorn`,
`starlette`, `sse-starlette`, `httpx-sse`, `python-multipart`, `pywin32` is installed or cached. No wheel for any of
them is in the local wheel folder (it holds only the 22 M5 wheels), so **exact versions cannot be determined offline**.

Pins already present that these packages are expected to need:

| Package | Pinned | Expected to be needed by |
|---|---|---|
| `anyio` | 4.15.1 | mcp, starlette, sse-starlette |
| `httpx` | 0.28.1 | mcp |
| `pydantic` / `pydantic-core` | 2.14.2 / 2.50.2 | mcp, fastapi |
| `pydantic-settings` | 2.16.2 | mcp |
| `jsonschema` | 4.26.0 | mcp |
| `typing-extensions`, `typing-inspection` | 4.16.0, 0.4.4 | mcp, fastapi |
| `click` | 8.5.0 | uvicorn |
| `h11` | 0.16.0 | uvicorn |
| `python-dotenv` | 1.2.4 | (optional extras only) |

### 8.2 Expected new packages [ASSUMPTION — from the packages' published metadata as known before this session; confirmed or corrected only by the dry run]

| Package | Pulled in by | Native code |
|---|---|---|
| `mcp` | direct | no |
| `fastapi` | direct | no |
| `uvicorn` (no `[standard]` extra) | direct; also mcp | no |
| `starlette` | fastapi, mcp, sse-starlette | no |
| `sse-starlette` | mcp | no |
| `httpx-sse` | mcp | no |
| `python-multipart` | mcp | no |
| `pywin32` | mcp, **Windows only** | **yes**: `.pyd` modules and two DLLs |
| possibly `annotated-doc` | recent fastapi releases | no |
| possibly `pyjwt` with `cryptography` (and `cffi`, `pycparser`) | some recent mcp releases | `cryptography` and `cffi` are native |

Roughly 8 to 13 new packages. The only expected tension is among new packages (fastapi accepts a limited range of
`starlette`, while mcp and sse-starlette set minimum versions); the resolver handles that by choosing compatible
versions, without touching existing pins.

### 8.3 Steps (each network step needs explicit approval)

1. **Baseline** (offline): `pip freeze`; SHA-256 of `pyproject.toml`, `requirements-lock.txt` and the 14 M5 files;
   last suite result.
2. **Dry run** (network to PyPI, nothing installed), same method as M5-P1:
   ```text
   python -m pip install --dry-run --only-binary=:all: -c requirements-lock.txt ^
       --uploaded-prior-to 2026-11-09T00:00:00Z --report <scratchpad>\m6_deps\report.json ^
       "mcp>=1.10,<2" "fastapi>=0.115,<1" "uvicorn>=0.30,<1"
   ```
   `-c requirements-lock.txt` makes every existing pin a hard constraint (pip fails instead of changing one);
   `--only-binary=:all:` forbids source builds; the upload cut-off keeps every chosen release at least two weeks old.
3. **Review and stop**: exact versions, the full tree, which packages are native, licences, and the proof that no
   existing pin changes. **Approval needed before step 4.**
4. **Download** the exact wheels named in the report into a new empty folder (`pip download --no-deps
   --only-binary=:all:` with exact `==` pins); compare each file's SHA-256 with the report.
5. **Install offline** after approval: `python -m pip install --no-index --find-links <wheels> --only-binary=:all:
   -c requirements-lock.txt <exact pins>`.
6. **Verify**: import `mcp`, `fastapi`, `uvicorn`, `starlette`; import the `pywin32` modules the MCP stdio client uses;
   one MCP stdio call between two processes; one FastAPI request in-process; `python -m uvicorn` starting on
   127.0.0.1 and stopping; full suite; M5 demonstration transcript byte-identical; integrity checks.
7. **Record**: add the three direct pins to `pyproject.toml`; extend `requirements-lock.txt` with the new lines only.
8. **Rollback** if any check fails: uninstall exactly the added packages; restore the two files from the baseline.

**Stop conditions:** any existing pin would change; a source build would be needed; a package cannot be imported
under Smart App Control; any step would require weakening a Windows security setting; the dry run returns no
solution.

### 8.4 Windows and Smart App Control risks

| Risk | Detail | Handling |
|---|---|---|
| `pywin32` DLLs | The wheel contains `.pyd` modules plus `pywintypes313.dll` and `pythoncom313.dll`, loaded through a `.pth` file that runs at **every** interpreter start in this environment | Smoke-test the imports; run the full suite to show no effect on other code. If blocked: stop and report (no security change) |
| `pywin32` post-install script | Optional; writes to system folders and needs administrator rights | **Not run.** Not needed for use from a virtual environment |
| MCP stdio client on Windows | The SDK uses `pywin32` to manage the child server process | Covered by the two-process smoke test |
| Possible `cryptography` / `cffi` | Native wheels, if the chosen mcp release needs them | Same import check; same stop rule |
| `.exe` launchers | pip creates `uvicorn.exe`; Smart App Control blocks unsigned launchers (seen in M1) | Never used: always `python -m uvicorn` |
| Docker image on Linux | The lock file is produced on Windows and will list `pywin32`, which does not exist for Linux | The Docker build must install a platform-filtered requirement list (or the lock must carry a `sys_platform == "win32"` marker for `pywin32`); decided in M8-P5 |

---

## 9. Docker verification plan (M8-D5, M8-D6)

**Current state [VERIFIED 2026-11-23]:** `docker` is not installed on this machine. The `Dockerfile` and
`docker-compose.yml` are placeholders. This is an environment limitation; nothing has been verified.

**Ways to obtain a Docker environment (owner decision; none is done yet).**

| Option | Notes |
|---|---|
| Install Docker Desktop here | Needs administrator rights, hardware virtualisation and WSL 2. The installer is signed by its publisher; how Smart App Control treats it is not verified. No security setting may be weakened to make it work |
| Another machine with Docker | Copy the project folder (without `.env`); run the steps below; record the evidence |
| A hosted runner after the final commit | Requires pushing, which the project rule allows only after M1–M8 are complete |

**Verification steps (to be executed and recorded before M8 closes).**

1. `docker build` succeeds from a clean checkout; the base image is pinned; dependencies come from the pinned list
   (platform-filtered, §8.4); no source build.
2. The container runs as a non-root user (`id -u` is not 0).
3. The image contains no `.env`, no API key and no golden labels (file scan of the image).
4. `docker compose up`: the API answers on its health and status-dashboard endpoints.
5. Persistence: start an offline scenario through the API, approve it, stop and remove the container, start it again —
   the run, its decision and its action records are still there (named volumes for checkpoints, outputs and logs;
   read-only mounts for the mock tables, the memory database and the corpus index).
6. Repeating the approval after the restart creates nothing new (idempotency survives the restart).
7. `docker compose down` and up again with the same result; no network call to any model provider (offline mode).

---

## 10. Outstanding items from earlier milestones (separate from M6–M8; implementation not changed)

| Milestone | Item | Status | What closes it |
|---|---|---|---|
| M3 | Persistent entity-scoped memory: items C3 (semantic facts) and A2 (a changed fact replaces the old one) | **PARTIAL** — fixes implemented offline on 2026-11-20; the live retest T1–T9 has not been run | The approved live retest (proposed: `python scripts/run_memory_test.py --confirm-paid-calls --max-requests 60 --budget-usd 0.20 --delay 5`, about $0.047 expected); needs the owner's approval |
| M4 | Golden reviewer scores (9 correct, 5 partial, 6 safe misses, 0 unsupported) were scored by the AI assistant | **Pending human confirmation** | A human reviewer confirms or corrects the scores (`docs/m4_phase0_design.md` §27.4) |

Both affect the README §9 checklist ("Persistent entity-scoped memory … demonstrated"; evaluation evidence). Neither
is changed by M6–M8 work.
