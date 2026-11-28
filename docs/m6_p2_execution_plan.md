# PlantGuard M6 — P2 execution plan (typed contracts and the five specialist roles)

Date: 2026-11-24. Planning only: no application code has been written or changed. Based on the accepted design
`docs/m6_phase0_design.md` (revision 3, decisions M6-D1–D27) and the existing M1–M5 code as inspected today.

## 1. Decisions needed before coding

| ID | Question | Recommendation |
|---|---|---|
| **P2-Q1** | **Phase numbering.** In the accepted design (§16), P2 is "typed contracts" only, the five roles are P4 (after the MCP phase P3), and M6 ends at P8. This plan was requested as "P2 = the five roles" and "M6 P2–P7". | Merge design P2 + P4 into one phase and renumber (section 2). The roles do not need the MCP process: Procurement receives its lookups through an injected interface, which P3 then implements over MCP. One phase and one regression cycle fewer |
| **P2-Q2** | **How Manual RAG and Maintenance Recommendation reuse M5.** The design (§5) says the two roles "together reproduce exactly what the M5 `recommend_node` does, using only public M5 helpers". Inspection shows `recommend_node` is itself public and free of side effects, but its skip rules, error entries and usage counting use private helpers (`_error`, `_usage`, `_entry`). Rebuilding it from `build_question` + `to_recommendation` would duplicate M5 logic and need those private helpers | **Call the public `recommend_node` once** (section 4.2). Zero duplication; identical to M5 by construction; M4 `answer_question` still runs unchanged, once per attempt. The design's stop rule ("if a private helper is needed, stop and report") is what triggers this question |
| **P2-Q3** | **Evidence text for Procurement and the reviewer.** `recommend_node` keeps the citations (chunk ID, document, source) but not the evidence text. The reviewer and Procurement need the cited text (part numbers, safety wording) | Resolve the **cited chunks by ID** through M4's public read-only corpus loader. A citation that does not resolve fails the reviewer's grounding check. Alternative: also record everything the model received through a recording wrapper around the reranker — more code, only needed if un-cited evidence must be reviewed |
| **P2-Q4** | **Regression rule per phase.** Design §12: after every phase run the 607 M5 tests *and* the full suite. The full suite already contains the 607 (measured: 21 min + 30 min when run separately) | One full-suite run per phase; report the M5 count from the same run (per-file results written to a file outside the repository). M5 hash manifest and M4 freeze check every phase (seconds) |
| **P2-Q5** | Three scaffold placeholders are replaced: `agents/rag_agent.py` (becomes the Manual RAG role, as the design names it), `agents/reviewer_agent.py` and `agents/action_agent.py` (become short pointers to the real modules; design §5, marked PROPOSED) | Approve; they are four-line TODO stubs, not M1–M5 implementation |

If P2-Q1 is declined, the same work is done in the design's order (contracts now, roles after MCP); sections 4–7
still apply, split across two phases.

## 2. Proposed M6 phase numbering (needs approval, P2-Q1)

| New | Content | Design phase |
|---|---|---|
| P1 | Dependencies — done (closure report) | P1 |
| **P2** | Typed contracts + five roles (this plan) | P2 + P4 |
| P3 | ERP lookup, MCP server and client (implements the lookup interface; local-versus-MCP parity) | P3 |
| P4 | Purchase store: draft, confirmation, purchase record — **new write action, needs its own approval** | P5 |
| P5 | Team graph and runner on M5 approval and checkpoints | P6 |
| P6 | Command line, demonstration, acceptance | P7 |
| P7 | Documentation, acceptance matrix R1–R11, final M6 regression | P8 |

## 3. What is reused, unchanged

| Existing code | Used by | How |
|---|---|---|
| M1 `IntakeAgent` via M5 `intake_node`, `context_node` (`workflows/nodes.py`) | Log Intake | Called on the embedded M5 state; `merge` validates |
| M4 `answer_question` (`rag/answer.py`), frozen | Manual RAG | Called once, unchanged, through M5 `recommend_node` |
| M5 `recommend_node`, `risk_route_node`, `route_decision`, `merge` | Manual RAG, Maintenance Recommendation | Public functions; no store; no writes |
| M5 state `WorkflowState` / `WorkflowStateDict`, `validate_state`, `recommendation_hash` (`schemas/state.py`) | All contracts | Embedded whole; never extended |
| M5 `WorkflowDeps`, `WorkflowConfig`, offline providers (`workflows/offline.py`: scripted intake completion, scripted/extractive answer model, temporary index) | All role tests | Same stand-ins as M5; no live model |
| M2 `find_spare_parts` with `FindSparePartsArgs` → `FindSparePartsResult` through `ToolRegistry.execute` | Procurement (through the lookup interface) | Typed result envelope reused as is |
| M2 result envelope (`ToolSuccess` / `ToolFailure`) | Lookup interface | A failed lookup is a value, never "in stock" |
| Indexed policy document `spares-procurement` (thresholds) | Procurement | Constants trace to chunk `spares-procurement#s5-01` (design §9) |
| M5 safety-term matching `routing.contains_safety_term` and the configured terms | Safety Reviewer | Same vocabulary as M5 routing; not a second list |

Not touched in P2: M4 code, M5 graph/CLI/state/approvals/action store/checkpoints, `ToolRegistry`, M2 tools, the M2
`MaintenanceAgent`, any database, any configuration file of M1–M5. P2 has **no file or database writes and no MCP
process**: roles are pure functions of their input.

## 4. Files

### 4.1 Created

| File | Content |
|---|---|
| `src/capstone/schemas/team.py` | Frozen typed models: `Handoff`, `EvidenceItem`, role inputs/outputs, `ProcurementLine`, `ProcurementDraft` + `draft_hash`, `ReviewVerdict` (`pass` / `revise` / `escalate`, reason codes — no "approve"), `TeamState` (`team_schema_version = 1`, embedded M5 state, handoffs, attempt, revision count, evidence, draft, reviews, overlay, status), bounds as constants (1 revision, 8 handoffs), permitted-transition table, validators (design §6, §11.1) |
| `src/capstone/schemas/erp.py` | Typed contract of the new read-only lookup `get_open_purchase_orders` (arguments incl. `raised_within_days`; the table's 13 fields; result envelope counts — M6-D27). Contract only; the lookup itself is P3 |
| `src/capstone/agents/team_roles.py` | `LogIntakeRole`, `MaintenanceRecommendationRole` (thin wrappers), the common `run(input) -> output` protocol, and the `PartsLookup` interface (two methods returning the M2 result envelope) |
| `src/capstone/agents/procurement_agent.py` | `ProcurementRole` (M6-D21): part numbers by pattern from recommendation and cited evidence; lookups through `PartsLookup`; quantity formula (§9.3); threshold and record kind (§9.2); "cannot be evaluated" conditions (§9.4); possible-duplicate signals (§9.5); `ProcurementDraft` (§9.6) |
| `src/capstone/agents/safety_reviewer.py` | `SafetyReviewer` (M6-D21): the eleven deterministic checks of §8.2, one reason code each; recomputes quantities itself |
| `tests/unit/test_team_state.py`, `test_team_roles.py`, `test_procurement_agent.py`, `test_safety_reviewer.py` | Section 6 |
| `tests/unit/team_helpers.py` | Shared builders and the scripted `PartsLookup` fake (same pattern as the M5 unit helpers) |

### 4.2 Modified (scaffold placeholders only)

| File | Change |
|---|---|
| `src/capstone/agents/rag_agent.py` | 4-line TODO stub → `ManualRagRole`: calls `recommend_node(state, deps)` once; returns status, text, citations, question, usage and the resolved cited evidence (P2-Q2, P2-Q3) |
| `src/capstone/agents/reviewer_agent.py`, `action_agent.py` | 4-line TODO stubs → short modules pointing to `safety_reviewer.py` / `procurement_agent.py` |

### 4.3 Role mapping

| Role | Class | Input → output | Built on | New logic |
|---|---|---|---|---|
| Log Intake | `LogIntakeRole` | raw record → intake status, event, asset, findings | `intake_node`, `context_node`, `merge` | none |
| Manual RAG | `ManualRagRole` | state after intake → evidence (status, text, citations, cited text) | `recommend_node` → `answer_question` | resolving cited chunks by ID |
| Maintenance Recommendation | `MaintenanceRecommendationRole` | state + evidence → recommendation, hash, route, reason codes | `risk_route_node` on the state produced above | none |
| Procurement | `ProcurementRole` | asset class, recommendation, cited evidence → `ProcurementDraft`, draft hash | `PartsLookup` (M2 `find_spare_parts`, new ERP contract) | drafting rules of §9 |
| Safety Reviewer | `SafetyReviewer` | event, recommendation, citations, draft, route, counters → `ReviewVerdict` | M5 safety terms; the §9.3 formula | checks of §8.2 |

A role never calls another role, never opens a file or database, and never approves anything.

## 5. Implementation sequence

Each step: write tests with the code, run the new tests, keep going only when green.

| Step | Work | Gate |
|---|---|---|
| 0 | Pre-flight: M5 manifest 37/37, M4 freeze `[]`, Git state recorded; decisions P2-Q1–Q5 confirmed | All equal |
| 1 | `schemas/team.py`, `schemas/erp.py` + `test_team_state.py` | Contracts frozen for the later steps; overlay-shaped state accepted by unmodified M5 `validate_state` (re-proved as a test) |
| 2 | `LogIntakeRole` + tests | Output equals `intake_node` + `context_node` on the five M5 fixtures |
| 3 | `ManualRagRole` (replace the stub) + tests | State after the role equals the state after M5 `recommend_node`; exactly one M4 call per run |
| 4 | `MaintenanceRecommendationRole` + tests | Roles 1–3 in sequence give the same state as the M5 nodes `intake → context → recommend → risk_route` for every M5 fixture and for the M5 decision-table cases |
| 5 | `ProcurementRole` + tests (scripted `PartsLookup`) | Every §9.3 boundary, every §9.4 condition, thresholds, duplicate signals |
| 6 | `SafetyReviewer` + tests | Every §8.2 check: pass, objection, and "second objection escalates" |
| 7 | Pointer modules; source-level tests (no role imports another role; no file/database/socket use in the five modules; no "approve" verdict exists) | Green |
| 8 | Regression (section 6.3), integrity, P2 record appended to `docs/m6_phase0_design.md`; report; stop | Section 7 |

If any step shows that an M1–M5 file would have to change, the step stops and the smallest change is proposed
for approval (design §12).

## 6. Tests

### 6.1 New unit tests (all offline, no process, no network)

| File | What | Estimated tests |
|---|---|---|
| `test_team_state.py` | Every field rule; unknown fields refused; schema version; embedded M5 state valid on its own; IDs agree; counters above bounds refused (second revision, ninth handoff); only permitted transitions representable; draft hash stable and sensitive to every field; recommendation-hash agreement; overlay shape accepted by M5; JSON round trip; ERP contract fields | 80–100 |
| `test_team_roles.py` | Log Intake: valid, rejected, impossible reading, unknown asset, quality flags. Manual RAG: answered, abstained, refused, model error, sanitised input, missing text, unresolvable citation, one M4 call. Recommendation: every decision-table row reached through the roles; equivalence with the M5 node chain; determinism | 60–80 |
| `test_procurement_agent.py` | Part-number extraction (named, absent, look-alike, from evidence only); lookup success/failure/empty; quantity = `max(MOQ, reorder_point + 1 − on_hand)` only when `on_hand ≤ reorder_point` with all boundaries; every "cannot be evaluated" condition gives no line and an escalation reason; totals ₹199,999 / ₹200,000 → purchase order, ₹200,001 → requisition; ₹1,000,000 / ₹1,000,001 authorisation; duplicate signals (open order, order within 30 days, earlier M6 purchase supplied as input); wrong asset class; empty draft; nothing invented | 90–110 |
| `test_safety_reviewer.py` | Eleven checks × (pass, objection → `revise` with the named role, objection on attempt 2 → `escalate`); checks that always escalate; a failed lookup is never read as "in stock"; quantity recomputed independently; counters at their limit; threshold is not an objection; verdict vocabulary | 70–90 |
| Source-level tests (in the files above) | Role independence, no I/O imports, bounds are constants | 8–12 |

Estimated new tests: **about 310–390**; expected run time under 3 minutes (the only slow part is the M5 offline
pipeline's temporary index, built once per module as the M5 tests do).

### 6.2 Not in P2 (later phases)

MCP as real processes and local-versus-MCP parity (P3); triggers, races and append-only store (P4); graph paths,
overlay, crash recovery (P5); command line as real processes and the demonstration (P6).

### 6.3 Regression and integrity at the end of P2

| Check | Expected | Time |
|---|---|---|
| Full suite, one run | 3,605 existing + the new tests passed; 3 xfailed; 32 deselected; 0 failed | about 35 min |
| M5 workflow tests | 607 passed, counted from the same run (P2-Q4), or a separate run if the design rule is kept | 0 or about 21 min |
| M5 frozen manifest | 37/37 identical; demo transcript byte-identical | seconds |
| M4 frozen configuration | `[]` | seconds |
| `pip check`, `pip freeze` | clean; 108 lines unchanged | seconds |
| Git | HEAD `7e43b8b`; only the files of section 4 new or changed; nothing staged | seconds |

**Estimated testing workload for P2: about 40 minutes of machine time** (new tests about 3 min, one full run about
35 min, integrity under 2 min); about 60 minutes if the separate M5 run is kept.

## 7. Acceptance criteria for P2

1. The five roles exist as typed, deterministic classes with the common `run(input) -> output` contract (R5).
2. Roles 1–3 reproduce the M5 node chain exactly on every M5 fixture and decision-table case; M4 is called once per
   attempt, unchanged.
3. Procurement invents nothing: every line traces to a named part, a successful stock lookup and a successful
   open-order lookup; every boundary and every "cannot be evaluated" condition of design §9 is tested.
4. The reviewer can `pass`, `revise` (once) or `escalate`, never approve; every §8.2 check has a failing-case test
   (R4, in isolation).
5. Bounds (1 revision, 8 handoffs) are enforced by the state validator (R2, in isolation).
6. No role writes a file, a database row or opens a socket; no role calls another role.
7. No M1–M5 file changed: M5 manifest 37/37, M4 freeze `[]`, all 3,605 existing tests pass unchanged, no existing
   test edited.
8. Offline only: stand-in models, no paid call, no network.

Not claimed by P2: R3, R6, R7, R9, R10 (MCP) and R8 "no duplicate procurement" end to end — these need P3–P6.

## 8. Risks

| Risk | Handling |
|---|---|
| Cited chunk text cannot be read through a public M4 function | Checked first in step 3; if not, stop and choose the alternative in P2-Q3 |
| A contract fixed in step 1 proves wrong in P3–P5 | The team state is versioned; contracts are changed only before P5 writes the first checkpoint |
| `capstone.mcp` (project package) and `mcp` (SDK) share a name | No clash with absolute imports. Always start the server as `python -m capstone.mcp.server` (P3); never run from inside `src/capstone` |
| Importing LiteLLM now also loads `cryptography` | Observed in P1; harmless so far; role modules do not import LiteLLM |
| Suite time grows with each phase | One full run per phase (P2-Q4) |

## 9. Stop condition

After step 8: report and stop. P3 does not start without review. Dependency files are not touched in P2 (their update
is the separate approval in `docs/m6_p1_closure_report.md` §8).
