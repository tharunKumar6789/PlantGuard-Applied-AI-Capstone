# PlantGuard M6 — P2 test evidence (typed contracts)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-24. All runs offline, on Windows 11, Python 3.13.14, project `.venv`. No model call, no network, no
database write. Raw output: `<team-archive>\m6_install\p2_contracts\`.

## 1. Commands and results

| Run | Command | Result |
|---|---|---|
| New P2 tests | `python -m pytest tests/unit/test_team_contracts.py tests/unit/test_erp_contracts.py -q` | **470 passed** in 7 s |
| Full regression (one run) | `python -m pytest -q --junitxml=…\pytest_full_suite_junit.xml` | **4,084 passed, 0 failed, 3 xfailed, 32 deselected**, 2 warnings, 29 min 54 s, exit code 0 |
| Dependency consistency | `python -m pytest tests/unit/test_dependency_declaration.py -q` | 9 passed |
| `pip check` | `python -m pip check` | No broken requirements found |

Full run: started 2026-11-24T11:01:49Z, finished 11:31:50Z. 4,084 = 3,614 (accepted P1 result) + 470 new.
The 2 warnings are the same Pydantic `ReadOnly` warnings from LiteLLM types as in every earlier run.
The 32 deselected tests are the `live` tests (paid calls), not run.

## 2. Counts from the full run's JUnit file

| Group | Passed | Failed |
|---|---|---|
| `tests/unit/test_team_contracts.py` | 304 | 0 |
| `tests/unit/test_erp_contracts.py` | 166 | 0 |
| `tests/unit/test_dependency_declaration.py` | 9 | 0 |
| M5 workflow tests (the 14 M5 test files) | **607** | 0 |
| Everything else | 2,998 | 0 (3 xfailed) |

No separate M5 run was made (owner decision: one full run per phase).

## 3. What the new tests cover

### `test_erp_contracts.py` (37 test functions, 166 cases)

| Section | Coverage |
|---|---|
| 1. Contract equals the seeded tables | Field list equals the 13 table fields, no asset field; all 117 orders and all 12 suppliers validate and serialise back unchanged; value sets, null counts (52 without `received_on`), 47 open orders; every order's part is in `inventory`, every supplier is known |
| 2. Purchase-order row rules | Each of the 13 fields required (nullable ones too); unknown fields; 37 invalid types, formats and values; boundaries (quantity 1, zero cost, same-day delivery); 11 contradictory rows; open/closed by status; frozen |
| 3. Lookup arguments and result | Only `part_number` and optional `raised_within_days`; boundaries 1, 30, 365 accepted; 0, 366, negative, text, float, boolean, unknown and missing arguments refused; tool schema; inventory contract is the M2 object; result counts, order, duplicates, mixed parts |
| 4. Response envelopes | JSON round trip; success and failure; 15 malformed or foreign responses refused; cross-tool responses refused; error text carries no row values |
| 5. Inventory findings | Verified record unchanged; 15 missing / ambiguous / mismatched cases each give the expected issue; 16 contradictory or incomplete records never verify; a missing field is not defaulted |
| 6. Purchase-order findings | Empty successful lookup is complete; rows unchanged; 11 failed, unreadable, truncated or foreign responses are incomplete and carry no orders; input not modified |
| 7. Source check | Imports are exactly the schema modules; no file, process, network, repository or registry use |

### `test_team_contracts.py` (87 test functions, 304 cases)

| Section | Coverage |
|---|---|
| 1. Vocabulary, bounds, thresholds | Enum values; no "approve" anywhere; bounds 1 and 8; the 7 transitions, read-only; totals 1, 199,999, 200,000, 200,001, 999,999, 1,000,000, 1,000,001; non-positive, fractional, text, null and boolean totals refused; purchase key |
| 2. Handoff record | 7 permitted transitions valid; all 29 other role pairs refused for every purpose; wrong purpose refused; field rules; required fields; reason-code and attempt rules |
| 3. Chains and bounds | Worst case = exactly 8 handoffs; **ninth handoff impossible; second revision impossible**; gaps, wrong start, broken chain, wrong attempts, anything after `human`; counters must agree; exhaustive walk of the transition table stays within the bounds |
| 4. Evidence | Item and pack rules; must cover exactly the cited chunks; unresolved citation listed, not dropped |
| 5. Line, in-stock part, note | Boundaries (`on_hand` = reorder point, zero stock, unit cost 1); each field required; 28 invalid, missing or unknown values; existing orders validated as ERP rows |
| 6. Draft and hash | Empty draft; one total; kind and authorisation at every policy boundary, each wrong value refused; a total cannot be split across lines; part rules; identity rules; hash = SHA-256 of canonical JSON, independent of key order, changes with each of 14 field mutations |
| 7. Verdict | Three verdicts only; `approve`, `approved`, `reject` refused; 15 rule violations |
| 8. Role requests and results | Each role's valid message; wrong stage, other run, mismatched hash, evidence, draft, attempt or counters refused; failed intake and abstained answer are valid results; frozen; unknown fields |
| 9. State at every stage | 13 stages (initial → purchased, revised-and-escalated, clarified, refused) valid; JSON, model and LangGraph serializer round trips; embedded state valid on its own |
| 10. Version, shape, embedded M5 | Version checked first; unknown fields; IDs agree; 7 invalid M5 states refused with the M5 message; M5 state cannot be extended |
| 11. Overlay and auto-log interception | Overlay shape accepted by the unmodified M5 validator; only `auto_log` → `human_approval`; rule/reason-code agreement; no auto-log with purchase lines or without a pass; draft stored before the review request |
| 12. Reviews | Order and count; open review after `revise`; final review bound to hashes; a draft with a blocking note cannot be passed |
| 13. Clarify / refuse | No draft, review or later handoff |
| 14. Stored draft and purchase record | Needs approval, a passed stored draft and matching hashes, key, kind, total; refused for a rejected run, an escalated draft, another draft; requisition above the threshold |
| 15–16. Status, errors, output | Status agreement with the M5 state; error shape; frozen models; input not modified; run output for each outcome |
| 17. Source check | Imports only schema modules; only public M5 names; no I/O |

## 4. Integrity after the run

| Check | Result |
|---|---|
| M5 frozen-source manifest | 37/37 identical; manifest file hash unchanged (`2c23bc9d343f5cc9…`) |
| M4 frozen configuration | differences `[]` |
| Project files versus the P2 baseline ZIP (607 files compared, including `data/`, `runtime/`, `evaluation/reports/`) | 4 added (the two modules, the two test files), 0 changed, 0 removed |
| Runtime and database artifacts | None created; `runtime/outputs` empty |
| `pip freeze` | 108 lines, identical to the post-installation snapshot |
| Lock versus environment | Equal line for line (107 pins) |
| Dependency files | Unchanged (`7c5be502a7d06b8a…`, `78b4b8ba1a446ce9…`) |
| Earlier evidence | Older ZIPs, wheelhouse (14), `.venv` backup, historical reports present and unchanged |
| Git | HEAD `7e43b8b`, 0 staged |

## 5. Defects found while testing

| Found by | Defect | Fix |
|---|---|---|
| `test_review_order_and_count` | In `TeamState`, a revision handoff without the `revise` verdict that requested it was accepted when the state had no reviews at all (the check ran after an early return) | The check now runs first (`schemas/team.py`); test added to the suite before the full run |

Seven other first-run failures were mistakes in the new tests' own helpers (argument-name clashes, a substring check
that matched `is_open(`); the tests were corrected, the contracts were not weakened. No existing test was changed.

## 6. Not tested

Linux; live providers; MCP processes, the lookup implementation, roles, stores and graph (later phases); mutation
testing of the new tests.
