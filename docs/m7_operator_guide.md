# PlantGuard M7 — operator guide: tracing, failure injection and what to do when a service is down

Design: [m7_architecture.md](m7_architecture.md). The team workflow itself: [m6_architecture.md](m6_architecture.md).
Every command below was run from the project root on the development machine. Everything is offline; purchase
records are mock rows.

## 1. Setup

- Windows 11, Python 3.13, the project `.venv`, dependencies as pinned in `requirements-lock.txt`. M7 added no
  dependency.
- The runtime data of M5/M6 must exist: seeded mock tables (`runtime/mock_api`), the ingested corpus, the M3 memory
  database.
- No API key is needed. `.env` is not read. Live models are not enabled: `start` needs an offline scenario file.
- Use a state folder outside the project (`--state-dir C:\Temp\pg7`). With the default (`runtime/`) the trace goes
  to `runtime\logs\traces.jsonl`.

## 2. Configuration

`configs/reliability.yaml`

| Key | Default | Meaning |
|---|---|---|
| `retries.max_attempts` | 3 | calls per request, the first included (1–5) |
| `retries.waits_s` | [0.25, 0.5] | seconds before each retry; exactly `max_attempts - 1` values |
| `timeouts.sensor_s` | 2.0 | time limit of one sensor-feed lookup |
| `timeouts.mcp_call_s` | 5.0 | time limit of one inventory or purchase-order lookup |
| `timeouts.mcp_start_s` | 20.0 | starting the MCP server |
| `circuit_breaker.failure_threshold` | 3 | failed requests in a row that open the breaker (1–10) |
| `circuit_breaker.open_seconds` | 30 | how long it stays open before one trial call (1–600) |
| `circuit_breaker.trial_calls` | 1 | fixed |

`configs/observability.yaml`

| Key | Default | Meaning |
|---|---|---|
| `tracing.trace_file` | `logs/traces.jsonl` | relative to the state folder |
| `tracing.max_bytes` | 10000000 | rotate when the file would exceed this |
| `tracing.backup_count` | 5 | rotated files kept |

An unknown key or a value outside its range stops the command with an error; nothing runs with a silent default.

## 3. A normal traced run

The two flags go **before** the command name.

```
python scripts/team_workflow.py --state-dir C:\Temp\pg7 --trace start --offline-scenario tests/fixtures/team/minor_belt_nothing_to_buy.json
```

The usual output is followed by one line: `trace <32 hex characters> written to <state-dir>/logs/traces.jsonl`.
The run itself is the same as without `--trace`. Every later command for the run can be traced the same way:

```
python scripts/team_workflow.py --state-dir C:\Temp\pg7 --trace status RUN_ID
python scripts/team_workflow.py --state-dir C:\Temp\pg7 --trace approve RUN_ID --record-id ID --hash HASH --approver "Your Name" --draft-hash DRAFT_HASH
```

Without `--trace` and `--inject-failure` the command behaves exactly as in M6 and writes no trace file.

## 4. Injecting a failure

```
python scripts/team_workflow.py --state-dir C:\Temp\pg7 --trace --inject-failure tests/fixtures/reliability/sensor_unavailable.json start --offline-scenario tests/fixtures/team/minor_belt_nothing_to_buy.json
```

Ready-made files in `tests/fixtures/reliability/`:

| File | Effect |
|---|---|
| `sensor_timeout.json` | every sensor-feed attempt times out |
| `sensor_unavailable.json` | every sensor-feed attempt answers "not available" |
| `sensor_transient_once.json` | the first sensor-feed attempt times out; the retry is a real call |
| `sensor_permanent.json` | the sensor feed fails with a permanent error (not retried) |
| `erp_unavailable.json` | every inventory and purchase-order lookup fails |

Format: `{"description": "...", "inject": [{"dependency": "sensor_feed" | "erp", "mode": "timeout" | "unavailable" | "permanent", "times": N, "tool": "..."}]}`.
`times` (optional) is the number of attempts that fail; without it every attempt fails. `tool` (optional) limits
the rule to one tool. An unusable file is refused before anything runs (exit code 3). Injection affects only the
command it is given to.

With the sensor feed down, the command ends like this (actual output):

```
  status: awaiting_approval   route: human_approval   outcome: -
  reasons: default_safe
  ...
  error: context / sensor_history_unavailable / data_unavailable
  ...
  trace 109e587f6b2e41f9b2c08cd266529a6f written to <state-dir>/logs/traces.jsonl
  SAFE FALLBACK: sensor_feed unavailable after 3 attempt(s); action: human_review; alarm limits of CONV-BELT for reference only: vibration_warning_mm_s=7.1, vibration_trip_mm_s=11.0, temp_warning_c=70, temp_trip_c=84
```

## 5. The reliability demonstration

```
python scripts/demo_reliability.py
python scripts/demo_reliability.py --report-dir C:\Temp\pg7_report
```

Six real commands and three in-process steps, in temporary state folders that are deleted afterwards. The
transcript is written to `evaluation/reports/reliability_demo/` (`transcript.md`, `transcript.json`) and is identical
on every run. It shows, in order: a normal traced run; one transient sensor failure recovered by a retry; a sensor
feed that stays down (fallback, human approval); the ERP not available (breaker opens, nothing bought, also after
approval); the breaker recovering through one trial call; a permanent error not retried; the database counts; what
the trace holds. Part 5 uses a simulated clock so that the 30-second cool-down does not have to be waited for.
Exit code 0 means every expectation was met; 1 means one was not, and the message names it.

## 6. Reading a trace

The file is JSON lines: one object per line. To list the spans of a state folder:

```
python -c "import json; from capstone.observability import tracing as ot; r=[json.loads(l) for l in open(r'C:\Temp\pg7\logs\traces.jsonl', encoding='utf-8')]; [print(s['name'], s['status'], s['error_type'], s['duration_ms']) for s in ot.spans(r)]"
```

Actual output for the injected run above (first lines):

```
get_sensor_history.attempt error injected_unavailable 0.237
get_sensor_history.attempt error injected_unavailable 0.499
get_sensor_history.attempt error injected_unavailable 0.204
sensor_feed.get_sensor_history error unavailable 760.997
node.log_intake ok None 771.832
node.manual_rag ok None 33.455
...
team.start ok None 4227.164
```

| Field | Meaning |
|---|---|
| `trace_id` | one command (one process). All spans of that command share it |
| `run_id` | the workflow run. The same across start, approve and resume: use it to follow one run through several traces |
| `span_id`, `parent_id` | the tree. The root (`team.<command>`) has no parent; children are written before their parent |
| `name`, `kind` | `team.start` (request) · `node.<name>` (agent or workflow) · `<dependency>.<tool>` (dependency) · `<tool>.attempt` (attempt) |
| `start`, `end`, `duration_ms` | UTC times and the measured duration |
| `status`, `error_type` | `ok` or `error`, and why: `timeout`, `unavailable`, `circuit_open`, `injected_…`, a failure code |
| `attributes` | `attempts`, `verdict`, `breaker_state`, and for a fallback `fallback_reason`, `fallback_action`, `limit_…` |
| `events` | each attempt of a dependency request; breaker state changes |

In Python, `ot.spans(records, run_id="RUN-…")` selects a run, `ot.span_tree(...)` nests the spans and
`ot.is_complete(...)` tells whether a trace has one root and no missing parent.

## 7. How the safeguards behave

**Retries.** A request to the sensor feed or the ERP is tried at most three times, waiting 0.25 s and then 0.5 s.
Only a timeout, a missing reply, a broken connection or "not available" is retried. A wrong request (unknown part,
invalid argument) or an unusable reply is returned after one call.

**Circuit breaker.** Three failed requests in a row to one dependency open its breaker. While open, requests are
answered "not available" at once, without a call. After 30 seconds one trial request is let through: success
closes the breaker, failure opens it for another 30 seconds. The state is per process: every new command starts
with closed breakers.

**Safe fallback and escalation.** When the sensor feed cannot be read, the run has no sensor summary, the alarm
limits of the asset class are shown for reference, and the run waits for a human (it is never auto-logged). When
the ERP cannot be read, no purchase line is drafted, the Safety Reviewer escalates, and nothing is bought — also
not after an approval, because the purchase re-check fails. A human approval with the exact draft hash remains the
only way to a mock purchase record.

## 8. Troubleshooting

| Symptom | Cause and action |
|---|---|
| `refused (InjectionError)` , exit code 3 | The injection file is not valid: check dependency, mode, `times`, the top-level `inject` key |
| `error (ReliabilityConfigError)` or `(ObservabilityConfigError)`, exit code 5 | A value in `configs/reliability.yaml` or `configs/observability.yaml` is missing, unknown or out of range |
| No `logs/traces.jsonl` | `--trace` was not given, or it was placed after the command name |
| A run that used to be auto-logged now waits for approval with `default_safe` | The sensor feed could not be read; see the `SAFE FALLBACK` line and the `sensor_feed.get_sensor_history` span |
| `error: create_purchase_record / approved_but_not_created / recheck_not_verified` | The ERP could not be verified after the approval. Nothing was bought; the approval of the recommendation stands. A purchase needs a new maintenance record |
| `breakers` shows `erp: open` in the JSON result | Three lookups in a row failed in that command. The next command starts closed |
| The trace has more than one `trace_id` for a run | Normal: one trace per command. Select by `run_id` |
| Full test run fails with subprocess timeouts | The laptop went to standby during the run. Keep it on mains power with the lid open and rerun the affected tests |
