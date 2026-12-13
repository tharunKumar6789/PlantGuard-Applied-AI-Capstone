# PlantGuard M7 — completion report (observability and reliability)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Dates: 2026-11-25 and 2026-11-26. Design: [m7_architecture.md](m7_architecture.md). Operator guide:
[m7_operator_guide.md](m7_operator_guide.md). Evidence: [m7_test_evidence.md](m7_test_evidence.md).

## 1. Status

**M7: COMPLETED (local).** All three phases passed their checks; the final full regression passed. Nothing was
committed or pushed. M8 is not started; the capstone as a whole is not complete.

## 2. Objectives

README M7: trace an entire request; simulate a timeout or an unavailable service; demonstrate bounded retries, a
circuit breaker and a safe fallback. PlantGuard: trace the pipeline; inject sensor-feed and ERP failures; use safe
fallback thresholds. Owner decisions M7-D1 to D9 (local JSON tracing, no LangFuse; correlation IDs; redaction;
transient-only retries; configurable limits; a breaker; alarm limits as the fallback reference; fallbacks go to a
human) and the limits approved on 2026-11-25.

## 3. Delivered

| Phase | Content | Files |
|---|---|---|
| A | Structured redacted logging, tracing with spans and correlation IDs, bounded retries, circuit breaker, fallback records, two strict configuration files | `observability/logging.py`, `tracing.py`; `reliability/retries.py`, `circuit_breaker.py`, `fallbacks.py`; `configs/observability.yaml`, `reliability.yaml` |
| B | Guards around the sensor feed and the ERP lookups; failure injection; observer for the team graph; `--trace` and `--inject-failure` | `reliability/wiring.py`; additive changes in `workflows/team_graph.py` and `scripts/team_workflow.py`; `tests/fixtures/reliability/` |
| C | Demonstration, acceptance tests, documentation | `scripts/demo_reliability.py`; `tests/acceptance/test_reliability_demo.py`; `docs/m7_*.md`; transcript in `evaluation/reports/reliability_demo/` |

How it works, in short: a command run with `--trace` writes one trace (root span, one span per graph node, one per
dependency request, one per attempt) to `<state>/logs/traces.jsonl`. The sensor feed and the ERP lookups are called
through a guard: a success is passed through unchanged; a permanent failure is passed through after one call; a
transient failure is retried up to three times; if it persists, or the breaker is open, the caller gets the typed
"not available" reply that M5 and M6 already handle, and a fallback record is written. The only fallback action is
human review. No routing, approval or purchase rule was added or changed.

## 4. Tests

| Item | Result |
|---|---|
| New M7 tests | 166 (108 unit, 48 integration, 10 acceptance), all passing |
| Reliability demonstration | PASSED: 6 real commands and 3 in-process steps; transcript identical on two runs |
| Final focused run (M7 + P6 + P7) | 245 passed |
| Final full regression | **5,007 passed, 0 failed, 3 xfailed, 32 deselected**, exit code 0 |
| M5 workflow tests within it | 607 passed |

One run was interrupted by standby in phase B (2 subprocess timeouts, environmental; both tests passed when rerun
alone). It is documented in the evidence, with its output kept.

## 5. Requirement acceptance

| ID | Requirement | Met | Main evidence |
|---|---|---|---|
| R1 | Files in `observability/`, `reliability/`, integration tests | yes | six modules, two configuration files, two integration test files |
| R2 | Trace an entire request | yes | one complete trace per command: five roles, every lookup |
| R3 | Simulate timeout / unavailable service | yes | failure injection at the dependency boundary; a real slow call cut at its limit |
| R4 | Bounded retries, circuit breaker, safe fallback | yes | three attempts, never a fourth; open, half-open, closed; fallback is human review |
| R5 | Sensor-feed and ERP failures; safe fallback thresholds | yes | alarm limits of the asset class recorded; nothing logged or bought after a failure |
| R6 | Redacted structured logs, correlation IDs, instrumentation | yes | trace and run ID on every line; secrets and record text absent |
| R7 | Traces and failure handling demonstrated | yes | `scripts/demo_reliability.py`, reproducible transcript |
| R8 | Acceptance tests include API failures | yes | `tests/acceptance/test_reliability_demo.py` |

## 6. Preservation

| Check | Result |
|---|---|
| M1–M5 files | unchanged; M5 manifest 37/37 identical |
| M4 frozen configuration | no differences |
| M6 | two approved additive changes (`team_graph.py`: optional observer; `team_workflow.py`: two optional flags); `team_runner.py`, the roles, MCP and the procurement store unchanged; the M6 demonstration transcript is byte-identical with the flags absent; all 64 P6 and 15 P7 tests pass |
| P5 approval, draft-hash, re-check and duplicate rules | unchanged; an approval under the wiring still needs the exact draft hash |
| Dependencies | none added; `pip check` clean; lock equals the environment |
| Existing tests | none modified |

## 7. Backups and Git

Backups before each phase, all verified (CRC and every member's hash), in `<team-archive>\backups\`:
`plantguard_pre_m7_phase_a_backup_20261125T161752Z.zip`, `plantguard_pre_m7_phase_b_backup_20261125T162837Z.zip`,
`plantguard_pre_m7_phase_c_backup_20261126T052310Z.zip`. All thirteen ZIPs in the folder pass CRC with their recorded
hashes. Git: HEAD `7e43b8b`, nothing staged, no commit, no push.

## 8. Known limitations

1. Circuit-breaker state is in memory, per process: each command-line invocation starts with closed breakers.
2. The time limit cannot stop a call that is already running; its late result is discarded. All wrapped calls are
   read-only.
3. Tracing is local JSON, not LangFuse (owner decision).
4. Retries for live model calls are outside M7: live model calls are not enabled.
5. `workflows/team_graph.py` and `scripts/team_workflow.py` (M6) carry the approved additive M7 changes; default
   behaviour is unchanged.
6. The breaker's 30-second cool-down is shown with a simulated clock, not by waiting across processes.
7. No live latency, cost or real-outage measurement exists; one platform (Windows 11) only.
8. The typed failure `DATA_UNAVAILABLE` covers both an unavailable service and an unreadable table; both are
   retried within the bound.

## 9. Future improvements (not part of M7)

Persisted breaker state and a trace summary endpoint for the long-lived M8 API process; an exporter to an
OpenTelemetry-style backend if a remote backend is ever approved; retries for live model calls if live calls are
enabled.

## 10. Remaining before final submission

- **M8**: evaluation of the 20 scenarios, adversarial guardrail checks, the FastAPI service and dashboard,
  reproducible setup. Note: the draft M8 dataset expects a route named `safe_fallback` for three scenarios; no such
  route exists in the frozen M5 state (M7 records the fallback and the run routes to `human_approval`). This needs a
  decision in M8.
- **M3**: the live-memory retest (paid, about $0.047, needs approval).
- **M4**: human confirmation of the golden reviewer scores.
- The single commit and push, on the owner's instruction, after M1–M8.
