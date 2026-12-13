# PlantGuard M6 — P5 test evidence (procurement store)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Offline, Windows 11, Python 3.13.14, project `.venv`. No paid call, no network, no write outside
pytest temporary folders. Raw output: `<team-archive>\m6_install\p5_store\`.

## 1. Runs

| Run | Started → finished (UTC) | Result | Exit code |
|---|---|---|---|
| New P5 tests alone (3 files) | — | **190 passed** in 137 s | 0 |
| Full regression (keep-awake runner, one run) | 2026-11-25 11:45:12 → 12:24:04 | **4,762 passed, 0 failed, 3 xfailed, 32 deselected**, 2 warnings, 38 min 44 s | **0** |
| `pip check` | — | No broken requirements found | 0 |

4,762 = 4,572 (accepted P4 result) + 190. M5 workflow tests in the run: 607 passed. The 32 deselected tests are the
`live` tests; the 3 xfailed are the long-standing expected failures; the 2 warnings are the known Pydantic warnings
from LiteLLM types. Files: `pytest_p5_new_tests_*`, `pytest_full_suite_*`, `post_p5_checks.json`.

## 2. New tests by file

| File | Tests | Kind |
|---|---|---|
| `tests/unit/test_procurement_store.py` | 173 | store, triggers, timestamps, policy, re-check, duplicates, recovery, source boundaries |
| `tests/integration/test_procurement_store_concurrency.py` | 10 | real processes: races and killed processes |
| `tests/integration/test_procurement_store_m5.py` | 7 | the unmodified M5 store beside the M6 tables |

## 3. What is shown, by requirement

| Requirement | Evidence |
|---|---|
| Exact draft-hash confirmation | The approver is shown the complete draft and the recomputed hash; a confirmation records run, record, both hashes and approver; a wrong, empty or changed hash and another record or recommendation are refused with nothing written (application and trigger) |
| Confirmation / decision approver mismatch | Application: `approver_mismatch`. Trigger: refused as the confirmer and as the decider. A second approver cannot confirm |
| Names alone prove nothing | A decision by the same name without a confirmation creates nothing |
| All five bindings | Six trigger cases with the application bypassed (other approver, run, record, recommendation, draft hash, re-check), each with an accepted control row; application cases for a decision bound to another record or recommendation, or without the M5 approved action |
| Missing, changed, stale approval | No decision; rejected run; approval of another run; a changed draft cannot be stored, confirmed or pass the trigger; a confirmation dated after the decision |
| Confirmation after a decision | Refused by the store and by the trigger, for approve and reject; an M5-only approval ends `approved_but_not_created` |
| Fabricated re-check | No public method takes a result, flag or time (every public signature inspected); a hand-written re-check row is refused without an approval, when dated before it, for another draft, run or record, with a longer validity, or with an inconsistent outcome |
| Every draft part checked | The recorded lookups are exactly one inventory lookup per line and in-stock part and one order lookup per line; the evidence list equals the parts of the draft |
| Inventory and ERP lookup failures | 19 cases: failure envelope, no reply, exception, garbage, ambiguous, part gone, price, stock, supplier, lead time, other class, order lookup failure, an order now existing, in-stock part changed — all `recheck_not_verified`, no record, M5 rows identical |
| Re-check after approval | Sequence test (`confirmed < decided < checked <= created <= valid_until`); a clock earlier than the decision gives `recheck_before_approval` |
| 300-second boundary | 0, 299 and 300 s accepted; 301 s and one day refused (`recheck_stale`), then a fresh re-check succeeds; the trigger alone accepts `valid_until` and refuses one second later |
| Permanent duplicate protection | The same part in another approved run 1 day, 31 days and 10 years later is refused each time, and still refused 10 years after that; the index DDL has no time condition; with the in-transaction check removed the unique index refuses and nothing is half-written |
| Concurrent attempts | 8 processes on one run → one record; two runs racing for one part → one record, the loser `duplicate_part` with refusal events only; two approvers confirming at once → one confirmation; approve racing reject → one decision |
| Repeated approval and recovery | Repeated creation returns the existing record without a new re-check, rows byte-identical; recovery by a new store object; a confirmation without a decision is completed only by the same approver |
| Crash before, during, after persistence | Real processes killed before the purchase transaction, inside it and after the commit: afterwards exactly one record and one creation event |
| Trigger-level rejection | Every binding; kind and level versus total (11 contradictory rows); malformed timestamps; the freshness window; append-only on all seven tables |
| `approved_but_not_created` | Typed result with reason and fixed explanation; one refusal event per attempt; M5 decision and approved action byte-identical before and after; reported by `reconcile()` |
| Policy | Totals 199,999 · 200,000 · 200,001 · 1,000,000 · 1,000,001 with the expected kind and level, each refused without a human approval; two lines crossing the threshold give one requisition |
| Timestamps | One canonical form; 13 other forms refused by the validator, 7 by the CHECK; string order equals time order across day, month and year boundaries; every stored time canonical |
| Events and mirror | Codes, hashes, identifiers and times only (no name, part, price or text); the mirror is generated from the database, a forged line creates nothing, a mirror failure does not lose the record |
| M5 compatibility | M5 objects and `user_version` identical before and after; the M5 schema text matches its pinned hash; every M5 operation behaves the same on a file with M6 rows; M6 changes no M5 row, mirror or queue line; the 37 frozen files equal the manifest |
| Boundaries | No SQL writing an M5 table, no UPDATE or DELETE, no network, subprocess or MCP import; the MCP modules do not import the store; the allow-list is still the two lookups; the `runtime/outputs` folder of the project is untouched |

## 4. Integrity after the run

M5 manifest 37/37; M4 freeze no differences; P2, P3 and P4 files unchanged; `pip check` clean; lock equals the
environment; `runtime/outputs` holds only `.gitkeep`; Git HEAD `7e43b8b`, 0 staged, 270 status entries; all seven
backup ZIPs pass CRC with their recorded hashes. Details: `post_p5_checks.json`.
