# PlantGuard M6 — P3 completion report (ERP lookup, MCP server and client)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Phase: M6 P3 of the accepted design (`docs/m6_phase0_design.md` revision 3, §7, §16).
Test detail: [m6_p3_test_evidence.md](m6_p3_test_evidence.md).

## 1. Status

**M6 P3: COMPLETED (local).** Every acceptance criterion in section 9 passed on the second full regression run. The
first run was interrupted by Windows sleep and is kept as historical evidence (section 6). Nothing was committed or
pushed. P4 has not been started.

## 2. Pre-flight and backup

| Check | Result |
|---|---|
| Design revision 3, P2 completion report, P2 test evidence, P2 plan read; MCP scaffold, M2 `ToolRegistry`, `run_tool`, `find_spare_parts`, repository inspected | Done |
| Git before P3 | HEAD `7e43b8b`, 239 status entries, 0 staged |
| M5 integrity manifest before P3 | 37/37 identical |
| P2 evidence | 4,084 passed, exit code 0 (recorded) |
| New backup | `<team-archive>\backups\plantguard_pre_m6_p3_backup_20261124T114109Z.zip` — 609 files, 4,510,585 bytes, SHA-256 `dd1f346107ae9cb3…`; CRC test OK; every member's SHA-256 equals its source; `.env` and `.venv` excluded. The P2 ZIP was not reused |

## 3. Architecture

```
caller (a role, later)                                     same typed envelope either way
   |                                                        ToolSuccess[...] | ToolFailure
   |-- LocalErpLookups ------------------------------+
   |                                                 v
   |-- McpErpClient ==stdio==> capstone.mcp.server --> ToolRegistry.execute(name, arguments)
        (child process:                                   |  run_tool: validate arguments, call, validate result
         this interpreter, -I,                            v
         minimal environment,                    find_spare_parts (M2, unchanged)
         no port)                                get_open_purchase_orders (new, read-only)
```

| File | Role | Holds business logic? |
|---|---|---|
| `src/capstone/tools/erp_lookups.py` (new) | `get_open_purchase_orders`; `load_purchase_orders`; `ERP_TOOL_TABLE` (the unchanged M2 entry for `find_spare_parts` + the new lookup); `erp_registry()` (the ordinary M2 `ToolRegistry` over that table); `ErpLookups` interface and `LocalErpLookups` | Yes — the one new lookup |
| `src/capstone/mcp/server.py` (was a 4-line stub) | Stdio server (MCP SDK 1.30.0, low-level `Server`). Lists the registry's tools; passes each call to `ToolRegistry.execute`; returns the envelope as JSON text | No (source test) |
| `src/capstone/mcp/client.py` (was a 4-line stub) | Starts the server, verifies its tools, sends calls, validates replies with the P2 parsers | No (source test; imports contracts only) |

No M2 file was edited: the registry constructor already accepts a tool table. No scaffold stub outside `mcp/` was
touched.

## 4. MCP tools and contracts

| Tool | Arguments (model) | Result (model) | Business function |
|---|---|---|---|
| `find_spare_parts` | `FindSparePartsArgs` (M2, unchanged) | `FindSparePartsResult` — includes supplier ID, tier, lead time, minimum order quantity | `tools/lookups.find_spare_parts` (M2, same object) |
| `get_open_purchase_orders` | `GetOpenPurchaseOrdersArgs`: `part_number`, optional `raised_within_days` (1–365) | `GetOpenPurchaseOrdersResult`: the 13-field rows, unchanged, + `total_matches`, `returned`, `truncated` | `tools/erp_lookups.get_open_purchase_orders` |

**Allow-list:** exactly these two names (`schemas/erp.ERP_MCP_TOOL_NAMES`). No supplier tool, no asset field, no
added field. Both tools are advertised with `readOnlyHint = true`.

**Matching rule of the new lookup (design §7):** a row matches when its part number equals the argument and either its
status is `pending_approval`, `approved` or `in_transit`, or `raised_within_days` is given and the row was raised
within that many days up to and including the reference date. Sorted by `raised_on`, then `po_id`. It reads only
`purchase_orders.json`, on every call; an unknown part gives an empty successful result; an unreadable table or any
row that does not fit the contract gives `DATA_UNAVAILABLE`.

**Errors (the existing M2 envelope, identical locally and over MCP):** `INVALID_ARGUMENT` (bad or unknown arguments,
unknown tool), `NOT_FOUND` (exact part that does not exist), `DATA_UNAVAILABLE` (table missing, broken, duplicated
key), `INTERNAL_ERROR`. Messages carry no path, stack trace or row value.

**Transport:** local stdio only. The client starts `python -I -m capstone.mcp.server --runtime-dir … --reference-date …`.
The server takes its two settings from the command line and reads no settings file and no `.env`.

**Client safety:**

| Situation | Behaviour |
|---|---|
| Caller asks for a tool not on the allow-list | Refused locally with the registry's own failure; never sent |
| Server offers an extra tool, lacks one, or describes one differently | Client stops; every call fails with `DATA_UNAVAILABLE` |
| Server cannot start, exits, never answers the handshake | `start()` returns False; calls fail with `DATA_UNAVAILABLE` |
| Call not answered in time (default 5 s), or connection lost | `DATA_UNAVAILABLE`; the client is unavailable afterwards; **no retry** |
| Reply is not the tool's valid envelope | `INTERNAL_ERROR` |
| Any of the above | Recorded in `client.issues` (kind, tool, run ID); never an exception, never an empty success |

**Correlation:** `run_id` is passed to the client and recorded on its issues and log lines. No state field was added
and `team_schema_version` is unchanged. The run ID is not sent to the server (the tool contracts have no such
argument).

## 5. Verification of the P3 requirements

| Requirement | Evidence (tests named in the evidence document) |
|---|---|
| Server uses local stdio | Real-process tests; server run by hand writes only protocol messages; source test forbids HTTP/SSE apps |
| Allow-list enforced by the client | 14 names refused without contacting the server; 4 real-process cases show no call reached the server |
| Both directions reject unapproved tools | Server: 10 unknown/write tool names over the protocol give the registry failure, nothing written; server refuses to be built over any other registry (4 cases). Client: refuses servers with extra, missing or changed tools (3 real-process + 9 unit cases) |
| All calls go through `ToolRegistry.execute` | Server source has exactly one `.execute` call and no table access, validation or lookup name; 11 protocol calls equal `registry.execute` |
| Same result through both paths | 40 parity cases (typed equality and equal JSON), all 97 seeded parts with orders, 7 data-failure cases |
| Purchase-order lookup uses the approved contract | Table entry's schema `is` `GET_OPEN_PURCHASE_ORDERS`; rows returned unchanged |
| Spare-parts lookup reused | Table entry `is` the M2 entry; function `is` `lookups.find_spare_parts`; M2 `TOOLS` still has its five names |
| No procurement write, approval or supplier communication | Two tools only; `request_human_review` and write-like names refused; no resources or prompts capability |
| No SQL, shell or filesystem tool | Same; `run_sql`, `read_file` refused; injection-like arguments are plain `INVALID_ARGUMENT` |
| No secrets | Child environment limited to the SDK's 12 harmless variables; a planted secret variable is absent in the child; replies carry no environment value |
| Processes terminate safely | Child process gone after `close()`, after a refused server, after start and call timeouts; no leftover process after the suite |
| No artifacts | Temporary runtime folders byte-identical before and after; project `runtime/`, `data/`, `evaluation/reports/` identical to the backup ZIP |
| No network | Audit hook in a real server process recorded no non-loopback network event |

## 6. Regression runs

| | Run 1 (2026-11-24) | Run 2 (2026-11-25) |
|---|---|---|
| Result | 4,307 passed, **1 failed**, 3 xfailed, 32 deselected | **4,308 passed, 0 failed, 3 xfailed, 32 deselected** |
| Exit code | 1 | **0** |
| Duration | 16 h 01 min wall clock | 28 min 17 s |
| Status | **Interrupted by system sleep — superseded by run 2** | Accepted |

Run 1: the failing test was `tests/integration/test_workflow_recovery.py::test_concurrent_approval_and_rejection_of_the_same_run_produce_exactly_one_decision`
(`subprocess.TimeoutExpired` after 240 s). The Windows system log records "entering sleep" at 19:30:53 and "resumed"
/ "returned from a low power state" at 09:25:30; the test's recorded duration is 55,778 s. Classification:
environmental interruption, not a code defect — no M5 file changed (manifest 37/37) and the same test passed in run 2
with identical code. Both runs collected the same 4,311 tests. Nothing was modified between the runs.

Run 2 was started by a small runner that asks Windows not to sleep for the lifetime of the test process
(`SetThreadExecutionState`); no power or security setting was changed.

## 7. Integrity after run 2

| Check | Result |
|---|---|
| M5 manifest | **37/37 identical**; manifest file unchanged |
| M4 frozen configuration | differences `[]` |
| `pip check` | No broken requirements found |
| Lock versus environment | Equal line for line (107 pins); `test_dependency_declaration.py` 9 passed; dependency files unchanged |
| Project versus the P3 backup ZIP | 7 added, 2 changed, 0 removed (before these documents) — section 8 |
| Runtime and database artifacts | None; `runtime/outputs` empty |

## 8. Changes against the P3 backup

| File | Change |
|---|---|
| `src/capstone/tools/erp_lookups.py` | added |
| `src/capstone/mcp/server.py`, `src/capstone/mcp/client.py` | changed (the two scaffold stubs) |
| `tests/unit/test_erp_lookups.py`, `test_mcp_server.py`, `test_mcp_client.py` | added |
| `tests/unit/erp_helpers.py` | added (shared test builders) |
| `tests/integration/test_mcp_erp.py` | added |
| `tests/fixtures/mcp/standin_server.py` | added (misbehaving stand-in servers; test code only) |
| `docs/m6_p3_completion_report.md`, `docs/m6_p3_test_evidence.md` | added |
| `docs/milestone_tracker.md` | M6 status updated |

No other file changed. No existing test was edited.

Git: HEAD `7e43b8b`; 0 staged; no commit, no push. Status entries 239 → 248 (2 stubs now modified, 7 new entries),
250 with the two documents.

## 9. Acceptance

| Criterion | Result |
|---|---|
| Second full regression has zero failures | Yes (exit code 0) |
| All 224 P3 tests pass | Yes |
| All 607 M5 workflow tests pass | Yes |
| M5 integrity 37/37 | Yes |
| M4 configuration unchanged | Yes |
| Dependency checks pass | Yes |
| MCP read-only boundaries verified | Yes (section 5) |
| Documentation and evidence complete | Yes |

Official requirements now shown by executed tests: R3 and R7 (same business logic, no duplicated rules), R6
(inventory/ERP mocks over MCP), R9 for MCP (integration tests, offline). R10 ("MCP integration demonstrated") still
needs the demonstration of P7.

## 10. Known limitations

| # | Limitation |
|---|---|
| 1 | The client checks the **shape** of a reply, not its truth. A server that returned a well-formed but wrong empty result would be believed (documented by a test). The server is local code started from a fixed command |
| 2 | An unknown part number gives an **empty success** from `get_open_purchase_orders` (the lookup reads no other table, by design), while `find_spare_parts` gives `NOT_FOUND`. Procurement verifies the part through `find_spare_parts` first (design §9.5) |
| 3 | Transport failures are returned as `DATA_UNAVAILABLE` / `INTERNAL_ERROR` envelopes; the precise kind (timeout, lost server, invalid reply) is only in `client.issues`. M7 retries will need that list |
| 4 | No retry, no circuit breaker (M7). After a timeout or lost connection a new client must be created |
| 5 | The purchase-order table is re-read and re-validated on every call (117 rows; about 10 ms). Simple and always current; not optimised |
| 6 | "No network" is shown by an audit hook that ignores loopback events: on Windows, asyncio's own event loop uses an internal loopback socket pair. The server opens no listening port of its own |
| 7 | Server start takes about 1.7 s on this laptop; default timeouts 20 s start, 5 s call (M7-D proposal) |
| 8 | Windows only; Linux not tested. Not connected to any role, graph or command line yet (P4–P7) |
| 9 | The project package `capstone.mcp` and the SDK `mcp` share a name; the server is always started with `-m capstone.mcp.server` in isolated mode, never from inside `src/capstone` |
| 10 | A full run can be spoiled by laptop sleep. The keep-awake runner covers idle sleep, not a closed lid |

Still open for submission: M3 live-memory retest (paid, needs approval) and human confirmation of the M4 golden
reviewer scores. Open design points carried from P2: correlation ID (decide before P6), supplier lookup tool (not
added).
