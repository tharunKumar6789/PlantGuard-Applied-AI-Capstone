# PlantGuard M6 — P4 completion report (five specialist roles)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Phase: M6 P4 of the accepted design (`docs/m6_phase0_design.md` revision 3, §5, §6, §8, §9, §16).
Numbering as accepted: P4 roles, P5 procurement store, P6 team graph, P7 integration and acceptance, P8 closure.
Test detail: [m6_p4_test_evidence.md](m6_p4_test_evidence.md).

## 1. Status

**M6 P4: COMPLETED (local).** Every acceptance criterion in section 10 passed on the second full regression run. The
first run was interrupted by Windows Modern Standby and is kept as environmental evidence (section 8). Nothing was
committed or pushed. P5 has not been started.

## 2. Pre-flight and backup

| Check | Result |
|---|---|
| Design revision 3, P2 and P3 reports and evidence, P2 plan, tracker read; M1 intake, M4 answer pipeline, M5 nodes, routing and offline providers, P3 lookups and client inspected | Done |
| Scaffold stubs and their callers | `agents/rag_agent.py`, `reviewer_agent.py`, `action_agent.py` were 4-line TODO stubs; nothing imported them |
| Git before P4 | HEAD `7e43b8b`, 250 status entries, 0 staged |
| M5 manifest before P4 | 37/37 identical |
| P2 and P3 evidence | exit code 0 on record for both |
| New backup | `<team-archive>\backups\plantguard_pre_m6_p4_backup_20261125T045056Z.zip` — 618 files, 4,552,342 bytes, SHA-256 `277a950d95cbf698…`; CRC test OK; every member's SHA-256 equals its source; `.env` and `.venv` excluded. Re-verified before the second run |

## 3. The five roles

Common contract: a class with `run(request) -> result` over the frozen P2 models; deterministic; never calls another
role; opens no file or database; takes no action. A role refuses anything but its own typed request.

| Role | Class, module | Request → result | Built on (unchanged) | New logic |
|---|---|---|---|---|
| Log Intake | `LogIntakeRole`, `agents/team_roles.py` | `LogIntakeRequest` → `LogIntakeResult` (intake status, event, asset, flags, sensor summary, plant history in the embedded M5 state) | M1 `IntakeAgent` through M5 `intake_node`; M5 `context_node` | none |
| Manual RAG | `ManualRagRole`, `agents/rag_agent.py` | `ManualRagRequest` → `ManualRagResult` (the answer in the state + `EvidencePack`) | M5 `recommend_node` → M4 `answer_question`, called **once**; M4 `load_corpus_chunks` | resolving and checking the cited chunks |
| Maintenance Recommendation | `MaintenanceRecommendationRole`, `agents/team_roles.py` | `RecommendationRequest` → `RecommendationResult` (recommendation, hash, route, reason codes) | M5 `recommend_node` (no-op after Manual RAG), M5 `risk_route_node` | none |
| Procurement | `ProcurementRole`, `agents/procurement_agent.py` | `ProcurementRequest` → `ProcurementResult` (`ProcurementDraft` + hash) | P2 findings; the two read-only lookups through `ErpLookups` (P3 MCP client in production) | drafting rules of design §9 |
| Safety Reviewer | `SafetyReviewer`, `agents/safety_reviewer.py` | `ReviewRequest` → `ReviewVerdict` | M5 safety vocabulary (`contains_safety_term`, configured terms and documents); P2 findings; the two read-only lookups | checks of design §8.2 |

`agents/reviewer_agent.py` and `agents/action_agent.py` are now short modules that point to the Safety Reviewer and
the Procurement role (design §5). Also in `team_roles.py`: `part_numbers_in()` (how part numbers are found in text)
and `record_handoff()` (the only way a handoff is appended to a team state).

### 3.1 Manual RAG and Maintenance Recommendation (approved decision)

`recommend_node` is the M5 code that calls M4. Manual RAG performs the **single** retrieval and model call through
it and keeps the answer and its citations in the embedded state. Maintenance Recommendation calls the same node
again with dependencies that have **no retriever and no model**: after Manual RAG it changes nothing, and it then
applies the M5 decision table. If Manual RAG never ran, no second M4 call is made; the node records
`recommendation_failed` and the table sends the run to a human.

### 3.2 Evidence validation (Manual RAG)

Every citation is looked up by chunk ID in the corpus read with M4's own loader and accepted only when: the chunk
exists; it belongs to the document the citation names; its machine class is a known one or it is a general
procedure; its text is present and within the size limit. Otherwise the citation is listed as **unresolved** — never
dropped, replaced or filled in — and the answer is not edited. Three outcomes stay distinct: no recommendation →
evidence `None`; a recommendation that cites nothing → an empty pack; an unverifiable citation → unresolved.

### 3.3 Procurement

1. Parts = part numbers (`VPW-P-` + five digits) written in an **answered** recommendation and in the cited evidence.
2. Each part is verified through `find_spare_parts` first: one record, for that part, for the asset's class, usable
   unit cost. No order lookup is made for an unverified part.
3. A line is needed only when `on_hand <= reorder_point`; otherwise the part is listed as in stock.
4. Only then `get_open_purchase_orders(part_number, raised_within_days=30)`. Any order returned, or an earlier M6
   purchase of the part, means no line (possible duplicate; the rows are listed for the human).
5. Quantity = `max(min_order_quantity, reorder_point + 1 − on_hand)`; one total; record kind and required
   authorisation from the P2 contract.

Every value in a line is copied from the typed lookup result. A lookup that fails, raises, times out or returns
something invalid, ambiguous, truncated or contradictory becomes a note and **no** line.

**Restrictions:** no write path of any kind — no purchase order, requisition, stored draft, approval, supplier message
or payment. The role calls only the two read-only lookups, with `part_number` and `raised_within_days` only.

### 3.4 Safety Reviewer (approved decision)

Verdicts: `pass`, `revise`, `escalate`. No approve; a pass is not an approval; the reviewer writes nothing and edits
nothing.

It does not believe the draft. Each line and each "in stock" entry is checked against a **fresh** read-only lookup,
and the quantity is recomputed with the reviewer's own copy of the formula (the module does not import the
Procurement role).

| Finding | Verdict |
|---|---|
| Evidence missing; citation unverified; citation mark not in the citation list; manual of another machine class | revise → Maintenance Recommendation |
| Any M1 quality flag (impossible or contradictory readings) | escalate |
| Safety wording, safety category or a cited safety procedure (answer or cited evidence) | escalate |
| No draft; draft of another attempt | escalate |
| Draft note "cannot evaluate" or "possible duplicate" | escalate |
| Drafted part the evidence does not name; named part the draft leaves out | revise → Procurement |
| **Any disagreement between draft and fresh lookup**: price, quantity, other line fields, stock status, part of another class | **escalate** (owner decision 2026-11-25; never sent back to be regenerated) |
| Stock or order lookup that cannot be verified now; an existing order for a drafted part | escalate |
| A revision that is no longer possible | escalate (`revision_limit_reached` / `handoff_limit_reached`) |

A total above ₹200,000 is not an objection: the contract makes the draft a requisition.

## 4. Handoff and revision enforcement

| Rule | Where enforced | Evidence |
|---|---|---|
| Only the 7 permitted transitions | P2 contract; `record_handoff` | all 29 other role pairs refused; unknown roles refused; out-of-order refused |
| At most 8 handoffs | P2 contract | the eighth is the last; any ninth refused; worst case is exactly 8 |
| At most 1 revision | P2 contract; reviewer | a second revision handoff cannot be recorded; reviewer escalates on attempt 2 |
| No loop | P2 contract | exhaustive walk of every permitted chain ends within 8 handoffs |
| Revision only with handoffs to spare | reviewer | Procurement revision needs 3 more, recommendation revision 4; otherwise escalate |
| Typed request and result for every role | P2 models | five-role sequences validated as `TeamState` after every step |

`run_team` in the tests calls the roles in order to prove they fit together. It is test code, not the team graph (P6).

## 5. Reuse evidence

| Reused | How it is shown |
|---|---|
| M1 `IntakeAgent` | Log Intake result equals M5 `intake_node` + `context_node`; M1 rejection, impossible readings, unknown asset, failing model |
| M4 `answer_question` | real pipeline run; exactly one call per run; state equals M5 `recommend_node` state |
| M5 `recommend_node`, `risk_route_node` | the three roles give **exactly** the M5 node-chain state on all 5 M5 fixtures and 11 decision-table cases (all four routes) |
| M5 functions are the same objects | `tr.intake_node is wn.intake_node` etc. |
| P2 contracts, P3 lookups and client | identical drafts and verdicts in process and through the real MCP server (6 cases) |

No M1–M5, P2 or P3 file was modified.

## 6. Verification of P4 behaviour

| Requirement | Result |
|---|---|
| Five roles work independently | each has its own test file or section with stand-in providers; no role imports another |
| M1 intake behaviour reused | yes (section 5) |
| M4 evidence and citations preserved | answer text never edited; cited text equals the corpus chunk |
| M5 recommendation equivalence | 16 equivalence cases |
| Procurement uses read-only lookups | only the two tools, approved arguments; real MCP server process |
| Reviewer independently validates figures | forged, internally consistent line caught; changed stock caught |
| Invalid evidence and unsupported claims escalate safely | unverifiable citation, other machine's manual, part not in evidence, impossible reading |
| 8 handoffs, 1 revision, 7 transitions | section 4 |
| Reviewer cannot approve | verdict vocabulary; no approve name or code; source test |
| No procurement write or approval | no action in any workflow state; runtime folders unchanged; source tests |

## 7. Files (compared with the P4 backup ZIP)

| File | Change |
|---|---|
| `src/capstone/agents/team_roles.py`, `procurement_agent.py`, `safety_reviewer.py` | added |
| `src/capstone/agents/rag_agent.py`, `reviewer_agent.py`, `action_agent.py` | changed (the three scaffold stubs) |
| `tests/unit/test_procurement_agent.py`, `test_safety_reviewer.py`, `team_helpers.py` | added |
| `tests/integration/test_team_roles.py`, `test_team_five_roles.py`, `test_team_roles_over_mcp.py` | added |
| `docs/m6_p4_completion_report.md`, `docs/m6_p4_test_evidence.md` | added |
| `docs/milestone_tracker.md` | M6 status updated |

Nothing else changed; no existing test was edited.

## 8. Regression runs

| | Run 1 | Run 2 |
|---|---|---|
| Result | 4,569 passed, **1 failed**, 3 xfailed, 32 deselected | **4,572 passed, 0 failed, 3 xfailed, 32 deselected** |
| Exit code | 1 | **0** |
| Duration | 58 min 00 s | 42 min 27 s |
| Status | **Interrupted by Modern Standby — environmental; superseded by run 2** | Accepted |

Run 1: `tests/acceptance/test_workflow_cli.py::test_retry_is_opt_in_refused_when_not_eligible_and_recorded_in_the_history`
— `subprocess.TimeoutExpired` after 300 s. The system log shows Modern Standby from 10:44:14 (with a power source
change) to 11:13:41; that test took 1,784 s (45 s in the accepted P3 run) and passed alone in 69 s with no change.

Between the runs one approved change was made: the reviewer rule "any disagreement between draft and fresh lookup
escalates" (section 3.4), in `agents/safety_reviewer.py` and the new P4 tests only. Run 2 therefore has 264 P4 tests
(262 in run 1; two added). All other test IDs are the same; no test of the accepted P3 run is missing.

## 9. Integrity after run 2

| Check | Result |
|---|---|
| M5 manifest | **37/37 identical**; no M5 source file modified |
| M4 frozen configuration | differences `[]` (`answer_question` unchanged) |
| P2 contracts, P3 lookups, server, client, allow-list | unchanged (not among the 3 changed files) |
| `pip check`; lock versus environment; dependency tests | clean; 107 pins equal; 9 passed |
| `runtime/`, `data/`, `evaluation/reports/` | identical to the backup ZIP; `runtime/outputs` empty |
| Leftover processes | none |
| Git | HEAD `7e43b8b`; 0 staged; 262 status entries before these documents (250 + 3 stubs now modified + 9 new), 264 with them |

## 10. Acceptance

| Criterion | Result |
|---|---|
| Second full regression: zero failures, exit code 0 | Yes |
| All P4 tests pass | Yes — 264 |
| All 224 P3 and 470 P2 tests pass | Yes |
| All 607 M5 workflow tests pass | Yes |
| M5 37/37; M4 unchanged; P2/P3 unchanged | Yes |
| Dependency checks | Yes |
| P4 behaviour (section 6) | Yes |

## 11. Known limitations and open points

| # | Point |
|---|---|
| 1 | **Sockets and the MCP client.** On Windows the client cannot start while `socket.connect` is blocked (its event loop needs an internal loopback socket pair). The M5 command line blocks sockets; the M6 command line (P7) must allow loopback or block differently. Found by a test; the real-MCP role tests run without that block |
| 2 | **Frequent escalation by design.** Safety terms in the *cited evidence* escalate, and many manual sections contain them. In the seeded data every conveyor part below its reorder point already has an order, so those runs escalate as possible duplicates |
| 3 | **A revision of the recommendation cannot change it.** The roles are deterministic and Manual RAG is not re-run, so a grounding objection is repeated on attempt 2 and escalates (exactly 8 handoffs). This is the design's worst case |
| 4 | **Reviewer strictness differs from design §8.2** for draft/lookup disagreements (escalate instead of one revision) by owner decision; the design text was not edited |
| 5 | The reviewer needs the two read-only lookups as a dependency; it calls them outside the handoff count (a lookup is not a handoff) |
| 6 | Part numbers are found only in their standard written form; a part described in words names no part |
| 7 | More than 48 named parts: only the first 48 are assessed and the draft carries a blocking note |
| 8 | Earlier M6 purchases reach Procurement as an input list; the reviewer does not re-check them (the store does not exist until P5) |
| 9 | Carried over: client checks reply shape, not truth (mitigated here by the reviewer's own lookups); no retry (M7); correlation ID undecided (before P6); Windows only |
| 10 | A full run can be spoiled by standby; the keep-awake request does not stop lid, power-button or unplug standby |

Still open for submission: M3 live-memory retest (paid, needs approval) and human confirmation of the M4 golden
reviewer scores.
