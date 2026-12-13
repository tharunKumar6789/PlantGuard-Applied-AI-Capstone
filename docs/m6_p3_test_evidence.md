# PlantGuard M6 — P3 test evidence (ERP lookup, MCP server and client)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Offline, Windows 11, Python 3.13.14, project `.venv`, MCP SDK 1.30.0. No model call, no network,
no write outside pytest temporary folders. Raw output: `<team-archive>\m6_install\p3_mcp\`.

## 1. Runs

| Run | Result | Exit code |
|---|---|---|
| New P3 tests alone (4 files) | **224 passed** in 75 s | 0 |
| Full regression, run 1 (2026-11-24T12:00:48Z → 2026-11-25T04:02:13Z) | 4,307 passed, 1 failed, 3 xfailed, 32 deselected, 16 h 01 min — **INTERRUPTED BY SYSTEM SLEEP; superseded by run 2** | 1 |
| Full regression, run 2 (2026-11-25T04:03:09Z → 04:31:31Z) | **4,308 passed, 0 failed, 3 xfailed, 32 deselected**, 2 warnings, 28 min 17 s | **0** |
| Dependency declaration tests | 9 passed | 0 |
| `pip check` | No broken requirements found | 0 |

4,308 = 4,084 (accepted P2 result) + 224. The 32 deselected tests are the `live` tests (paid calls). The 3 xfailed
tests are the long-standing expected failures; no other test was skipped. Both full runs collected the same 4,311
test IDs. The 2 warnings are the known Pydantic warnings from LiteLLM types.

Files of run 1 are kept with the prefix `run1_interrupted_by_sleep__`; files of run 2 are `pytest_full_suite_*`.

### Run 1 failure

| Item | Value |
|---|---|
| Test | `tests/integration/test_workflow_recovery.py::test_concurrent_approval_and_rejection_of_the_same_run_produce_exactly_one_decision` (M5) |
| Error | `subprocess.TimeoutExpired`: a `workflow_process_driver.py … resume` child "timed out after 240 seconds" |
| Recorded duration of that test | 55,778 s |
| Windows System log | Kernel-Power 42 "The system is entering sleep" 2026-11-24 19:30:53; Kernel-Power 107 resumed; Power-Troubleshooter 1 "returned from a low power state" 2026-11-25 09:25:30 |
| Cause | Environmental interruption (laptop sleep while the child process was running) |
| Same test in run 2 | Passed, with no file changed in between |

## 2. Counts from run 2's JUnit file

| Group | Passed | Failed |
|---|---|---|
| `tests/unit/test_erp_lookups.py` | 49 | 0 |
| `tests/unit/test_mcp_server.py` | 38 | 0 |
| `tests/unit/test_mcp_client.py` | 57 | 0 |
| `tests/integration/test_mcp_erp.py` | 80 | 0 |
| **P3 total** | **224** | 0 |
| M5 workflow tests (14 files) | **607** | 0 |
| Everything else | 3,477 | 0 (3 xfailed) |

## 3. Coverage

### `test_erp_lookups.py` — the new lookup and the tool table (49)

| Area | Tests |
|---|---|
| Matching rule | Open orders only without a window; window adds recent orders of any status up to and including the reference date; boundaries 1, 9, 10, 29, 31, 365 days; exactly 30 days in, 31 out; anchored on the reference date, not the clock; other parts never returned; unknown part = empty success; rows unchanged; 51 matches → 50 returned, truncated |
| Seeded table | Every part's open orders equal the table; 47 open = 47 within 30 days; loader returns the 117 rows |
| Data errors | 12 unusable tables (missing, empty, not a list, missing field, unknown `asset_tag` field, bad status/type/date, contradictory total or dates, duplicate ID) → `MockDataError` and `DATA_UNAVAILABLE`, no path in the message; a bad row for another part still fails; invalid JSON and non-UTF-8; table re-read every call |
| Arguments | 9 invalid argument sets refused before the table is read, with the field named; JSON-text arguments |
| Reuse | Table = allow-list; spare-parts entry, function and schema are the M2 objects; M2 `TOOLS` unchanged; unknown and write tool names refused; results equal the direct M2 call; supplier terms come through `find_spare_parts`; missing and duplicated inventory records never silently resolved |
| Read-only | Folder byte-identical after calls; no review-store file; source has no write call and names only the `purchase_orders` table |

### `test_mcp_server.py` — the adapter over in-memory MCP streams (38)

Tool definitions equal the existing schemas and are marked read-only; discovery lists exactly two tools; no resources,
prompts or logging capability; the server refuses four other registries (all five M2 tools, one tool, three tools,
reordered); 11 calls return exactly `registry.execute`'s envelope and error flag; 10 unknown or write-like tool names
(`request_human_review`, `create_purchase_order`, `run_sql`, `read_file`, …) get the registry's failure and write
nothing; data failure is structured and carries no path, traceback or row value; replies carry no environment value;
5 usage errors exit 2 and an unseeded folder exits 3, both with empty standard output; source test: one `.execute`
call, no table access, validation or lookup.

### `test_mcp_client.py` — the client without a process (57)

Fixed server command; child environment limited to the SDK's harmless variables (planted secrets absent); unusable
settings refused; a call without a session is `DATA_UNAVAILABLE`, starts nothing and is never read as "in stock" or
"nothing on order"; 14 names outside the allow-list refused with the registry's own failure; non-JSON arguments
refused; the exact approved tool list accepted and 9 other lists refused (empty, missing, extra, renamed, duplicate,
changed description, changed schema, swapped schema, extra argument); a valid reply becomes the typed envelope; 19
invalid replies (not JSON, wrong shape, invalid or contradictory row, extra `asset_tag`, wrong counts, other tool's
envelope, contradictory error flag, unknown error code, no / two / non-text content blocks, SDK error text) →
`INTERNAL_ERROR`, never a success; failure messages do not echo the reply; source test: contracts only.

### `test_mcp_erp.py` — two real processes over stdio (80)

| Area | Tests |
|---|---|
| Start, discovery, shutdown | Real server started and verified; start idempotent; close ends the session and the child process; calls after close fail; context manager; server run by hand writes nothing but protocol messages, exits 0 when its input closes, 2 on usage error, 3 for an unseeded folder; garbage input does not produce data |
| Parity | 40 argument sets (18 spare-parts, 22 purchase-order): typed equality and equal JSON; the set covers found, empty, `NOT_FOUND` and `INVALID_ARGUMENT` for the tools; all 97 seeded parts with orders (47 orders); typed methods = generic call; identical P2 findings |
| Data failures | 7 broken-table cases: identical `DATA_UNAVAILABLE` through both paths, no path in the reply, the other tool keeps working, the session stays up, folder unchanged; a table that breaks while the server runs fails the next call |
| Allow-list | 4 names never reach the server; servers with an extra tool, a missing tool or a changed schema are refused and their process ends |
| Unavailable, lost, slow, wrong | Interpreter missing; exits at once; not an MCP server; usage error; missing runtime folder; handshake never completes (stopped within the timeout); unanswered call → one timeout, **exactly one call reached the server, no retry**, client unavailable; server dies during a call; real server killed between calls; malformed, wrong-tool and protocol-error replies → `INTERNAL_ERROR` with no leaked text |
| Read-only, secrets, network | No file written anywhere under the temporary folder after all 40 calls plus a `request_human_review` attempt; planted secret variables absent from the child's environment; audit hook in a real server process recorded no non-loopback network event |

## 4. Integrity after run 2

| Check | Result |
|---|---|
| M5 frozen-source manifest | 37/37 identical (`2c23bc9d343f5cc9…` unchanged) |
| M4 frozen configuration | differences `[]` |
| Project versus the P3 backup ZIP (616 files) | 7 added, 2 changed (`mcp/server.py`, `mcp/client.py`), 0 removed |
| Runtime and database artifacts | None |
| `pip freeze` / lock | 108 lines unchanged; lock = environment (107 pins) |
| Earlier evidence and backups | Present and unchanged |
| Leftover server or test processes | 0 |
| Git | HEAD `7e43b8b`, 0 staged |

## 5. Defects found while testing

No defect was found in the P3 implementation by its tests. Two first-run failures were a mistake in one new test's
helper call (corrected in the test; the client was not changed).

## 6. Not tested

Linux; live providers; roles, purchase store, graph and command line (later phases); mutation testing of the new
tests; behaviour under load or with several clients (one server serves one client by design).
