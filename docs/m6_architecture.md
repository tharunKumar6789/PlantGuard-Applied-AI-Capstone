# PlantGuard M6 — multi-agent team and MCP: architecture and operator guide

Status: M6 P1–P8 completed locally on 2026-11-25. This is the one document to read first; the design
(`m6_phase0_design.md`), the store plan (`m6_p5_execution_plan.md`) and the phase reports (`m6_p1_…` to `m6_p8_…`)
hold the detail. Everything here is **offline** and every purchase record is a **mock**: a row in a local database.
Nothing is ordered, no supplier is contacted, nothing is paid.

## 1. What M6 adds

README §6.5 asks for: *Log Intake, Manual RAG, Maintenance Recommendation, Procurement and Safety Reviewer agents;
inventory/ERP mocks exposed over MCP.* M6 adds exactly that on top of the frozen M1–M5 code:

| Piece | Module | Phase |
|---|---|---|
| Typed contracts: team state, handoffs, draft, verdict, ERP rows | `schemas/team.py`, `schemas/erp.py` | P2 |
| Read-only purchase-order lookup; MCP server and client | `tools/erp_lookups.py`, `mcp/server.py`, `mcp/client.py` | P3 |
| Five specialist roles | `agents/team_roles.py`, `rag_agent.py`, `procurement_agent.py`, `safety_reviewer.py` | P4 |
| Procurement store (drafts, confirmations, re-checks, mock purchase records) | `tools/procurement_actions.py` | P5 |
| Team graph and runner | `workflows/team_graph.py`, `workflows/team_runner.py` | P6 |
| Operator command line and demonstration | `scripts/team_workflow.py`, `scripts/demo_team_workflow.py` | P7 |

No M1–M5 source file, table, trigger, test or command was changed during M6 (37 frozen M5 files verified against a
manifest after every phase). The 2026-12-12 remediation later changed four M5 files on purpose (state reducers for
M5.C1, see `docs/m5_manifest_update_20261212.md`); the manifest was re-issued with the old and new hashes.

## 1a. Why a team, and why these five roles (design rationale, evaluator feedback M6.C1)

**The problem calls for separation of duties, not for more model calls.** A maintenance event turns into two kinds of
consequence: a recommendation that a technician may act on, and a purchase that spends money. In the plant, the person
who diagnoses a fault is not the person who orders parts, and neither signs off their own work. A single agent that
reads the log, retrieves the manual, recommends, drafts the order and judges the result would mark its own homework;
one prompt or one bug could then both produce and approve an unsafe or wrong result. The team splits that path where
the plant splits it, so each boundary is a place where a mistake is stopped.

| Role | Why it is a separate role | What it is not allowed to do (the point of the boundary) |
|---|---|---|
| Log Intake | Raw operator text and sensor values are untrusted input. Validating them once, into a typed event with quality flags, means no later role re-interprets free text | Cannot retrieve, recommend or touch inventory |
| Manual RAG | Retrieval and grounded answering is the only step that needs a model and the corpus. Isolating it makes the one non-deterministic step replaceable and testable on its own (M4 evaluation) | Cannot route, buy or approve; an unverifiable citation is reported, never dropped |
| Maintenance Recommendation | The route (auto-log, human approval, clarify, refuse) is a deterministic decision table (M5). Keeping it out of the model call means risk routing cannot be talked out of by the answer text | Makes no model call; cannot buy |
| Procurement | Buying needs live, verified stock and order data and a quantity rule, not prose. A role that only reads the ERP lookups and the supplier register (resource `erp://suppliers`) and returns a draft has no way to place an order | No write path; no line without a verified part, a needed quantity and an approved supplier |
| Safety Reviewer | An independent check by a role that did not produce the work, re-reading the inventory itself (fresh lookups), catches stale or invented figures and unsafe wording | Cannot approve. Its only outputs are pass, revise (one named role, once) or escalate to a human |

**Why the roles are deterministic where they can be.** Only Manual RAG calls a model. The reviewer, procurement and
routing are code, so their behaviour is fixed, testable and identical between runs; the team's safety does not depend
on a model following instructions.

**Why a graph with hard limits instead of free conversation.** The roles hand work over along seven fixed transitions,
with at most 8 handoffs and one reviewer-requested revision per run. Agents that talk freely can loop, argue or drift;
here every run ends, and a second objection always escalates to a human instead of another round.

**Why the inventory goes through MCP.** The ERP is a separate system in the plant. Serving the two lookups and the
supplier register from a separate read-only process gives the team the same contract it would have against a real
ERP, keeps the team from opening the inventory tables directly, and makes "read-only" a property of the server (no
write tool exists), not a promise of the caller.

**Why a human still decides.** No role can approve. Every draft with a purchase line and every escalation waits for a
named person, who must type the record ID, the recommendation hash and the draft hash shown to them.

**Costs and alternatives considered.** Five roles mean more code and more contracts than one agent, and the extra
MCP process adds a child-process start-up to every command that uses the lookups. A single agent with tools was rejected because it cannot
give independent review or a role without a write path. A larger team (separate cost, scheduling or supplier agents)
was not built: those checks are deterministic lookups that fit inside Procurement and the reviewer without new
handoffs.

## 2. The five roles

Each role is a class with `run(request) -> result` over frozen typed models. A role never calls another role, opens
no file or database of its own and takes no action.

| Role | Does | Built on (unchanged) |
|---|---|---|
| **Log Intake** | Validates the raw record, builds the typed event, reports quality flags and impossible readings, attaches the asset's register entry, sensor summary and plant history | M1 intake agent through M5 `intake_node`, `context_node` |
| **Manual RAG** | Makes the single retrieval-and-answer call; returns the cited answer and the text of every cited chunk (an unverifiable citation is listed as unresolved, never dropped) | M4 `answer_question` through M5 `recommend_node` |
| **Maintenance Recommendation** | Forms the recommendation record and hash and applies the M5 decision table (route and reasons). Makes no model call | M5 `recommend_node` (no-op here), `risk_route_node` |
| **Procurement** | Finds the part numbers named in the answered recommendation and its evidence; verifies each through the two lookups; drafts purchase lines only for parts at or below their reorder point with no existing order, and only for a supplier the supplier register (MCP resource `erp://suppliers`) lists as `approved` (policy `spares-procurement` §3.0). A supplier on probation drops the line; an unlisted supplier or an unreadable register is a "cannot evaluate" note. Has no write path | P2 findings, the two lookups, the supplier register |
| **Safety Reviewer** | Deterministic checks of grounding, safety wording, data quality and every figure of the draft against **fresh** lookups. Verdict: `pass`, `revise` (one named role, once per run) or `escalate`. There is no "approve" | M5 safety vocabulary, the two lookups |

Quantity rule: a line is needed only when `on_hand <= reorder_point`; quantity =
`max(minimum order quantity, reorder_point + 1 - on_hand)`. Nothing is invented: a failed, empty, ambiguous or
contradictory lookup produces a note and an escalation, never a line.

## 3. MCP

- **Server** (`python -m capstone.mcp.server --runtime-dir <dir> --reference-date <date>`): stdio only, a local child
  process, no network. It exposes exactly two tools, `find_spare_parts` and `get_open_purchase_orders`, and refuses
  any other name. Both are read-only.
- **Resource** (added 2026-12-12, evaluator feedback M6.C6): one read-only resource, `erp://suppliers`, the supplier
  register (supplier ID, tier, status, on-time delivery; no names or prices), built once at server start from the
  seeded `suppliers` table (`tools/supplier_register.py`). The Procurement role reads it through
  `McpErpClient.supplier_register()` (`resources/read`) and uses it to keep lines to approved suppliers. Any other URI
  is an error; if the table is unusable the server offers no resource capability and the client reports
  `resource_unavailable`, so "unknown" is never read as "approved". Tests: `tests/unit/test_mcp_supplier_resource.py`
  (list/read/unknown URI/no register, in memory) and `tests/integration/test_mcp_supplier_resource_processes.py`
  (client and server as two processes).
- **Same business logic.** The server and the in-process path call the same `ToolRegistry.execute`, the same
  validation and the same function per tool. The team run is identical either way (tested on the seeded tables).
- **Client** (`McpErpClient`): starts the server with a minimal environment, checks the tool list both ways, applies
  timeouts, and turns every failure into a typed failure value. It never retries and never guesses.
- **No procurement write goes through MCP.** The server and client do not import the procurement store; drafts,
  confirmations, approvals and purchase records are local operations only.

## 4. Team graph

```
log_intake -> manual_rag -> maintenance_recommendation -+-> clarify / refuse -> end
                                 ^                      v
                                 +---- revise ---- procurement <-- revise --+
                                 +---------------- safety_reviewer ---------+
                                                        v  pass / escalate
                                  apply_overlay -> store_draft -> auto_log -> end
                                                             \-> request_review -> await_approval (waits for a human)
                                              execute_approved -> create_purchase_record -> end      record_rejection -> end
```

| Rule | How it is kept |
|---|---|
| At most **8 handoffs** and **1 reviewer-requested revision** per run | The contract refuses a ninth handoff and a second revision; the edge after the reviewer turns a revision that is no longer possible into an escalation. A second objection always escalates |
| Only seven transitions exist | Anything else is not representable in the team state |
| The reviewer cannot approve | Its vocabulary is pass / revise / escalate; a decision is only ever a human's |
| **Escalate-only overlay** | After the final verdict, a run the M5 table routed to `auto_log` becomes `human_approval` if the reviewer escalated or the draft has a purchase line. No other route is ever changed; nothing works in the other direction |
| No M5 auto-log before the review | The compiled M5 graph is not used; the first database write happens after the overlay |
| M5 state preserved | The complete M5 workflow state is embedded unchanged in a separate, versioned team state. Team checkpoints live in `checkpoints/team/`; the run lock is shared with M5 |
| A checkpoint is not proof | Before a stored run is reported or continued, its claimed decision, stored draft and purchase record are compared with the action database |

## 5. Procurement approval and duplicate protection

**Every draft with at least one purchase line needs a human approval**, whatever its total. The policy thresholds
(`spares-procurement`, ≤ ₹200,000 → purchase order; above → requisition; above ₹1,000,000 → Plant Head level) only
choose the kind of mock record and the policy level stored with it. The level `automatic` never replaces the human.

A mock purchase record is created only when all of this is in the database, checked in code **and** by a trigger:

1. the run's one immutable stored draft, passed by the Safety Reviewer, whose SHA-256 hash is recomputed on every use;
2. a **confirmation**: the approver was shown the complete draft and typed its exact hash, before any decision existed;
3. the M5 **approve decision** for the same run, record and recommendation hash, by the same recorded approver;
4. a **re-check** made by the store itself after the approval: every part of the stored draft is looked up again and
   must still agree with the draft; it is valid for 300 seconds.

Consequences:

- Approving without the draft hash, or with another hash, is refused and writes nothing.
- A changed draft has another hash. It cannot replace the stored one or reuse the approval: it needs a new,
  human-raised maintenance record, a new run and a fresh approval.
- An approval given through the M5 command line covers the recommendation only; no purchase record is created.
- If anything is missing, changed or stale after a valid approval, the run ends `completed` with the error
  `approved_but_not_created` and a reason code. The M5 approval stands untouched.

**Duplicates.** One record per run. One M6 record per part number, with **no expiry**: a part contained in an M6
purchase record is never drafted or purchased again through M6 (a later run escalates to a human). Existing ERP
orders (open, or raised in the last 30 days) also stop a line. Concurrent attempts are decided by the database: one
commits. Releasing a part after receipt or cancellation would need a separately approved lifecycle design.

## 6. Command line

Run from the project root. `--state-dir`, `--json` and `--lookups {mcp,local}` come before the command.

```
python scripts/team_workflow.py --state-dir C:\Temp\pg start --offline-scenario tests/fixtures/team/minor_robot_parts_to_buy.json
python scripts/team_workflow.py --state-dir C:\Temp\pg pending
python scripts/team_workflow.py --state-dir C:\Temp\pg status RUN_ID
python scripts/team_workflow.py --state-dir C:\Temp\pg approve RUN_ID --record-id ID --hash HASH --approver "Your Name" --draft-hash DRAFT_HASH
python scripts/team_workflow.py --state-dir C:\Temp\pg reject  RUN_ID --record-id ID --hash HASH --approver "Your Name" --reason "Why"
python scripts/team_workflow.py --state-dir C:\Temp\pg resume RUN_ID
```

- `status` shows the handoffs, the reviewer's verdicts, the recommendation and, for a waiting run, the complete
  procurement draft with its hash. Nothing is filled in for the approver.
- `--draft-hash` is required to approve a run whose draft can be confirmed. Without it the approval is refused.
- Exit codes: 0 done; 1 the run failed; 2 invalid command line; 3 refused (nothing changed); 4 busy; 5 storage problem.
- The approver name is an audit record, **not authentication**.
- Use a state folder outside the project for experiments. With the default (`runtime/`), files appear under
  `runtime/outputs` and `runtime/checkpoints`.

Scenario files (`tests/fixtures/team/`): `minor_belt_nothing_to_buy`, `minor_robot_parts_to_buy`,
`minor_robot_rejected`, `minor_belt_existing_order`, `minor_robot_duplicate`.

## 7. Demonstration

```
python scripts/demo_team_workflow.py                  # temporary state folder; transcript in evaluation/reports/team_workflow_demo/
python scripts/demo_team_workflow.py --lookups local  # the same without the MCP child process
```

Sixteen commands, each its own process: nothing to buy → auto-logged after review; parts to buy → never auto-logged,
approval without or with the wrong draft hash refused, rejection buys nothing; approval with the exact hash → one
mock requisition (₹274,800), unchanged by repeated approval and resume; existing open order → escalated; parts
already bought → not drafted again. The transcript is identical on every run (times are placeholders).

**Kill and resume (evaluator feedback M5/M6.C4–C5).** `python scripts/demo_kill_resume.py` (transcript in
`evaluation/reports/kill_resume_demo/`) runs the unmodified command lines as separate processes, stops the approve or
reject process at a named point — before the mock purchase record is written, just after it was written, or before
the rejection is closed — kills that process from outside (`Popen.kill`: TerminateProcess / SIGKILL, no clean-up),
then resumes the run in a new process and counts the database rows. Team scenarios run with `--lookups mcp`. Result
on every scenario: the run completes on resume; exactly one decision; exactly one mock purchase record for an
approval (whether the kill came before or after the write), none for a rejection; a repeated decision changes
nothing. Test: `tests/acceptance/test_kill_resume_demo.py`.

## 8. Setup and configuration

- Windows 11, Python 3.13, the project `.venv`; dependencies exactly as pinned in `requirements-lock.txt`
  (`mcp==1.30.0` was added for M6 in P1). Run tools as `python -m …`.
- Runtime data must exist: the seeded mock tables (`runtime/mock_api`), the ingested corpus and the M3 memory
  database, as for M5.
- No API key is needed and `.env` is never read by the M6 commands. Live models are not enabled: `start` needs an
  offline scenario file. The process refuses every network connection except the loopback pair its own event loop
  needs to talk to the MCP child process.

## 9. Testing

```
python -m pytest -q                                              # everything (about 40 minutes on the development laptop)
python -m pytest -q tests/unit/test_team_contracts.py tests/unit/test_erp_contracts.py           # P2
python -m pytest -q tests/unit/test_erp_lookups.py tests/unit/test_mcp_server.py tests/unit/test_mcp_client.py tests/integration/test_mcp_erp.py   # P3
python -m pytest -q tests/unit/test_procurement_agent.py tests/unit/test_safety_reviewer.py tests/integration/test_team_roles.py tests/integration/test_team_five_roles.py tests/integration/test_team_roles_over_mcp.py   # P4
python -m pytest -q tests/unit/test_procurement_store.py tests/integration/test_procurement_store_concurrency.py tests/integration/test_procurement_store_m5.py   # P5
python -m pytest -q tests/integration/test_team_graph.py tests/integration/test_team_graph_over_mcp.py tests/integration/test_team_graph_recovery.py   # P6
python -m pytest -q tests/acceptance/test_team_workflow_cli.py   # P7
```

All tests are offline and write only to temporary folders. Keep the laptop on mains power for the full run: a
Windows Modern Standby in the middle of a run makes subprocess tests time out.

## 10. Known limitations and safety restrictions

| Item | Statement |
|---|---|
| Mock only | No real purchasing, supplier communication or payment exists anywhere in the code |
| Offline only | Live model providers are not enabled for the team workflow; no latency or cost of live calls was measured |
| Approver identity | A typed audit value, not authentication (planned for M8) |
| Local database | A program that edits the SQLite file directly is outside what a local store can prevent; triggers and `integrity_violations()` narrow and report it |
| No expiry of duplicates | A part in an M6 purchase record can never be purchased again through M6; there is no receiving or cancellation lifecycle |
| No retry | A failed team run, and a run that ended `approved_but_not_created`, are not retried; a purchase then needs a new human-raised record |
| Changed draft | Needs a new maintenance record, run and approval |
| Platform | Developed and tested on one Windows 11 machine only; no Linux or macOS run was made |
| MCP transport | stdio child process only; no network transport |
| Open observation | One team test ("approve racing reject") failed once just after a wake-up from standby. It is consistent with the timing defect corrected in P7, but that run recorded no reason code, so the cause is **not confirmed** |

## 11. Additions made by M7 (2026-11-25/26)

M7 made two approved, additive changes to M6 files. Neither changes M6 behaviour unless it is switched on.

| File | Addition | When nothing is switched on |
|---|---|---|
| `workflows/team_graph.py` | `TeamDeps.observer` (optional, default none) and an optional `observer` parameter of `build_team_graph`: each node reports its start and end to the observer | The compiled graph is the unobserved graph; an observer error never reaches a node |
| `scripts/team_workflow.py` | Optional flags `--trace` and `--inject-failure FILE` (before the command name) | The M6 code path runs as before; the demonstration transcript of section 7 is byte-identical |

`team_runner.py`, the roles, the MCP modules and the procurement store were not changed. Details:
[m7_architecture.md](m7_architecture.md) §8.
