# PlantGuard M6 — P7 test evidence (command line, demonstration, acceptance)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Offline, Windows 11, Python 3.13.14, project `.venv`. No paid call, no network. Raw output:
`<team-archive>\m6_install\p7_acceptance\`.

## 1. Runs

| Run | Started → finished (UTC) | Result | Exit code |
|---|---|---|---|
| P7 acceptance tests alone | — | 15 passed in 7 min 08 s | 0 |
| Demonstration, twice | — | PASSED, 16 commands; transcripts byte-identical | 0 |
| Full regression, run 1 | 14:07:47 → 14:46:15 | 4,834 passed, **6 errors**, 3 xfailed, 32 deselected | **1** |
| New test on the old runner / on the corrected runner | — | 1 failed (`confirmation_after_decision`) / 47 passed (whole file) | — |
| P7 acceptance + P6 team tests after the correction | — | **79 passed** in 6 min 39 s | 0 |
| Full regression, run 2 | 14:54:23 → 15:22:46 | **4,841 passed, 0 failed, 3 xfailed, 32 deselected**, 28 min 18 s | **0** |
| `pip check` | — | No broken requirements found | 0 |

4,841 = 4,825 (accepted P6 result) + 15 + 1. M5 workflow tests in run 2: 607 passed.

Files: run 1 `run1_first_failure__pytest_full_suite_*` (unchanged copy); focused re-run
`pytest_p7_and_p6_after_fix_*`; run 2 `pytest_full_suite_*`; checks `post_p7_checks.json`.

### Run 1 errors

All six are the tests that use the module fixture running the demonstration once. The demonstration stopped at its
seventh command: the approval with the correct draft hash was recorded by M5, and the purchase was refused with
`approved_but_not_created` / `confirmation_after_decision`. Classification: **code-related, confirmed** (completion
report §4). The other nine tests of the file passed in run 1.

Not evidence: an attempt to reproduce the failure while run 1 was still going wrapped the demonstration in a
100-second timeout, which killed a child process and produced an unrelated "no JSON" message. It is discarded.

## 2. Acceptance tests and the official requirements

| Requirement | Shown by |
|---|---|
| R1, R11 required files; the command line only calls the library | file and source checks |
| R2, R5 five roles, bounded handoffs | demonstration: handoff order, sequence numbers, 4–8 handoffs, at most one revision |
| R3, R7 MCP runs the same business logic | the same scenario started with `--lookups mcp` and `--lookups local`: identical run, request and draft hash |
| R4 reviewer can escalate, never approves | demonstration part 4: escalation handoff to a human with reason codes; every decision is a human's |
| R6, R10 inventory/ERP mocks over MCP, demonstrated | the demonstration runs through the MCP server; the allow-list is the two read-only lookups |
| R8 approval enforcement | never auto-logged with parts to buy; approval without or with a wrong draft hash refused; eight refusal cases write nothing and exit with code 3 |
| R8 no duplicate procurement | one record after repeated approval and resume; the same parts are not drafted in a later run |
| R9 offline tests | everything offline with stand-in models; production runtime folders and mock tables byte-identical at module end |

Also: status output shows the complete draft and never pre-fills the hashes; the stored record has its confirmation,
verified re-check, three events and mirror line; only loopback connections are allowed.

## 3. Limitation of one test

`test_an_approval_through_the_m5_command_line_releases_no_purchase_record` starts the same record through the M5
command line and approves there **only if** the M5 run is waiting. For this criticality-C scenario M5 alone may
route to auto-log, in which case the approval branch is skipped and the test only shows that no purchase record
exists. **This test does not independently prove the M5-approval path.** That path is proven unconditionally by the
P6 test `test_a_run_approved_through_m5_alone_completes_without_a_purchase_record` (criticality-A asset, in process).

## 4. Not measured

No live model call was made, so there is no latency or cost figure for live providers. Test durations above are wall
times on one development laptop. No run was made on another operating system.
