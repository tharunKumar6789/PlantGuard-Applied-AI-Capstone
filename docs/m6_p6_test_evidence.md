# PlantGuard M6 — P6 test evidence (team graph)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Offline, Windows 11, Python 3.13.14, project `.venv`. No paid call, no network. Raw output:
`<team-archive>\m6_install\p6_graph\`.

## 1. Runs

| Run | Started → finished (UTC) | Result | Exit code |
|---|---|---|---|
| Focused P6 tests, run 1 | 12:32 → 12:57 | 61 passed, **2 failed**, 24 min 43 s — **interrupted by Modern Standby** | 1 |
| "Approve racing reject" alone, five times | — | 5 × 1 passed | 0 |
| Focused P6 tests, run 2 (keep-awake) | — | **63 passed** in 6 min 42 s | 0 |
| Full regression (keep-awake, one run) | 13:08:15 → 13:48:15 | **4,825 passed, 0 failed, 3 xfailed, 32 deselected**, 39 min 51 s | **0** |
| `pip check` | — | No broken requirements found | 0 |

4,825 = 4,762 (accepted P5 result) + 63. M5 workflow tests in the run: 607 passed.

### Run 1 failures

Windows log: power source change 12:34:02 UTC; Modern Standby 12:35:27 → 12:56:28 UTC.

| Test | What happened | Classification |
|---|---|---|
| crash inside the purchase transaction | took 1,268 s across the standby; its worker hit the 240 s subprocess timeout | environmental |
| approve racing reject | ran just after wake-up; decision `approve`, no purchase record | **cause not confirmed**; not reproduced in 5 reruns, run 2 or the full regression |

Files: `run1_interrupted_by_standby__pytest_p6_new_tests_*`.

## 2. What is shown

| Requirement | Evidence |
|---|---|
| Complete successful workflow | part to buy on a criticality-C asset: overlay, draft stored, review request, wait; approval with the draft hash → one mock purchase order; node and write order asserted |
| Specialist ordering | traces `log_intake, manual_rag, maintenance_recommendation, procurement, safety_reviewer, apply_overlay, store_draft, …` for every path |
| MCP and in-process equivalence | the same run through the real MCP server and in process on the real seeded tables: identical state, request, draft hash and purchase record (robot welder and conveyor) |
| Eight handoffs; ninth rejected | worst case reaches exactly 8; a ninth handoff and an edited counter are refused by the contract |
| One revision; second escalated | reviewer sends a draft back once and passes the corrected one; a second objection escalates with `revision_limit_reached`; the edge overrules a reviewer that asks again |
| Safety escalation | existing order, failed lookup, missing draft → escalate → human approval; an escalated draft is stored as escalated and never bought |
| Interrupt and resume | waiting run survives separate processes; resume without a decision runs nothing |
| Approval enforcement | no hash, wrong hash, wrong record or recommendation, blank approver → refused, nothing written; a second approver cannot take over a confirmed draft; an M5-only approval gives no purchase record |
| P5 re-check | price changed while waiting, or the MCP server lost after approval → `approved_but_not_created` / `recheck_not_verified`; M5 approval intact |
| Duplicates | a part bought by an earlier run is not drafted again; two runs drafted before either purchase end with one record (`duplicate_part`) |
| Concurrency | six processes approving one run → one decision, one record; approve racing reject → one decision |
| Crash and restart | real processes killed in a role, after the draft row, after the confirmation, after the decision, inside the purchase transaction, after the purchase row: resume ends with exactly one record; recovery writes no M5 row |
| No auto-log before the overlay | no `log_minor_issue` row at any point for a run with a purchase line; the overlay precedes the first write |
| Checkpoint is not proof | copied checkpoints claiming an approval, a purchase or a stored draft the database lacks are refused |
| M5 preserved | M5 and M6 on one record share one review request; 607 M5 tests pass; manifest 37/37 |
| No MCP writes | the server refuses every tool but the two lookups; neither graph module imports MCP or contains SQL writes |

## 3. Integrity after the run

M5 manifest 37/37; M4 freeze no differences; 21 P2–P5 files unchanged; `pip check` clean; `runtime/outputs` holds
only `.gitkeep`; Git HEAD `7e43b8b`, 0 staged. Details: `post_p6_checks.json`.
