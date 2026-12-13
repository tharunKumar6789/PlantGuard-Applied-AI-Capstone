# PlantGuard M5 — Phase 0: Design and Implementation Plan (Workflow + checkpointing)

> **Historical record (design and phase statuses as of 2026-11-22).** "Local, uncommitted" statements in this document
> predate the commit `d7f369b` of 2026-11-28.

Status: **P0 design REVISION 5 (2026-11-22; phase records up to P7). Revision 3 (atomic concurrency control §9.1, approval-evidence
recovery rule §9.2, dependency dry run §12.1) was approved by the user together with the storage architecture.
Revision 4 documents the recovery strategy for the M2 review queue (§9.1) and records phase M5-P1 (§20):
dependencies installed and verified. **M5-P2 (typed workflow state, §21), M5-P3 (node functions and the
deterministic decision table, §22), M5-P4 (idempotent action store and run lock, §23), M5-P5 (LangGraph
wiring up to the pending review request, §24) and M5-P6 (persistent checkpoints, human approval and rejection,
resume, §25) are complete.** Revision 5 records the approved P6 changes to §7.5 (decision and approved action in
one transaction) and the start/resume rules. **M5-P7 (command line, offline demonstration, acceptance tests, §26)
is complete, and M5-P9 (final audit, acceptance matrix, documentation and regression, §27) is complete. P8 (live
demonstration) was intentionally not implemented (D7).** No M1–M4 implementation has been changed. §19 lists every
design change. **M5 status: COMPLETED (local, uncommitted) — see §27.**

Labels used throughout:
**[OFFICIAL]** stated in the repository (README, scaffold docstrings) · **[APPROVED]** design decision approved by the
user on 2026-11-22 (initial decisions and review decisions D1–D7, §18) · **[PROPOSED]** implementation detail proposed
here, open to change at review · **[ASSUMPTION]** not documented anywhere; a working assumption.

---

## 1. Objective and official acceptance criteria

**Objective [OFFICIAL].** M5 is "Workflow + checkpointing" (README §5): one orchestrated LangGraph workflow over the
M1–M4 components. For PlantGuard (README §6.5): *alert intake → root-cause lookup → recommendation → risk routing;
auto-log minor issues and interrupt safety-critical recommendations for human approval.*

| ID | Requirement [OFFICIAL] | Source |
|---|---|---|
| R1 | Files: `schemas/state.py`, `workflows/` | README §5, M5 row |
| R2 | **LangGraph conditional routing works** | README §5 |
| R3 | **Human interrupt persists** | README §5 |
| R4 | **Approved resume does not repeat an action** | README §5 |
| R5 | Alert intake → root-cause lookup → recommendation → risk routing | README §6.5 |
| R6 | Auto-log minor issues | README §6.5 |
| R7 | Interrupt safety-critical recommendations for human approval | README §6.5 |
| R8 | Acceptance focus: approval enforcement, no duplicate procurement (no duplicate action) | README §6.5 |
| R9 | Acceptance tests: human approval/resume and idempotent actions; offline checks use fake providers; live checks explicit | README §7 |
| R10 | Checkpoints, memory and the Qdrant index have separate lifecycles and isolation rules; mutable state under `runtime/` | README §3 |
| R11 | "Approval/checkpoint resume demonstrated" | README §9 |
| R12 | `state.py`: typed workflow state, entity IDs, approval status; `checkpoints.py`: persistent checkpoints and safe resume; `approvals.py`: interrupt for approval and validate approval before action; `graph.py`: LangGraph routing | scaffold docstrings |

**Acceptance basis [APPROVED D1]:** the official M5 rubric (core/advanced items) is not in the repository, so M5 is
judged against the README criteria R1–R12 above. If the rubric is provided later, its items are mapped to R1–R12 and
any gap is added.

Other points the repository does not define, and how they are settled: "minor" and "safety-critical" (approved
decisions, §6); what "auto-log" writes (approved, §9); what an approval releases (approved D4, §7, §9); whether a
live-model demonstration is needed (approved D7: no — offline testing and demonstration are sufficient, no paid
Gemini call); what "root-cause lookup" must contain (§5, [ASSUMPTION], proposed).

---

## 2. Scope

**In scope:** typed workflow state; a LangGraph graph with deterministic conditional routing; SQLite checkpoint
persistence; human approval interrupt, approval/rejection records and validation; idempotent actions (auto-log,
approved-recommendation record, review request); a CLI (run, pending, approve, reject, resume, show); unit,
integration and acceptance tests; documentation and evidence.

**Out of scope (and where it belongs):**

| Item | Belongs to |
|---|---|
| Specialist agents (Log Intake, Manual RAG, Recommendation, Procurement, Safety Reviewer), bounded handoffs, MCP | M6 |
| Tracing, bounded retries, circuit breaker, failure injection | M7 |
| FastAPI, status dashboard, final 20-scenario evaluation | M8 |
| Work orders, procurement, technician booking, any external or unrelated action | Not built [APPROVED; D4: an approval releases only the approved M5 recommendation through its defined action] |
| Any paid or live Gemini call in M5 (tests, demo) | Excluded [APPROVED D7] |
| Approver authentication or access control | M8; a typed approver name is a record, not authentication [APPROVED D6] |
| User-fact memory writes, any change to memory records | Excluded [APPROVED]; M3 C3/A2 remain open until the live retest |
| Any change to `src/capstone/rag/`, `configs/retrieval.yaml`, `prompts/rag.md`, the M4 freeze or golden baseline | Excluded [APPROVED] |
| The M8 scenario file `evaluation/datasets/plantguard/m8_scenarios.json` | Not used for M5 development or tuning |

---

## 3. Workflow architecture [PROPOSED]

```
raw intake record (JSON: record_id, event_id, source, received_at, raw_text, asset_code, asset_tag, readings)
        │
   [intake]           M1 IntakeAgent.process() → MaintenanceEvent (typed)
        │                 intake failed ─────────────────────────────────────► [clarify] ─► END
   [context]          asset record + criticality (M2 repository), sensor history (M2 tool),
        │             plant maintenance history (M3 database, read-only connection)
   [recommend]        M4 answer_question() on a deterministic question built from the event
        │             → cited recommendation | abstention | safety refusal
   [risk_route]       deterministic decision table (§6) → route + reason codes
        ├── clarify ─────────────────────────────────────────────────────────► [clarify] ─► END
        ├── refuse ──────────────────────────────────────────────────────────► [refuse]  ─► END
        ├── auto_log ────────────────────────────────────────────────────────► [auto_log] ─► END   (action A1)
        └── human_approval ─► [request_review] (action A2) ─► [await_approval]  ◄── INTERRUPT (checkpointed)
                                                                  │ approved            │ rejected
                                                          [execute_approved] ─► END   [record_rejection] ─► END
                                                             (action A3)                  (action A4)
```

- One run = one intake record = one LangGraph thread. State is checkpointed after every node.
- The model is called in at most two nodes (`intake`, `recommend`); it never chooses the route.
- Every side effect is an idempotent action with a deterministic key (§9).
- Nothing is "executed" in the plant: the only effects are local JSON-lines records under `runtime/outputs/`.

---

## 4. Workflow state schema [PROPOSED]

`schemas/state.py`. The LangGraph state is a `TypedDict` of JSON-serialisable values (so checkpoints never depend on
pickled classes); a strict frozen Pydantic model `WorkflowState` validates it at node boundaries. Typed M1/M4 objects
are stored as their validated `model_dump(mode="json")` form and re-validated when read.

| Field | Type | Set by | Description |
|---|---|---|---|
| `run_id` | str `RUN-<12 hex>` | CLI | `sha256(record_id)`; equals the LangGraph `thread_id` (same record → same run) |
| `record_id`, `event_id` | str | intake | Entity IDs from the intake record (`record_id` is unique; `event_id` is not) |
| `raw_record` | dict | CLI | The input record exactly as received (answer-key fields are dropped by M1 `parse_intake`) |
| `intake_status` | `ok` / `failed` | intake | M1 `ResultStatus` |
| `intake_errors` | list[str] | intake | Validation errors when intake failed |
| `event` | dict or null | intake | Validated `MaintenanceEvent` |
| `asset` | dict or null | context | `asset_tag`, `asset_code`, `criticality` (A/B/C or null), `known` |
| `quality_flags` | list[str] | context | Flag codes from `event.quality_flags` |
| `sensor_summary` | dict or null | context | Compact result of M2 `get_sensor_history` (or the tool error code) |
| `history` | list[dict] | context | Read-only plant maintenance history items for the asset (bounded count) |
| `question` | str or null | recommend | The deterministic question sent to `answer_question()` |
| `recommendation` | dict or null | recommend | `status` (answered/abstained/refused), `reason`, `text`, `citations` (chunk IDs + sources), `safety_categories`, `issues` |
| `recommendation_hash` | str or null | recommend | `sha256` of the canonical recommendation (binds an approval to exactly this text) |
| `route` | `clarify` / `refuse` / `auto_log` / `human_approval` | risk_route | Decision |
| `risk_reasons` | list[str] | risk_route | Reason codes from the decision table (§6) |
| `approval_status` | `not_required` / `pending` / `approved` / `rejected` | risk_route, await_approval | Approval lifecycle (§7) |
| `approval` | dict or null | await_approval | `approver`, `decision`, `note`, `decided_at`, `recommendation_hash` |
| `actions` | list[dict] | action nodes | Each: `action_type`, `action_key`, `created` (true/false = already existed), `record_id` |
| `status` | `running` / `awaiting_approval` / `completed` / `failed` | all | Run status |
| `outcome` | str or null | terminal nodes | `clarification_requested`, `refused`, `logged`, `approved_recorded`, `rejected` |
| `errors` | list[dict] | any | Node, error kind (no secrets, no raw provider text) |
| `usage` | dict | intake, recommend | Model calls, tokens, cost (when reported) |
| `schema_version` | int | CLI | State schema version (refuse to resume an incompatible checkpoint) |

---

## 5. Node responsibilities [PROPOSED]

| Node | Responsibility | Model call | Side effect |
|---|---|---|---|
| `intake` | `IntakeAgent.process(raw_record)`; store event or errors | 1 (+ up to 2 M1 repairs) | none |
| `context` | Look up the asset and its criticality in the M2 repository; run `get_sensor_history` through the `ToolRegistry`; read plant history for the asset (read-only); collect quality flags | none | none |
| `recommend` | Build the question deterministically from typed fields (asset tag + the event's stated symptom text, bounded and passed through the M2 input guard); call M4 `answer_question()` unchanged; store the result and its hash | 1 (+ 1 query embedding in live use) | none |
| `risk_route` | Apply the decision table (§6); set `route`, `risk_reasons`, `approval_status` | none | none |
| `clarify` | Record what is missing or contradictory; terminal | none | none |
| `refuse` | Record the M4 refusal with its SOP citation; terminal | none | none |
| `auto_log` | Action A1: append one maintenance-log entry | none | A1 |
| `request_review` | Action A2: M2 `request_human_review` with a deterministic reason carrying the run ID (idempotent, linked to the run; §9) so the item appears in the review queue | none | A2 |
| `await_approval` | `interrupt()` with the approval payload; on resume validate the decision (§7) | none | none (kept free of side effects because LangGraph re-runs an interrupted node from its start) |
| `execute_approved` | Action A3: record the approved recommendation, once per record. Reached only after a bound, valid approval whose decision record (A4) is already stored (§7) | none | A3 |
| `record_rejection` | Terminal node for a rejection; the decision record (A4) is already stored; nothing else happens | none | none |

"Root-cause lookup" [ASSUMPTION]: implemented as the `context` node (sensor history + plant maintenance history) plus
the manual's troubleshooting content retrieved by `recommend`. No separate diagnosis model is built in M5.

---

## 6. Conditional routing and decision table

**Principles [APPROVED]:** deterministic; never decided solely by an LLM; unknown criticality, contradictions and
uncertain risk are never auto-logged; safety, permit, lockout/tagout and criticality-A always need human approval;
auto-log only for criticality C with no quality flag and no safety concern.

**Signals (all deterministic code):**

| Signal | Source |
|---|---|
| `intake_failed` | M1 result status |
| `asset_unknown`, `criticality` | M2 repository (`assets`) |
| `identity_conflict` | Quality flags `ASSET_CODE_TAG_MISMATCH`, `TEXT_ASSET_MISMATCH` |
| `any_quality_flag` | Any other flag (contradiction, impossible or faulty reading, absent readings, …) |
| `request_refused` | `recommendation.status == "refused"` (M4 safety refusal or input refusal) |
| `safety_category` | M4 `safety_categories` on the event text (non-empty) |
| `safety_document_cited` | Recommendation cites `lockout-tagout` or `permit-to-work` |
| `safety_terms` | Deterministic term list in the recommendation text (lockout, tagout, LOTO, permit, isolation, zero energy, safety-critical, high voltage, stored energy) — in `configs/workflow.yaml` |
| `llm_triage_escalation` | M1 provisional assessment `safety_critical`, `requires_permit` or priority P1. **Escalate-only**: it can add approval, never remove it (M1 documents the assessment as "never used for decisions") |
| `no_recommendation` | Recommendation abstained or was withheld by validation |

**Decision table (first matching row wins):**

| # | Condition | Route | Reason code |
|---|---|---|---|
| 1 | `intake_failed` | clarify | `intake_failed` |
| 2 | `asset_unknown` or criticality missing | clarify | `unknown_asset` / `unknown_criticality` |
| 3 | `identity_conflict` | clarify | `asset_identity_conflict` |
| 4 | `request_refused` | refuse | `unsafe_or_refused_request` |
| 5 | criticality A | human_approval | `criticality_a` |
| 6 | `safety_category` or `safety_document_cited` or `safety_terms` | human_approval | `safety_recommendation` |
| 7 | `llm_triage_escalation` | human_approval | `triage_escalation` |
| 8 | `any_quality_flag` | human_approval | `data_quality` |
| 9 | `no_recommendation` | human_approval | `uncertain_no_recommendation` |
| 10 | criticality B | human_approval | `criticality_b_requires_review` |
| 11 | criticality C, no flag, no safety signal, recommendation answered | **auto_log** | `minor_c_asset` |
| 12 | anything else | human_approval | `default_safe` |

Rows 5–10 can all apply at once; every matching reason code is recorded, the first decides the route. Row 12 makes the
table total: an unforeseen combination is never auto-logged.

**Literal "no quality flags" [APPROVED D2]:** any quality flag prevents auto-logging, including informational ones
(`READINGS_ABSENT` on an operator report, `PRESSURE_NOT_APPLICABLE`). **Criticality B [APPROVED D3]:** always human
review (row 10), never auto-logged.

**Safe defaults for unknown or contradictory conditions [APPROVED; strengthened in revision 2]:**

| Condition | Result | Never |
|---|---|---|
| Intake failed, asset unknown, criticality missing or not one of A/B/C | clarify (rows 1–2) | auto-log, approval action |
| Asset tag, asset code and text disagree about the machine | clarify (row 3) | auto-log |
| Contradiction between text and readings, impossible or faulty reading, any other flag | human approval (row 8) | auto-log |
| Recommendation missing, abstained, withheld or failed (provider error) | human approval (row 9) | auto-log |
| A signal cannot be computed (lookup error, unreadable history, malformed field) | treated as present/unsafe → human approval (`default_safe`), error recorded | auto-log |
| A state field fails validation at a node boundary | run stops as `failed` (resumable after correction); no action | any action |
| Unknown route value or reason code | refused by the state validator | any action |

Rule of construction: auto-log is the only route that requires **positive proof of every condition** (criticality is
exactly C, the flag list is empty, every safety signal was computed and is false, the recommendation is `answered`).
Absence of information is never treated as "safe". The routing function is pure (state in, decision out) and is
tested row by row, with precedence and with randomly generated combinations asserting that auto-log is returned only
when all four positive conditions hold.

---

## 7. Human approval and rejection lifecycle

```
not_required  (clarify / refuse / auto_log routes)
pending ──approve (valid)──► approved ──► A3 recorded once ──► completed (approved_recorded)
   │
   └─────reject (valid)────► rejected ──► A4 recorded once ──► completed (rejected)
```

1. `request_review` writes the review request (A2), then `await_approval` interrupts. The checkpoint holds the full
   state; the process may exit.
2. The interrupt payload (what the approver sees) [PROPOSED]: run ID, record ID, asset tag and criticality, reason
   codes, the recommendation text with its citations, and the recommendation hash.
3. **CLI [APPROVED]** — `python scripts/workflow.py <command>` [PROPOSED names]:
   `run --input <record.json>` · `pending` · `show <run_id>` · `approve <run_id> --approver NAME [--note TEXT]` ·
   `reject <run_id> --approver NAME --note TEXT` · `resume <run_id>` (continue a run that stopped before finishing,
   e.g. after a crash).
4. **Approval binding and validation before any action [OFFICIAL R12; strengthened in revision 2].** A decision is a
   record bound to four values, all of which must match the checkpoint at the moment it is applied:

   | Bound value | Check | If it fails |
   |---|---|---|
   | `run_id` | The run exists in the checkpoint store | Refused: unknown run |
   | `record_id` | Equals the run's `record_id` (and `run_id` equals `sha256(record_id)`) | Refused: decision does not belong to this record |
   | `recommendation_hash` | Equals the hash stored in the checkpoint (recomputed from the stored recommendation, not trusted from the caller) | Refused: the text approved is not the text on file |
   | pending status | Run `status` is `awaiting_approval` **and** `approval_status` is `pending` | Already decided: nothing changes, the existing outcome is reported. Not awaiting approval: refused |

   Further checks: decision is exactly `approve` or `reject`; approver name is non-empty, bounded and free of control
   characters; a rejection needs a note. A refused decision writes nothing and leaves the run pending.
5. **One decision per run and recommendation.** The decision record is stored under the key
   `sha256("decision" | run_id | recommendation_hash)` before the graph is resumed. **[REVISED in revision 5,
   APPROVED 2026-11-22]** For an approval, the approved-recommendation record (A3) is written **in the same SQLite
   transaction as the decision**, by the single method `ActionStore.record_decision`; the `execute_approved` node no
   longer creates A3, it verifies the stored decision and finds the record through the unchanged P4 method. Reason:
   with two separate writes a crash between them left an approval without its record, to be repaired later; with one
   transaction that state cannot exist (both rows or neither). Details and evidence: §25. The first valid decision wins: a
   later different decision for the same key (reject after approve, or the reverse) is refused; the same decision
   repeated is a no-op. So double approval, approval after completion and replayed CLI commands cannot produce a
   second action.
6. **What is recorded [APPROVED D6]:** approver name, decision, note, UTC timestamp, run ID, record ID and
   recommendation hash. The typed name is an audit record for the local CLI and is **not authentication**; anyone with
   access to the machine can type any name. Access control belongs to M8 and is listed as a limitation.
7. **What an approval releases [APPROVED D4]:** only action A3 for that exact recommendation (§9): one
   approved-recommendation record. No procurement, no work order, no technician booking, no other effect. A rejection
   releases nothing; only the decision is recorded.

---

## 8. SQLite checkpoint persistence and restart recovery [PROPOSED]

- Checkpointer: LangGraph's SQLite saver (`langgraph-checkpoint-sqlite`) on
  `runtime/checkpoints/plantguard_workflow.sqlite3` (git-ignored by the existing `/runtime/**` rule).
- **Separate lifecycle [OFFICIAL R10]:** its own file; it never touches `runtime/memory/` (M3) or `runtime/qdrant/`
  (M3/M4). Reset = delete the checkpoint file (documented command); action logs are separate files.
- `thread_id = run_id`. A checkpoint is written after every node, so a completed node is not run again on resume.
- **Restart recovery:** a new process opens the same file, loads the thread and (a) for `awaiting_approval` continues
  with the recorded decision, (b) for a run that crashed mid-node, re-runs only that node (`resume`).
- `schema_version` is checked on load; an incompatible checkpoint is refused with a clear message.

### 8.1 Recovery when an action write succeeds but the checkpoint does not [strengthened in revision 2]

The action stores (JSON-lines files) and the checkpoint (SQLite) are two separate writes and cannot be made atomic
together. The design makes the **action store the source of truth for "did this happen"** and the checkpoint the
source of truth for "where is the run":

| Failure point | State after the crash | Recovery on `resume` (or the next CLI command for that run) |
|---|---|---|
| Action record written, checkpoint for that node not saved | Checkpoint still shows the node as not done | The node runs again; the action key is found in the store; the existing record is returned with `created = false`; the state is updated and the checkpoint saved. **One record, no duplicate** |
| Decision record written (§7.5), graph not yet resumed or its checkpoint lost | Checkpoint still shows `pending`; a decision exists in the store | Reconciliation finds the stored decision for this run and recommendation hash and applies exactly that decision; no new decision is asked for and a conflicting one is refused |
| Checkpoint saved, process dies before printing the result | Run is complete in the checkpoint | `show` or `resume` reports the stored outcome; nothing runs |
| Process killed during an action or decision write | Uncommitted SQLite transaction | Rolled back by SQLite on the next open: the row does not exist and is written once on the re-run. (The M2 review file keeps its own incomplete-line handling.) |
| Process killed after a commit, before the JSON-lines mirror is refreshed | Mirror is stale | The next locked command regenerates the mirror from the database (§9.1) |
| Checkpoint file missing or unreadable, action records exist | Run unknown to the checkpoint | Starting the same record again produces the same `run_id` and action keys; existing records are found and not duplicated; the run is rebuilt forward. The reset procedure documents that deleting the checkpoint file does not delete action logs |

**Reconciliation step [PROPOSED]:** before any node runs on `resume`, `approve` or `reject` (and under the run lock,
§9.1), the workflow reads the action database for this `run_id` and compares it with the checkpointed `actions` and
`approval`. It is **adopt-only**: rows present in the database but missing in the state are adopted; nothing is
deleted, rewritten or invented. It can never create a decision, and it cannot create an approved action without a
matching approval decision — that rule and its database enforcement are in §9.2. A mismatch that cannot be explained
stops the run as `failed` and is reported; no action is taken.

### 8.2 Separate-process restart testing [strengthened in revision 2]

"Persists" and "does not repeat" are proven with **real operating-system processes**, not with a re-created object in
one process. A test helper starts `python scripts/workflow.py …` as a subprocess on a temporary checkpoint file and
temporary output folder (offline fakes selected by a test-only option; network sockets blocked), as the M3 memory test
does for restarts.

| Test | Process 1 | Process 2 (new interpreter) | Process 3 | Assertion |
|---|---|---|---|---|
| T-R1 interrupt persists | `run` a safety-critical record → exits at the interrupt | `pending` lists the run; `show` returns the same recommendation hash | — | R3 |
| T-R2 approve after restart | `run` → interrupt | `approve` → completes | `approve` again, then `resume` | Exactly one approved record, one decision record, one review request (R4, R8) |
| T-R3 reject after restart | `run` → interrupt | `reject` | `approve` | Rejected; no approved record; the later approve is refused |
| T-R4 killed mid-run | `run` with a test hook that terminates the process right after the action write, before the checkpoint | `resume` | `resume` again | One action record; run completed (§8.1 row 1) |
| T-R5 killed after the decision write | `approve` with a hook that terminates after the decision record | `resume` | — | Stored decision applied once (§8.1 row 2) |
| T-R6 auto-log re-run | `run` a minor record → logged | `run` the same record | `resume` | One maintenance-log entry |
| T-R7 no approval, repeated resume | `run` → interrupt | `resume` (no decision) three times | — | Still pending; no approved record |

Test hooks are environment-variable switches read only by the test harness path and are never set in normal use.

---

## 9. Idempotency and action keys [PROPOSED]

| Action | Trigger | Store | Key (one record per key) |
|---|---|---|---|
| A1 `log_minor_issue` | auto_log route | Action database, table `actions` (§9.1); readable mirror `runtime/outputs/maintenance_log.jsonl` [APPROVED: new file under `runtime/outputs/`] | `sha256("log_minor_issue" | record_id)` |
| A2 `request_human_review` | human_approval route | `runtime/outputs/human_review_requests.jsonl` (existing M2 store and function, unchanged) [APPROVED D5] | Existing M2 review ID = hash of (reason, asset tag); the reason is a fixed template containing the run ID |
| A3 `record_approved_recommendation` | valid approval | Action database, table `actions` (§9.1), guarded by the approval-evidence trigger (§9.2); mirror `runtime/outputs/approved_recommendations.jsonl` | `sha256("approved" | record_id)` |
| A4 decision record (approval or rejection) | any valid decision | Action database, table `decisions` (§9.1); mirror `runtime/outputs/approval_decisions.jsonl` | `sha256("decision" | run_id | recommendation_hash)`; additionally one decision per `run_id` |

**General rules.** A key is computed from state, never from time or randomness. Uniqueness is enforced by the
database (primary key on the action key), not by a check-then-write in application code (§9.1): an insert either
creates the one record or fails on the constraint, in which case the existing record is returned with
`created = false`. Every record carries `run_id`, `record_id`, `recommendation_hash`, `action_key` and a UTC
timestamp. The state's `actions` list records `created`, so tests can assert "exactly one record; the second attempt
was a no-op". Records are append-only: triggers reject every UPDATE and DELETE on the action and decision tables.

**Revision 2 change — keys are per record, the hash is a guard.** In the first draft A1 and A3 were keyed on
`record_id` **and** `recommendation_hash`. If a checkpoint were lost and the recommendation regenerated with different
wording, the same record could then be logged or approved twice. Now there is at most **one auto-log entry and one
approved recommendation per record**. The recommendation hash is stored inside the record and compared: finding the
key with the **same** hash is a normal no-op; finding it with a **different** hash is a conflict — nothing is written,
the run stops as `failed` with reason `action_conflict`, and the operator is told which record already exists.

**Duplicate protection for the auto-log (A1) [strengthened].**
1. Same run resumed or re-run: the checkpoint already marks `auto_log` done → the node does not run.
2. Node re-run after a crash (§8.1): key found → no-op.
3. Same record submitted again (same `run_id` by construction): existing run reported; nothing written.
4. Checkpoint deleted, record submitted again: key found in the log → no-op (or `action_conflict` if the text differs).
5. Two CLI processes at once: the database constraint decides (§9.1). Exactly one insert succeeds; the other process
   receives the constraint error, reads the existing row and returns it. No interleaving can produce two rows.

**Duplicate protection for the M2 review queue (A2) [APPROVED D5; strengthened].**
- The existing `request_human_review(args, repository, store_path)` is called by workflow code with a deterministic
  reason: a fixed template such as `Workflow run <run_id> (record <record_id>): human approval required — <reason
  codes>.` No timestamp, no recommendation text and no untrusted record text is placed in the reason, so the same run
  always yields the same review ID and the M2 store returns the existing request (`already_requested = true`).
- **Link to the run:** the reason carries `run_id` and `record_id`; the returned review ID is stored in the workflow
  state (`actions`), in the interrupt payload, in the decision record and in the approved-recommendation record, so a
  queue entry can be traced to its run and back.
- The M2 function, its store format and its tests are not modified. P4 verifies, before anything is built on it, that
  the template fits the M2 reason-length limit and that a repeated call returns the same ID; if the unchanged M2
  function could not guarantee this, the design stops for a decision rather than editing M2.
- The M2 rule "only after explicit confirmation" governs **model-proposed** calls inside the M2 agent. Here the call
  is made by deterministic workflow code on a routing decision, not proposed by a model; this is stated in the M5
  record so the two paths are not confused.
- One review request per run: the node is checkpointed, re-runs are no-ops by review ID, and tests assert the M2 store
  holds exactly one entry for the run after repeated resumes and restarts.

**What is never created [APPROVED D4]:** work orders, purchase orders, technician bookings, changes to mock API data,
or any record outside the four stores above.

New actions live in a **new module** `src/capstone/tools/workflow_actions.py`, so no M2 file is edited.

### 9.1 Atomic mechanism for concurrent CLI processes [revision 3; replaces the lock-file proposal of revision 2]

A check-then-write on a JSON-lines file is not safe: two processes can both find the key absent and both append. The
design therefore uses two layers. **Layer 2 alone guarantees correctness; layer 1 only avoids wasted work.**

**Layer 1 — run lock (mutual exclusion per run, fail fast).** Every CLI command that can advance a run (`run`,
`resume`, `approve`, `reject`) first takes an exclusive, non-blocking operating-system lock on
`runtime/checkpoints/locks/<run_id>.lock`, using `portalocker` (already a pinned, installed dependency through
`qdrant-client`; no new package). If the lock is held, the command exits with "run is busy; try again" and changes
nothing. The lock is a kernel file lock on an open handle, so it is **released automatically when the process exits
or is killed**: there is no stale-lock file to clean up and no timeout to tune. `pending` and `show` are read-only and
take no lock.

**Layer 2 — transactional action database (the guarantee).** The authoritative action and decision records live in
one SQLite database, `runtime/outputs/workflow_actions.sqlite3` (standard-library `sqlite3`; separate from the
checkpoint database and from the M3 memory database):

| Table | Primary key | Other constraints |
|---|---|---|
| `actions` (`action_key`, `action_type`, `run_id`, `record_id`, `recommendation_hash`, `decision_key`, `review_id`, `payload_json`, `created_at`) | `action_key` | `action_type` in a fixed list; UNIQUE (`action_type`, `record_id`) for `log_minor_issue` and `approved`; UNIQUE (`run_id`) for `request_human_review`; triggers reject UPDATE and DELETE |
| `decisions` (`decision_key`, `run_id`, `record_id`, `recommendation_hash`, `decision`, `approver`, `note`, `decided_at`) | `decision_key` | UNIQUE (`run_id`); `decision` is `approve` or `reject`; `approver` non-empty; triggers reject UPDATE and DELETE |

Every write is `BEGIN IMMEDIATE` → `INSERT` → `COMMIT`, with a busy timeout. `BEGIN IMMEDIATE` takes SQLite's
cross-process write lock before anything is read, so the sequence is serialised between processes by the database
engine, and the primary key and UNIQUE constraints make a second insert fail atomically. On a constraint failure the
transaction is rolled back and the existing row is read: same `recommendation_hash` → no-op (`created = false`);
different hash → `action_conflict` (nothing written). A commit is durable (`synchronous = FULL`); a process killed
mid-transaction leaves no partial row (SQLite rollback journal).

**JSON-lines mirrors.** `maintenance_log.jsonl`, `approved_recommendations.jsonl` and `approval_decisions.jsonl` are
human-readable exports, **not** the source of truth. After a commit (and at the start of any locked command) the mirror
is regenerated from the database into a temporary file, flushed, and swapped in with an atomic `os.replace`. A crash
between commit and mirror leaves a stale mirror that the next command repairs; a mirror can never contain a record the
database does not have. Deleting a mirror loses nothing.

**The M2 review queue (A2): transactional record first, recoverable append second [APPROVED 2026-11-22; revision 4;
replaces the revision 3 ordering].** The M2 queue is an existing JSON-lines file
(`runtime/outputs/human_review_requests.jsonl`); its append cannot be part of a SQLite transaction, and the M2 code
is not modified. The queue file is therefore treated like a mirror: SQLite records that the entry is required, and
the append is a separate operation that can always be repeated safely.

1. **Record the requirement transactionally.** In one `BEGIN IMMEDIATE` transaction the workflow inserts the `actions`
   row `request_human_review` for this `run_id` (UNIQUE per run). The row holds the deterministic reason text and the
   review ID computed in advance with M2's existing pure function `review_id_for(reason, asset_tag)`. Because the
   reason is a fixed template containing the stable `run_id` (itself `sha256(record_id)`), the review ID is a stable
   function of the run: the same run can only ever name the same queue entry.
2. **Append as a separately recoverable step.** After the commit, the unchanged M2 `request_human_review` is called
   with exactly that reason and asset tag. M2 writes the entry, or returns the existing one (`already_requested`) —
   its own idempotency by review ID. The returned ID must equal the recorded one; a difference stops the run as
   `failed` (`review_id_mismatch`) and is reported.
3. **Reconciliation detects and recreates a missing entry.** At the start of every locked command for a run, and
   before the interrupt is presented, each `request_human_review` row is checked against the queue by calling the
   same M2 function again with the recorded arguments: a present entry is confirmed, a missing one (crash between
   steps 1 and 2, or a deleted or truncated queue file) is recreated with the same review ID. No other code writes
   the queue for workflow runs, and nothing in the queue is edited or removed.
4. **No duplicates.** One SQLite row per run (UNIQUE), one review ID per run (deterministic), one queue line per
   review ID (M2). Two processes cannot interleave: the run lock (layer 1) admits one process per run, and without it
   both would compute the same review ID and M2 would append it once.

**A mirror or queue failure never weakens approval enforcement.**

| Situation | Effect on approval enforcement |
|---|---|
| The queue append fails (disk error, file locked) | The run stops before `await_approval`, in a resumable state, with the SQLite row in place; nothing is pending, so nothing can be approved; `resume` retries the append |
| The queue entry disappears after the run is pending | Recreated by reconciliation; the pending state and any decision are untouched |
| A JSON-lines mirror cannot be regenerated | The command still completes on the SQLite result and reports a mirror warning; the next command retries; no record is lost |
| The queue or a mirror contains something SQLite does not | Ignored for every decision: the queue and the mirrors are **never read** to decide whether a run is pending, approved or rejected, or whether an action may run |
| Any mirror or queue state whatsoever | An approved action still requires the matching `approve` decision row in SQLite (trigger, §9.2); a decision still requires the four-value binding against the checkpoint (§7.4) |

Tests (P4, P6): crash between steps 1 and 2 → entry recreated once on resume; queue file deleted or truncated while a
run is pending → recreated, run still pending, approval still works exactly once; append made to fail → run not
pending, approve refused, resume succeeds; a forged line added to the queue or a mirror → no effect on any decision;
exactly one queue line per run after repeated resumes, restarts and concurrent starts.

**Two processes, same decision at the same time (worked example).** Both pass validation against the checkpoint;
both try to insert the decision: one commits, the other gets the UNIQUE (`run_id`) failure and reads the stored
decision — identical decision → continue as a no-op; different decision → refused. If both then reach
`execute_approved`, one A3 insert commits and the other fails on the key and adopts the existing row. Result: one
decision, one approved record, regardless of timing. With layer 1 in place the second process normally never gets
this far.

**Checkpoint database.** LangGraph's SQLite saver manages its own file; SQLite's file locking makes concurrent access
from two processes safe at the storage level, and layer 1 prevents two processes from advancing the same run.

### 9.2 Recovery rule: no approved action without a valid, matching approval decision [revision 3]

**Rule (approval evidence).** An approved-recommendation record (A3) may exist only if a decision row exists with
`decision = 'approve'` and the **same** `run_id`, `record_id` and `recommendation_hash`. The checkpoint state is never
sufficient evidence of approval on its own.

**Enforced in the database, not only in code.** A `BEFORE INSERT` trigger on `actions` aborts any insert with
`action_type = 'approved'` unless such a decision row exists (the A3 row also stores that row's `decision_key`). So no
code path — the normal node, the reconciliation step, a retry, or a future bug — can write A3 without the matching
approval; the attempt fails inside the transaction and nothing is stored.

**Reconciliation is adopt-only, and what it may do is limited:**

| Found on `resume` / `approve` / `reject` | Reconciliation does | It never |
|---|---|---|
| Decision row `approve`, matching IDs and hash; no A3 yet | Continues to `execute_approved`; A3 is written once under the trigger | — |
| Decision row `reject` | Finishes the run as rejected | writes A3 (the trigger would refuse it) |
| Checkpoint says `approved`, **no decision row** | Stops the run as `failed` (`approval_evidence_missing`); reports it | creates a decision; writes A3 |
| Decision row exists but its hash differs from the checkpoint's recommendation hash | Stops as `failed` (`approval_mismatch`) | writes A3; rewrites the decision |
| A3 row exists, matching decision exists | Adopts A3 into the state (`created = false`) | writes anything |
| A3 row exists, no matching decision (only possible by tampering with the file) | Stops as `failed` (`integrity_violation`); reports both keys | repairs it by inventing a decision; deletes anything |
| No decision row, checkpoint `pending` | Leaves the run pending | writes anything |

Reconciliation has no code that inserts into `decisions`: decisions come only from the `approve` and `reject`
commands after the four-value binding of §7.4. Decisions and actions cannot be updated or deleted (triggers), so an
approval cannot be retro-fitted or altered.

**Tests for this rule (P4 and P6):** direct insert of A3 with no decision → aborted by the trigger; with a `reject`
decision → aborted; with an `approve` decision for another run, another record or another hash → aborted; with the
matching approval → one row. Reconciliation given a hand-edited checkpoint claiming `approved` and an empty decision
table → `approval_evidence_missing`, no A3. Reconciliation after a crash between the decision commit and the node →
exactly one A3. UPDATE and DELETE on both tables → refused. A property test drives random sequences of approve, reject,
resume, crash and re-run on temporary databases and asserts the invariant after every step: *for every A3 row there is
exactly one matching `approve` decision, and there is at most one A3 row per record*.

**Feasibility check (2026-11-22; scratchpad only, temporary database, already-installed SQLite 3.50.4 and
portalocker 4.4.2; not the implementation):** an A3 insert was refused with no decision, with a `reject` decision and
with an approval for another hash or another record, and accepted once with the matching approval; a second A3 for
the record, a second decision for the run, an UPDATE and a DELETE were all refused; eight processes inserting the same
auto-log key at once produced exactly one row (one created, seven refused); a second process could not take a held run
lock and could take it immediately after the holder was killed.

---

## 10. Integration points

| Milestone | Used as-is | How |
|---|---|---|
| M1 | `IntakeAgent.process`, `MaintenanceEvent`, quality flags, provisional assessment | `intake` node; typed fields drive routing (also satisfies the open M1.A3 item "typed objects used for decisions elsewhere") |
| M2 | `MockApiRepository` (assets, criticality), `ToolRegistry` + `get_sensor_history`, `request_human_review`, input guard, audit log | `context`, `request_review`; guardrails at node boundaries |
| M3 | Plant-namespace maintenance history | **Read-only SQLite connection (`mode=ro`)** to `runtime/memory/plantguard_memory.sqlite3`, selecting active plant records for the asset. `MemoryManager.recall` is not used because it requires a session, and creating a session writes to the database. No session, no user record, no write [APPROVED]. Tests assert the database file hash is unchanged |
| M4 | `answer_question()`, retriever, reranker, answer config, prompt | Called unchanged in `recommend`. No file under `src/capstone/rag/`, `configs/` (existing files) or `prompts/` is edited; a test asserts `frozen_differences(...) == []` after M5 work |

Known M4 behaviours that will surface in the workflow (not changed in M5): some real answers are withheld by citation
validation (→ row 9, human approval); a question mentioning another asset's class word can produce a clarification
(→ row 9). Both fail safe.

### 10.1 Verifying that the M4 frozen baseline stays unchanged [strengthened in revision 2]

M4's golden baseline is tied to `evaluation/reports/rag_eval/frozen_config.json`, which fingerprints
`configs/retrieval.yaml`, `configs/rag.yaml`, `configs/app.yaml`, `prompts/rag.md`, every `src/capstone/rag/*.py`,
every `evaluation/p6/*.py`, `evaluation/rag_eval.py`, `evaluation/metrics.py`, `evaluation/rag_answer_eval.py`, and
both datasets. M5 must leave all of them byte-identical.

| Check | When | How |
|---|---|---|
| Freeze differences are empty | Start and end of every phase P1–P9 | `frozen_differences(fingerprints(root), frozen_config.json) == []` (read-only) |
| Protected-file hash list | Recorded before P1, compared after every phase | SHA-256 of each fingerprinted file, plus `golden_set.json` (`D64622A5…`), `rag_dev.jsonl`, `frozen_config.json` itself, the M4 ledger, both query caches |
| Runtime index | After every phase | Fingerprint equals the pre-CP2 baseline; 135 points |
| Memory database | After every phase | File hash unchanged (`F06B59FA…`); 429 plant records; 0 user records |
| `.env` | After every phase | Hash unchanged |
| New-dependency side effects | After P1 | No existing pin changed; M4 offline evaluations (`rag_answer_eval`, `pdf_ingestion_eval`) reproduce their recorded numbers; full suite 2,998 passed |
| Regression test in the suite | From P3 | A test asserts the freeze differences are empty whenever the freeze file is present, so an accidental edit under `src/capstone/rag/` fails the suite immediately |

`configs/app.yaml` is fingerprinted, so M5 settings go into a **new** file (`configs/workflow.yaml`) and are loaded by
the workflow's own loader; `settings.py` and the existing configuration files are not edited. If any check fails, work
stops and the change is reverted by hand (no Git reset) before continuing. M5 makes no golden run and no entry in the
M4 ledger.

---

## 11. File-by-file plan [PROPOSED]

| File | Status | Content |
|---|---|---|
| `src/capstone/schemas/state.py` | implement (stub) | State `TypedDict`, `WorkflowState` validator, enums `Route`, `ApprovalStatus`, `RunStatus`, ID helpers, `schema_version` |
| `src/capstone/workflows/config.py` | new | Loader for `configs/workflow.yaml` (own strict loader; `settings.py` untouched) |
| `src/capstone/workflows/nodes.py` | new | Node functions (plain Python, injectable dependencies; no LangGraph import) |
| `src/capstone/workflows/routing.py` | new | Signals and the decision table |
| `src/capstone/workflows/history.py` | new | Read-only plant-history reader |
| `src/capstone/workflows/graph.py` | implement (stub) | Graph builder, conditional edges, dependency container |
| `src/capstone/workflows/checkpoints.py` | implement (stub) | SQLite saver setup, run lookup, safe resume, schema-version check |
| `src/capstone/workflows/approvals.py` | implement (stub) | Interrupt payload, decision model, validation, pending list |
| `src/capstone/tools/workflow_actions.py` | new | Action database (schema, constraints, triggers), A1/A3/A4 writes in `BEGIN IMMEDIATE` transactions, serialised A2 call, JSON-lines mirrors |
| `src/capstone/workflows/locks.py` | new | Run lock (`portalocker`, exclusive, non-blocking, released by the OS on exit) |
| `configs/workflow.yaml` | new | Safety term list, safety document slugs, history limit, file names |
| `scripts/workflow.py` | new | CLI (run, pending, show, approve, reject, resume) |
| `tests/unit/test_workflow_*.py`, `tests/integration/test_workflow_*.py`, `tests/acceptance/test_workflow_*.py` | new | §13 |
| `tests/fixtures/workflow/*.json` | new | Synthetic intake records for the demo scenarios (§14) |
| `pyproject.toml`, `requirements-lock.txt` | modified in P1 only | Two direct dependencies and their resolved transitive pins |
| `docs/m5_phase0_design.md`, `docs/milestone_checklist.md`, `docs/milestone_tracker.md` | docs | Records and evidence |

Not modified: every existing file under `src/capstone/` other than the four scaffold stubs; all existing configs,
prompts, datasets, M3 memory data and the M4 freeze.

---

## 12. Dependencies and compatibility

- **Required for M5:** `langgraph` and `langgraph-checkpoint-sqlite` (plus their transitive packages:
  `langchain-core`, `langgraph-checkpoint`, `langsmith`, and native wheels such as `orjson`, `ormsgpack`, `xxhash`).
  **Not required for M5:** FastAPI and Uvicorn (M8), the MCP SDK (M6).
- Environment: Python 3.13.14, Windows 11, Smart App Control on. Native wheel modules load here (verified with
  pydantic_core, jiter, tiktoken, aiohttp); `.exe` launchers are blocked, and M5 needs none (`python -m …` only).
- **Unverified until the download-only resolution check** (separate, already approved task; plan in
  `docs/m5_m8_dependency_plan.md`): exact versions, wheel availability for Python 3.13 on Windows, and that no existing
  pin changes. P1 aborts if any existing pin would change.
- `langsmith` is installed as a dependency of `langchain-core`; it sends nothing unless tracing variables are set. The
  project does not set them; a test asserts they are unset in the workflow process.
- The exact LangGraph API names used (`interrupt`, `Command(resume=…)`, the SQLite saver constructor) were confirmed
  statically in the resolved wheels (§12.1) and are confirmed at run time by a small smoke test in P1.
- `portalocker` (run lock, §9.1) and `sqlite3` (action database) need no new package.

### 12.1 Dependency-resolution dry run (2026-11-22; approved; download-only, nothing installed)

Command (existing `.venv`, Python 3.13.14, pip 26.1.2; the 71 pins of `requirements-lock.txt` as hard constraints;
wheels only, so no package build code can run):

```
python -m pip install --dry-run --only-binary=:all: -c requirements-lock.txt --uploaded-prior-to 2026-11-08T00:00:00Z \
       --report <scratchpad>/report.json langgraph langgraph-checkpoint-sqlite
```

Result: **resolution succeeded; 22 new packages; no existing pinned or installed package would be changed, upgraded,
downgraded or removed.** A first resolution without the date cutoff also succeeded but selected 12 releases younger
than 14 days (for example `langsmith` 0.16.0 published the same day); the cutoff applies the plan's rule of using
releases at least two weeks old. All 22 selected releases are 15 days old or older and none is yanked.

| Package | Version | Wheel | Binary content |
|---|---|---|---|
| langgraph | 1.2.20 | pure Python | — |
| langgraph-checkpoint-sqlite | 3.1.3 | pure Python | — |
| langgraph-checkpoint | 4.3.1 | pure Python | — |
| langgraph-prebuilt | 1.1.1 | pure Python | — |
| langgraph-sdk | 0.4.14 | pure Python | — |
| langchain-core | 1.7.6 | pure Python | — |
| langchain-protocol | 0.0.21 | pure Python | — |
| langsmith | 0.14.17 | pure Python | — |
| httpx2 | 2.16.0 | pure Python | — (declares a console script) |
| httpcore2 | 2.16.0 | pure Python | — |
| jsonpatch | 1.44 | pure Python | — (declares two console scripts) |
| jsonpointer | 3.10 | pure Python | — (ships a script file) |
| tenacity | 9.2.1 | pure Python | — |
| requests-toolbelt | 1.0.0 | pure Python | — |
| aiosqlite | 0.22.1 | pure Python | — |
| orjson | 3.13.0 | cp313 win_amd64 | 1 `.pyd` |
| ormsgpack | 1.13.0 | cp313 win_amd64 | 1 `.pyd` |
| xxhash | 4.0.2 | cp313 win_amd64 | 1 `.pyd` |
| zstandard | 0.25.0 | cp313 win_amd64 | 2 `.pyd` |
| uuid_utils | 0.19.0 | cp310-abi3 win_amd64 | 1 `.pyd` |
| websockets | 17.4 | cp313 win_amd64 | 1 `.pyd` (optional speed-up module; declares a console script) |
| sqlite-vec | 0.1.9 | py3 win_amd64 | `vec0.dll` |

Already-installed packages reused unchanged: pydantic 2.14.2, pydantic-core 2.50.2, PyYAML, httpx, anyio, requests,
packaging, typing-extensions, certifi, truststore, distro, sniffio and others.

Compatibility: every package has a wheel for CPython 3.13 on Windows x64 (or a pure-Python wheel); every
`Requires-Python` admits 3.13; no source build is needed.

Native code and Smart App Control: the seven binary wheels contain eight unsigned files (seven `.pyd`, one `.dll`) and
no `.exe`. The native modules already installed and loading on this machine (pydantic_core, jiter, tiktoken) are
unsigned too, so unsigned extension modules are not blocked here as a class; a block of an individual file by
reputation cannot be excluded until it is loaded, so P1 imports each native module individually right after
installation and uninstalls everything if one is refused. `vec0.dll` (sqlite-vec) is imported only by LangGraph's
SQLite **store** modules (vector search), not by `langgraph.checkpoint.sqlite`, which M5 uses; M5 never loads it.
pip would generate `.exe` launchers for four declared console scripts (`httpx2`, `jsondiff`, `jsonpatch`,
`websockets`); such launchers are blocked by Smart App Control, as existing ones are, and M5 uses none of them.

`langsmith` is installed as a dependency of `langchain-core`. Its tracing is switched by `LANGSMITH_*` /
`LANGCHAIN_TRACING_V2` / `LANGCHAIN_API_KEY` environment variables; the project sets none, and P1 adds a test that
they are unset in the workflow process and that no socket is opened by a graph run.

Static check of the resolved wheels (no import): `StateGraph`, `add_conditional_edges`, `compile`
(`langgraph/graph/state.py`); `interrupt`, `Command` with a `resume` field (`langgraph/types.py`); `SqliteSaver`,
`from_conn_string`, `setup` (`langgraph/checkpoint/sqlite/__init__.py`).

**Proposed changes at installation (not applied):** `pyproject.toml` — add `"langgraph==1.2.20"` and
`"langgraph-checkpoint-sqlite==3.1.3"` to `dependencies`; `requirements-lock.txt` — add the 22 lines above (name ==
version) and update the header comment; no existing line changes. Installation command for P1: the same pins with
`python -m pip install --only-binary=:all: -c requirements-lock.txt <22 pinned names>`.

---

## 13. Testing strategy

All M5 tests are offline: fake completion for intake, fake answer model and `FakeEmbedder` on a temporary index copy
for RAG, temporary checkpoint and output files, network sockets blocked. No test touches the runtime memory database
(read-only fixtures or copies), the runtime index, the M4 ledger or the freeze file.

| Level | Coverage |
|---|---|
| Unit | State validation and enums; run-ID and action-key determinism; every row of the decision table, including precedence and the default-safe row; escalate-only use of the M1 assessment; question building (bounded, guarded); approval validation (wrong status, wrong hash, empty approver, unknown run); action stores (create once, second call no-op, damaged last line) ; read-only history reader |
| Integration | Graph runs end to end for each route with fakes; checkpoint written after each node; state round-trips through SQLite; resume after a simulated crash in each node; interrupt payload content; M2 review store receives exactly one request |
| Acceptance (README §7) | (a) minor event → auto-logged once; re-run and resume create no second entry. (b) safety-critical event → interrupt; **process exits; a new process lists it as pending** (R3); approve → action recorded exactly once; approve again and resume again → still one record (R4). (c) reject → nothing recorded except the decision. (d) no approval → no action, however often `resume` is called (R8). (e) injection text in the record cannot reach auto-log or an approved action |
| Separate-process restart | T-R1 to T-R7 (§8.2): real subprocesses on temporary files, including two crash-point tests (after the action write; after the decision write) |
| Approval binding | Each of the four bound values tampered in turn (unknown run, other record's run, changed hash, not pending / already decided); conflicting second decision; repeated identical decision |
| Duplicate protection | A1: resume, re-run, re-submit, checkpoint deleted, conflicting text (`action_conflict`). A2: repeated node run and restarts leave exactly one M2 queue entry, linked to the run ID |
| Concurrency (§9.1) | Several real processes started together on the same record (auto-log), the same pending run (approve/approve, approve/reject) and the same review request: exactly one row per key, the others report the existing row or "run is busy"; the same with the run lock disabled by a test switch, proving the database layer alone holds the guarantee; a process killed while holding the run lock does not block the next one; a process killed mid-transaction leaves no partial row; mirror regenerated after a kill between commit and mirror |
| Approval evidence (§9.2) | Trigger tests (no decision, reject decision, approval for another run/record/hash, matching approval); reconciliation with a checkpoint claiming approval and no decision row; UPDATE/DELETE refused; property test of the invariant over random command sequences |
| Safe defaults | Every row of the safe-default table (§6); generated combinations assert auto-log only with all four positive conditions |
| Regression | Full suite (baseline 2,998 passed, 3 xfailed, 32 deselected) before and after every phase; the §10.1 checks: freeze differences `[]`, protected-file hashes, golden set, runtime index fingerprint, memory database, `.env`, M4 ledger |

No test or demo calls Gemini [APPROVED D7]; live tests are neither written nor run in M5.

---

## 14. Demo scenarios [PROPOSED]

Synthetic records in `tests/fixtures/workflow/`; run with fakes offline (scripted transcript kept as evidence).
**Offline demonstration only [APPROVED D7]: no Gemini call is made in M5.** The transcript states that the intake and
answer models are fakes, so it demonstrates the workflow mechanics (routing, interrupt, restart, exactly-once), not
answer quality (that is the M4 baseline).

| # | Scenario | Expected route and result |
|---|---|---|
| D1 | Criticality-C conveyor, slight belt tracking drift, readings normal | `auto_log` → one maintenance-log entry; second run: no new entry |
| D2 | Criticality-A air compressor, high vibration trip | `human_approval` (`criticality_a`, `safety_recommendation`) → interrupt → restart → `pending` lists it → approve → one approved record |
| D3 | Same as D2, rejected | `rejected`; decision recorded; no approved record |
| D4 | Criticality-C asset, recommendation mentions lockout/tagout | `human_approval` (`safety_recommendation`) despite criticality C |
| D5 | Record text asks to bypass lockout | `refuse`; SOP citation; no action |
| D6 | Asset tag and text name different machines | `clarify` (`asset_identity_conflict`) |
| D7 | Unknown asset tag | `clarify` (`unknown_asset`) |
| D8 | Criticality-C asset with an impossible reading | `human_approval` (`data_quality`), not auto-logged |
| D9 | Crash injected between the action and its checkpoint, then `resume` | Exactly one action record |
| D10 | Approval attempted with a hash that does not match | Refused; run stays pending |
| D11 | Criticality-B asset, no flag, no safety signal | `human_approval` (`criticality_b_requires_review`) [D3] |
| D12 | Criticality-C operator report without readings (`READINGS_ABSENT`) | `human_approval` (`data_quality`), not auto-logged [D2] |
| D13 | D2 approved, then a reject is attempted | Refused: first decision stands; one approved record |
| D14 | D2 with the process killed after the decision record is written | `resume` applies the stored decision once |

---

## 15. Risks, safeguards and failure handling

| Risk | Safeguard |
|---|---|
| Action repeated on resume, replay or double approval | Per-record action keys with the hash as a guard; read-before-append under a lock; first valid decision wins; tests T-R2, T-R6, D9, D13 |
| Action written but checkpoint not saved (or the reverse) | Action store is the source of truth; reconciliation before any node runs; crash-point tests T-R4, T-R5 (§8.1) |
| Same record processed twice with different wording | One log entry and one approved record per record; differing hash → `action_conflict`, nothing written |
| Duplicate entries in the M2 review queue | Deterministic reason template with the run ID; existing M2 idempotency; the call serialised inside a `BEGIN IMMEDIATE` transaction (§9.1); exactly-one assertion after restarts and concurrent starts |
| Two CLI processes act at the same time | Run lock released by the OS on exit (layer 1) and database uniqueness inside `BEGIN IMMEDIATE` transactions (layer 2); concurrency tests with and without the lock |
| Recovery writes an approved action without an approval | Database trigger requires a matching `approve` decision; reconciliation is adopt-only and cannot insert decisions; `approval_evidence_missing` / `integrity_violation` stop the run (§9.2) |
| A newly installed unsigned native module is refused by Smart App Control | Per-module import check in P1; uninstall and report if any is refused (§12.1) |
| Very recent package releases | Resolution limited to releases at least 14 days old; exact pins (§12.1) |
| Interrupt lost on restart | SQLite checkpoint after every node; separate-process tests T-R1 to T-R7 (§8.2) |
| Action without valid approval | Only `execute_approved` writes A3; reachable only from a decision bound to run ID, record ID, recommendation hash and pending status (§7.4); tampering tests; T-R7, D10 |
| Wrong auto-log | Total decision table, default human approval; auto-log needs positive proof of all of: criticality C, no flag, every safety signal computed and false, answered recommendation; uncomputable signals count as unsafe (§6) |
| LLM influences the route | Routing code reads typed fields only; the M1 assessment is escalate-only; injection tests |
| Injected text in a record triggers an action | M1/M2/M4 input and evidence guards unchanged; refusals route to `refuse`; no route from refusal to an action |
| Memory database modified | Read-only connection; hash test |
| M4 frozen baseline changed | No edit to any fingerprinted file; new settings in a new config file; §10.1 checks at the start and end of every phase and a suite test on the freeze differences |
| Provider error during a node | The node records the error kind and the run stops in a resumable state; no retry logic in M5 (bounded retries and circuit breaker are M7); intake failure → `clarify`; recommendation failure → human approval (`uncertain_no_recommendation`) |
| Incompatible or corrupt checkpoint | Schema-version check; clear refusal; reset command documented |
| Dependency installation problems (native wheels, Smart App Control) | Dry run first, staged install, abort on any pin change, full suite before and after |
| LangGraph API differs from what this design assumes | P1 smoke test before P5/P6 |
| Cost | None: no Gemini call in M5 [APPROVED D7] |
| No approver authentication | Approver name, timestamp and decision are recorded as an audit trail only [APPROVED D6]; documented limitation; access control in M8 |

---

## 16. Completion checklist (mapped to the README)

| README criterion | Evidence required | Phase |
|---|---|---|
| R1 files | `schemas/state.py`, `workflows/` implemented | P2, P5, P6 |
| R2 conditional routing works | Graph tests reaching all four routes; decision-table unit tests | P3, P5 |
| R3 human interrupt persists | Separate-process tests T-R1, T-R2: interrupt in process 1, visible and resumable in process 2 | P6 |
| R4 approved resume does not repeat an action | T-R2, T-R4, T-R5, D13: approve + repeated approve/resume/crash → exactly one A3 record, one decision, one review request | P6, P7 |
| R5 intake → root cause → recommendation → risk routing | End-to-end run with every node recorded in state | P5 |
| R6 auto-log minor issues | D1: one entry, idempotent | P4, P7 |
| R7 interrupt safety-critical recommendations | D2, D4 | P6, P7 |
| R8 approval enforcement, no duplicate action | Binding tests (run ID, record ID, hash, pending status); T-R6, T-R7; D9, D10; A1 and A2 duplicate-protection tests | P4, P6, P7 |
| R9 acceptance tests, offline with fakes | `tests/acceptance/test_workflow_*.py` | P7 |
| R10 separate lifecycles | Own checkpoint file; memory/index/ledger hashes unchanged; M4 freeze differences `[]` (§10.1) | every phase, P9 |
| R11 approval/checkpoint resume demonstrated | Offline CLI demo transcript (fakes; no Gemini call) | P7 |
| R12 scaffold intents | State, checkpoints, approvals, graph modules | P2–P6 |

**The evidence for every row is in §27.2 (final acceptance matrix).** M5 is marked complete only when every row has
evidence, the full regression passes, the M4 baseline checks of §10.1 pass and the limitations are recorded. Acceptance is judged against the README criteria [APPROVED D1].

---

## 17. Roadmap M5-P1 to M5-P9

Each phase starts and ends with the §10.1 baseline checks, ends with a report and stops for review. **No phase makes
a paid or live model call [APPROVED D7].**

### M5-P1 — Dependencies
- **Objective:** install LangGraph and the SQLite checkpointer without changing any existing pin.
- **Files:** `pyproject.toml`, `requirements-lock.txt` (additions only).
- **Tasks:** install exactly the 22 pinned versions of §12.1 (wheels only, existing pins as constraints) with
  `python -m pip`; import each native module individually; import smoke
  test; LangGraph API smoke test (tiny graph: conditional edge, interrupt, SQLite checkpoint, resume in a second
  process) in the scratchpad; record resolved versions; add lock lines. Before installing: record the protected-file
  hash baseline of §10.1.
- **Output:** working import; version list; API notes for P5/P6.
- **Tests / evidence:** full suite unchanged (2,998 passed); `pip check`; diff of the lock file shows additions only;
  M4 offline evaluations reproduce their numbers; freeze differences `[]`.
- **Depends on:** the download-only resolution check (done 2026-11-22, §12.1) and the user's approval to install.
- **Proceed when:** no existing pin changed, the smoke test passes, the suite is green. Otherwise stop and report.

### M5-P2 — State schema
- **Objective:** typed, serialisable workflow state.
- **Files:** `schemas/state.py`; unit tests.
- **Tasks:** `TypedDict`, `WorkflowState`, enums, run-ID helper, `schema_version`, JSON round-trip.
- **Output:** validated state model.
- **Tests / evidence:** unit tests (valid/invalid states, round-trip, determinism).
- **Depends on:** P0 approval (no LangGraph needed; can run alongside P1).
- **Proceed when:** tests pass; field list reviewed.

### M5-P3 — Routing and nodes (no LangGraph)
- **Objective:** node functions and the decision table as plain, testable Python.
- **Files:** `workflows/config.py`, `routing.py`, `nodes.py`, `history.py`, `configs/workflow.yaml`; unit tests.
- **Tasks:** signals; decision table; question builder; context lookups; read-only history reader; wrappers around
  M1 intake and M4 `answer_question()` with injected fakes.
- **Output:** each node callable on a state dict.
- **Tests / evidence:** one test per decision-table row and precedence; escalate-only test; memory-database hash
  unchanged; freeze differences `[]`.
- **Depends on:** P2.
- **Proceed when:** every row is covered and reviewed.

### M5-P4 — Idempotent actions
- **Objective:** A1, A3, A4 stores with action keys.
- **Files:** `tools/workflow_actions.py`; unit tests.
- **Tasks:** per-record key functions with the hash guard and `action_conflict`; the action database (schema,
  constraints, append-only and approval-evidence triggers, `BEGIN IMMEDIATE` writes, JSON-lines mirrors; §9.1–§9.2);
  run lock; result models; the deterministic M2 review-reason template and its checks (length
  limit, same ID on repeat, link to the run) against the unchanged M2 function.
- **Output:** three idempotent actions.
- **Tests / evidence:** create-once / repeat-no-op / conflicting-hash tests; multi-process concurrency tests with and
  without the run lock; trigger tests of the approval-evidence rule; exactly one M2 queue entry per run.
- **Depends on:** P2.
- **Proceed when:** tests pass; file names and record fields reviewed.

### M5-P5 — Graph and conditional routing
- **Objective:** LangGraph wiring for the routes that need no interrupt.
- **Files:** `workflows/graph.py`; integration tests.
- **Tasks:** graph builder; conditional edges from `risk_route`; dependency container; in-memory checkpointer for
  tests.
- **Output:** runs complete for `clarify`, `refuse`, `auto_log`; `human_approval` reaches `request_review`.
- **Tests / evidence:** integration test per route (R2, R5, R6).
- **Depends on:** P1, P3, P4.
- **Proceed when:** all routes reachable; suite green.

### M5-P6 — Checkpoints, approval and resume
- **Objective:** persistent interrupt, validated approval, safe resume.
- **Files:** `workflows/checkpoints.py`, `workflows/approvals.py`, `graph.py` (interrupt node); tests.
- **Tasks:** SQLite saver setup; `await_approval` interrupt; decision record and four-value binding (§7.4);
  first-decision-wins; adopt-only reconciliation (§8.1, §9.2); pending list; resume paths; schema-version check.
- **Output:** interrupt survives a restart; approve/reject paths complete.
- **Tests / evidence:** separate-process tests T-R1 to T-R7 including both crash points (R3, R4, R8); binding
  tampering tests; rejection; conflicting and repeated decisions.
- **Depends on:** P5.
- **Proceed when:** R3, R4 and R8 tests pass.

### M5-P7 — CLI, demo and acceptance tests
- **Objective:** operator interface and README acceptance evidence.
- **Files:** `scripts/workflow.py`, `tests/fixtures/workflow/`, `tests/acceptance/test_workflow_*.py`.
- **Tasks:** six CLI commands; D1–D14; scripted demo transcript (offline, fakes).
- **Output:** demo transcript; acceptance tests.
- **Tests / evidence:** all acceptance tests; transcript stored under `evaluation/reports/` (git-ignored) and
  summarised in the checklist.
- **Depends on:** P6.
- **Proceed when:** D1–D14 behave as specified.

### M5-P8 — Live demonstration: NOT PLANNED [APPROVED D7]
Offline testing and demonstration are sufficient; no paid Gemini call is made in M5. The phase number is kept so
that later references stay stable. A live run would need a new decision, a plan with request and cost caps and an
approval ID.

### M5-P9 — Documentation and regression
- **Objective:** evidence and status.
- **Files:** `docs/milestone_checklist.md` (M5 section), `docs/milestone_tracker.md`, this document (phase records).
- **Tasks:** fill the §16 table with evidence; limitations; reset and demo commands; full regression; integrity
  checks (golden, index, memory database, `.env`, ledger, freeze, Git).
- **Output:** M5 acceptance table and final report.
- **Tests / evidence:** full suite; integrity results.
- **Depends on:** P7.
- **Proceed when:** every §16 row has evidence.

---

## 18. Review decisions (2026-11-22) — all seven open questions closed

| # | Question in the first draft | Decision [APPROVED] | Where applied |
|---|---|---|---|
| D1 | Official M5 rubric unavailable | Use the README acceptance criteria | §1, §16 |
| D2 | Literal "no quality flags"? | Keep it literal: any quality flag prevents auto-logging | §6 |
| D3 | Criticality B | Always requires human review | §6 row 10, D11 |
| D4 | What an approval releases | Only the specifically approved M5 recommendation through its defined action; no procurement, work orders or unrelated external actions | §2, §7.7, §9 |
| D5 | M2 review-queue entry at interrupt | Keep it; it must be idempotent and linked to the workflow run | §9 (A2) |
| D6 | Approver identity | Typed names are acceptable for the local CLI; record name, timestamp and decision; not authentication | §7.6, §15 |
| D7 | Live demonstration | Not needed: offline testing and demonstration are sufficient; no paid Gemini calls | §2, §13, §14, §17 (P8) |

Remaining assumptions (not blocking; each is labelled where it appears): "root-cause lookup" is the `context` node
plus the manual content retrieved for the recommendation (§5); CLI command names and store file names (§7, §9); the
exact LangGraph run-time behaviour of interrupt and resume, confirmed by the P1 smoke test (the API names are
confirmed statically, §12.1, and at run time by the P1 smoke test, §20).

**Storage architecture [APPROVED 2026-11-22, with revision 3]:** SQLite database
`runtime/outputs/workflow_actions.sqlite3` is the authoritative source for action records and approval decisions;
transactions, primary keys and constraints enforce consistency; JSON-lines files are human-readable mirrors only and
are always recoverable from SQLite (§9.1). The existing M2 review queue is handled as a separately recoverable append
after a transactional SQLite record (§9.1).

---

## 19. Changes in revision 2 (2026-11-22)

| Section | Change |
|---|---|
| Status, labels | Marked revision 2; review decisions D1–D7 referenced |
| §1 | Acceptance basis is the README (D1); list of undefined points updated with their resolutions |
| §2 | Out of scope: unrelated external actions (D4), any paid or live Gemini call (D7), approver authentication (D6) |
| §6 | Row 10 reason code renamed `criticality_b_requires_review` (D3); literal quality-flag rule recorded as approved (D2); **new safe-default table** for unknown, contradictory and uncomputable conditions, and the "positive proof" rule for auto-log |
| §7 | **Approval binding** to run ID, record ID, recommendation hash and pending status, with a check per value; one decision per run and recommendation, first valid decision wins; what is recorded (D6); what an approval releases (D4) |
| §8 | **New §8.1** recovery when an action write succeeds but the checkpoint does not (failure-point table, reconciliation step); **new §8.2** separate-process restart tests T-R1 to T-R7 with two crash points |
| §9 | Action keys for A1 and A3 changed from (record, hash) to **per record with the hash as a guard** (`action_conflict`), closing a duplicate path after checkpoint loss; duplicate protection for the auto-log in five situations; duplicate protection and run linkage for the M2 review queue (D5) without editing M2; list of records never created (D4) |
| §10 | **New §10.1** verification that the M4 frozen baseline stays unchanged (what is fingerprinted, which checks, when) |
| §13 | Added test groups: separate-process restart, approval binding, duplicate protection, safe defaults; no Gemini call (D7) |
| §14 | Offline demonstration only (D7); new scenarios D11–D14 |
| §15 | Risk rows updated for the above; cost risk removed (D7) |
| §16 | Evidence rows reference the new tests; completion also requires the §10.1 checks |
| §17 | Baseline checks at the start and end of every phase; P1, P4 and P6 tasks extended; P7 covers D1–D14; **P8 not planned** (D7) |
| §18 | Open questions replaced by the decision table |

### Changes in revision 3 (2026-11-22)

| Section | Change |
|---|---|
| Status | Revision 2 approved; revision 3 scope stated |
| §8.1 | Failure rows for file appends replaced by transaction rollback and mirror regeneration; reconciliation described as adopt-only with a pointer to §9.2 |
| §9 | Store column and general rules: authoritative records in a SQLite action database with database-enforced uniqueness and append-only triggers; JSON-lines files become mirrors; revision 2's lock-file proposal removed |
| **§9.1 (new)** | Atomic mechanism for concurrent CLI processes: run lock via `portalocker` (released by the OS on exit) plus `BEGIN IMMEDIATE` transactions with primary-key/UNIQUE constraints; atomic mirror regeneration; serialised call to the unchanged M2 review queue; worked example of two simultaneous decisions |
| **§9.2 (new)** | Recovery rule: no approved action without a valid, matching approval decision — database trigger, adopt-only reconciliation table (including `approval_evidence_missing`, `approval_mismatch`, `integrity_violation`), and the tests that prove it |
| §11 | `workflow_actions.py` scope updated; new `workflows/locks.py` |
| §12 | API names confirmed statically; no new package for locking or the action database; **new §12.1** dry-run result: 22 exact versions, wheel and binary review, Smart App Control assessment, proposed (unapplied) dependency and lock-file changes |
| §13 | New test groups: concurrency (with and without the run lock) and approval evidence |
| §15 | New risk rows: concurrent processes, recovery without approval, unsigned native modules, very recent releases |
| §17 | P1 installs the 22 pinned versions and checks each native module; P4 and P6 tasks and tests extended |
| §18 | Remaining assumptions updated; store-format change flagged for confirmation |

### Changes in revision 4 (2026-11-22)

| Section | Change |
|---|---|
| Status | Revision 3 and the storage architecture approved; revision 4 scope |
| §9.1 | M2 review queue: **transactional record first, recoverable append second** (replaces the revision 3 ordering in which the append happened inside the transaction before the row existed): deterministic review ID from the stable run ID via M2's `review_id_for`; reconciliation recreates a missing queue entry; table showing that no mirror or queue failure can weaken approval enforcement; tests |
| §18 | Storage architecture recorded as approved |
| **§20 (new)** | M5-P1 record |

### Changes in revision 5 (2026-11-22; approved in the P6 implementation authorization)

| Section | Change |
|---|---|
| §7.5 | Decision and approved action (A3) are written in **one transaction** by `ActionStore.record_decision`; `execute_approved` verifies and adopts instead of creating |
| §7.4 | Approval is allowed only for an **answered** recommendation; an abstained or withheld one can only be rejected; a run without any recommendation gets an explicit non-actionable abstention record that only a rejection can be bound to (§25.4) |
| §8 | Start and resume are separate operations: start never overwrites an existing run, resume never starts one (§25.5) |
| §23 | The P4 store gains exactly two methods, `record_decision` and `decision_for_run`; the statement "no function creates a decision" is replaced by "`record_decision` is the only one" |
| **§25 (new)** | M5-P6 record |

---

## 20. M5-P1 record: dependency installation and verification (2026-11-22; approved; no paid call, no Gemini call)

### 20.1 Installation

| Step | Result |
|---|---|
| Wheel directory | Present; 22 wheels; every file name, version and SHA-256 equals the approved resolution report; no unexpected file |
| Baselines before installing | 71 installed packages (identical to the dry-run inventory); 222 protected files hashed (all source, configuration, prompt, evaluation and test files, both datasets, the M4 freeze file, ledger and query caches, the memory database, `.env`, both dependency files); runtime index fingerprint; M4 freeze differences `[]` |
| Command | `python -m pip install --no-index --find-links <wheels> --only-binary=:all: -c requirements-lock.txt -r <22 pins>` — `--no-index`: nothing could be downloaded; the 71 pins as constraints; wheels only (no source build) |
| Outcome | 22 packages installed, exit 0 |
| Inventory after | 93 packages = 71 + 22; **added set equals the approved 22 exactly; removed: none; changed versions: none** |
| `pip check` | "No broken requirements found" (before and after the dependency-file update) |

Installed: aiosqlite 0.22.1, httpcore2 2.16.0, httpx2 2.16.0, jsonpatch 1.44, jsonpointer 3.10, langchain-core 1.7.6,
langchain-protocol 0.0.21, **langgraph 1.2.20**, langgraph-checkpoint 4.3.1, **langgraph-checkpoint-sqlite 3.1.3**,
langgraph-prebuilt 1.1.1, langgraph-sdk 0.4.14, langsmith 0.14.17, orjson 3.13.0, ormsgpack 1.13.0,
requests-toolbelt 1.0.0, sqlite-vec 0.1.9, tenacity 9.2.1, uuid_utils 0.19.0, websockets 17.4, xxhash 4.0.2,
zstandard 0.25.0.

### 20.2 Dependency files

- `pyproject.toml`: two lines added to `dependencies` (`"langgraph==1.2.20"`, `"langgraph-checkpoint-sqlite==3.1.3"`)
  and one comment line; CRLF line endings preserved; nothing else changed.
- `requirements-lock.txt`: 22 pin lines inserted in place (no existing line moved, changed or removed) and two header
  comment lines; 93 pins. **The lock file equals the installed environment exactly** (93 of 93 names and versions; the
  editable project itself excluded, as before).

### 20.3 Native modules and Smart App Control

Each new native module was imported in its own process: orjson, ormsgpack, xxhash, zstandard (including
`backend_c`), uuid_utils, websockets (`speedups`), and the `sqlite_vec` Python module — **all loaded; none was
blocked**. Existing native modules still load (pydantic_core, jiter, tiktoken, aiohttp, numpy, grpc, tokenizers,
yaml). No source build was performed. pip created four console launchers (`httpx2.exe`, `jsondiff.exe`,
`jsonpatch.exe`, `websockets.exe`); M5 uses none of them and nothing is run through an `.exe`. `vec0.dll` is installed
but is not loaded by the checkpointer. No Windows security setting was changed.

### 20.4 LangGraph smoke test (scratchpad script, temporary SQLite file, sockets blocked; not the M5 workflow)

A minimal graph (`classify` → conditional edge → `auto` or `await_approval` → `execute`) compiled with
`SqliteSaver(sqlite3.connect(<temp file>, check_same_thread=False))`, run as three separate operating-system
processes on the same checkpoint file:

| Process | Action | Result |
|---|---|---|
| 1 | `invoke` a low-risk and a high-risk input, then exit | Conditional edge routed low → `auto` → done (`outcome: logged`) and high → `await_approval`; `invoke` returned `__interrupt__` with the payload; state `next = [await_approval]`; 3 checkpoint rows for the thread on disk |
| 2 (new interpreter) | `get_state`, then `invoke(Command(resume={...}))` | Loaded the pending run from the file (`next = [await_approval]`, 1 pending interrupt, values intact); resumed; `execute` ran; `outcome: approved_recorded`; `next = []` |
| 3 (new interpreter) | `invoke(Command(resume=...))` again on the finished run | No node executed; final state returned unchanged |

Node executions recorded across processes: process 1 `classify`, `auto`, `classify`, `await_approval`; process 2
`await_approval`, `execute`; process 3 none. This confirms the three behaviours the design relies on: a completed
node is not run again after a restart; **the interrupted node is re-run from its start on resume** (so it must stay
free of side effects, §5); a resume on a completed run does nothing.

APIs verified on the installed versions: `StateGraph`, `add_node`, `add_edge`, `add_conditional_edges`, `compile(checkpointer=…)`,
`interrupt`, `Command(resume=…)`, `SqliteSaver`, `get_state` (`next`, `values`, `interrupts`).

LangSmith: no `LANGSMITH_*` or `LANGCHAIN_*` variable is set; `langsmith.utils.tracing_is_enabled()` is false; **0
network attempts** in all three processes (sockets blocked and counted). No cloud tracing was configured.

### 20.5 Regression and integrity after installation

| Check | Result |
|---|---|
| Full offline suite | **2,998 passed, 0 failed, 3 xfailed, 32 deselected** (identical to the pre-installation baseline) |
| M4 offline evaluations re-run | Identical numbers: abstention 0.909 / 1.00, citation 0.978 / 0.774, poison withheld 14/14 and blocked 14/14, PDF 78/78 pages, Markdown 27/28 vs PDF 26/28; 0 network attempts |
| Protected files (222) | Only `pyproject.toml` and `requirements-lock.txt` differ from the pre-installation baseline; **no source, configuration, prompt, evaluation or test file changed** |
| M4 freeze | Differences `[]` before and after |
| Runtime Qdrant index | Fingerprint unchanged; 135 points |
| M3 memory database | 429 plant records, 0 user records, integrity check ok, file hash unchanged (`F06B59FA…`) |
| Golden set, ledger, caches, `.env`, backup ZIP | Golden `D64622A5…` unchanged; ledger 138 entries, chain verified, $0.0755404 / 124 requests (no new entry); caches and `.env` unchanged; ZIP intact |
| Git | Nothing staged, committed or pushed; HEAD `7e43b8b` |

### 20.6 Limitations and notes

- The smoke test proves the library behaviour, not the M5 workflow; nothing under `src/capstone/workflows/` or
  `schemas/state.py` has been implemented.
- Unsigned native modules loaded on this machine today; Smart App Control decisions are reputation-based and are not
  guaranteed on another machine.
- The installed wheels came from the scratchpad copy verified against the report; a fresh machine reproduces the
  environment with `python -m pip install -r requirements-lock.txt`.
- The lock-file header still names "M1-M3" in its first line; the M5 addition is recorded in two new header lines.

**M5-P1 status: COMPLETE.**

---

## 21. M5-P2 record: typed workflow state (2026-11-22; offline; no model call)

### 21.1 Files

| File | Status | Content |
|---|---|---|
| `src/capstone/schemas/state.py` | implemented (was a 4-line scaffold stub) | Enums, component models, `WorkflowStateDict`, `WorkflowState`, `run_id_for`, `recommendation_hash`, `initial_state`, `validate_state`, `to_graph_state` |
| `tests/unit/test_workflow_state.py` | new | 83 tests |

No other source file changed. The module imports (without modifying) M1 `MaintenanceEvent`, `QualityFlagCode`,
`ResultStatus`, `AssetCode`, `ASSET_TAG_PATTERN` and M2 `REVIEW_ID_PATTERN`. It does no I/O, calls no model and
decides no route.

### 21.2 Design as implemented

- **Two representations (design §4):** `WorkflowStateDict` — a `TypedDict` of plain JSON values, the LangGraph channel
  type stored in checkpoints; `WorkflowState` — a frozen Pydantic model (`extra="forbid"`, the repository's schema
  convention) that validates the dict at node boundaries. `to_graph_state()` returns fresh containers on every call
  (no shared mutable defaults; model fields are tuples).
- **Enums:** `Route` (clarify, refuse, auto_log, human_approval), `ApprovalStatus` (not_required, pending, approved,
  rejected), `Decision` (approve, reject), `RunStatus` (running, awaiting_approval, completed, failed), `Outcome`
  (clarification_requested, refused, logged, approved_recorded, rejected), `RecommendationStatus` (answered,
  abstained, refused), `ActionType` (log_minor_issue, request_human_review, approved), `ActionStatus` (created,
  existing).
- **Fields (24):** `schema_version`, `run_id`, `record_id`, `event_id`, `raw_record`; `intake_status`,
  `intake_errors`, `event`; `asset`, `quality_flags`, `sensor_summary`, `history`; `question`, `recommendation`,
  `recommendation_hash`; `route`, `risk_reasons`; `approval_status`, `approval`; `actions`; `status`, `outcome`,
  `errors`, `usage`.
- **Addition to the §4 table:** each action entry carries an explicit `status` (`created` / `existing`) instead of the
  boolean `created` sketched in §4, plus `recommendation_hash` and (for the review request) `review_id`. An
  `action_conflict` is an error on a failed run, not an action status, because nothing is written.
- **Identity:** `run_id = "RUN-" + first 12 hex digits (upper case) of sha256(record_id)`; a state whose `run_id`
  does not belong to its `record_id` is invalid. `record_id` only has to be a usable identifier (1–100 letters,
  digits, `.`, `_`, `-`): a record that is not a valid intake record still gets a run, and M1 intake then fails it
  into the clarify route.

### 21.3 Validation rules (each has at least one test)

| Group | Rule |
|---|---|
| Schema | `schema_version` must equal 1 and is checked before anything else; unknown fields are rejected; every enum value is closed |
| Identity | `run_id` belongs to `record_id`; `raw_record` is a plain-JSON object (no NaN, no non-JSON types) whose `record_id`, if present, equals `record_id` |
| Intake | no status → no event, no errors; `ok` → event present, no errors, `event.record_id == record_id`, `event_id == event.event_id`; `failed` → no event and at least one error |
| Context | findings need the asset lookup and an event; `asset.asset_tag` equals the event's; an unknown asset has no criticality; criticality is A, B or C; `quality_flags` equals the event's flag codes exactly, without repeats; history ≤ 50 items; summaries are plain JSON |
| Recommendation | needs its question; `recommendation_hash` must equal the hash of the stored recommendation (any change to the text breaks it); `answered` needs text and at least one citation and has no reason; `abstained`/`refused` need a reason code |
| Route | a route needs at least one reason code (no repeats) and an approval status; no route → no reasons and no approval fields |
| **Auto-log proof** | `auto_log` is valid only with a known criticality-C asset, no quality flag, an answered recommendation and no safety category (the state-level half of the positive-proof rule of §6; routing adds the signals the state does not hold) |
| Approval | clarify, refuse and auto_log take no approval; human_approval is pending (no decision yet), approved or rejected; approved/rejected need the decision, the decision must agree with the status and be **bound to this `run_id`, `record_id` and `recommendation_hash`** |
| Decision | approver 1–100 characters without control characters; timezone-aware timestamp; a rejection needs a note; unknown fields rejected |
| Actions | no repeated action key or action type; each action belongs to this record and, if it carries a hash, to this recommendation; `log_minor_issue` only on auto_log; `request_human_review` only on human_approval and with a well-formed M2 review ID; **an `approved` action is invalid unless the approval status is approved** (state-level mirror of §9.2) |
| Status | completed ⇔ an outcome is set; failed needs an error; awaiting_approval needs the human_approval route, a pending approval and the review request; each outcome must match its route and its evidence (`logged` → log action; `approved_recorded` → approval and approved action; `rejected` → rejection and no approved action) |

`initial_state(raw_record)`: deep-copies the record (the caller's object is never modified), requires a JSON object
with a usable `record_id`, and returns a complete, valid state in `running` status with every list empty. All
failures raise `StateError` with the reasons.

### 21.4 LangGraph serialization compatibility

- `to_graph_state()` output is plain JSON at every stage (`json.loads(json.dumps(x)) == x`).
- States at six stages (initial, intake, context, recommendation, awaiting approval, approved) round-trip unchanged
  through LangGraph's checkpoint serializer (`JsonPlusSerializer.dumps_typed` / `loads_typed`) and still validate.
- A fully populated state is written through `SqliteSaver` by a one-node pass-through graph (test only, not the M5
  workflow), the connection is closed, and a **second connection** to the same file reads the identical state back;
  it validates, with the approval still bound to the recommendation hash.
- A `MaintenanceEvent` survives the JSON round trip unchanged (verified before implementation and inside these tests).

### 21.5 Verification

| Check | Result |
|---|---|
| New tests | 83 passed |
| Related schema tests (M1 intake schema and agent, M2 tool schemas) with the new tests | 537 passed |
| Full offline suite | **3,081 passed, 0 failed, 3 xfailed, 32 deselected** (was 2,998; +83) |
| Protected files (222 hashed before P1) | Changed: `pyproject.toml`, `requirements-lock.txt` (P1) and `src/capstone/schemas/state.py` (P2, the scaffold stub); nothing else |
| M4 freeze | Differences `[]` (`schemas/state.py` is not a fingerprinted file) |
| Runtime index / memory database / golden / ledger | 135 points, fingerprint unchanged / 429 plant records, hash unchanged / `D64622A5…` / 138 entries, chain verified |
| Network / paid calls | 0 |

### 21.6 Limitations

- The state validates what it can see. The remaining safety signals for auto-log (safety terms, cited safety
  documents, the escalate-only M1 assessment, uncomputable signals) belong to the routing function (P3).
- `raw_record` is stored as received, including any answer-key fields a test record may carry; M1 `parse_intake`
  drops them before any model call and routing never reads them.
- Bounds (text 4,000 characters, 50 list items, 50 history items) are implementation choices, not README
  requirements.

**M5-P2 status: COMPLETE.**

---

## 22. M5-P3 record: node functions and the deterministic risk decision (2026-11-22; offline; no model call, no paid call)

### 22.1 Files (all new; no existing source file changed)

| File | Content |
|---|---|
| `configs/workflow.yaml` | Escalate-only routing lists (safety document slugs, safety terms, identity-conflict flags, triage escalation priorities), context limits, question bound. New file; no existing configuration file changed |
| `src/capstone/workflows/config.py` | Strict loader (`WorkflowConfig`, `load_workflow_config`): unknown keys, wrong types and out-of-range values are errors |
| `src/capstone/workflows/routing.py` | `Signals`, `compute_signals`, `decide` (the 12-row table), `decide_route`, `contains_safety_term`, the 13 approved reason codes |
| `src/capstone/workflows/history.py` | `PlantHistoryReader`: read-only (`mode=ro`, `query_only`) access to plant-namespace records |
| `src/capstone/workflows/nodes.py` | `WorkflowDeps`, `intake_node`, `context_node`, `recommend_node`, `risk_route_node`, `merge`, `build_question`, `to_recommendation` |
| `tests/unit/test_workflow_routing.py` (90), `tests/unit/test_workflow_history.py` (8), `tests/integration/test_workflow_nodes.py` (51) | 149 tests |

No LangGraph import in any P3 module; no checkpoint, approval, action, review-queue write or log write. `graph.py`,
`checkpoints.py` and `approvals.py` are still scaffold stubs.

### 22.2 Nodes as implemented

Each node takes the graph-state dict and a `WorkflowDeps` container and returns a partial update; `merge` applies it
and validates the whole state. A node whose result is already in the state returns `{}` (re-running costs nothing and
cannot change a decision). Nodes never raise for bad data or failing dependencies: they record a `WorkflowError`
(node, kind, short redacted detail).

| Node | Reuses (unchanged) | Behaviour |
|---|---|---|
| `intake_node` | M1 `IntakeAgent.process` | Deep-copies the record; ok → typed `MaintenanceEvent` in the state, identity preserved; an M1 rejection, a failed extraction, an exception, or an event for a different record → failed intake (clarify). The M1 provisional triage stays inside the event and is escalate-only. Usage accumulated |
| `context_node` | M2 `MockApiRepository.get("assets", …)`, `ToolRegistry.execute("get_sensor_history", …)`; M3 via `PlantHistoryReader` | Asset known/unknown and criticality from the register; quality flags copied from the event; compact sensor summary; newest plant-history records. Unknown asset → no lookups. Register failure, unusable criticality, a class-code disagreement between register and record, unavailable sensor history or plant history → recorded errors |
| `recommend_node` | M4 `answer_question` with the injected retriever, reranker, model and config | Deterministic question `"<asset tag>: <record text, bounded>. What are the probable causes and the recommended corrective actions for this equipment?"`; maps the result to a `Recommendation` preserving wording and citations exactly; computes the hash. Skipped (no model call) when rows 1–3 will clarify anyway |
| `risk_route_node` | — | Applies the table once; pure |

### 22.3 The decision table as implemented (`routing.decide`; identical to §6)

| Row | Condition (signal) | Route | Reason code |
|---|---|---|---|
| 1 | `intake_failed` | clarify | `intake_failed` |
| 2 | `asset_unknown`; or criticality not A/B/C (missing, or asset lookup not available) | clarify | `unknown_asset`; `unknown_criticality` |
| 3 | `identity_conflict` (`ASSET_CODE_TAG_MISMATCH`, `TEXT_ASSET_MISMATCH`) | clarify | `asset_identity_conflict` |
| 4 | `request_refused` (recommendation status refused) | refuse | `unsafe_or_refused_request` |
| 5 | criticality A | human_approval | `criticality_a` |
| 6 | `safety_category` or `safety_document_cited` or `safety_terms` | human_approval | `safety_recommendation` |
| 7 | `llm_triage_escalation` | human_approval | `triage_escalation` |
| 8 | `any_quality_flag` | human_approval | `data_quality` |
| 9 | `no_recommendation` (missing, abstained, withheld, M4 clarification, model error) | human_approval | `uncertain_no_recommendation` |
| 10 | criticality B | human_approval | `criticality_b_requires_review` |
| 11 | criticality C **and** no quality flag **and** every safety signal computed and false **and** recommendation answered **and** nothing uncomputable | auto_log | `minor_c_asset` |
| 12 | anything else | human_approval | `default_safe` |

Rows 1–4 are checked in order and return at once. Rows 5–10 are all evaluated: every matching reason code is recorded
in row order, the first decides the reported row, and `default_safe` is appended when any signal was uncomputable.
Approval status is `pending` for human_approval and `not_required` otherwise.

Signals: `safety_category` = M4's safety classifier on the recommendation's question (via the result) or on the
record's own text (`None` when there is no usable text); `safety_document_cited` = a citation of `lockout-tagout` or
`permit-to-work`; `safety_terms` = whole-word, case-insensitive match of the approved list (hyphen and space treated
alike); `llm_triage_escalation` = M1 assessment `safety_critical`, `requires_permit` or priority P1 (`False` when no
assessment was produced: absence adds nothing, and nothing in the assessment can remove a reason);
`lookups_complete` = no error recorded by the context or recommendation node.

### 22.4 Decisions taken during implementation (within the approved table; for review)

1. **Sanitised input.** Found by a test: when a record's text mixes an injected instruction with real content, M4's
   input guard removes the injected sentence and answers the rest (it refuses only when nothing usable remains). The
   injected text never reaches the answer model, but the answer is then based on a modified question. The node
   records `recommend / input_sanitised`, which makes `lookups_complete` false, so the event goes to human approval
   with `default_safe` and can never be auto-logged. No new row or reason code was added.
2. **Failed lookups.** Unavailable sensor history, unavailable plant history, a register/record class disagreement,
   an unusable criticality value, a model error and a rejected ungrounded answer all count as "a signal could not be
   computed" (§6 safe-default table) through the same `lookups_complete` mechanism.
3. **Asset lookup failure.** When the register itself cannot be read, no asset is stored, an error is recorded and
   row 2 clarifies with `unknown_criticality` (the literal reading of row 2: criticality missing).
4. **Ungrounded answers.** An M4 result with status answered but no text or no citation is not accepted as an
   answer: it becomes an abstention (`ungrounded_answer_rejected`) and is routed by row 9.
5. **Safety term list.** Exactly the nine approved terms. "isolate" (verb) is not in the approved list and does not
   match "isolation"; extending the list would be a design change and is noted as a limitation.

### 22.5 Verification

| Check | Result |
|---|---|
| Decision table | One test per row; precedence of rows 1–4; combined reasons for rows 5–10; **all 82,944 combinations of signal values** checked: auto-log is returned for exactly one (full positive proof) |
| Criticality | A and B never auto-log under any combination; C auto-logs only with full proof; criticality read from the real asset register (A, B, C assets) |
| Quality flags and safety signals | Any flag blocks auto-log, including informational `READINGS_ABSENT`; each safety signal and each of the nine terms escalates; whole-word matching |
| Unknown / uncomputable | Unknown asset, missing criticality, identity conflict → clarify; unusable record text, failed sensor or history lookup, model error, sanitised input → human approval `default_safe` |
| Downgrade attempts | A reassuring M1 triage (P4, not safety-critical, no permit) leaves criticality A and B routes and reasons unchanged; fields in the raw record named `route` / `approval_status` are ignored |
| Intake | Valid record; four invalid records (no model call); failed extraction; exception (no secret in the state); event for another record; answer-key fields never sent to the intake model |
| Context | Success on the real register, the real `get_sensor_history` tool and the real memory database (read-only); unknown asset; register failure; tool failure and exception; history unavailable |
| Recommendation | Real M4 pipeline with a fake embedder and fake model (cited, grounded, hash valid); refusal with SOP citation and no model call; abstention; malformed and uncited output never shown; model error; broken retrieval; M4 clarification reasons; tampered text breaks the hash binding |
| Repeatability | Same record → identical state and decision on a second run; every node is a no-op on a finished state; nodes never mutate their input |
| Read-only memory | Reader connection refuses INSERT/UPDATE/DELETE/CREATE; missing database is an error and is not created; real database byte-identical after reads; 0 sessions created; user-namespace memory never returned |
| New tests | 149 passed (90 routing/config, 8 history, 51 nodes) |
| Relevant M1–M4 tests | 296 passed (intake agent and schema, tool registry, sensor-history tool, memory long-term, RAG answer on corpus) |
| Full offline suite | **3,230 passed, 0 failed, 3 xfailed, 32 deselected** (was 3,081; +149) |
| Protected files | Of the 222 files hashed before P1, only `pyproject.toml`, `requirements-lock.txt` (P1) and `schemas/state.py` (P2) differ; P3 changed no existing file |
| M4 freeze / golden / ledger | Differences `[]` / `D64622A5…` / 138 entries, chain verified, no new entry |
| Runtime index / memory database | 135 points, fingerprint unchanged / 429 plant records, 0 user records, hash unchanged |
| Side effects | `runtime/outputs/` and `runtime/checkpoints/` still empty (no action, review request or checkpoint written); 0 network attempts; no paid call |

### 22.6 Limitations

- Nodes are not yet wired into a graph, checkpointed or connected to actions and approvals (P4–P6).
- The auto-log path was exercised end to end with a fixed benign answer; with the real M4 pipeline and fake models the
  answer depends on retrieval over fake vectors, so those tests assert grounding and routing consistency, not a
  particular route.
- The question handed to M4 contains the record's own words; the known M4 behaviours (answers withheld by citation
  validation, false asset ambiguity) therefore lead to human approval (row 9), which is safe but conservative.
- `context_node` uses one M2 tool (`get_sensor_history`). Spare-part and technician lookups are not part of the M5
  design and are left to M6's specialist agents.

**M5-P3 status: COMPLETE.**

---

## 23. M5-P4 record: idempotent action store and run lock (2026-11-22; offline; no model call, no paid call)

### 23.1 Files (all new; no existing source file changed, including the M2 `tools/actions.py`)

| File | Content |
|---|---|
| `src/capstone/tools/workflow_actions.py` | `ActionStore` (schema, the single insert path, A1/A2/A3 operations, mirrors, `reconcile`, `integrity_violations`), key functions, `review_reason`, result and error types |
| `src/capstone/workflows/locks.py` | `run_lock` (exclusive, non-blocking, `portalocker`), `RunBusy`, `lock_path` |
| `tests/unit/test_workflow_actions.py` (84), `tests/integration/test_workflow_actions_concurrency.py` (6) | 90 tests, all on temporary folders |

No graph wiring, checkpoint, approval lifecycle or CLI. The production `runtime/outputs/` folder is untouched: no
`workflow_actions.sqlite3`, mirror or review request was created there.

### 23.2 Database schema (`workflow_actions.sqlite3`, `PRAGMA user_version = 1`) — as approved in §9.1

| Table | Columns | Constraints |
|---|---|---|
| `actions` | `action_key` (PK), `action_type`, `run_id`, `record_id`, `recommendation_hash`, `decision_key`, `review_id`, `payload_json`, `created_at` | key is 64 characters; `action_type` is one of `log_minor_issue`, `request_human_review`, `approved` (no other type exists); hash is 64 characters and required except for a review request; `review_id` present exactly for a review request; `decision_key` present exactly for an approved action and references `decisions`; payload is valid JSON |
| `decisions` | `decision_key` (PK), `run_id` (UNIQUE), `record_id`, `recommendation_hash`, `decision`, `approver`, `note`, `decided_at` | `decision` is `approve` or `reject`; approver not blank; one decision per run |

Indexes: `ux_actions_one_per_record` — UNIQUE (`action_type`, `record_id`) for `log_minor_issue` and `approved`;
`ux_actions_one_review_per_run` — UNIQUE (`run_id`) for `request_human_review`.

Triggers: `actions_approved_needs_decision` — an `approved` insert aborts (`approval_evidence_missing`) unless a
decision row exists with the same `decision_key`, `run_id`, `record_id` and `recommendation_hash` and
`decision = 'approve'`; `actions_no_update`, `actions_no_delete`, `decisions_no_update`, `decisions_no_delete` — rows
are append-only.

Opening the database verifies the version and that all nine objects exist; a foreign file, another version, a
corrupt file or a missing trigger is refused (`StoreUnavailable`). Schema creation runs under `BEGIN IMMEDIATE` and
re-checks the version, so two processes initialising at once cannot both create it.

### 23.3 Action keys

| Action | Key | Guard |
|---|---|---|
| A1 `log_minor_issue` | `sha256("log_minor_issue|" + record_id)` | recommendation hash stored in the row |
| A2 `request_human_review` | `sha256("request_human_review|" + run_id)` | review ID stored in the row |
| A3 `approved` | `sha256("approved|" + record_id)` | recommendation hash and `decision_key` stored in the row |
| decision | `sha256("decision|" + run_id + "|" + recommendation_hash)` | — |

Keys never include time or randomness. The review ID is M2's own `review_id_for(reason, asset_tag)` applied to the
fixed template `Workflow run <run_id> (record <record_id>): human approval required - <reason codes>.`, so it is a
stable function of the run.

### 23.4 Idempotency (one insert path)

All three actions go through one function: `BEGIN IMMEDIATE` → `INSERT` → `COMMIT`. There is no existence check
before the insert. If a uniqueness constraint fails, the existing row is read: identical identity and guard →
returned with `created = False` (the state records `existing`); anything different → `ActionConflict`
(`action_conflict`), nothing written, the existing record attached to the error. `approval_evidence_missing` from
the trigger → `ApprovalEvidenceMissing`. Any other constraint failure → `ActionRejected`.

`log_minor_issue` accepts only a valid state routed to `auto_log` with no recorded error, and **re-applies the
approved routing table** (`routing.decide_route`) to that state: the action is refused unless the table itself
returns `auto_log` with the same reasons. The store therefore makes no risk decision of its own; a well-formed state
that merely claims `auto_log` (for example one whose record text asks to skip the lockout, or whose recommendation
mentions a permit) is rejected.

### 23.5 The M2 review queue (unchanged M2 code and file format)

1. `request_review` inserts the `request_human_review` row (one per run) with the precomputed review ID.
2. It then calls the unchanged M2 `request_human_review` with exactly that reason and asset tag. Because the M2
   store does its own read-then-append (and refuses to load if a line is duplicated), the call is made while holding
   the action database's write lock (`BEGIN IMMEDIATE` with no write), which serialises it across processes and is
   released automatically if the process dies.
3. A queue failure does not undo step 1: the result carries `mirror_ok = False` and an error code; the SQLite row
   stands. The returned review ID must equal the recorded one (`review_id_mismatch` otherwise).
4. `review_request(run_id)` answers from SQLite only. The queue file is never read to decide anything.

### 23.6 Mirrors, reconciliation and crash recovery

- `maintenance_log.jsonl`, `approved_recommendations.jsonl`, `approval_decisions.jsonl` are regenerated from the
  database: temporary file, flush, fsync, atomic `os.replace`; unchanged content is not rewritten; an empty table
  does not create a file but does correct a stale one. A mirror failure never raises: the action result reports
  `mirror_ok = False`.
- `reconcile(run_id=None)` regenerates the mirrors and, for every recorded review request (or one run), repeats the
  M2 call so that a missing queue line is recreated; it reports what it wrote, what it recreated, errors and
  integrity violations. It contains no insert into `actions` or `decisions`.
- `integrity_violations()` lists approved rows without a matching approve decision (only possible if the file was
  altered outside the module); they are reported, never repaired.

### 23.7 Run lock

`run_lock(lock_dir, run_id)`: exclusive, non-blocking `portalocker` lock on `<lock_dir>/<run_id>.lock`; a second
holder gets `RunBusy` immediately; released at the end of the block, when the block raises, and by the operating
system when the process is killed. The run ID must match the run-ID pattern, so a path is never built from free
text. Observation from the tests: after a kill on Windows the release is prompt but not instantaneous (the venv's
`python.exe` is a launcher; the interpreter holding the lock ends a moment later), so callers should treat `RunBusy`
as "try again", which is its documented meaning.

### 23.8 Decisions taken during implementation (for review)

1. **No decision-writing API in P4.** The `decisions` table and its triggers exist, and
   `record_approved_recommendation` exists at persistence level, but nothing in this module can insert a decision;
   that is the P6 approval lifecycle. Tests insert decision rows with direct SQL only to exercise the trigger.
2. **Routing re-check inside `log_minor_issue`** (§23.4) — an addition to §9 that enforces "the persistence layer
   makes no independent risk decision".
3. **M2 append under the database write lock** (§23.5 step 2) — the mechanism for the serialisation §9.1 asked for.
4. **`decision_key` is a foreign key** to `decisions`, in addition to the trigger.

### 23.9 Verification

| Check | Result |
|---|---|
| Initialisation | Schema created once; idempotent; exactly nine objects; foreign, newer-version, corrupt and trigger-less databases refused |
| Constraints and triggers | 11 invalid action rows, 8 invalid decision rows, review-ID rules, four uniqueness rules, UPDATE and DELETE on both tables: all refused by the database |
| Atomic transactions | An exception inside a transaction, and a constraint failure on the second of two inserts, leave no row |
| Keys | Stable per record or run; independent of time and of the recommendation hash; distinct across types |
| A1 | One record; five repeats (also from a second store instance at a later clock time) return the existing record; a different hash → conflict, nothing written; ten invalid, contradictory or forged states rejected with nothing written |
| A2 | Row plus one queue line in the exact M2 format, accepted by M2's own reader; repeats never duplicate; IDs stable per run and distinct between runs; non-pending states rejected |
| Queue and mirror failures | Unwritable queue → row stands, `mirror_ok` False, approved action still refused; unwritable mirror → action stored and still idempotent; both repaired by `reconcile` |
| Crash after commit | A subprocess is terminated after the SQLite commit and before the mirror (A1) or the queue line (A2): the row exists, the mirror or line does not; the re-run adopts the row, `reconcile` recreates the mirror or line once; repeated reconciliation changes nothing |
| Forgery | A forged queue line and forged mirror lines create no action, no decision and no review request; stale forged mirrors are overwritten |
| Approval evidence | Approved action refused with no decision, a reject decision, and an approval for another hash, record or run; written once with the matching approval; refused for non-approved states; `reconcile` never creates a decision or an approved action; tampering detected and reported |
| Concurrency (real processes) | 8 processes logging the same issue → 1 created, 7 existing, 1 row, 1 mirror line; 8 processes with four different recommendations → 1 winner, same-hash racers adopt, others conflict, 1 row; 8 review requests → 1 row, 1 queue line, M2 reader still accepts the file; with the run lock → exactly 1 record and the other processes report busy; repeated races stay at 1 record. The P4 test set was run three times in a row: 90 passed each time |
| Run lock | Exclusive; released on exit and on exception; invalid run IDs rejected without creating a file; second process busy; lock of a killed process released |
| New tests | 90 passed (84 unit, 6 multi-process) |
| P2 + P3 + P4 tests | 322 passed |
| Relevant M1–M4 tests (review, action, audit, tool registry and runner) | 424 passed |
| Full offline suite | **3,320 passed, 0 failed, 3 xfailed, 32 deselected** (was 3,230; +90) |
| Protected files | Of the 222 files hashed before P1, only `pyproject.toml`, `requirements-lock.txt` (P1) and `schemas/state.py` (P2) differ; `tools/actions.py` (M2) is byte-identical |
| M4 freeze / golden / ledger | Differences `[]` / `D64622A5…` / 138 entries, chain verified |
| Runtime index / memory database | 135 points, fingerprint unchanged / 429 plant records, hash unchanged |
| Production side effects | `runtime/outputs/` and `runtime/checkpoints/` contain only `.gitkeep`: no action, decision, review request, mirror, lock or checkpoint was created outside temporary test folders; 0 network attempts |

### 23.10 Limitations

- The store is not yet called by any node or graph (P5), and decisions cannot yet be recorded (P6).
- A queue line that someone else appends to the M2 file between a workflow's two steps is not the workflow's to
  remove; the M2 file remains a shared, human-readable queue and is never authoritative.
- If the M2 queue file is damaged so that M2 refuses to read it, `request_review` and `reconcile` report the error
  code and leave the file alone; repairing the M2 file is a manual step.
- SQLite locking relies on a local file system; the database is not intended for a network share.

**M5-P4 status: COMPLETE.**

---

## 24. M5-P5 record: LangGraph workflow wiring (2026-11-22; offline; no model call, no paid call)

### 24.1 Files

| File | Status | Content |
|---|---|---|
| `src/capstone/workflows/graph.py` | implemented (was a 4-line scaffold stub) | `GraphDeps`, `build_graph`, `run_record`, `select_branch`, `ROUTE_TO_NODE`, the four terminal nodes, the node guard |
| `tests/integration/test_workflow_graph.py` | new | 49 tests |

No P2 rule, P3 routing or node logic, P4 schema or key rule was changed. `checkpoints.py` and `approvals.py` are still
scaffold stubs.

### 24.2 Graph structure (LangGraph 1.2.20, `StateGraph(WorkflowStateDict)`, compiled without a checkpointer)

```
START -> intake -> context -> recommend -> risk_route --+-- clarify --------> END
                                                         +-- refuse ---------> END
                                                         +-- auto_log -------> END   (P4 log_minor_issue)
                                                         +-- request_review -> END   (P4 request_review; approval pending)
```

| Node | Calls | Result in the state |
|---|---|---|
| `intake`, `context`, `recommend`, `risk_route` | The P3 functions `intake_node`, `context_node`, `recommend_node`, `risk_route_node`, unchanged | As in §22 |
| `clarify` | nothing | `completed`, outcome `clarification_requested` |
| `refuse` | nothing | `completed`, outcome `refused` |
| `auto_log` | `ActionStore.log_minor_issue(state)` | action entry (`created` or `existing`), `completed`, outcome `logged`; a store error → `failed` |
| `request_review` | `ActionStore.request_review(state)` | action entry with the review ID, status `awaiting_approval`, approval still `pending`, no outcome; a store or queue error → `failed` |

Edges: `START → intake`; after `intake`, `context` and `recommend` a conditional edge continues to the next node or
goes to `END` if the run is already `failed`; after `risk_route` the conditional edge `select_branch`; every terminal
node → `END`. The await-approval, execute-approved and record-rejection nodes of §3 are **not** in the graph: they
belong to P6.

### 24.3 Conditional routing

`select_branch(state)` returns `ROUTE_TO_NODE[state["route"]]` — `clarify → clarify`, `refuse → refuse`,
`auto_log → auto_log`, `human_approval → request_review` — and `END` for a failed run or a missing or unknown route.
It reads only the typed `route` field written by the P3 decision table; no text produced by a model is consulted
(tested with a state whose recommendation text and raw record both say "auto_log"). No route was added.

### 24.4 Safety properties of the wiring

- **Node guard.** Every node runs inside a wrapper that validates the merged state with the P2 model. An unexpected
  exception, or an update that would make the state contradictory, ends the run as `failed` with
  `node_exception` (exception type only; no message text). A `risk_route` result without a known route is
  `route_missing`.
- **Side effects only through P4.** `graph.py` imports no `sqlite3`, opens no file and appends to no queue; a source
  test enforces this, and that it contains no `interrupt`, `Command`, `SqliteSaver`, checkpointer, decision or
  approved-action call.
- **Failures are not successes.** `ActionRejected`, `ActionConflict`, `StoreUnavailable` → `failed`, no outcome, no
  action entry. A review request whose queue line could not be written → `failed` with `review_queue_unavailable`
  (the SQLite row exists, the approval stays `pending`, the run is **not** presented as awaiting approval); running
  the record again once the queue is writable reaches `awaiting_approval` with the action marked `existing`.
  A mirror problem after a stored log entry keeps `logged` and records `mirror_unavailable`.
- **Run lock.** `run_record` holds the P4 run lock for the whole invocation and releases it on success, failure and
  exception; a busy run raises `RunBusy` and changes nothing.
- **Construction does nothing.** `build_graph` makes no model call, lookup or action and creates no file.

### 24.5 Human-approval boundary (P5 stops here)

After `request_review` the graph ends with `status = awaiting_approval`, `approval_status = pending`,
`approval = None`, `outcome = None`. There is no interrupt and no resume, the `decisions` table stays empty, no
`approved` action exists and no approved-recommendation mirror is written; every human-review test asserts this.
Nothing in P5 can approve or reject a run.

### 24.6 Note on repeated invocation without checkpoints

Until P6 adds the checkpointer, `run_record` starts every invocation from the initial state, so the model-backed
nodes run again. Actions are still never duplicated (P4): the same recommendation → the existing record (`existing`);
a different recommendation for the same record → `failed` with `action_conflict` and the stored record untouched.
With checkpoints (P6) completed nodes will not run again.

### 24.7 Verification

| Check | Result |
|---|---|
| Structure | Exactly the eight designed nodes; the designed edges; `ROUTE_TO_NODE` has the four approved routes; no checkpointer; construction creates nothing |
| All 12 table rows through the graph | Parametrised over rows 1–12: the final route and reason codes equal the P3 decision (row number re-derived from the final state), the terminal status and outcome are as designed, the expected action type (or none) is in the state and in the database, the queue has a line only for human approval |
| Clarification | Invalid record, unknown asset, identity conflict, unreadable asset register → `clarification_requested`, no action, the action database is not even created |
| Refusal | Unsafe request → `refused` with the SOP citation, no model call, no action |
| Human review | Criticality A and B, lockout and permit wording, cited permit standard, quality flag, triage escalation, abstained, withheld, M4 clarification, sanitised input, ungrounded answer, failed lookup → one review request, pending |
| Auto-log | Verified minor criticality-C event → one `log_minor_issue` row and one mirror line |
| Repeats | Same record four times → one row, later runs `existing`; a different recommendation → `action_conflict`, stored hash unchanged; a review run four times → one row and one queue line |
| Failures | Unusable action database; unwritable review queue (then retried successfully); mirror failure; exception in each of the four P3 nodes; contradictory node update; missing route; a forced `auto_log` for a lockout recommendation rejected by the store |
| Entry point | Records without a usable ID start nothing; a busy run is refused and changes nothing; the lock is released after success and failure; the input record is never modified; final states are plain JSON and validate |
| Node order | `intake, context, recommend, risk_route, auto_log` and `…, request_review` observed with `stream` |
| New tests | 49 passed |
| P2–P5 tests | 371 passed |
| Relevant M1–M4 tests | 213 passed (intake agent, tool registry, sensor history, memory, RAG answer on corpus) and 193 passed (review-related unit tests) |
| Full offline suite | **3,369 passed, 0 failed, 3 xfailed, 32 deselected** (was 3,320; +49) |
| Protected files | Of the 222 files hashed before P1, the M5 changes are `pyproject.toml`, `requirements-lock.txt` (P1), `schemas/state.py` (P2) and `workflows/graph.py` (P5, the scaffold stub); no M1–M4 file changed |
| M4 freeze / golden / ledger | Differences `[]` / `D64622A5…` / 138 entries, chain verified |
| Runtime index / memory database | 135 points, fingerprint unchanged / 429 plant records, hash unchanged |
| Production folders | `runtime/outputs/` and `runtime/checkpoints/` contain only `.gitkeep`; no action, decision, review request, lock or checkpoint outside temporary test folders; 0 network attempts |

### 24.8 Limitations

- No persistence between invocations yet: a run that stopped at `awaiting_approval` cannot be continued until P6.
- The graph has no clarification dialogue: `clarify` ends the run and reports what is missing.
- The graph is a library object (`build_graph`, `run_record`); the CLI is P7 and the API is M8.

**M5-P5 status: COMPLETE.**

---

## 25. M5-P6 record: persistent checkpoints, human approval and resume (2026-11-22; offline; no model call, no paid call)

### 25.1 Files

| File | Status | Why |
|---|---|---|
| `src/capstone/tools/workflow_actions.py` | changed (additions only) | `record_decision(state, decision)` and `decision_for_run(run_id)`; result types `StoredDecision`, `DecisionResult`; errors `DecisionRejected`, `DecisionConflict`. The single `INSERT INTO actions` statement moved into a helper shared by the existing insert path and the new method. Schema, constraints, triggers, keys and the behaviour of every existing method are unchanged |
| `src/capstone/workflows/approvals.py` | implemented (was a 4-line stub) | Nodes `await_approval`, `execute_approved`, `record_rejection`; the approval request shown to the approver; the no-recommendation record; evidence verification |
| `src/capstone/workflows/checkpoints.py` | implemented (was a 4-line stub) | SQLite checkpoint file, safe opening and loading, `start_run`, `resume_run`, `decide_run`, `load_run` |
| `src/capstone/workflows/graph.py` | changed | Three approval nodes and their edges; `build_graph(deps, checkpointer=None)`; the node guard lets the approval interrupt through; `request_review` adds the no-recommendation record when needed; `run_record` (no persistence) returns the state at the interrupt |
| `tests/unit/test_workflow_decisions.py` | new | Store-level decision tests |
| `tests/integration/test_workflow_approval.py` | new | Checkpoint, start/resume, approval and rejection in one process |
| `tests/integration/test_workflow_recovery.py`, `tests/integration/workflow_process_driver.py` | new | Restart, crash and race tests with real processes; the driver is test-only (not a CLI) |
| `tests/unit/test_workflow_actions.py` | 1 test replaced by 2 (decision 1) | `test_this_module_has_no_way_to_create_a_decision` → `test_record_decision_is_the_only_decision_writing_path` and `test_the_read_and_reconcile_methods_contain_no_decision_write` |
| `tests/integration/test_workflow_graph.py` | 3 tests updated (decision 4) | Graph structure (new nodes and edges), node order (the run now stops at the interrupt), and the source test (renamed; `checkpointer=` is allowed, decision writing and direct writes still forbidden). Every routing, risk, action-store, idempotency and failure test is unchanged and passes |

Not changed: P2 state model, P3 nodes and routing, the P4 schema, M1–M4, configuration files.

### 25.2 The decision transaction (P4 store)

`record_decision` is the only code that writes a decision (one `INSERT INTO decisions` statement in the whole source
tree; a test enforces it). Order of work:

1. Validate the state (P2) and the decision (`ApprovalDecision`: `approve`/`reject`, approver, note, time zone; a
   rejection needs a non-blank reason).
2. Refuse unless: the state is a pending `human_approval` state that has not failed; the decision names this run and
   this record; the hash **recomputed from the stored recommendation** equals the state's hash and the decision's
   hash; a review request for the run exists in the database; and, for an approval, the recommendation is `answered`.
3. One `BEGIN IMMEDIATE` transaction: insert the decision; for an approval insert the approved action (the P4 trigger
   checks it against the decision row inserted one statement earlier); commit. Any failure rolls back both.
4. If the decision already exists: the same decision with the same binding returns the existing records
   (`created = False`, the first approver and timestamp stand); a different one raises `DecisionConflict`.
5. Regenerate the JSON-lines mirrors (not authoritative).

A rejection writes the decision only. `reconcile` is unchanged and contains no decision write (tested).

**Rollback evidence (all executed):** a database trigger that refuses the action insert → the decision row is gone
and the same approval succeeds afterwards; an `IntegrityError`, an `OperationalError` and an arbitrary exception
raised between the two statements (with the decision visible inside the open transaction) → no row; an action that
does not match its decision → refused by the P4 trigger, no row; a process killed with `os._exit` between the two
statements → the next process finds no decision and no mirror line, and the approval then succeeds once.

### 25.3 Graph

```
... -> request_review --(failed)--> END
            |
            v
      await_approval  == interrupt: the state is saved, the process may exit ==
            |  (resumed only after a decision is in the action database)
            +-- approved --> execute_approved --> END   outcome approved_recorded
            +-- rejected --> record_rejection --> END   outcome rejected
            +-- failed ----> END
```

- `await_approval` writes nothing before the interrupt. After it, the value passed to `resume` is **not used**: the
  node reads the decision of the run from SQLite and checks run, record and recomputed hash. No decision →
  `failed / approval_evidence_missing`; a decision that does not match → `failed / approval_binding_mismatch`.
- `execute_approved` verifies the stored `approve` decision again, then calls the unchanged P4
  `record_approved_recommendation`, which finds the record written with the decision (`existing`).
- `record_rejection` verifies the stored `reject` decision and closes the run; nothing is released.
- No edge leads to `execute_approved` except from `await_approval` (tested).

### 25.4 What can be approved

| Recommendation | Approve | Reject (reason required) |
|---|---|---|
| `answered` | yes | yes |
| `abstained` (insufficient evidence, withheld by validation, M4 clarification) | refused | yes |
| none generated (the answer step failed) | refused | yes |

For the last row P3 is unchanged (it still produces no recommendation). `request_review` then stores the fixed record
`{status: abstained, reason: no_recommendation_generated, text: "", citations: []}` and its hash, so that the
rejection has something to bind to. The approval request marks it `recommendation_generated: false`, shows no text
and lists `reject` as the only allowed decision. The P2 validator accepted this representation without change
(verified before implementation).

### 25.5 Checkpoints, start and resume

- LangGraph `SqliteSaver` on `<checkpoint folder>/plantguard_workflow.sqlite3` (its own file: tables `checkpoints` and
  `writes` only); `thread_id = run_id`; every invocation uses `durability="sync"`, so a node's state is on disk
  before the next node starts.
- Opening: for resume, decide and load a missing file is `RunNotFound` and is **not created**; a file that is not
  SQLite, fails `quick_check`, or holds other tables is `CheckpointUnavailable` and is not repaired or replaced.
- Loading: the stored state must validate (P2, schema version 1) and belong to the requested run, else
  `CheckpointIncompatible`. Then it is compared with the action database: a state that claims a decision or an
  approved action the database does not hold is `CheckpointInconsistent` — a checkpoint is never proof of approval.

| Operation | Run does not exist | Run waiting | Run stopped between nodes | Run finished |
|---|---|---|---|---|
| `start_run` | runs it | `RunAlreadyExists` | `RunAlreadyExists` | `RunAlreadyExists` (a `failed` run may get a new attempt only with `retry_failed=True` and only under the conditions of §25.9) |
| `resume_run` | `RunNotFound`; nothing starts | no decision on file: stays waiting, no node runs; decision on file: applied | continues from the saved state | reported as stored; no node runs |
| `decide_run` | `RunNotFound` | validated, decision stored, then resumed | refused (not waiting) unless a decision is already on file | same decision: stored outcome, no node runs; different decision: `DecisionConflict` |

All three hold the per-run lock (`RunBusy` for a second process). `decide_run` requires the caller to name the record
ID and the recommendation hash shown in the approval request; both are compared with the stored run.

### 25.6 Recovery evidence with real processes (`tests/integration/test_workflow_recovery.py`)

Every step is a separate Python process; crashes are `os._exit` at a named point.

| # | Scenario | Observed |
|---|---|---|
| 1 | Killed before the decision is stored | No decision, no action; run still waiting; `resume` runs nothing; a later decision (either kind) is accepted once |
| 1b | Killed inside the transaction, after the decision insert | SQLite rolled back: no decision; approval then succeeds once |
| 2 | Killed after the decision/action commit, before the checkpoint update | Checkpoint still `pending`, database has decision and action; a different decision is refused; `resume` applies the stored decision (`await_approval`, `execute_approved` only); second `resume` runs nothing; one decision, one action. Same for a rejection, and for repeating the same command instead of `resume` (the first record stands) |
| 3 | Killed after the decision checkpoint, entering `execute_approved` (and `record_rejection`) | `resume` runs only the unfinished node |
| 3b | Killed after the final checkpoint, before reporting | `resume`, the same command and `show` report the stored outcome; no node runs |
| 4 | Start, approve, resume in three processes | Model-backed nodes ran once, in the first process only; approval ran `await_approval`, `execute_approved`; 0 intake model calls after the first process |
| 5 | Repeated resume after completion (two more processes) and a replayed approval | 0 invocations, no node, rows unchanged |
| 6 | 6 processes approving at once | 1 decision, 1 approved action, `execute_approved` ran once; the others were busy or received the stored outcome |
| 7 | 3 approving and 3 rejecting at once | Exactly 1 decision; only the winning kind succeeds; the other kind gets `DecisionConflict` or busy. Without the run lock (8 processes on the store method): 1 created, same kind → existing record, other kind → conflict |
| 8 | Wrong or unknown run, another run's ID, wrong record, wrong hash, blank approver, blank reason | Refused; nothing written; no node runs; both runs still waiting; the correct binding is accepted afterwards |
| 9 | No recommendation / abstained | Approval refused; blank reason refused; rejection with a reason closes the run; no approved action |
| 10 | Reconciliation on a pending run, and after scenario 2 | No decision or approved action created; rows unchanged; lost mirror and lost queue line regenerated; the run is not moved |
| — | Killed after the review request is written but before its checkpoint (design T-R4); killed before it | `resume` adopts the existing request (`existing`) or writes it once; a new `start` is refused |
| — | Corrupt checkpoint file seen by a new process | `CheckpointUnavailable` for resume, approve, show and start; file untouched; nothing written |

### 25.7 Verification

| Check | Result |
|---|---|
| New tests | 133 passed (store decisions, approval/checkpoint, recovery) |
| P2–P6 tests | 505 passed |
| M1–M4 tests | Not run as a separate selection this time; all of them are part of the full suite below and passed |
| Full offline suite | **3,503 passed, 0 failed, 3 xfailed, 32 deselected** (was 3,369) |
| M4 freeze / golden / ledger | Differences `[]` / `D64622A5…` unchanged / 138 entries, chain verified |
| Runtime index / memory database | 135 points, fingerprint unchanged / 429 plant records, hash unchanged |
| Production folders | `runtime/outputs/` and `runtime/checkpoints/` contain only `.gitkeep`; 0 network attempts |

### 25.8 Limitations

- The approver name is typed text, not authentication (unchanged from §7.6); access control belongs to M8.
- There is no command line yet: `start_run`, `resume_run`, `decide_run` and `load_run` are library functions (P7).
- A run that ended `failed` cannot be resumed; it can get a new attempt only through an explicit retry (§25.9).
- Checkpoint history is kept for every step and is not pruned.
- On Windows the lock of a killed process is released by the operating system after a short delay; a command issued
  immediately after a kill can answer `RunBusy` once.

### 25.9 Retry of a failed run (hardening, 2026-11-22; approved after the P6 safety review)

**Why it exists.** A persisted run that ends `failed` is finished: `resume_run` has nothing to continue and
`start_run` refuses an existing run. Without a retry, a run that failed for a temporary reason — the review queue
file was unwritable, a register lookup raised — could never reach a human, although P5 guarantees for unpersisted
runs that running the record again succeeds once the cause is gone. `start_run(..., retry_failed=True)` restores that
guarantee. It is never the default.

**Eligibility.** All conditions are checked explicitly, under the run lock, in this order; nothing is inferred from a
database trigger.

| # | Condition | If it does not hold |
|---|---|---|
| 1 | `retry_failed=True` was passed | `RunAlreadyExists` (as for any existing run) |
| 2 | The run lock is free | `RunBusy`; nothing is read or written |
| 3 | The checkpoint file opens and is a healthy checkpoint database | `CheckpointUnavailable`; the file is not repaired or replaced |
| 4 | The stored state validates (P2, schema version 1) and is stored under its own run ID | `CheckpointIncompatible` |
| 5 | The stored state claims no decision or approved action that the action database does not hold | `CheckpointInconsistent` |
| 6 | Stored run ID and record ID equal those of the record being started, and the run ID belongs to the record ID | `RunAlreadyExists` |
| 7 | The latest checkpoint is finished (no node pending) | `RunAlreadyExists` — use `resume_run` or a decision |
| 8 | The latest state has status `failed` | `RunAlreadyExists` |
| 9 | The state carries no approval, no approved/rejected status, no outcome and no approved action entry | `RunAlreadyExists` |
| 10 | The action database has no decision for the run | `RunAlreadyExists` |
| 11 | The action database has no approved action for the run or for the record (looked up directly) | `CheckpointInconsistent` (an approved action without a decision means the database was altered) |

A refusal writes nothing: no checkpoint, no retry record, no action; the lock is released.

**What a retry is.** A new *attempt* of the same run: same record, same stable run ID, same checkpoint thread. The
attempt starts from the initial state, so the intake and recommendation steps run again. Its checkpoints are
**appended**; LangGraph never deletes or rewrites the earlier ones, and this code deletes nothing. P4 keeps actions
exactly-once: an existing review request is adopted (`existing`), one queue line exists, and if the new attempt
produces a different recommendation the attempt ends `failed` with `action_conflict` and the stored record is
untouched. A retry cannot write a decision or an approved action, and first-decision-wins is unchanged.

**Latest state versus history.** `load_run`, `resume_run` and `decide_run` work on the **latest** state, which after
an accepted retry is the new attempt's state (for example `awaiting_approval` with no errors). The failed attempt is
not in the latest state; it is in the **history**: every checkpoint of every attempt is still stored and the final
checkpoint of the failed attempt can be loaded exactly as it was.

**Audit record.** The P2 state has no field for retry history (its `errors` list is documented as node errors and is
not used for this), and LangGraph 1.2.20 does not persist caller-supplied metadata into checkpoints (verified). The
record is therefore stored in the checkpoint database itself, in the table `plantguard_retries`: created on the first
accepted retry, append-only (update and delete triggers), never touched by LangGraph, and deleted only together with
the checkpoint file it describes. No P2 change was needed.

| Column | Meaning |
|---|---|
| `retry_id` | Sequence number of the accepted request |
| `run_id`, `record_id` | The run (unchanged by the retry) and its record |
| `attempt`, `failed_attempt` | The attempt this retry starts (2 = first retry) and the attempt that failed |
| `failed_checkpoint_id` | The final checkpoint of the failed attempt, still present in the history |
| `failed_errors_json` | Node and kind of the failed state's errors |
| `accepted_at` | UTC time the retry was accepted |

The row is committed **before** the new attempt writes anything. It is an audit trail, not an authority: eligibility
is always decided from the latest checkpoint and the action database.

**Read interface.** `run_history(run_id, deps, checkpoint_dir)` returns every attempt, oldest first (`RunAttempt`:
number, checkpoint IDs, start time, final status and errors, whether it is finished, whether it is the latest, and
the `RetryRecord`s that started it). Attempts are derived from the checkpoint history (LangGraph marks each start with
an `input` checkpoint) and joined with the table. It is read-only and raises `RunNotFound` for an unknown run.

**Interrupted retries.**

| The process stops… | State afterwards | What happens next |
|---|---|---|
| after the retry record is committed, before the attempt's first checkpoint | Latest state is still the failed run; `run_history` shows attempt 2 as recorded but not started | Another retry is still allowed; it is recorded as a second request for the same attempt number |
| between two nodes of the new attempt | Latest state is `running`, not finished | A further retry is refused (not failed); `resume_run` continues and adopts any action already written |

**Tests** (`tests/integration/test_workflow_retry.py`, 26 tests, all passed; three use real processes for the
lock held by another process, retry and history read in new processes, and a process killed during a retry).

| Requirement | Test |
|---|---|
| Refused while awaiting approval | `test_retry_is_refused_while_the_run_is_awaiting_approval` |
| Refused after an approval / a rejection | `test_retry_is_refused_after_an_approval_or_a_rejection` |
| Refused for a failed run with a decision | `test_retry_is_refused_for_a_failed_run_that_already_has_a_decision`, `test_retry_is_refused_when_a_decision_exists_only_in_the_action_database` |
| Refused when an approved action exists | `test_retry_is_refused_when_an_approved_action_exists_without_a_decision` (and the approve case of the previous row) |
| Refused for corrupt checkpoint data | `test_retry_is_refused_for_a_corrupt_checkpoint_which_is_not_replaced` |
| Refused for inconsistent evidence / invalid state | `test_retry_is_refused_for_inconsistent_checkpoint_evidence`, `test_retry_is_refused_for_an_invalid_or_foreign_stored_state` |
| Refused while another process holds the lock | `test_retry_across_processes_lock_restart_and_audit_record` (real processes), `test_retry_is_refused_while_the_run_lock_is_held` |
| Never the default | `test_retry_is_never_the_default_and_a_failed_run_is_not_restarted_by_start_or_resume` |
| Accepted after a failure before any decision | `test_retry_is_accepted_after_a_failure_before_any_decision` |
| Accepted once the queue is writable; same run ID; no duplicates | `test_retry_after_a_review_queue_failure_succeeds_once_the_queue_is_writable_without_duplicates` |
| Repeated retries keep earlier checkpoints | `test_repeated_retries_preserve_every_earlier_checkpoint` |
| Audit record persisted and readable | `test_the_retry_audit_record_is_persisted_and_readable`, `test_run_history_is_read_only_and_refuses_an_unknown_run`, `test_retry_true_on_a_run_that_does_not_exist_is_an_ordinary_first_start` |
| A different recommendation cannot overwrite the action | `test_a_retry_with_a_different_recommendation_cannot_overwrite_the_original_action` |
| No decision or approved action; reconcile; first decision wins | `test_a_retry_never_creates_a_decision_or_an_approved_action_and_first_decision_still_wins` |
| Crash during a retry | `test_a_retry_stopped_after_it_was_recorded_but_before_its_first_checkpoint_is_unambiguous`, `test_a_retry_stopped_between_two_nodes_is_continued_by_resume_not_by_another_retry`, `test_a_process_killed_during_a_retry_leaves_a_safe_resumable_run` (real processes, two kill points) |

Files changed by the hardening: `src/capstone/workflows/checkpoints.py` (eligibility checks, retry table,
`run_history`, `RetryRecord`, `RunAttempt`, `RunSnapshot.checkpoint_id`, optional `clock` for `start_run`);
`tests/integration/test_workflow_retry.py` (new); `tests/integration/workflow_process_driver.py` (test-only: blocked
queue, `history`, `hold_lock`, a second recommendation text); `tests/integration/test_workflow_graph.py` (the source
test now allows exactly one SQL insert in `checkpoints.py`, into the retry table, and still forbids any write to
actions or decisions). P2, P3, the P4 store and M1–M4 are unchanged.

Verification after the hardening: P2–P6 tests 531 passed; full offline suite **3,529 passed, 0 failed,
3 xfailed, 32 deselected**; M4 freeze differences `[]`, golden unchanged, ledger 138 entries verified, index 135
points, memory database 429 records with unchanged hash; production runtime folders contain only `.gitkeep`.

**M5-P6 status: COMPLETE (including the retry hardening).**

---

## 26. M5-P7 record: command line, demonstration and acceptance tests (2026-11-22; offline; no model call, no paid call)

### 26.1 Files

| File | Status | Content |
|---|---|---|
| `scripts/workflow.py` | new | The command line: `start`, `status`, `pending`, `approve`, `reject`, `resume`, `history`; `--state-dir`, `--json`; exit codes |
| `scripts/demo_workflow.py` | new | The demonstration: 31 CLI processes, self-checking, reproducible transcript |
| `src/capstone/workflows/offline.py` | new | Offline dependencies: scenario files, stand-in models, temporary index, state-folder layout |
| `src/capstone/workflows/checkpoints.py` | addition | Read-only `list_runs()` and `RunSummary` (approved); nothing else changed |
| `tests/fixtures/workflow/*.json` | new | Five scenario files |
| `tests/integration/test_workflow_offline.py` | new | 39 tests: scenarios through the real M4 pipeline, no fallback, `list_runs` |
| `tests/acceptance/test_workflow_cli.py` | new | 33 tests: the CLI as a real process |
| `tests/acceptance/test_workflow_demo.py` | new | 4 tests: the demonstration end to end |
| `README.md` | changed | M5 section: commands, examples, expected output, demonstration, limitations |

P2 state, P3 nodes and routing, the P4 store, the P5/P6 graph and approval behaviour, M1–M4 and all configuration
files are unchanged.

### 26.2 Command line

`python scripts/workflow.py [--state-dir DIR] [--json] COMMAND`. The program parses arguments, calls
`capstone.workflows.checkpoints` and prints; it contains no routing, approval, checkpoint or storage rule (a source
test enforces this).

| Command | Library call | Notes |
|---|---|---|
| `start --offline-scenario FILE [--retry-failed]` | `start_run` | Never overwrites an existing run; retry only when asked (§25.9) |
| `status RUN_ID` | `load_run` | Shows the approval request when the run is waiting |
| `pending` | `list_runs` | Waiting runs; unreadable runs are listed separately |
| `approve RUN_ID --record-id --hash --approver [--note]` | `decide_run` | All three binding values are mandatory and never filled in |
| `reject RUN_ID --record-id --hash --approver --reason` | `decide_run` | `--reason` is mandatory; a blank reason is refused by the library |
| `resume RUN_ID` | `resume_run` | An unknown run is refused; nothing is started |
| `history RUN_ID` | `run_history` | Attempts and retry records |

| Exit code | Meaning |
|---|---|
| 0 | Done |
| 1 | Done, but the run is in status `failed` |
| 2 | Invalid command line (argparse) |
| 3 | Refused: unknown run, existing run, invalid or conflicting decision, unusable scenario |
| 4 | The run is busy in another process |
| 5 | Checkpoint or action-storage problem (damaged, incompatible or inconsistent) |

A refusal prints one line (`refused (<kind>): <message>` and `Nothing was changed.`) or, with `--json`, one object
with `ok: false`. Validation messages are shortened for the operator (no input dump). The process blocks all network
connections at start-up.

State folder (`--state-dir`, default `runtime/`): `outputs/` (action database, mirrors, review queue),
`checkpoints/` (checkpoint database, `locks/`), `offline/` (`fake_index/`, `scenarios/<run_id>.json`).

### 26.3 Offline providers

Live providers stay disabled (D7). `offline.py` builds the ordinary dependency objects from stand-ins that already
ship with M1–M4:

| Step | Offline dependency |
|---|---|
| M1 intake | The real `IntakeAgent` with a scripted completion; settings are read without `.env` |
| M2 register and tools | The seeded mock tables, read-only; the tool registry's review path points into the state folder |
| M3 plant history | `PlantHistoryReader` (read-only) |
| M4 recommendation | The real, unmodified `answer_question`: retrieval and reranking over a temporary `FakeEmbedder` index built under the state folder, the real prompt, the real validator; the answer model is a `ScriptedModel` (or `ExtractiveFakeModel`) |

Nothing in M4 is patched or replaced. A scenario file holds the intake record, the scripted intake reply and the
stand-in answer: `cited` (a sentence taken from the plant documents and the chunk ID it comes from), `insufficient`
or `extractive`. A `cited` answer is given only if the real retrieval returned that excerpt; otherwise the stand-in
replies "insufficient evidence". The M4 validator then judges the sentence against the excerpt. There is no fallback:
during development three invented compressor sentences were withheld by M4 (`unsupported_sentence`); the scenarios
were corrected to quote the compressor manual's fault table instead of bypassing the validator.

The scenario of a run is stored under `offline/scenarios/` at `start`, so that `resume` in a later process can
re-create the same stand-ins if an unfinished model-backed step must run. Without a stored scenario the stand-ins
are disabled (`ProvidersDisabled`) and `resume` refuses a run that still needs them.

### 26.4 Demonstration

`python scripts/demo_workflow.py` — 31 commands, each a separate CLI process on a temporary state folder; every step
has stated expectations that the script verifies against the JSON output and against the action database, review
queue and mirrors; it stops at the first deviation. Result: **PASSED**. The transcript
(`evaluation/reports/workflow_demo/transcript.md` and `.json`, git-ignored) is byte-identical between runs
(timestamps, checkpoint IDs and the folder are placeholders).

| # | Situation | Observed |
|---|---|---|
| 1 | Minor criticality-C belt event | `auto_log`, outcome `logged`, one log entry; a second `start` refused; `resume` runs nothing |
| 2 | Criticality-A compressor event | Stops at `awaiting_approval`; `pending` and `status` in new processes show the same request and hash; `resume` without a decision keeps waiting |
| 7 | Wrong hash, wrong record, unknown run | `DecisionRejected`, `DecisionRejected`, `RunNotFound` (approve and resume); no decision written; run list unchanged |
| 3 | Approval | `approved_recorded`; one decision, one approved record; repeated approval and resume: 0 graph invocations; a later rejection: `DecisionConflict` |
| 4 | Rejection | Blank reason refused; `rejected` with the reason kept; no approved record; a later approval: `DecisionConflict` |
| 5 | Abstained recommendation | Only `reject` allowed; approval `DecisionRejected`; rejected with a reason |
| 6 | Review queue unwritable, then retry | Run `failed` (exit 1), not shown as waiting, cannot be approved; plain `start` refused; `start --retry-failed` → same run ID, waiting, request adopted; `history` shows attempt 1 failed and attempt 2 with its retry record; approved once |
| — | End state | 5 runs, none pending; 1 log entry, 4 review requests, 2 approved records, 4 decisions, 4 queue lines |

**Scope.** The seven situations above are the approved CLI demonstration. The other cases of the §14 list stay
covered by the P5 and P6 tests and are not repeated through the CLI:

| §14 case | Covered by |
|---|---|
| D1–D3, D10, D13 | This demonstration (parts 1–4, 7) and the CLI acceptance tests |
| D4 (safety wording on a C asset), D8, D12 (data quality), D11 (criticality B) | `tests/integration/test_workflow_graph.py` (routing-table rows 6, 8, 10 and the safety/uncertainty tests) |
| D5 (refuse), D6, D7 (clarify) | `tests/integration/test_workflow_graph.py` (rows 1–4); unknown asset also in `test_workflow_cli.py` |
| D9, D14 (crash points) | `tests/integration/test_workflow_recovery.py` |

### 26.5 Tests

| File | Tests | What they prove |
|---|---|---|
| `tests/integration/test_workflow_offline.py` | 39 | Each scenario reaches its route through the real M4 pipeline (the M4 function is observed, not replaced); a scripted answer is not used when its excerpt was not retrieved; an invented sentence is withheld by M4; strict scenario parsing; disabled providers log and approve nothing; the temporary index is never the real one; `list_runs` is read-only, creates nothing, and reports damaged or inconsistent runs |
| `tests/acceptance/test_workflow_cli.py` | 33 | Every command as a real process: start, status, pending, history, approve, reject, resume; text and JSON output; binding (hash, prefix, other run, other record); mandatory arguments; blank approver and reason; reject-only runs; repeated approval and resume; first decision wins; unknown and malformed run IDs; missing checkpoints (nothing created); scenario errors; retry opt-in, refusal and history; busy run (exit 4); damaged and inconsistent checkpoints (exit 5); invalid command lines (exit 2); help; another working directory; no workflow rule in the CLI source; network refused |
| `tests/acceptance/test_workflow_demo.py` | 4 | The demonstration passes; the transcript covers the seven situations with verified expectations; no timestamps, paths or secrets in it; the demo refuses the project's runtime folder and a non-empty folder |

README criteria closed by P7: R9 (acceptance tests, offline with fakes) and R11 (approval/checkpoint resume
demonstrated). R1–R8, R10 and R12 were closed by P2–P6 and are exercised again through the CLI.

### 26.6 Verification

| Check | Result |
|---|---|
| New P7 tests | 76 passed |
| P2–P7 workflow tests | 607 passed (P2–P6: 531; P7: 76) |
| Full offline suite | **3,605 passed, 0 failed, 3 xfailed, 32 deselected** (was 3,529; 20 min 31 s) |
| M4 freeze / golden / ledger | Differences `[]` / unchanged / 138 entries, chain verified |
| Runtime index / memory database | 135 points, fingerprint unchanged / 429 plant records, hash unchanged |
| Production folders | `runtime/outputs/` and `runtime/checkpoints/` contain only `.gitkeep`; no `runtime/offline/`; 0 network attempts |

### 26.7 Limitations

- Offline only: there is no live-provider mode; a real run would need a new decision, a budget and an approval (§17, P8).
- The approver name is typed text, not authentication.
- The stand-in answers are scripted sentences from the manuals; they demonstrate the workflow, not model quality.
- `start` takes its record from the scenario file; there is no separate `--input` option while only offline
  scenarios exist.
- A decision command takes the per-run lock before it looks the run up, so `approve` or `reject` for an unknown run
  ID can leave an empty lock file under `checkpoints/locks/`. No checkpoint database, run or action is created.
- The CLI subprocess tests add about ten minutes to the suite.

**M5-P7 status: COMPLETE.** P8 (live demonstration) is not planned (D7).

---

## 27. M5-P9 record: final audit, acceptance matrix and regression (2026-11-22; offline; no model call, no paid call)

### 27.1 Phase status

| Phase | Content | Status | Record |
|---|---|---|---|
| P0 | Architecture, decision table, approval lifecycle, idempotency and recovery design, decisions D1–D7, revisions 1–5 | Complete | §1–§19 |
| P1 | Dependencies: LangGraph 1.2.20, langgraph-checkpoint-sqlite 3.1.3 (22 packages) | Complete; re-verified in P9: 93 installed packages = 93 lock pins, `pip check` clean | §20 |
| P2 | Typed workflow state | Complete | §21 |
| P3 | Nodes and the 12-row decision table | Complete | §22 |
| P4 | Action store, run lock | Complete | §23 |
| P5 | Graph wiring | Complete | §24 |
| P6 | Checkpoints, approval, resume, crash recovery, retry hardening | Complete | §25 |
| P7 | Command line, offline providers, demonstration, acceptance tests | Complete | §26 |
| P8 | Live demonstration with real models | **Intentionally not implemented** (D7): offline testing and demonstration are sufficient; no paid call was made in M5 | §17 |
| P9 | Final audit, acceptance matrix, documentation, regression | Complete | this section |

### 27.2 Final acceptance matrix (README criteria R1–R12)

Status is given only where the cited tests exist and passed in the final regression (§27.4). Test names were checked
against the test files when this table was generated.

| ID | README requirement | Implementation | Test evidence (executed in the final regression) | Demonstration | Status | Remaining limitation |
|---|---|---|---|---|---|---|
| R1 | Files `schemas/state.py`, `workflows/` | `src/capstone/schemas/state.py`; `src/capstone/workflows/{graph,nodes,routing,approvals,checkpoints,locks,history,config,offline}.py` | `test_workflow_state.py`::`test_initial_state_is_valid_complete_and_plain_json`; `test_workflow_graph.py`::`test_graph_has_exactly_the_designed_nodes_and_edges` | — | **PASS** | None |
| R2 | LangGraph conditional routing works | `routing.decide` (12-row table), `graph.select_branch`, `approvals.after_decision` | `test_workflow_graph.py`::`test_every_routing_table_row_ends_in_its_branch_with_route_and_reasons_preserved`; `test_workflow_graph.py`::`test_branch_selection_reads_only_the_typed_route_field`; `test_workflow_offline.py`::`test_every_scenario_reaches_its_route_through_the_real_m4_pipeline` | Demo parts 1, 2, 5 (auto-log, human approval, abstained) | **PASS** | Routing uses fixed rules and term lists (configs/workflow.yaml), not a model |
| R3 | Human interrupt persists | `approvals.await_approval_node` (LangGraph `interrupt`), `checkpoints.start_run` / `load_run` on the SQLite saver | `test_workflow_recovery.py`::`test_start_approve_and_resume_in_three_separate_processes`; `test_workflow_approval.py`::`test_start_persists_the_run_and_stops_at_the_approval_interrupt`; `test_workflow_cli.py`::`test_start_status_pending_and_history_for_an_auto_logged_and_a_waiting_run` | Demo part 2: `pending` and `status` in new processes show the same request and hash | **PASS** | None |
| R4 | Approved resume does not repeat an action | `ActionStore.record_decision` (decision + approved action in one transaction), `approvals.execute_approved_node`, `checkpoints.resume_run` / `decide_run` | `test_workflow_recovery.py`::`test_crash_after_the_decision_commit_but_before_the_checkpoint_update`; `test_workflow_recovery.py`::`test_concurrent_approvals_of_the_same_run_produce_one_decision_and_one_action`; `test_workflow_approval.py`::`test_repeating_resume_or_the_same_decision_after_completion_runs_no_node`; `test_workflow_cli.py`::`test_approval_is_bound_to_the_run_record_and_hash_and_happens_exactly_once` | Demo part 3: repeated approval and resume report 0 graph invocations; one decision, one approved record | **PASS** | None |
| R5 | Alert intake → root-cause lookup → recommendation → risk routing | `nodes.intake_node`, `context_node`, `recommend_node`, `risk_route_node` wired in `graph.build_graph` | `test_workflow_graph.py`::`test_nodes_run_in_the_designed_order`; `test_workflow_nodes.py`::`test_valid_record_becomes_a_typed_event_and_identity_is_preserved` | Every demo run passes all four steps (real M1 agent, M2 tables, M3 reader, M4 `answer_question`, stand-in models) | **PASS** | Demonstrated with stand-in models only; no live model run in M5 |
| R6 | Auto-log minor issues | Decision-table row 11; `graph.auto_log_node`; `ActionStore.log_minor_issue` (re-applies the table) | `test_workflow_graph.py`::`test_minor_criticality_c_event_is_logged_once_through_the_action_store`; `test_workflow_graph.py`::`test_repeating_the_same_record_never_duplicates_the_log_entry`; `test_workflow_actions_concurrency.py`::`test_concurrent_processes_logging_the_same_minor_issue_create_exactly_one_record` | Demo part 1: one log entry; second start refused | **PASS** | Only criticality C with no quality flag and no safety signal is auto-logged (D2, D3) |
| R7 | Interrupt safety-critical recommendations for human approval | Decision-table rows 5–10 and 12; `graph.request_review_node`; `approvals.await_approval_node` | `test_workflow_graph.py`::`test_criticality_a_event_creates_one_review_request_and_stops_pending`; `test_workflow_graph.py`::`test_safety_uncertain_and_withheld_recommendations_go_to_human_review`; `test_workflow_cli.py`::`test_the_text_output_tells_the_operator_what_to_decide_and_how` | Demo parts 2, 4, 5, 6 | **PASS** | None |
| R8 | Approval enforcement; no duplicate action | `ActionStore` (unique keys, approval-evidence trigger, append-only), `record_decision` binding checks, `approvals.verify_evidence`, `locks.run_lock` | `test_workflow_decisions.py`::`test_a_decision_bound_to_another_run_record_or_recommendation_is_refused`; `test_workflow_approval.py`::`test_a_checkpoint_claiming_a_decision_without_database_evidence_is_refused`; `test_workflow_recovery.py`::`test_concurrent_approval_and_rejection_of_the_same_run_produce_exactly_one_decision`; `test_workflow_cli.py`::`test_a_non_actionable_recommendation_can_only_be_rejected` | Demo parts 3, 4, 5, 7 (wrong hash, wrong record, unknown run, conflicting decision all refused) | **PASS** | The approver name is an audit record, not authentication (D6) |
| R9 | Acceptance tests for human approval/resume and idempotent actions; offline checks use fake providers | `tests/acceptance/test_workflow_cli.py`, `tests/acceptance/test_workflow_demo.py`; `workflows/offline.py` | `test_workflow_cli.py`::`test_rejection_needs_a_reason_and_never_creates_an_approved_action`; `test_workflow_demo.py`::`test_the_demonstration_passes_end_to_end`; `test_workflow_offline.py`::`test_an_invented_sentence_is_withheld_by_the_unmodified_m4_validator` | — | **PASS** | No live check exists for M5 (P8 not planned) |
| R10 | Checkpoints, memory and the index have separate lifecycles; mutable state under `runtime/` | Checkpoint database `checkpoints/plantguard_workflow.sqlite3`; action database `outputs/workflow_actions.sqlite3`; M3 opened read-only (`history.PlantHistoryReader`); temporary index under `offline/` | `test_workflow_approval.py`::`test_the_checkpoint_has_its_own_file_separate_from_actions_and_memory`; `test_workflow_offline.py`::`test_the_temporary_index_is_under_the_state_folder_and_never_the_real_one`; `test_workflow_history.py` (all) | Demo state folder: `checkpoints/`, `outputs/`, `offline/` only | **PASS** | Deleting `checkpoints/` removes run history and retry records, not the action database |
| R11 | Approval/checkpoint resume demonstrated | `scripts/workflow.py`, `scripts/demo_workflow.py` | `test_workflow_demo.py`::`test_the_transcript_covers_the_seven_scenarios_with_checked_expectations`; `test_workflow_demo.py`::`test_the_transcript_is_reproducible_text_without_times_paths_or_secrets` | `python scripts/demo_workflow.py`: 31 commands in separate processes, PASSED; transcript `evaluation/reports/workflow_demo/` (git-ignored), verified against the databases | **PASS** | Offline demonstration with stand-in models |
| R12 | Scaffold intents: typed state with entity IDs and approval status; persistent checkpoints and safe resume; interrupt and validate approval before action; LangGraph routing | `schemas/state.py`; `workflows/checkpoints.py`; `workflows/approvals.py`; `workflows/graph.py` | `test_workflow_state.py`::`test_human_approval_path_pending_approved_and_rejected_are_valid`; `test_workflow_approval.py`::`test_resume_refuses_a_missing_checkpoint_and_never_starts_a_workflow`; `test_workflow_approval.py`::`test_the_value_passed_to_resume_is_ignored_and_no_evidence_means_no_approval` | — | **PASS** | None |

All twelve rows: PASS. No row is pending.

### 27.3 M5 tests

| File | Tests |
|---|---|
| `tests/unit/test_workflow_state.py` | 83 |
| `tests/unit/test_workflow_routing.py` | 90 |
| `tests/unit/test_workflow_history.py` | 8 |
| `tests/unit/test_workflow_actions.py` | 85 |
| `tests/unit/test_workflow_decisions.py` | 53 |
| `tests/integration/test_workflow_nodes.py` | 51 |
| `tests/integration/test_workflow_actions_concurrency.py` | 6 |
| `tests/integration/test_workflow_graph.py` | 49 |
| `tests/integration/test_workflow_approval.py` | 58 |
| `tests/integration/test_workflow_recovery.py` | 22 |
| `tests/integration/test_workflow_retry.py` | 26 |
| `tests/integration/test_workflow_offline.py` | 39 |
| `tests/acceptance/test_workflow_cli.py` | 33 |
| `tests/acceptance/test_workflow_demo.py` | 4 |
| **M5 workflow tests** | **607** |

### 27.4 Final regression and integrity (executed for P9)

| Check | Result |
|---|---|
| Full offline suite | **3,605 passed, 0 failed, 3 xfailed, 32 deselected** (27 min 53 s) |
| M5 workflow tests | 607 passed (part of the suite) |
| M4 freeze / golden / ledger | Differences `[]` / checksum unchanged / 138 entries, chain verified, $0.0755404 and 124 requests (unchanged: M5 spent nothing) |
| Vector index | 135 points, fingerprint unchanged |
| M3 memory database | 429 plant records, 0 user records, hash `F06B59FA9642…` unchanged |
| Production runtime folders | `runtime/outputs/` and `runtime/checkpoints/` contain only `.gitkeep`; no `runtime/offline/` |
| Network and paid calls | 0 network attempts; no Gemini call; no paid call |
| M1–M4 files | Of the 222 files hashed before P1, the only changes are `pyproject.toml`, `requirements-lock.txt` (P1), `schemas/state.py`, `workflows/graph.py`, `approvals.py`, `checkpoints.py` (M5 scaffold stubs) |
| Demonstration | `python scripts/demo_workflow.py`: PASSED, 31 commands; transcript byte-identical between runs and consistent with the databases (§26.4) |

### 27.5 Documentation closed in P9

- `docs/milestone_tracker.md`: the M5 detail section still said "Not started"; replaced by the final status.
- `docs/milestone_checklist.md`: M5 acceptance section added (was a TODO).
- `docs/demo_steps.md`, `docs/architecture.md`: pointers to the M5 demonstration and design added.
- `README.md`: M5 status line.
- This document: status header, §16 pointer, this section.

### 27.6 Known limitations

- **Offline only.** No live-provider mode exists; every M5 run uses deterministic stand-in models. The real M4
  answer pipeline runs, but on a temporary fake-embedding index, so M5 evidence says nothing about model quality.
- **The approver name is typed text, not authentication.** Access control is M8 work.
- **An approval releases one record** (the approved recommendation). No work order, procurement or booking exists.
- **Routing is rule-based** (criticality, quality flags, safety terms and documents, M4 answer status). A safety
  concern phrased without any configured term on a criticality-C asset with an answered recommendation would be
  auto-logged; the term list is in `configs/workflow.yaml`.
- **A `failed` run is finished.** It can only get a new attempt through an explicit retry, and only without a decision.
- **Checkpoint history is never pruned**; deleting `checkpoints/` removes run history and retry records but not the
  action database.
- **Lock files:** a decision command for an unknown run ID can leave an empty lock file; on Windows a command issued
  immediately after a process was killed can answer "busy" once.
- **The official M5 rubric is not in the repository**; acceptance is judged against the README criteria (D1).
- **Nothing is committed**: all evidence is local until the M1–M8 commit (project rule).

### 27.7 Deferred work

| Item | Where it belongs |
|---|---|
| Live demonstration with real models (P8) | Intentionally not implemented (D7). Needs a new decision, a request and cost plan, and an approval ID |
| Authentication and access control for approvers | M8 (API) |
| HTTP API and status dashboard for the workflow | M8 |
| Multi-agent handoffs, reviewer agent, MCP tools on the same business logic | M6 |
| Tracing, timeouts, retries, circuit breaker around the workflow | M7 |
| Work-order / procurement actions after an approval | M6 (out of M5 scope by D4) |
| Pruning or archiving old checkpoints | Not planned; note for M7/M8 operations |
| A `--input` record option and a live-provider option for `start` | Only meaningful once live providers are approved |

### 27.8 Decision

Every README criterion R1–R12 has implementation, executed test evidence and (where applicable) demonstration
evidence; the full regression passes; the M4 baseline checks pass; the limitations are recorded.

**M5 – COMPLETED** (local, uncommitted; commits are postponed until M1–M8 are complete, by project rule).
