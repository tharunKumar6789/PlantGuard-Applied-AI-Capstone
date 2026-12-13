# PlantGuard M7 — test evidence (observability and reliability)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Dates: 2026-11-25 and 2026-11-26. Offline, Windows 11, Python 3.13.14, project `.venv`. No paid call, no network, no
real failure: every failure is injected. Raw output: `<team-archive>\m6_install\m7_phase_a\`,
`m7_phase_b\`, `m7_phase_c\`.

## 1. Runs

| Phase | Run | Started → finished (UTC) | Result | Exit code |
|---|---|---|---|---|
| A | New unit tests (2 files) | 2026-11-25 | **108 passed** | 0 |
| B | Real-process flag tests | 2026-11-25 | 10 passed | 0 |
| B | Focused M7 + P6 + P7, run 1 | 11-25 16:39 → 11-26 04:09 | 233 passed, **2 failed** — **interrupted by standby (lid closed)** | 1 |
| B | The two failed tests, alone | 2026-11-26 | **2 passed** in 50 s | 0 |
| B | Full regression | 11-26 04:10:32 → 04:45:08 | **4,997 passed, 0 failed, 3 xfailed, 32 deselected** | 0 |
| C | Acceptance tests (run after one corrected assertion) | 2026-11-26 | **10 passed** | 0 |
| C | Reliability demonstration, twice | 2026-11-26 | PASSED; transcripts byte-identical | 0 |
| C | Focused M7 + P6 + P7 | 11-26 05:31:41 → 05:39:58 | **245 passed** | 0 |
| C | Final full regression | 11-26 05:39:59 → 06:11:29 | **5,007 passed, 0 failed, 3 xfailed, 32 deselected**, 31 min 25 s | **0** |
| C | M6 demonstration with the new flags absent | 2026-11-26 | transcript byte-identical to the stored one | 0 |
| C | `pip check` | — | No broken requirements found | 0 |

5,007 = 4,841 (M6 baseline) + 166 M7 tests (108 + 38 + 10 + 10). M5 workflow tests in the final run: 607 passed.
The 32 deselected tests are the `live` tests; the 3 xfailed are long-standing expected failures of earlier milestones.

### The interrupted focused run of phase B

The laptop lid was closed while the run was going. Windows log: standby from 16:41 to 18:32 UTC and again until
04:01 UTC. The pytest process survived and finished after wake-up with 233 passed and 2 failed, wall time 11 h 30 min.

| Test (`tests/integration/test_team_graph_recovery.py`) | Duration in run 1 | Failure | Rerun alone |
|---|---|---|---|
| `test_start_approve_and_resume_in_separate_processes_give_one_record` | 6,640 s | subprocess timeout (240 s limit) | passed |
| `test_a_rejection_in_another_process_ends_the_run_with_nothing_bought` | 34,171 s | subprocess timeout | passed |

Classification: **environmental** (the durations span the standby periods). The other 233 results had normal
durations and were kept. Nothing was changed between run 1 and the reruns. Files:
`m7_phase_b\run1_interrupted_by_lid_close__*` (unchanged copy) and `m7_phase_b\rerun_20261126T0410Z_two_interrupted_tests_*`.

### Corrections made to tests while writing them

Not product defects, listed for completeness: a wrong import path in the first draft of `wiring.py` (caught on the
first run, before any test passed); one phase B test expected lookups that the workflow does not make once the ERP
is down; one demonstration check expected zero stored drafts where one is correct; one acceptance assertion
miscounted run IDs.

## 2. New tests

| File | Tests | Phase |
|---|---|---|
| `tests/unit/test_observability.py` | 38 | A |
| `tests/unit/test_reliability_core.py` | 70 | A |
| `tests/integration/test_reliability_wiring.py` | 38 | B |
| `tests/integration/test_reliability_cli.py` | 10 | B |
| `tests/acceptance/test_reliability_demo.py` | 10 | C |

Commands:

```
python -m pytest -q tests/unit/test_observability.py tests/unit/test_reliability_core.py
python -m pytest -q tests/integration/test_reliability_wiring.py tests/integration/test_reliability_cli.py
python -m pytest -q tests/acceptance/test_reliability_demo.py
python scripts/demo_reliability.py
python -m pytest -q          # everything
```

## 3. Official requirements against evidence

Requirements as audited in `docs/m6_m8_completion_plan.md` §2.1.

| ID | Requirement | Implementation | Tests | Result |
|---|---|---|---|---|
| R1 | Files: `observability/`, `reliability/`, integration tests | `observability/logging.py`, `tracing.py`; `reliability/retries.py`, `circuit_breaker.py`, `fallbacks.py`, `wiring.py`; `configs/observability.yaml`, `reliability.yaml` | acceptance `test_r1_…`; the two integration files exist and run | passed |
| R2 | Trace an entire request | `Tracer`, `TeamObserver`, `traced_request`; observer hook in `team_graph.py` | wiring `test_without_a_failure_the_guarded_run_is_the_same_run_and_gives_one_complete_trace`; CLI `test_without_the_flags_…` (traced half); acceptance `test_r2_…` | passed: one root, every span linked, five roles, every lookup |
| R3 | Simulate timeout / unavailable service | `FailureInjector`; `--inject-failure`; `call_with_timeout` | wiring `test_a_sensor_feed_that_stays_down_…[timeout, unavailable]`, `test_a_sensor_call_that_really_takes_too_long_…`; CLI `test_an_injected_sensor_failure_…`; acceptance `test_r3_…` | passed |
| R4 | Bounded retries, circuit breaker, safe fallback | `run_with_retries`, `CircuitBreaker`, `FallbackRecord` | unit `test_retries_are_bounded_three_attempts_and_never_a_fourth`, `test_a_permanent_failure_is_never_retried`, breaker state tests, fallback tests; wiring `test_the_breaker_refuses_while_open_allows_one_trial_…`, `test_a_failed_trial_reopens_…`; acceptance three `test_r4_…` | passed |
| R5 | PlantGuard: sensor-feed and ERP failures; safe fallback thresholds | `ResilientTools`, `ResilientLookups`, `sensor_fallback` with `alarm_limit_reference` | wiring sensor and ERP tests; `test_an_erp_failure_after_the_approval_buys_nothing_…`; CLI `test_an_injected_erp_outage_…`; acceptance `test_r4_r5_…`, `test_r5_r8_…` | passed: alarm limits equal the `asset_classes` row; human approval; nothing bought |
| R6 | Redacted structured logs, correlation IDs, instrumentation | `JsonLinesWriter`, `safe_fields`, `StructuredLogger`; M2 `redact` | unit `test_a_secret_never_reaches_the_trace_file`, `test_log_records_carry_the_correlation_ids_…`, rotation tests; wiring `test_the_trace_follows_one_run_across_commands_and_holds_no_record_text_names_or_secrets`; acceptance `test_r6_…` | passed |
| R7 | Traces and injected-failure handling demonstrated | `scripts/demo_reliability.py` | acceptance `test_r7_…`; transcript in `evaluation/reports/reliability_demo/` | passed; reproducible |
| R8 | Acceptance tests include API failures | — | `tests/acceptance/test_reliability_demo.py` (sensor and ERP failures through the command line) | passed |

Also shown: human approval stays mandatory and an approval still needs the exact draft hash under the wiring
(`test_with_the_wiring_an_approval_still_needs_the_exact_draft_hash`); a successful reply is the same object
(`test_a_successful_reply_is_the_very_same_object_…`); the observer is optional and cannot break the graph; invalid
configuration is refused (44 cases); the M6 command line is unchanged without the flags (CLI test, acceptance check,
transcript comparison).

## 4. Preservation after the final run

| Check | Result |
|---|---|
| M5 manifest | 37/37 identical |
| M4 frozen configuration | no differences |
| Files changed since the phase C backup | new M7 files only, plus `README.md` and `docs/m6_architecture.md`; 36 P2–P7 files unchanged in phase C |
| M6 files changed by M7 (phase B, approved) | `workflows/team_graph.py` (+32/−3 lines), `scripts/team_workflow.py` (+78/−3 lines) |
| Existing tests modified | none |
| `pip check`; lock = environment | clean; equal; no dependency added |
| Runtime artefacts | none: `runtime/outputs` holds only `.gitkeep`; no trace file in the project |
| Secrets | none; the scan matches only dummy keys in test names |
| Backups | all thirteen ZIPs pass CRC with their recorded hashes |
| Git | HEAD `7e43b8b`, 0 staged; no commit, no push |

Details: `post_phase_a_checks.json`, `post_phase_b_checks.json`, `post_phase_c_checks.json`.

## 5. Not measured, not verified

- No live model or live service was called: there is no live latency, cost or real-outage measurement. Span
  durations in traces are those of local stand-ins.
- The 30-second breaker cool-down is shown with a simulated clock (unit, integration and demonstration part 5), not
  by waiting 30 real seconds across processes.
- One platform only (Windows 11); no Linux or macOS run.
