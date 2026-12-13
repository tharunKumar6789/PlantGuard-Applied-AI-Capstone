# PlantGuard M7 — observability and reliability: architecture

Status: M7 phases A–C completed locally on 2026-11-26. Operator instructions: [m7_operator_guide.md](m7_operator_guide.md).
Evidence: [m7_test_evidence.md](m7_test_evidence.md). Everything is offline; failures are injected, never real.

## 1. Purpose

README M7: *trace an entire request; simulate a timeout or an unavailable service; demonstrate bounded retries, a
circuit breaker and a safe fallback.* For PlantGuard: *trace the pipeline; inject sensor-feed and ERP failures; use
safe fallback thresholds, bounded retries and a circuit breaker.*

M7 adds two things around the existing M6 team workflow without changing what it decides:

- **Observability**: every step of a command is written as a span to a local JSON-lines file, with correlation IDs.
- **Reliability**: the two external dependencies — the sensor feed and the ERP lookups — are called through a guard
  that retries transient failures a bounded number of times, stops calling a service that keeps failing, and
  records an explicit fallback. The fallback is always the same: no guess, no automatic action, a human decides.

## 2. Components

| Module | Content |
|---|---|
| `observability/logging.py` | `JsonLinesWriter` (append, size rotation, never raises), `safe_fields` (bounded, redacted values), `StructuredLogger`, `ObservabilityConfig` and its strict loader |
| `observability/tracing.py` | `Tracer`, `Span`, `null_tracer`; helpers `spans`, `span_tree`, `is_complete` to read a trace back |
| `reliability/retries.py` | `RetryPolicy`, `run_with_retries`, `call_with_timeout`, `ReliabilityConfig` and its strict loader |
| `reliability/circuit_breaker.py` | `CircuitBreaker` (closed / open / half-open), `BreakerState`, `CircuitOpen` |
| `reliability/fallbacks.py` | `FallbackRecord`, `sensor_fallback`, `erp_fallback`, `alarm_limit_reference` |
| `reliability/wiring.py` | `ResilientTools`, `ResilientLookups`, `ReliabilityContext`, `FailureInjector`, `TeamObserver`, `resilient_team_deps`, `traced_request` |
| `configs/observability.yaml`, `configs/reliability.yaml` | the limits (section 6) |

The core modules (first five rows) use the standard library and PyYAML only; `logging.py` also uses the M2 redaction.
They import nothing from the workflow, tool, agent or MCP code. Only `wiring.py` knows the M6 interfaces.

```mermaid
flowchart TD
    CLI["scripts/team_workflow.py<br/>--trace / --inject-failure (optional)"] --> CTX["ReliabilityContext<br/>limits, tracer, breakers, injector, fallbacks"]
    CLI --> RUN["M6 team runner and graph (unchanged logic)"]
    CTX --> OBS["TeamObserver<br/>node start / end -> spans"]
    RUN -. "observer (optional, default none)" .-> OBS
    RUN --> M5["M5 context step<br/>deps.tools.execute(get_sensor_history)"]
    RUN --> ROLES["Procurement role, Safety Reviewer,<br/>P5 purchase re-check"]
    M5 --> RT["ResilientTools"]
    ROLES --> RL["ResilientLookups"]
    RT --> G["guarded call:<br/>breaker -> attempts with time limit -> classify"]
    RL --> G
    INJ["FailureInjector<br/>(tests and demo only)"] -.-> G
    G -->|success: same object| RUN
    G -->|permanent: unchanged, 1 call| RUN
    G -->|transient exhausted or breaker open:<br/>typed 'not available' + FallbackRecord| RUN
    G --> SENSOR["M2 sensor tool (read-only)"]
    G --> ERP["ERP lookups: MCP client or in process (read-only)"]
    OBS --> TR["Tracer"]
    G --> TR
    TR --> FILE["&lt;state&gt;/logs/traces.jsonl<br/>local, rotated, redacted"]
```

## 3. Logging and tracing

**Record.** One JSON object per line. Two types:

- `span`: `trace_id`, `run_id`, `span_id`, `parent_id`, `name`, `kind`, `start`, `end`, `duration_ms`, `status`
  (`ok` or `error`), `error_type`, `attributes`, `events`. Written when the span ends, so children precede parents
  in the file.
- `log`: `ts`, `level`, `event`, `trace_id`, `run_id`, `fields`.

**Span kinds used.** `request` (the command), `agent` (the five role nodes), `workflow` (the other graph nodes),
`dependency` (one guarded request to the sensor feed or the ERP), `attempt` (one try inside it).

**Shape of one command.**

```
team.start [request]
  node.log_intake [agent]
    sensor_feed.get_sensor_history [dependency]  attempts=N
      get_sensor_history.attempt [attempt]   (one per try)
  node.manual_rag [agent]
  node.maintenance_recommendation [agent]
  node.procurement [agent]
    erp.find_spare_parts [dependency] ...
  node.safety_reviewer [agent]
    erp.find_spare_parts [dependency] ...
  node.apply_overlay, node.store_draft, node.request_review, node.await_approval [workflow]
```

**Correlation IDs.** A **trace ID** (32 hex characters) is created by each command process and carried by every span
and log line it writes: one command, one trace. The **run ID** (`RUN-…`, derived from the record ID since M5) is on
every line too, so all commands for one run — start, approve, resume — can be collected across processes. Spans nest
through a context variable; a child's `parent_id` is its parent's `span_id`. `is_complete` checks that a trace has
exactly one root and no missing parent.

**Timestamps.** UTC, millisecond precision, fixed width. Durations come from a monotonic timer.

**Rotation.** When a write would take the file past `max_bytes` (default 10 MB), the files shift
(`traces.jsonl` → `.1` → … → `.5`) and the oldest is deleted. A write problem is counted, never raised: tracing
cannot break a run.

## 4. Security and redaction

- The modules never put record text, recommendation text, approver names, prices or supplier IDs into a span. The
  attributes written are identifiers (asset tag, part number, node, tool), codes, counts, states and the alarm
  limits of the fallback.
- Every attribute still passes through `safe_fields`: keys must be simple identifiers, strings are cut to 300
  characters and passed through the M2 redaction (`guardrails/redaction.py`), lists to 20 items, anything else is
  turned into a bounded string.
- Traces are local files. Nothing is sent to any service; there is no LangFuse or other remote backend.
- `.env` is never read. The command line still refuses every network connection except loopback.

## 5. Reliability

### 5.1 The guarded call

Both wrappers implement the interface the workflow already uses (`tools.execute(name, arguments)` for the M5 context
step; `find_spare_parts` / `get_open_purchase_orders` for the M6 roles and the purchase re-check), so neither M5 nor
the roles change. One guarded request does:

1. **Breaker.** If the dependency's breaker is open, no call is made: fallback (`circuit_open`, 0 attempts).
2. **Attempts.** Up to `max_attempts` tries, each bounded by the dependency's time limit, with the configured wait
   before each retry.
3. **Classification** of each attempt:

| Attempt result | Class | Retried |
|---|---|---|
| A successful reply | success | — |
| Timeout; no reply; broken pipe or connection; the typed failure `DATA_UNAVAILABLE` | transient | yes, within the bound |
| `NOT_FOUND`, `INVALID_ARGUMENT`, `OUT_OF_RANGE`, `INTERNAL_ERROR`; a reply that is not a tool reply; any other exception | permanent | **never** |

4. **Outcome.**

| Outcome | What the caller gets | Breaker | Fallback record |
|---|---|---|---|
| Success | the very same reply object | success | none |
| Permanent failure | the reply or exception unchanged, after one call | not counted (the request was wrong, not the service) | none |
| Transient failure on every attempt | a typed `DATA_UNAVAILABLE` failure | one failure | `timeout` or `unavailable` |
| Breaker open | a typed `DATA_UNAVAILABLE` failure, no call | — | `circuit_open` |

The typed `DATA_UNAVAILABLE` failure is what M5 and M6 already treat as "not known": M5 records
`sensor_history_unavailable` and its decision table routes to human approval; the Procurement role drafts no line
and the Safety Reviewer escalates; the P5 purchase re-check is `not_verified`. M7 adds no routing rule.

### 5.2 Circuit breaker

```
CLOSED --(3 failed calls in a row)--> OPEN --(30 s)--> HALF_OPEN --(trial succeeds)--> CLOSED
                                        ^                  |
                                        +--(trial fails)---+
```

One breaker per dependency (`sensor_feed`, `erp`), in memory, per process. A "failed call" is one request after its
retries. In half-open exactly one trial is allowed; other callers are refused while it is in flight. Every state
change is written to the trace as an event.

### 5.3 Safe fallback

A `FallbackRecord` names the dependency, the reason, the number of attempts and the action. **The only action that
exists is `human_review`**; the record cannot be built with another one.

- **Sensor feed.** The run has no sensor summary. The asset class's configured alarm limits (`asset_classes`:
  vibration warning and trip, temperature warning and trip, pressure nominal and low alarm) are attached as the
  conservative *reference* for the human. They are read from the table as they are; if any required limit is
  missing there is no reference. Nothing is computed from them and no reading is invented.
- **ERP.** No purchase line for the part; nothing is bought.

The record is written to the dependency span (`fallback_*`, `limit_*` attributes) and shown by the command line.
The M6 approval request is not changed.

## 6. Limits (`configs/reliability.yaml`, `configs/observability.yaml`)

| Setting | Value | Allowed range |
|---|---|---|
| Attempts per request | 3 | 1–5 |
| Waits before retries | 0.25 s, 0.5 s | 0–10 s each; exactly attempts − 1 values |
| Sensor time limit | 2 s | 0.1–60 s |
| ERP lookup time limit | 5 s | 0.1–60 s |
| MCP server start | 20 s | 0.1–60 s |
| Breaker opens after | 3 consecutive failed calls | 1–10 |
| Breaker stays open | 30 s, then 1 trial call | 1–600 s; trial calls fixed at 1 |
| Trace file | `logs/traces.jsonl` under the state folder | relative `.jsonl` path inside the state folder |
| Rotation | 10 MB, 5 files kept | 1 KB–100 MB; 1–20 |

Both loaders refuse unknown keys and out-of-range values, so no configuration makes retries unbounded. Worst case
for one ERP lookup: 3 × 5 s + 0.75 s = 15.75 s; with the breaker stopping after three failed lookups, a purchase
re-check stays far inside its 300-second validity.

## 7. Failure injection

`FailureInjector` holds rules `{dependency, mode, times?, tool?}` with modes `timeout`, `unavailable`, `permanent`.
It sits inside the attempt: an injected `timeout` raises the same exception a real time limit raises, `unavailable`
returns the typed failure, `permanent` raises an error that is never retried. It exists only when a caller builds
one (the `--inject-failure FILE` flag, tests, the demonstration); without it the guard calls the real dependency.
The file format is strict JSON: `{"description": "...", "inject": [rule, ...]}`.

## 8. Integration with the M6 team workflow

Two approved, additive changes to M6 files; nothing else in M6 changed.

| File | Change | Default behaviour |
|---|---|---|
| `workflows/team_graph.py` | `TeamDeps` has an optional `observer` field (default none); `build_team_graph` an optional `observer` parameter; a node is wrapped only when an observer exists. An observer error never reaches the graph | Without an observer the compiled graph is the same graph |
| `scripts/team_workflow.py` | Optional flags `--trace` and `--inject-failure FILE`. With either, the dependencies are wrapped and the command runs inside a root span; the result gains an `m7` part | Without the flags the old code path runs; the M6 demonstration transcript is byte-identical |

`team_runner.py` was not touched: the observer travels on `TeamDeps`. M1–M5 files are unchanged (manifest 37/37).

## 9. Limitations and future improvements

| Limitation | Note |
|---|---|
| Breaker state is in memory, per process | Each command-line invocation starts with closed breakers. It matters for a long-lived process (the M8 API); persisting it is a possible later step |
| The time limit cannot stop a call in flight | The call runs on a helper thread; after a timeout its late result is discarded. Only read-only calls are wrapped |
| Local JSON tracing, not LangFuse | Owner decision (no cloud, no paid infrastructure). The span model would map to an OpenTelemetry-style exporter later |
| No retries for live model calls | Live model calls are not enabled; the model gateway keeps its existing rule |
| `DATA_UNAVAILABLE` covers both "service down" and "table unreadable" | Both are retried within the bound; a damaged table simply fails three times and falls back |
| No trace viewer | The file is read with the helpers in `tracing.py` or any JSON tool |
| One platform | Developed and tested on one Windows 11 machine |

## 10. Additions of 2026-12-12 (evaluator feedback M7.C2, C3, C4, C6)

### 10.1 Model-call spans (M7.C2)

Every model call made while a request is traced is a span of kind `model`, nested in the request's trace
(`capstone/observability/model_calls.py`):

| Where | Span | Attributes |
|---|---|---|
| `llm/client.py` `complete_structured()` — one span per attempt (M1 intake, M2 agent, the LLM judge) | `model.structured_output` | `model`, `operation`, `schema`, `attempt`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `cost_usd`, `served_model`, `injected_completion`, status, duration |
| The M4 answer model handed to the M5/M6 workflow (`TracedAnswerModel`, a wrapper; the frozen M4 code is unchanged) | `model.answer` | the same, plus `stand_in` |

Nothing is invented: a token count or a cost the provider did not report is `null` ("not reported"), never 0. The
M5–M8 command lines and the API run only deterministic stand-in models, so they open the trace with
`stand_in_models=True` and every model span there carries `stand_in: true`; its zero cost is not a price.
`injected_completion` says whether the completion function was supplied by the caller (tests, offline stand-ins)
rather than LiteLLM. Without an active tracer the span helper does nothing, so untraced code behaves exactly as before.

### 10.2 User and session on the request (M7.C3)

The request span and every model span carry `user_id` and `session_id`.

- **`user_id`.** A pseudonym: `user-` followed by the first 16 hex digits of SHA-256 over a fixed domain string and the
  operator name, with case and spacing ignored. The name itself is never written. Whoever knows a name can recompute
  its pseudonym to find that person's requests.
- **`session_id`.** Taken from the caller when it is a short safe code; otherwise it is a new random ID.
- **Where the values come from.**
  - Command line: `--user NAME --session-id ID` (`scripts/team_workflow.py`). A decision uses the approver's name
    when `--user` is not given.
  - API: the headers `X-PlantGuard-User` and `X-PlantGuard-Session`.

### 10.3 Per-run KPI table (M7.C4)

`python scripts/trace_kpis.py <state>/logs/traces.jsonl --out DIR` (`capstone/observability/kpis.py`) summarises a
trace file per run ID:

- requests, and how many succeeded;
- request latency;
- model calls, failed and stand-in;
- tokens and cost, with the number of calls that did not report them;
- dependency calls, attempts and retries;
- fallbacks and failed spans;
- the users and sessions seen.

Committed example: `evaluation/reports/m7_kpis/`, made by `python scripts/demo_kpi_report.py`. It runs four traced
team commands over MCP by two pseudonymous operators:

| Run | What happens | Requests | Dependency calls failed | Retries | Fallbacks |
|---|---|---|---|---|---|
| A | Purchase draft, then approval | 2 | 0 | 0 | 0 |
| B1 | The sensor feed fails twice | 1 | 0 | 2 | 0 |
| B2 | The ERP lookups are down | 1 | 4 | 5 | 4 |

All model calls there are stand-ins: tokens 0, cost 0, labelled `stand_in`. A real cost per request needs a live run,
which is not enabled for M5–M8.

### 10.4 With and without the wrappers (M7.C6)

`python scripts/run_reliability_comparison.py` (`capstone/reliability/experiment.py`) sends the same 100 requests
twice: once directly, and once through `ResilientLookups` / `ResilientTools` with the limits of
`configs/reliability.yaml`. Both arms meet exactly the same injected faults: whether attempt *k* of request *i* fails is
SHA-256(seed, dependency, i, k). The services behind the faults are the real seeded tables, and time is simulated.
Committed result: `evaluation/reports/reliability_comparison/` (seed 20261212; identical on every run, which the tests
check).

| Profile | Dependency | Success without | Success with | Calls to the service (with) | Refused by the open breaker |
|---|---|---|---|---|---|
| Transient: each attempt fails with p = 0.30 | ERP | 66% | 99% | 147 | 0 |
| Transient | Sensor feed | 71% | 96% | 141 | 0 |
| Outage: requests 30–59 always fail, otherwise p = 0.05 | ERP | 64% | 70% | 94 | 24 |
| Outage | Sensor feed | 66% | 70% | 93 | 24 |

Retries recover transient failures. In an outage they cannot help inside the window. The breaker then refuses 24
requests at once instead of calling a service that is down three times each. Every request that still fails carries an
explicit fallback record.
