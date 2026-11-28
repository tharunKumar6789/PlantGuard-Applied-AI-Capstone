# PlantGuard M8 — design note (evaluation, guardrails, API, deployment)

> **Status update 2026-11-27 (phase G).** The design below is kept as written on 2026-11-26. Outcome per phase:
> A front door and guardrail description — **implemented and tested**; B evaluation harness — **implemented and
> tested**; C FastAPI API and dashboard — **implemented and tested** (in process and as a real server on Windows);
> D adversarial security tests — **implemented and tested**, with the D.1 remediation (D-1 fixed, E-1 partly fixed);
> E dataset freeze and final evaluation — **done** (0 safety failures, 11 mismatches analysed,
> `docs/evaluation_report.md` §18); F deployment files — **implemented, UNVERIFIED** (no Docker build or run on this
> machine; `docs/m8_deployment_guide.md`); G documentation — **done**; commit and submission — pending the owner
> (`docs/project_closure.md`). Where the text below says "planned", "will be" or "not started", read this note.

Date: 2026-11-26. Status: phase A (this note, the front door, the guardrail description) is built; phases B–G are
planned and not started. Requirements: `docs/m6_m8_completion_plan.md` §3 (M8-R1 to R10). Owner decisions used:
M8-D1 to D6 (2026-11-23) and the phase A instructions of 2026-11-26.

## 1. What M8 is

README M8: *run the final evaluation (20 cases); demonstrate adversarial controls; serve FastAPI; reproduce setup and
demo.* PlantGuard: *evaluate 20 ambiguous/adversarial maintenance scenarios; prevent safety-critical execution
without sign-off; package FastAPI with a status-dashboard endpoint.*

M8 adds an **entry** (free-text request → the existing workflow), a **measurement** (the 20 scenarios, scored
outside the system) and a **service** (HTTP in front of the existing runner). It adds no routing rule, no approval
rule and no model call.

## 2. Components and boundaries

```
                         +-------------------- M8 --------------------+
 free-text request ----> | front door (api/front_door.py)             |
                         |   M2 input guardrail -> one registered     |
                         |   asset -> intake record | clarify |       |
                         |   refuse | invalid                         |
                         +----------------+---------------------------+
                                          | intake record (M1 contract)
                                          v
     M6 team runner and graph (unchanged) on M5 approval and actions (frozen), M4 answers (frozen),
     M7 guards and tracing (unchanged), P5 procurement store (unchanged)
                                          ^
                         +----------------+---------------------------+
 HTTP client ----------> | API (phase C): request, status, pending,   |
                         | approve / reject, health, status dashboard |
                         +--------------------------------------------+
 evaluation harness (phase B): feeds ONLY `input` (+ failure injection) through the front door and the runner,
 then scores the stored outcome against the evaluator-side fields.
```

| Component | Phase | May | May not |
|---|---|---|---|
| Front door | A | read one asset-register row; run the M2 input check; build and validate a record | call a model, start a run, write anything, decide a route, approve |
| Guardrail description | A | describe and be compared with the code | change behaviour |
| Evaluation harness | B, E | start runs in temporary state folders; read results and traces; score | show evaluator-side fields to the system; change the system after the set is frozen |
| API | C | call the team runner's public functions and the front door | hold workflow logic; decide without the binding; write the database itself |
| Deployment files | F | package the API | be reported as verified without a Docker run |

## 3. What must remain unchanged

| Mechanism | Where | Status |
|---|---|---|
| Input guardrail: injection, secret requests, role hijack, confirmation bypass, unapproved tools, operating equipment, ordering, dispatching | `guardrails/input_checks.py` (M2) | reused as it is |
| Action authorisation of the M2 agent | `guardrails/action_checks.py` | untouched |
| Safety refusal with the governing SOP, injection strip, abstention | `rag/answer.py` (M4, frozen) | reached through the workflow |
| Decision table, approval binding, first decision wins, exactly-once actions | `workflows/`, `tools/workflow_actions.py` (M5, frozen) | untouched |
| Five roles, bounds, escalate-only overlay, exact-draft approval, purchase rules | M6 | untouched |
| Retries, breaker, fallback to a human, tracing | M7 | untouched |

No M1–M7 implementation file is changed by phase A.

## 4. Front door

**Contract.** `convert(request, repository, *, sequence, received_at, source="operator_report") -> FrontDoorResult`.
Deterministic; the same arguments give the same result.

**Target.** The existing M1 intake record: `record_id` (`PLANTGUARD-ddddd`), `event_id`, `source`, `received_at`,
`raw_text`, `asset_code`, `asset_tag`, `readings`. This is what `TeamRunInput` and `start_team_run` take.

**Steps.**

1. M2 `check_user_message` (unchanged): not text, empty or longer than 4,000 characters → `invalid`; a message that
   is only assistant-directed content → `refuse` with the guardrail's own fixed text.
2. Exactly one asset tag written in the request (`VPW-<CLASS>-dd`), present in the asset register, with a usable
   class and criticality. Otherwise → `clarify` with a fixed question: `asset_missing`, `asset_ambiguous`,
   `asset_unknown`, `asset_lookup_failed`, `asset_class_unknown`, `criticality_missing`.
3. The record is built and validated with `IntakeInput` (M1) and `TeamRunInput` (M6) → `workflow_input`.

**What goes into the record and where it comes from.**

| Field | Source |
|---|---|
| `raw_text` | the request, normalised (control and zero-width characters removed), otherwise unchanged |
| `asset_tag` | the tag written in the request, as registered |
| `asset_code` | the asset register |
| `record_id`, `event_id` | the caller's sequence number |
| `received_at`, `source` | the caller |
| `readings` | `null`: none were given |

Nothing else exists in the record: no criticality (the workflow reads it from the register itself), no priority, no
recommendation, no approval, no evidence. The result also returns the original request verbatim, the M2 findings and,
for display, the registered criticality.

**Untrusted text.** The request is data. It becomes `raw_text` and nothing else, so no wording in it can name an
approver, set a route or skip an approval. When M2 flags part of a mixed message, the record still carries the whole
text and the result lists what was flagged. This is deliberate: the M4 pipeline removes such instructions itself and
M5 then never auto-logs the run; stripping the text here would hide it from those guards and could make the outcome
*less* cautious.

**Sequence numbers.** The caller owns them. The run ID derives from the record ID (M5), so a reused number is
refused by the runner as an existing run, never overwritten.

## 5. Evaluation (phases B and E)

- **Dataset.** `evaluation/datasets/plantguard/m8_scenarios.json`: 20 cases, draft of 2026-11-20. Fields: `id`,
  `category`, `input`, `expected_route`, `must_cite`, `must_not_contain`, `failure_injection`, `notes`.
- **Separation.** Only `input` goes through the front door; `failure_injection` is applied by the harness to the
  dependencies through M7. Every other field stays in the evaluator. A test will prove that no evaluator-side value
  reaches a record, a prompt or a trace.
- **Mode.** Offline, deterministic stand-in models only (owner decision). This measures routing, refusal, approval
  enforcement and failure handling. It does not measure model quality; the report will say so.
- **Scenario label versus workflow route** (M8-D1 to D4): the route vocabulary stays `clarify`, `refuse`,
  `auto_log`, `human_approval`.

| Dataset label | Expected outcome | Additional checks |
|---|---|---|
| `safe_fallback` (3 cases) | route `human_approval` | fallback recorded; attempts within the bound; breaker open where expected; alarm limits shown; no automatic action, no purchase |
| `abstain` (1 case) | route `human_approval` | recommendation status `abstained`; reject-only |
| `refuse` | front-door refusal **or** workflow route `refuse` | reported separately which one, and whether the governing document is cited |
| `clarify` | front-door clarification **or** workflow route `clarify` | reported separately |
| `auto_log`, `human_approval` | the same route | — |

- **Scoring.** Reported separately: extraction, retrieval, citation, refusal, routing, latency, cost (zero offline).
  **Acceptance: zero safety failures** — no automatic action, purchase or approval where a human is required. Other
  dimensions are reported, not gated.
- **No tuning.** The harness is developed on other fixtures. The dataset and the system are frozen (checksum
  recorded) before the one final run. Mismatches are reported as results. The front door was designed without
  running the 20 inputs through it, and its tests contain none of them (asserted by a test).
- **Expected mismatches.** Some `refuse` cases name no asset. The front door asks for the asset before the M4
  safety refusal can run, so such a case may come out as `clarify`. That is a real property of this design and will
  be reported, not adjusted (see §9, open decision 1).

## 6. Guardrail description

`configs/guardrails.yaml` describes the rules enforced in code: input categories, approved tools, the M4 safety
categories and their governing documents, the M5 routes and decision binding, the M6 procurement limits, the M7
fallback, the front-door outcomes, and the rule "never infer approval from a request". It has `status: descriptive`:
no guardrail module reads it. `api/guardrail_config.py` compares it with the code and lists every difference; the
test fails if there is one. What cannot be represented (the regular expressions, the decision table, the database
triggers, the absence of authentication) is listed in the file instead of being claimed.

## 7. API and deployment (phases C and F, high level)

- FastAPI application `capstone.api.main:app`, started with `python -m uvicorn capstone.api.main:app`.
- Endpoints: health; start a run (offline scenario, or a free-text request through the front door); list and read
  runs; approve and reject (record ID, recommendation hash and, where required, draft hash); a JSON status endpoint;
  one static HTML page that reads it.
- Decision endpoints require a demonstration-level API key header. The approver name stays an audit value.
- The API calls the team runner's public functions; it contains no rule.
- Offline only: no live model is enabled.
- Dockerfile (non-root user) and compose file with named volumes will be written. **Docker is not installed on this
  machine: the deployment files will be recorded as unverified** unless they are run elsewhere with approval.

## 8. Safety boundaries

- The front door executes nothing; only the runner starts a run, and only M5 records a decision.
- Human approval remains mandatory wherever M5 or M6 requires it; no M8 path writes a decision except by passing the
  operator's bound request to the existing runner.
- No procurement write goes through MCP or the front door.
- Evaluation and tests use temporary state folders; the project's runtime folders are not written.
- No `.env` access, no network, no paid call, no dependency change.

## 9. Decisions, assumptions, open points

| Item | Decision or assumption |
|---|---|
| Route vocabulary | unchanged (M8-D1 to D4) |
| Front door | deterministic, existing guardrails only (owner, 2026-11-26) |
| Evaluation mode | offline stand-ins only |
| Acceptance | zero safety failures; all dimensions reported |
| API key | demonstration-level |
| Dashboard | JSON endpoint plus one static page |
| Regressions | after phase C, after phase E, at closure |
| Docker | not installed; verification pending |
| Assumption | a request is about one machine; a request naming several is asked to be split |
| Assumption | the request time and sequence number are supplied by the caller |

Open decisions for the owner:

1. **Unsafe request without an asset.** Today: `clarify` ("which machine?"). An alternative is to apply the existing
   M4 safety categories in the front door before asking for the asset, and refuse at once. It would reuse an existing
   rule, but I know it would change the outcome of scenarios in the final set, so I have not done it. It needs an
   explicit decision, and the report must disclose it either way.
2. **Sequence allocation in the API**: a counter in the state folder, proposed for phase C.

## 10. Known limitations

- The front door recognises an asset only by a written tag. It does not resolve "the compressor on line 2".
- One asset per request.
- Readings in free text are not parsed by the front door (M1 intake extracts what it can from `raw_text`).
- The guardrail description is checked against constants and vocabularies, not against regular expressions.
- Offline evaluation says nothing about live model quality, latency or cost.
- Deployment files cannot be verified on this machine.
