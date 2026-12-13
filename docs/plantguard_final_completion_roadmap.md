# PlantGuard — final completion roadmap (M6 P2 → M8)

> **Historical record (note added 2026-12-09).** Committed in `d7f369b` on 2026-11-28. Docker Desktop is now installed on
> the development machine, but no image has been built and no container run (root README §13); Docker remains UNVERIFIED.

> **Status update 2026-11-27.** This is the planning record of 2026-11-24 and is kept unchanged. Outcome: M6
> completed 2026-11-25; M7 completed 2026-11-26; M8 phases A–E completed 2026-11-26/27; the Docker files (planned here
> as "M8-D") were written in phase F and remain **UNVERIFIED** because Docker is not installed on this machine; the
> README, reproduction notes and documentation (planned here as "M8-F") were completed in phase G. The single commit is
> **not** made: it waits for the owner's approval of the scope (`docs/project_closure.md` §6). Phase letters used in
> the M8 records differ from this plan (A front door, B harness, C API, D security, E evaluation, F Docker, G closure).

Date: 2026-11-24. Planning only. Sources: `docs/m6_phase0_design.md` (rev. 3), `docs/m6_m8_completion_plan.md`
(owner decisions M7-D1–D9, M8-D1–D6), `docs/m6_p1_closure_report.md`, `docs/m6_p2_execution_plan.md`. Phase numbers
for M6 are the proposed merged numbering (P2-Q1 in the P2 plan); they change back if that is declined.

## 1. Where the project stands

| Milestone | Status |
|---|---|
| M1 | Partial — core done; advanced items A2–A4 open |
| M2 | Pass (local) |
| M3 | **Partial — live-memory retest T1–T9 not run (needs approval, about $0.047)** |
| M4 | Pass (local) — **golden reviewer scores await human confirmation** |
| M5 | Completed and accepted (local); frozen |
| M6 | P0 design final; **P1 installation and verification completed**; dependency declaration awaiting approval; P2 planned |
| M7 | Not started (decisions recorded; no new dependency needed) |
| M8 | Not started (`fastapi`, `uvicorn` already installed; dataset drafted; Docker not installed) |

Suite: 3,605 passed, 3 xfailed, 32 deselected. Nothing committed since the scaffold (rule: one commit after M1–M8).

## 2. Critical path

```
[deps declared] ─┐
M6 P2 contracts+roles ─► P3 ERP lookup + MCP ─► P4 purchase store ─► P5 team graph ─► P6 CLI/demo ─► P7 M6 closure
        │                        │                                        │
        └─► M7-A tracing + retry/breaker primitives (independent) ────────┴─► M7-B wiring + failure injection ─► M7-C demo/closure
                                                                                         │
M8-0 decisions (early, lead time) ───────────────────────────────────────────────────────┴─► M8-A guardrail config ─► M8-B eval harness + freeze
                                                                                              ─► M8-C FastAPI ─► M8-D Docker files ─► M8-E final run ─► M8-F README, clean reproduction, single commit
```

Hard dependencies: M7 failure injection needs the M6 MCP client (P3) and team graph (P5). The M8 API serves the M6
team flow (P5). The final evaluation needs M7 (three failure scenarios) and a frozen dataset. Docker verification
needs a machine with Docker.

## 3. M6 (P2–P7)

| Phase | Deliverable | Depends on | New tests (est.) | Approval gate |
|---|---|---|---|---|
| P2 | `schemas/team.py`, `schemas/erp.py`, five role classes | — | 310–390 unit | Decisions P2-Q1–Q5 |
| P3 | `tools/erp_lookups.py` (read-only `get_open_purchase_orders`), `mcp/server.py`, `mcp/client.py` implementing the roles' lookup interface; tool allow-list built without editing `ToolRegistry` | P2 contracts | 60–80 unit, 40–60 integration with two real processes (parity, allow-list, timeout, killed server, malformed reply, no write path, no network) | None (stop if the registry would have to change) |
| P4 | `tools/procurement_actions.py`: `m6_` tables and triggers in the M5 action database file | P2 contracts | 70–90 unit, 15–20 real-process races; M5 store tests against a database containing the M6 objects | **Required — new write action** |
| P5 | `workflows/team_graph.py`, `team_runner.py` | P2, P3, P4 | 90–120 integration incl. crash recovery in real processes | None |
| P6 | `scripts/team_workflow.py`, `scripts/demo_team_workflow.py`, fixtures, acceptance tests | P5 | 40–50 acceptance (real processes) | None |
| P7 | Acceptance matrix R1–R11 with executed evidence; checklist, tracker, architecture, known limitations; final M6 regression | P6 | — | Owner acceptance of M6 |

M6 total: roughly 650–800 new tests.

## 4. M7 — reliability and observability (three steps instead of six)

A short design note (decisions are already recorded: local JSON tracing, correlation ID, redaction, transient-only
retries, configurable bounds, circuit breaker, alarm limits as fallback reference, uncertainty → human review, no
LangFuse) replaces a full design document.

| Step | Deliverable | Depends on | Can start | New tests (est.) |
|---|---|---|---|---|
| M7-A | Design note + `observability/logging.py`, `tracing.py`, `reliability/retries.py`, `circuit_breaker.py`, `fallbacks.py`, `configs/observability.yaml`. Reuses M2 `guardrails/redaction.py` | nothing in M6 | **In parallel with M6 P3–P5** | 80–100 unit (injected clock and sleep; no waiting) |
| M7-B | Wrap the sensor lookup and the MCP client; spans from the team graph (no M5 edit); failure injection: timeout, unavailable, repeated failures | M6 P3, P5 | after M6 P5 | 30–40 integration, real processes |
| M7-C | `scripts/demo_reliability.py`, acceptance tests, documentation, regression | M7-B | — | 10–15 acceptance |

Proposed limits (to confirm in the design note): 3 attempts; waits 0.25 s and 0.5 s; timeouts 2 s sensor, 5 s MCP
call, 20 s server start; breaker opens after 3 failed calls for 30 s.

## 5. M8 — evaluation, FastAPI, deployment

`fastapi` and `uvicorn` are installed and verified, so the planned M8 dependency phase is no longer needed.

| Step | Deliverable | Depends on | Notes |
|---|---|---|---|
| **M8-0** | Decisions: evaluation mode (offline baseline; optional small approved live run), API authentication level, dashboard form, **Docker route** | — | **Ask early**: Docker has lead time and is a blocker for closing M8 (M8-D5) |
| M8-A | `configs/guardrails.yaml` driving the existing M2/M3 guardrails; adversarial tests | — | Can run in parallel with M7 |
| M8-B | Final-evaluation harness for the 20 scenarios; evaluator-side route mapping (M8-D1–D4); **dataset frozen with checksum** | M6 P5, M7-B | Nothing may be tuned on the dataset after the freeze |
| M8-C | `api/main.py`, `api/routes.py`: request, status, pending, approve/reject, health, status dashboard; one real `python -m uvicorn` process test | M6 P5 | Serves the M6 team flow through its library functions |
| M8-D | `Dockerfile`, `docker-compose.yml`, persistent volumes; Linux dependency list without pywin32 | M8-C | **Linux/Docker is NOT VERIFIED today.** Needs Docker here or on another machine; cryptography/cffi need Linux wheels |
| M8-E | Final evaluation run(s), failure analysis, `docs/evaluation_report.md` | M8-B | A live run is a paid call: explicit approval and budget |
| M8-F | README rewrite, checklist M6–M8, clean-environment reproduction, secret scan, final regression, **single commit of M1–M8** | all | Push only after the owner's instruction |

## 6. Testing strategy: reuse instead of repeating

| Evidence | Reused as is | Re-checked how |
|---|---|---|
| Dependency installation, hashes, Smart App Control (P1) | Yes — not repeated unless a package changes | `pip check` + `pip freeze` comparison each phase (seconds) |
| M5 acceptance R1–R12 | Yes — M5 is frozen | 37-file manifest each phase (seconds); the 607 tests inside the full run |
| M4 evaluation and freeze | Yes | `frozen_differences` → `[]` each phase (seconds) |
| Full suite | One run at the end of each phase that changes code | Not after documentation-only steps |
| Real-process tests (slow) | Written once per behaviour; not duplicated at unit level | — |
| Final clean-environment reproduction | Once, at M8-F | — |

Estimated machine time for regression (one full run per code phase; the suite grows from about 30 to about 45
minutes as real-process tests are added):

| Block | Full runs | Approx. time |
|---|---|---|
| M6 P2–P7 | 6 | 3.5–4 h |
| M7 A–C | 3 | 2 h |
| M8 A–F | 5 + final | 4–4.5 h |
| **Total** | **about 15** | **about 10 h**, unattended |

Keeping the design's rule of a separate M5 run after every phase would add about 20 minutes per phase (about 5 h in
total) for tests that the full run already executes.

## 7. Approvals and decisions still needed

| # | Item | Blocks |
|---|---|---|
| 1 | Dependency declaration in `pyproject.toml` and `requirements-lock.txt` (closure report §8) | Formal closure of M6 P1; reproducible setup |
| 2 | P2-Q1–Q5 (P2 plan §1) | Start of M6 P2 |
| 3 | M6 P4 purchase store (new write action) | M6 P4 |
| 4 | M8-0: evaluation mode and budget, authentication level, dashboard, **Docker route** | M8-B onwards; M8 closure |
| 5 | **M3 live-memory retest** (about $0.047, paid) | M3 leaving "partial" |
| 6 | **Human confirmation of the M4 golden reviewer scores** (no cost; a person reviews 20 scored cases) | M4 evidence being final |
| 7 | Final commit and push | Submission |

Items 5 and 6 are independent of M6–M8 and can be done at any time; leaving them to the end risks submitting with
M3 partial.

## 8. Open risks

- Docker is not installed; the deployment files cannot be verified on this machine (M8-D5 requires verification).
- LiteLLM's optional MCP bridge is incompatible with mcp 1.30.0 (known limitation; unused by the project).
- Rollback restore of the environment has not been rehearsed.
- All work since the scaffold is uncommitted; the only copies are the working folder and the ZIP backup of
  2026-11-18 (which predates M5). A fresh backup ZIP before M6 P2 is recommended (needs approval; nothing deleted).
- The official assessment rubric is not in the repository; acceptance is judged against the README only.
- M1 advanced items A2–A4 remain open.
