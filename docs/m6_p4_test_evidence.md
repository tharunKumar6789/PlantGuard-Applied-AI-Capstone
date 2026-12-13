# PlantGuard M6 — P4 test evidence (five specialist roles)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Offline, Windows 11, Python 3.13.14, project `.venv`. No paid call, no network, no write outside
pytest temporary folders. Raw output: `<team-archive>\m6_install\p4_roles\`.

## 1. Runs

Command for both full runs (started by the keep-awake runner, project folder as working directory):
`python -m pytest -q --junitxml=<evidence folder>\pytest_full_suite_junit.xml`

| Run | Started → finished (UTC) | Result | Exit code |
|---|---|---|---|
| New P4 tests alone (5 files) | — | **264 passed** in 36 s | 0 |
| Full regression, run 1 | 2026-11-25 05:10:05 → 06:08:10 | 4,569 passed, 1 failed, 3 xfailed, 32 deselected, 58 min 00 s — **INTERRUPTED BY MODERN STANDBY; superseded by run 2** | 1 |
| Failed test of run 1, alone | — | 1 passed in 69 s | 0 |
| Full regression, run 2 | 2026-11-25 06:37:08 → 07:19:41 | **4,572 passed, 0 failed, 3 xfailed, 32 deselected**, 2 warnings, 42 min 27 s | **0** |
| Dependency declaration tests | — | 9 passed | 0 |
| `pip check` | — | No broken requirements found | 0 |

4,572 = 4,308 (accepted P3 result) + 264. The 32 deselected tests are the `live` tests (paid calls); the 3 xfailed are
the long-standing expected failures; no other test was skipped; every test ID of the accepted P3 run is present.
The 2 warnings are the known Pydantic warnings from LiteLLM types.

Files: run 1 `run1_interrupted_by_standby__*`; run 2 `pytest_full_suite_*`; the single test
`diagnosis_failed_test_alone_stdout.txt`; P4 tests before the reviewer rule `before_reviewer_rule__*`.

### Run 1 failure

| Item | Value |
|---|---|
| Test | `tests/acceptance/test_workflow_cli.py::test_retry_is_opt_in_refused_when_not_eligible_and_recorded_in_the_history` (M5) |
| Error | `subprocess.TimeoutExpired`: `scripts/workflow.py … start --offline-scenario … --retry-failed` "timed out after 300 seconds" |
| Duration of that test | 1,784 s (45 s in the accepted P3 run) |
| Windows System log | Kernel-Power 506 "entering Modern Standby" 10:44:14, 105 "Power source change" 10:44:18, final 507 "exiting Modern Standby" 11:13:41 |
| Cause | Environmental interruption |
| Same test alone and in run 2 | Passed |

Run 2 took longer than usual (42 min against 28): the system log has two brief standby transitions in that window;
no test timed out.

Difference between the two runs' test sets: run 2 has two more P4 tests and 12 renamed ones, all in
`test_safety_reviewer.py` and `test_team_five_roles.py`, from the approved reviewer rule (disagreement with the fresh
lookup escalates). Nothing else differs.

## 2. Counts from run 2's JUnit file

| Group | Passed | Failed |
|---|---|---|
| `tests/integration/test_team_roles.py` | 45 | 0 |
| `tests/unit/test_procurement_agent.py` | 75 | 0 |
| `tests/unit/test_safety_reviewer.py` | 76 | 0 |
| `tests/integration/test_team_five_roles.py` | 58 | 0 |
| `tests/integration/test_team_roles_over_mcp.py` | 10 | 0 |
| **P4 total** | **264** | 0 |
| P3 (4 files) | 224 | 0 |
| P2 (2 files) | 470 | 0 |
| M5 workflow tests (14 files) | **607** | 0 |

## 3. Coverage

### Log Intake, Manual RAG, Maintenance Recommendation — `test_team_roles.py` (45)

Real M1–M5 components with the M5 test fakes (fake intake completion, FakeEmbedder on a temporary index, fake answer
models); sockets blocked; the module asserts that the memory database, real index, mock tables and output folder are
unchanged.

| Area | Tests |
|---|---|
| Log Intake | Result equals M5 `intake_node` + `context_node`; 4 records M1 rejects → failed intake, no model call; impossible readings → quality flags; unknown asset reported; failing intake model → failed intake, no secret in the state; typed request only; deterministic |
| Manual RAG | Real M4 pipeline: cited text equals the corpus chunk; state equals M5 `recommend_node`; **exactly one M4 call**; abstained → empty pack; clarify cases → no call, evidence `None`; pipeline failure → no recommendation; 3 unverifiable citations (no such chunk, other document, no such document) → unresolved, answer not edited; resolved and unresolved kept apart; unknown class, oversize text, duplicates; all 135 real chunks resolve |
| Maintenance Recommendation | **Equivalence with the M5 node chain on all 5 M5 fixtures and 11 decision-table cases** (invalid record, unknown asset, C answered, C abstained, refused, safety document, safety term, quality flag, pipeline failure, sanitised input, other machine); all four routes reached; never calls M4 (real pipeline with a model that fails if called; retriever, reranker and model that fail if touched); Manual RAG not run → `recommendation_failed`, human approval; deterministic; no action; evidence must belong to the recommendation |

### Procurement — `test_procurement_agent.py` (75)

| Area | Tests |
|---|---|
| Normal draft | Line fields copied from the lookup; **part verified before any order lookup**; order lookup with `part_number` and `raised_within_days=30` only; nothing to buy → empty draft, no lookup; parts only from the answer and cited evidence; strict part-number pattern; abstained/refused name no part |
| Quantity | 10 boundary cases incl. at the reorder point, zero stock, MOQ above the shortfall; stock above the reorder point → no line; 3,200-point grid; unusable inputs → none |
| Thresholds | ₹199,999 / 200,000 → purchase order; 200,001 / 1,000,000 → requisition, Maintenance Manager; 1,000,001 → Plant Head; two lines make one total (no splitting) |
| Cannot evaluate | **21 unusable stock replies** (unknown part, failures, no response, exception, not an envelope, other tool's envelope, two records, another part, zero or negative or missing price, negative / missing / fractional stock, missing reorder point, MOQ 0, missing supplier, unknown tier, contradictory flag, unknown class) → note, no line, **no order lookup**; other class → dropped with a note; **9 unusable order replies** → never "nothing on order"; unread excerpt noted; one bad part does not affect others; too many parts noted |
| Possible duplicate | 5 order states incl. received and cancelled within 30 days → no line, rows shown; earlier M6 purchase; in-stock part not checked |
| Determinism, binding, no write | Same request → same draft and hash; bound to run, record, recommendation, attempt; typed request only; only the two lookups are ever called; source has no write, store, approval or network code |

### Safety Reviewer — `test_safety_reviewer.py` (76)

| Area | Tests |
|---|---|
| Pass | Correct draft; after a revision; nothing to buy; total above the threshold; dropped line |
| Vocabulary | Exactly pass / revise / escalate; no approve name or reason code; request, draft and state unchanged |
| Grounding | Unverified citation; missing evidence; citation mark not listed; other machine's manual; general procedure accepted; same objections on attempt 2 → escalate |
| Always escalate | Quality flag; 5 safety wordings in the answer; safety wording only in the evidence; cited safety procedure; safety category; look-alike words do not escalate |
| Draft not believed | Missing or stale draft; **10 forged line fields → escalate, not regenerated**; an internally consistent line with false stock figures caught; stock changed since the draft; **9 unverifiable parts** → never passed; 6 unverifiable order lookups; existing order the draft omits; blocking notes; false in-stock claim; part not in the evidence; named part left out; only the two lookups called |
| Own quantity rule | Reviewer module does not import the Procurement role; both rules agree on a 7,854-point grid |
| Bounds | One revision then escalate; revise never returned once used; a figure disagreement is never a revision on either attempt; Procurement revision allowed at 4–5 handoffs, refused at 6–8; recommendation revision allowed at 4 only; pass and escalate still possible at 8; earlier role first; escalation outranks revision |
| Inputs | Deterministic; typed request and dependencies required; uses the M5 safety vocabulary, no list of its own; no write, store or decision code |

### Five roles together — `test_team_five_roles.py` (58)

| Area | Tests |
|---|---|
| Real tables | In-stock parts → pass in 4 handoffs, nothing done; parts below reorder point → lines equal to the inventory and supplier tables; existing order → no line, escalation, 5 handoffs; other machine's manual → revise once, then escalate in **exactly 8 handoffs**; unverifiable citation never reaches a pass; impossible reading escalates; clarify and refuse skip Procurement and review |
| Revision | Incomplete draft sent back once, corrected draft passes (6 handoffs, pass bound to the new hash); second objection escalates, no third review can be recorded; unpassed draft kept as it is; **draft that disagrees with the inventory escalates at once, Procurement not asked again, draft not corrected** |
| Handoffs | Fields derived, input unchanged; **all 29 transitions outside the 7 refused**; unknown roles; out of order; revision needs a reason and a revise verdict; eighth handoff is the last; exhaustive walk: no chain exceeds 8 or has two revisions, every chain ends |
| Unavailable lookups | MCP client not started → no line, four notes, escalation; reviewer whose own lookup fails does not pass a correct draft |
| Boundaries | No role imports another role, the action store, graph, approvals, checkpoints, MCP modules or SQLite; exactly five roles; M1–M5, P2, P3 objects reused, not redefined |

### Roles over the real MCP server — `test_team_roles_over_mcp.py` (10)

One real server process; temporary tables. Draft and verdict identical in process and over MCP for 6 part sets
(needed and in stock, in stock only, duplicate, other class, unknown part, none); lines carry the table values and
pass the independent review; an existing order shows the 13-field rows and escalates; only the two read-only tools
were used; the folder is byte-identical afterwards.

## 4. Integrity after run 2

| Check | Result |
|---|---|
| M5 frozen-source manifest | 37/37 identical (`2c23bc9d343f5cc9…` unchanged) |
| M4 frozen configuration | differences `[]` |
| Project versus the P4 backup ZIP (627 files) | 9 added, 3 changed (the three agent stubs), 0 removed |
| P2 and P3 files | unchanged |
| Runtime, data, evaluation reports | identical; `runtime/outputs` empty |
| `pip freeze` / lock | 108 lines unchanged; lock = environment (107 pins) |
| Leftover processes | 0 |
| Git | HEAD `7e43b8b`, 0 staged |

## 5. Defects and corrections during P4

| Found by | Item | Outcome |
|---|---|---|
| Owner review | Reviewer sent a draft that disagreed with the fresh lookup back once before escalating | Changed to escalate at once (approved decision); 2 tests added, 12 adapted |
| `test_team_five_roles` | The MCP client cannot start when the M5 test fixture blocks `socket.connect` (Windows event loop) | Not a defect of the roles; the real-MCP tests moved to their own module; recorded as a point for P7 |
| First runs of the new tests | Mistakes in the new tests' own set-up (scripted intake reply as text, evidence pack size, helper arguments, a quoted phrase, seeded data without a suitable part) | Tests corrected; no role was weakened |

No existing test was changed.

## 6. Not tested

Linux; live providers; the purchase store, team graph and command line (later phases); mutation testing of the new
tests; the reviewer's handling of earlier M6 purchases (no store yet).
