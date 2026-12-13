# PlantGuard M6 — P8 test evidence, requirement mapping and test history

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Offline, Windows 11, Python 3.13.14, project `.venv`. No paid call, no network. Raw output:
`<team-archive>\m6_install\p8_closure\` (earlier phases: the sibling folders `p1_declaration` to
`p7_acceptance`).

## 1. P8 runs

| Run | Started → finished (UTC) | Result | Exit code |
|---|---|---|---|
| Documentation validation | — | 29 paths, 5 scenarios, `--help` of both command lines: no problem | 0 |
| Collection of the M6 test files | — | 1,227 tests | 0 |
| Final full regression (keep-awake, one run) | 15:24:30 → 16:08:09 | **4,841 passed, 0 failed, 3 xfailed, 32 deselected**, 43 min 34 s | **0** |
| `pip check` | — | No broken requirements found | 0 |

M5 workflow tests in the run: 607 passed. The 32 deselected tests are the `live` tests (paid calls, not run); the 3
xfailed are long-standing expected failures from earlier milestones. Checks: `post_p8_checks.json`.

## 2. Official requirements (design §1) against what exists

| ID | Requirement | Implementation | Executed evidence |
|---|---|---|---|
| R1 | Files: specialist `agents/`, `mcp/`, graph | `agents/team_roles.py`, `rag_agent.py`, `procurement_agent.py`, `safety_reviewer.py`; `mcp/server.py`, `client.py`; `workflows/team_graph.py` | file checks in the P7 acceptance tests |
| R2 | Team coordinates with bounded handoffs | 8 handoffs, 1 revision, 7 permitted transitions | P2 contract tests; P6: worst case exactly 8, ninth refused, second objection escalates |
| R3, R7 | MCP tools call the same business logic, no duplicated rules | server and in-process path both call `ToolRegistry.execute` | P3 parity tests; P6 and P7: identical team run with `mcp` and `local` lookups on the seeded tables |
| R4 | Reviewer can reject/escalate | verdicts pass / revise / escalate; no approve | P4 reviewer tests; P6 escalation paths; P7 demonstration part 4 |
| R5 | The five agents | five role classes | P4 tests; every P6 trace |
| R6 | Inventory/ERP mocks over MCP | `find_spare_parts`, `get_open_purchase_orders`, read-only, allow-listed both ways | P3 real-process tests; unknown tools refused |
| R8 | Approval enforcement; no duplicate procurement (asset-specific evidence and impossible readings: reviewer checks) | exact-draft confirmation, five bindings in code and trigger, store re-check; one record per run and per part | P5 (190 tests); P6 approval, duplicate, race and crash tests; P7 demonstration parts 2, 3, 5 |
| R9 | `tests/integration/` covers MCP; offline fakes; live explicit | `test_mcp_erp.py`, `test_team_roles_over_mcp.py`, `test_team_graph_over_mcp.py`; stand-in models; `live` marker deselected | in every full run |
| R10 | MCP integration demonstrated | `scripts/demo_team_workflow.py` through the MCP server | transcript in `evaluation/reports/team_workflow_demo/`, byte-identical between runs |
| R11 | Scaffold intents for `mcp/server.py`, `mcp/client.py`, `agents/reviewer_agent.py` | stubs replaced in P3 and P4 | P3 and P4 tests |

No official requirement is left without executed evidence. What the README does not define (number of handoffs,
whether Procurement creates a record, the MCP transport) was settled by recorded owner decisions, not presented as
official.

## 3. Scenario coverage

| Situation | Where shown |
|---|---|
| Minor event, nothing to buy: reviewed, auto-logged | P6; P7 demonstration part 1 |
| Minor event with a part at its reorder point: not auto-logged, approval, one mock record | P6; P7 parts 2–3 |
| Repeated approval and resume: still one | P5, P6, P7 |
| Rejection: none | P5, P6, P7 |
| Reviewer sends a draft back once, then passes | P6 (stand-in Procurement on attempt 1) |
| Total above ₹200,000: requisition | P5 boundaries; P7 (₹274,800) |
| Existing open order: escalated, no line | P4, P6, P7 part 4 |
| MCP or lookup failure: escalated, nothing bought | P4, P6 (stand-in failures; a never-started MCP client) |
| Wrong or missing draft hash refused | P5, P6, P7 |
| Clarify, refuse, no recommendation | P6 |
| Crash at each point of the recovery table; concurrent commands | P5 and P6 real-process tests |

Not shown through the command line: an MCP server dying in the middle of a run, and a reviewer-requested revision
(both are covered by P6 tests with stand-ins, not by a scenario file).

## 4. Test history, including failures

| Phase | Run | Result | Classification |
|---|---|---|---|
| P3 | full regression 1 | 1 failed | environmental: the laptop slept; run 2 passed |
| P4 | full regression 1 | 1 failed | environmental: Modern Standby; run 2 passed |
| P5 | full regression | 4,762 passed | — |
| P6 | focused run 1 | 2 failed | one environmental (Modern Standby, timeout); one **unconfirmed** ("approve racing reject") |
| P6 | focused run 2; full regression | 63 passed; 4,825 passed | — |
| P7 | full regression 1 | 6 errors | **code-related, confirmed**: decision time read before the confirmation was written; corrected (5 lines), regression test added |
| P7 | focused after the fix; full regression 2 | 79 passed; 4,841 passed | — |
| P8 | final full regression | 4,841 passed | — |

Every failed run's output is kept in its evidence folder under a `run1_…` name.

## 5. What was and was not measured

- Measured: test counts, pass/fail, wall time of each run on one development laptop (28–44 minutes for the full
  suite; the spread reflects machine load, not a code change).
- Not measured: latency or cost of live model calls (none was made for M6); behaviour on Linux or macOS; behaviour
  with a network MCP transport (none exists).
