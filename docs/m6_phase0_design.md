# PlantGuard M6 — Phase 0: Architecture and Design (Multi-agent + MCP)

Status: **P0 design, REVISION 3 (2026-11-23) — final for review.** Revision 3 records the owner's decisions
M6-D23 to M6-D27 (duplicate-procurement rule, separate transactions with reconciliation, the ERP contract derived
from the seeded table, MCP on Windows, command names) and points P1 to one combined dependency plan. Revision 2 records the user's decisions on the nine
open questions of revision 1 (M6-D14 to M6-D22) and the four mandatory safety clarifications A–D (auto-log
interception §8.3, approval bound to the exact draft §10.3, procurement threshold and policy §9, crash recovery
§13.2). **The project owner re-confirmed these decisions and safeguards on 2026-11-23 (finalization instruction); the
content of revision 2 already matches them and was not changed.** Design only: no application code, no dependency,
no database and no M1–M5 file was changed. P1 has not started and needs explicit approval. §20 lists the changes from
revision 1. The plan for M7, M8 and the order of work is in [m6_m8_completion_plan.md](m6_m8_completion_plan.md).

Labels used throughout:
**[OFFICIAL]** stated in the repository (README, scaffold docstrings, code comments, the indexed policy document) ·
**[APPROVED]** design decision given by the user on 2026-11-23 (M6-D1 to M6-D22, §18) · **[VERIFIED]** checked against
the repository's code or data for this design (how: §19) · **[PROPOSED]** design detail proposed here, open to change
at review · **[ASSUMPTION]** not documented anywhere; a working assumption.

---

## 1. Objective and official acceptance criteria

**Objective [OFFICIAL].** M6 is "Multi-agent + MCP" (README §5). For PlantGuard (README §6.5): *"Add Log Intake,
Manual RAG, Maintenance Recommendation, Procurement and Safety Reviewer agents; expose inventory/ERP mocks over MCP."*

| ID | Requirement [OFFICIAL] | Source |
|---|---|---|
| R1 | Files: domain specialist `agents/`, `mcp/`, graph | README §5, M6 row |
| R2 | **Required team coordinates with bounded handoffs** | README §5, M6 row |
| R3 | **MCP tools call the same business logic** | README §5, M6 row |
| R4 | **Reviewer can reject/escalate** | README §5, M6 row |
| R5 | Agents: Log Intake, Manual RAG, Maintenance Recommendation, Procurement, Safety Reviewer | README §6.5 |
| R6 | Expose inventory/ERP mocks over MCP | README §6.5 |
| R7 | "MCP exposes the same tool functions used locally; it should not duplicate business rules" | README §3 |
| R8 | Acceptance focus (PlantGuard, all milestones): correct asset-specific evidence, impossible-reading handling, approval enforcement, **no duplicate procurement** | README §6.5 |
| R9 | `tests/integration/` covers MCP behaviour; offline checks use fake providers; live checks stay explicit | README §7 |
| R10 | "MCP integration … demonstrated" | README §9 checklist |
| R11 | Scaffold intents: `mcp/server.py` exposes existing tools via MCP with typed inputs and outputs; `mcp/client.py` connects agents to the mock-domain MCP server; `agents/reviewer_agent.py` reviews grounding, risk and safety and routes to humans when required | scaffold docstrings |

**What the repository does not define.** There is no official M6 rubric. The README does not say how many handoffs
are allowed, whether agents must call a language model, whether Procurement creates a record, which transport MCP
uses, or which tables are "ERP". Those points are settled by the approved decisions of §18, never presented as
official requirements. `agents/procurement_agent.py` and `safety_reviewer.py` are "suggested additions" in the README.

Acceptance is judged against R1–R11 only.

---

## 2. Scope and non-goals [APPROVED]

**In scope.** Five deterministic specialist roles with offline stand-in models (M6-D1, D5). An MCP server and client
over local stdio (D2, D4) exposing the existing inventory lookup and one new read-only ERP lookup (D3, D14). A
reviewer that can reject once and otherwise escalates (D6, D18). A separate, versioned team state wrapping the M5
state (D7) and a separate team graph (D8). A procurement draft checked through MCP (D9). A **mock** purchase order or
requisition, created locally, only after a valid M5 human approval bound to the exact draft (D10, D16, D17, D20). A
separate M6 command line (D22).

**Non-goals.**

| Not built | Decision |
|---|---|
| Real purchase, supplier communication, payment, any external procurement operation | M6-D11 |
| Work-order creation, technician booking | M6-D12 |
| M3 user-memory integration | M6-D13 |
| Any procurement **write** over MCP | M6-D16 |
| Changes to M1–M5 code, M5 state, graph, approval logic, action tables, constraints, triggers, checkpoints, CLI or demonstration | M5 is frozen (§12) |
| Changes to M2 business logic | M6-D14 |
| HTTP/SSE MCP transport, remote MCP servers | M6-D4 |
| Live model runs; tracing, retries, circuit breaker (M7); API, dashboard, approver authentication (M8) | Out of M6 |

---

## 3. What exists and is reused [OFFICIAL / VERIFIED facts]

| Component | Location | Use in M6 |
|---|---|---|
| Log Intake agent (M1) | `agents/intake_agent.py` | The Log Intake role |
| M4 answer pipeline | `rag/answer.py` (`answer_question`), frozen | Called unchanged by the Manual RAG role |
| M5 node functions | `workflows/nodes.py`: `intake_node`, `context_node`, `recommend_node`, `risk_route_node` (all free of side effects), public helpers `build_question`, `to_recommendation`, `merge` | Called on the embedded M5 state |
| M5 action nodes | `workflows/graph.py`: `auto_log_node(state, store)`, `request_review_node(state, store)`, `clarify_node`, `refuse_node` (plain functions) | Called by the team graph at the point §8.3 defines |
| M5 action store | `tools/workflow_actions.py` (`ActionStore`) | The only path to a log entry, review request, decision and approved-recommendation record |
| M5 approval nodes | `workflows/approvals.py` | Interrupt and evidence verification |
| M5 checkpoint and lock helpers | `workflows/checkpoints.py` (`open_checkpointer`), `workflows/locks.py` | Reused as library functions |
| M5 offline providers | `workflows/offline.py` | Stand-in models, temporary index |
| Inventory lookup (M2) | `tools/lookups.find_spare_parts` via `ToolRegistry.execute`; typed `FindSparePartsArgs` → `FindSparePartsResult` | First MCP tool |
| Mock tables | `runtime/mock_api/`: `inventory` (280), `part_suppliers` (280), `purchase_orders` (117), `suppliers`, `work_orders` | Read-only |
| Procurement policy | Indexed corpus document `spares-procurement` (VPW-SOP-MNT-042, revision 4.1) | Source of §9 |

`tools/repository.py` says: *"suppliers and purchase_orders belong to the M6 inventory/ERP server and are not modelled
yet."* Both tables are seeded but have no typed model and no lookup; M6-D14 adds the lookup. The stubs
`agents/rag_agent.py`, `reviewer_agent.py`, `action_agent.py`, `mcp/server.py`, `mcp/client.py` are four-line
placeholders; the MCP SDK is not installed.

---

## 4. Architecture and execution order

```
 raw record
     |                                                      M6 TEAM GRAPH (new)            writes
     v
 1 [Log Intake]                 M5 intake_node + context_node (asset, sensors, history)   none
     |  h1
 2 [Manual RAG]                 M4 answer_question, unmodified                            none
     |  h2
 3 [Maintenance Recommendation] recommendation record + M5 decision table (risk_route)    none
     |  h3
 4 [Procurement]                part numbers -> MCP lookups -> draft                      none
     |  h4                           |  stdio, local child process
     |                               v
     |                      [MCP server: find_spare_parts, get_open_purchase_orders]      read-only
 5 [Safety Reviewer]            checks -> pass | revise (once) | escalate                 none
     |        ^
     |        +---- revise: back to step 3 or 4, then step 5 again (at most once)
     v
 6 overlay (escalate-only)      auto_log -> human_approval if escalated or draft has lines   none
     |
 7 store draft                  only if the draft has purchase lines (before any approval)   M6 draft row
     |
 8 branch on the FINAL route:
     clarify / refuse  -> M5 clarify_node / refuse_node -> end                             none
     auto_log          -> M5 auto_log_node (draft is empty, reviewer passed) -> end        M5 log entry
     human_approval    -> M5 request_review_node                                           M5 review request
                              |
 9                      M5 await_approval (interrupt; checkpoint; process may exit)        none
                              |   operator: approve / reject (M6 command, §10.3)           M6 confirmation; M5 decision
                              |                                                            (+ M5 approved record)
 10   approved -> M5 execute_approved -> [create purchase record] -> end                   M6 purchase record (0 or 1)
      rejected -> M5 record_rejection -> end                                               none
```

Steps 1–6 write nothing outside the checkpoint. The first write to the action database happens at step 7 or 8, after
the reviewer and the overlay have run.

**Principles.**

1. **Roles are classes; coordination is the graph.** A role never calls another role.
2. **M5 does every side effect M5 already owns**, through the unchanged `ActionStore` and node functions. M6 adds one
   side effect: the mock purchase record (with its draft and confirmation rows).
3. **M6 can add caution, never remove it.** Nothing in M6 can approve, write a decision, or turn a human approval
   into an automatic action.
4. **MCP carries lookups only** [APPROVED M6-D16].

---

## 5. The five roles [APPROVED M6-D1, D5; details PROPOSED]

Common contract: `run(input) -> output`, frozen typed models (`schemas/team.py`); deterministic for a given input and
stand-in model; no file or database access of its own.

| Role | Input | Work | Output | Built on | Module |
|---|---|---|---|---|---|
| **Log Intake** | Raw record | Validates; builds the typed event; reports quality flags and impossible readings; attaches the asset's register entry, sensor summary and plant history | Intake status, event, asset, findings | M1 `IntakeAgent` via M5 `intake_node`, `context_node` | thin wrapper |
| **Manual RAG** | Asset tag and class, the question | Retrieves and answers with citations, or abstains or refuses | Status, text, cited chunk IDs and document slugs, evidence excerpts used | M4 `answer_question`, unmodified | `agents/rag_agent.py` |
| **Maintenance Recommendation** | Event, asset, findings, the RAG output | Forms the recommendation record and hash; applies the M5 decision table | Recommendation, hash, route, reason codes | M5 `to_recommendation`, `risk_route_node` | thin wrapper |
| **Procurement** | Asset class, recommendation, cited evidence | Finds part numbers; looks each up through the MCP client; drafts purchase lines (§9) | `ProcurementDraft`, draft hash | New | `agents/procurement_agent.py` [APPROVED M6-D21] |
| **Safety Reviewer** | Event, recommendation, citations, draft, route, counters | Deterministic checks (§8.2) | `ReviewVerdict` | New | `agents/safety_reviewer.py` [APPROVED M6-D21] |

- The M4 function is called once per attempt. The Manual RAG role and the Maintenance Recommendation role together
  reproduce exactly what the M5 `recommend_node` does, using only public M5 helpers. If an M5 private helper turned
  out to be needed, the implementation stops and reports; M5 is not edited.
- Stand-in models: scripted intake completion and scripted or extractive answer model from `workflows/offline.py`.
  Procurement and the Safety Reviewer use no model.
- The scaffold placeholders `agents/reviewer_agent.py` and `agents/action_agent.py` become short modules that point to
  the real role modules [PROPOSED]. The M2 `MaintenanceAgent` (interactive chat agent) is not one of the five roles
  and is not changed.

---

## 6. Handoff protocol and bounds [APPROVED M6-D6, D18]

**Handoff record** (appended to the team state on every transfer): `seq`, `from_role`, `to_role` (a role or
`human`), `purpose` (`evidence`, `recommendation`, `procurement_check`, `review`, `revision`, `escalation`),
`reason_codes`, `attempt` (1 or 2).

| Bound | Value | At the bound |
|---|---|---|
| Reviewer-requested revisions per run | **1** | A further revision request becomes an escalation to a human |
| Agent handoffs per run | **8** | The run is escalated to a human |

Worst case inside the bound: 4 handoffs on the first pass (h1–h4), reviewer → Maintenance Recommendation (5),
→ Procurement (6), → Safety Reviewer (7), reviewer → human (8).

The bounds are constants enforced by the graph edge, not by a role. The team-state validator rejects a state whose
counters exceed them, so a corrupted or edited checkpoint cannot grant extra rounds. Reaching a bound never retries
silently and never approves.

**Permitted transitions** (nothing else is representable):

```
Log Intake -> Manual RAG -> Maintenance Recommendation -> Procurement -> Safety Reviewer
Safety Reviewer -> Maintenance Recommendation   (revise; attempt 1 only)
Safety Reviewer -> Procurement                  (revise; attempt 1 only)
Safety Reviewer -> human                        (escalate)
```

When intake fails, the asset is unknown, or M4 refuses, the M5 table routes to `clarify` or `refuse`; later roles are
skipped and no handoff to them is recorded.

---

## 7. MCP server and client

**Transport [APPROVED M6-D4].** Local stdio only. The client starts `python -m capstone.mcp.server` as a child
process; no port is opened; one server serves one client for one command.

**Server** (`src/capstone/mcp/server.py`) [PROPOSED].

- Builds the tool registry over the mock tables and registers each allowed tool under its existing name.
- Input schema = the JSON schema of the tool's typed argument model; output = the existing `ToolSuccess` /
  `ToolFailure` envelope as JSON.
- Every call is passed to `ToolRegistry.execute(name, arguments)`, the same call local code makes. The server holds
  no lookup, validation or business rule of its own (R3, R7).
- Mock tables opened read-only; no write path; no `.env`; no network; protocol messages only on standard output.

**Client** (`src/capstone/mcp/client.py`) [PROPOSED].

- Start, list tools, call with a timeout, stop.
- Refuses a tool name not on the allow-list, and refuses to continue if the server offers any tool not on it.
- Validates each result against the tool's typed result model before a role sees it.
- A timeout, a dead server or an invalid reply is a typed failure, never an exception into a role, never retried here.

**Allow-list.**

| MCP tool | Business logic | Kind | Status |
|---|---|---|---|
| `find_spare_parts` | M2 `tools/lookups.find_spare_parts`, unchanged | Read-only | Exists |
| `get_open_purchase_orders` | **New** read-only function (below), registered in the same registry | Read-only | [APPROVED M6-D14] |

**The new ERP lookup [APPROVED M6-D14, M6-D25; contract derived from the seeded table — VERIFIED].**
`tools/erp_lookups.py`, a new module. No M2 file is edited: the typed row model for `purchase_orders` and the lookup
live in the new module, and the M6 server and local callers build a registry with the M2 tools plus this one (the
registry constructor already accepts a tool table). It is exposed over MCP only after its typed input and output have
passed their unit tests (P3 gate).

*Source table* `runtime/mock_api/purchase_orders.json`: 117 rows, one field set for every row, `po_id` unique, every
`part_number` present in `inventory`, 18 parts with more than one order. **The table has no asset field**; an order is
tied to a part only.

*Row model — exactly the 13 fields of the table, no others:*

| Field | Type (as found in all 117 rows) | Notes |
|---|---|---|
| `po_id` | text | Unique key, e.g. `VPW-PO-00000` |
| `part_number` | text, part-number pattern | Present in `inventory` |
| `supplier_id` | text | |
| `quantity` | integer | |
| `unit_cost_inr` | integer | |
| `total_inr` | integer | Equals `quantity` × `unit_cost_inr` in all rows |
| `raised_on` | ISO date | |
| `expected_delivery_on` | ISO date | |
| `received_on` | ISO date or null | Null in all 52 rows that are not `received` |
| `status` | one of `pending_approval`, `approved`, `in_transit`, `received`, `cancelled` | The five values present |
| `raised_by` | text | Present values: `planner`, `auto_reorder` |
| `approval_tier` | one of `auto`, `maintenance_manager`, `plant_head` | The three values present |
| `approved_by` | text or null | Null for `pending_approval` and `cancelled` |

A row that does not fit this model (missing field, wrong type, unknown status or tier, unparseable date) is a data
error: the lookup returns a typed failure and the run escalates. Nothing is guessed or defaulted.

*Arguments:* `part_number` (required, the existing pattern); `raised_within_days` (optional integer 1–365).

*Result:* the matching rows, unchanged, ordered by `raised_on` then `po_id`, plus the result-envelope counts the M2
lookups already use (`total_matches`, `returned`, `truncated`). A row matches when its `part_number` equals the
argument **and** either its status is one of the three open statuses `pending_approval`, `approved`, `in_transit`, or
`raised_within_days` is given and `raised_on` lies within that many days up to and including the configured reference
date (the same "today" the M2 tools use, `intake.reference_date`, currently 2026-08-01).

*Classification of "open"* [PROPOSED]: the three statuses with no `received_on` that are neither received nor
cancelled. In the seeded data the 47 open orders are exactly the 47 orders raised in the 30 days up to the reference
date.

It never writes, never reads another table, and never changes a row.

**Never exposed over MCP [APPROVED M6-D16; rest PROPOSED].** Creating a purchase order or requisition; recording a
decision; `request_human_review`; storing a draft or a confirmation. Also not exposed: `get_sensor_history`,
`calculate_downtime_cost`, `find_available_technicians` (not inventory or ERP).

**Proof of "same business logic" (R3).** A parity test calls every allow-listed tool with the same arguments through
`ToolRegistry.execute` and through the MCP client and requires identical typed results, including failures. A source
test requires the server module to contain no table access and no rule of its own.

---

## 8. Safety Reviewer, overlay, and auto-log interception

### 8.1 Verdicts [APPROVED M6-D6]

| Verdict | Meaning | Effect |
|---|---|---|
| `pass` | No objection | The run continues on its route. Not an approval |
| `revise` | Rejected; one named role redoes its work | Once per run. Then the reviewer reviews again |
| `escalate` | Rejected or uncertain; a human must decide | Route becomes human approval. A draft that was not passed can never become a purchase record |

There is no "approve" verdict. A second objection after the single revision is always `escalate`.

### 8.2 Checks [PROPOSED] (deterministic; one reason code each)

| Area | Check | On failure |
|---|---|---|
| Grounding | An answered recommendation has citations, all from the evidence the RAG role returned | `revise` → Maintenance Recommendation; then `escalate` |
| Asset-specific evidence (R8) | Citations are from the asset's own manual or a general procedure, never another machine's manual | `revise`; then `escalate` |
| Impossible readings (R8) | Any M1 quality flag or impossible reading | `escalate` |
| Safety wording | Lockout/tagout, permit, isolation, stored energy in the recommendation or cited evidence | `escalate` |
| Parts belong to the asset | Each drafted part is named in the recommendation or cited evidence and its inventory record is for the asset's class | `revise` → Procurement (line dropped); then `escalate` |
| Lookups succeeded | Every drafted part has a successful MCP stock lookup and a successful open-order lookup from this run | `escalate` — a failed lookup is never read as "in stock" or "nothing on order" |
| Quantity | Equals the formula of §9.3 recomputed by the reviewer from the looked-up fields | `revise` → Procurement; then `escalate` |
| Data quality | Any §9.4 "cannot be evaluated" condition | `escalate` |
| Possible duplicate procurement (R8) | An open order for the part in the ERP table, an order for it raised within the last 30 days, or an earlier M6 purchase record for the part | `escalate` (§9.5) |
| Authorisation threshold | Draft total above ₹200,000 | Not an objection: the record kind becomes requisition (§9.2) |
| Bounds | Revision or handoff counter at its limit | `escalate` |

### 8.3 Escalate-only overlay and interception of the auto-log path [APPROVED M6-D20 and clarification A; VERIFIED]

**Rule.** After the reviewer's final verdict, and before any action node:

1. if the final verdict is `escalate`, or
2. if the draft contains at least one purchase line (every non-empty draft needs a human, M6-D20),

a run that the M5 table routed to `auto_log` is changed to `human_approval`, approval `pending`, with the added reason
code `m6_reviewer_escalation` or `m6_procurement_requires_approval`. Runs on `human_approval`, `clarify` or `refuse`
are never changed. No rule exists in the other direction.

**Why no M5 auto-log can happen first.**

- The team graph is its own graph. It does not run the compiled M5 graph, so M5's edge "after `risk_route`, go to
  `auto_log`" does not exist in it.
- The four M5 functions the team graph calls before the overlay — `intake_node`, `context_node`, the recommendation
  step and `risk_route_node` — take no action store and write nothing. `risk_route_node` only computes the route.
- The M5 `auto_log_node` is called from exactly one team-graph branch (step 8), reached only when the **final** route
  is still `auto_log`, the draft has no purchase line and the reviewer's verdict is `pass`.
- Nothing is ever logged and then reversed: no reversal exists in the design, and the M5 tables are append-only.

**Verified with the unmodified M5 code** (temporary folder, §19): the overlay state is accepted by M5
`validate_state`; `request_review_node` accepts it and reaches `awaiting_approval`; `record_decision` accepts an
approval for it; and, as a second line of defence, if `auto_log_node` or `ActionStore.log_minor_issue` were ever
called with the overlay state, both refuse and write nothing ("only allowed for a state routed to auto_log"). No M5
source change is needed for the interception.

---

## 9. Procurement policy, draft and quantity

### 9.1 What the policy says [OFFICIAL — indexed document `spares-procurement`, chunk `spares-procurement#s5-01`]

> | Order Value Threshold (INR) | Generation Mechanism | Required Authorisation Level |
> |---|---|---|
> | **Up to ₹200,000** | System may generate and approve automatically | **Reorder System (Automated)** |
> | **Above ₹200,000 and up to ₹1,000,000** | Manual PO generation mandatory | **Maintenance Manager** (Single Signature) |
> | **Above ₹1,000,000** | Manual PO generation mandatory | **Plant Head** (Countersigned by Finance Controller) |
>
> 5.1 … No purchase order exceeding ₹200,000 may be raised automatically under any circumstances. If an automated
> replenishment calculation yields a total purchase requirement exceeding ₹200,000, the ERP will restrict output to a
> Purchase Requisition (PR) and block automated PO creation. The requisition must then be reviewed and manually raised
> by the assigned Procurement Officer, subject to the sign-off tiers detailed above.
>
> 5.2 … Splitting single requisitions into multiple line items or consecutive sub-₹200,000 purchase orders within a
> 30-day window to bypass approval thresholds constitutes an immediate compliance violation.

Also [OFFICIAL, chunk `spares-procurement#s4-02`]: *"When current stock plus open incoming purchase orders drops to
[the reorder point], the system flags the part for replenishment."*

### 9.2 How M6 applies it [APPROVED M6-D17 and clarification C]

| Question | Answer | Basis |
|---|---|---|
| Is ₹200,000 inclusive? | **Yes.** A total of exactly ₹200,000 is "up to ₹200,000". Requisition applies to totals **strictly greater than** ₹200,000 ("exceeding", "above") | [OFFICIAL] wording. The seeded orders agree: automatic tier ₹1,800–₹192,000; Maintenance Manager ₹216,000–₹936,000; Plant Head from ₹1,014,000. No seeded order sits exactly on a boundary [VERIFIED] |
| Second boundary | Exactly ₹1,000,000 → Maintenance Manager; strictly above → Plant Head | [OFFICIAL] "up to ₹1,000,000" / "Above ₹1,000,000" |
| Which value is compared? | The **draft total**: the sum over all purchase lines of quantity × unit cost, in whole rupees — the "order value" / "total purchase requirement" of one requisition | [OFFICIAL] terms; unit cost is the inventory `unit_cost_inr`, which equals the supplier quote for all 280 parts [VERIFIED] |
| One total per run | A run produces at most **one** record covering all its lines. Lines are never split into separate records | [OFFICIAL] §5.2 forbids splitting |
| Record kind | Total ≤ ₹200,000 → mock `purchase_order`. Total > ₹200,000 → mock `purchase_requisition` | [APPROVED M6-D17] |
| `required_authorisation` | `automatic`, `maintenance_manager` or `plant_head` from the table above, recorded as **required**, never as granted | The M5 approver name is an audit record, not a role (M5 D6) |

**Stricter than the policy in one respect [APPROVED M6-D10, D20].** The policy lets the ERP raise orders up to
₹200,000 automatically. M6 never does: every non-empty draft needs a human approval first, whatever its total.

**Lifecycle difference between the two kinds.**

| | Mock purchase order (≤ ₹200,000) | Mock purchase requisition (> ₹200,000) |
|---|---|---|
| Created | Once, after human approval | Once, after human approval |
| Meaning | "An order for these lines would be raised" | "A requisition for these lines exists; a Procurement Officer must raise the order manually and obtain the named sign-off" (policy §5.1) |
| Later steps in M6 | None | None. M6 never converts a requisition into an order and never records a sign-off |
| Status | `created`, immutable | `created`, immutable |

Neither kind is written to the seeded `purchase_orders` table, sent anywhere, or acted on.

**What the policy does not say** (so M6 does not claim it): how much to order (it defines the reorder point, not an
order quantity); how the 30-day window of §5.2 is anchored; whether a cancelled order counts toward it; any currency
other than INR; taxes or freight. The minimum-stock rules of policy §2 need consumption history that the mock tables
do not contain, so M6 does not evaluate them.

### 9.3 Draft lines and the quantity formula [APPROVED M6-D19]

**Finding parts.** Part numbers (`VPW-P-` + five digits) are taken from the recommendation text and from the text of
the evidence chunks it cites. Nothing is added that the cited evidence does not name.

**Fields used — all from the typed MCP results, nothing else** [VERIFIED present for all 280 parts, no nulls, no
negatives; exactly one supplier row per part; minimum order quantity 1–10]:

| Field | Source |
|---|---|
| `on_hand`, `reorder_point`, `unit_cost_inr`, `asset_code`, `supplier_id`, `supplier_tier`, `lead_time_days` | `find_spare_parts` (`inventory`) |
| `min_order_quantity` | `find_spare_parts` (`part_suppliers`) |
| Open orders for the part | `get_open_purchase_orders` (`purchase_orders`) |

**Formula.**

```
purchase line needed   <=>   on_hand <= reorder_point                     (the tool's at_or_below_reorder_point)
quantity               =     max( min_order_quantity , reorder_point + 1 - on_hand )
line_total_inr         =     quantity * unit_cost_inr
draft_total_inr        =     sum of line_total_inr
```

The quantity is the smallest order that brings stock on hand above the reorder point, raised to the supplier's
minimum order quantity. The minimum order quantity is treated as a minimum, not as a pack multiple (the data does not
say it is a multiple).

**Boundary behaviour.**

| Case | Result |
|---|---|
| `on_hand` > `reorder_point` | No purchase line; the part is listed as "in stock" |
| `on_hand` = `reorder_point` | Line; quantity = max(MOQ, 1) |
| `on_hand` = 0 | Line; quantity = max(MOQ, `reorder_point` + 1) |
| MOQ larger than the shortfall | Quantity = MOQ |
| Upper bound | Quantity ≤ max(MOQ, `reorder_point` + 1), since `on_hand` ≥ 0. No other cap is invented |
| No part number in the recommendation or evidence | Empty draft; nothing to buy |

All values are integers; totals are whole rupees. This is a design rule for a mock, not a policy formula (§9.2).

### 9.4 When a quantity or the policy cannot be evaluated [APPROVED M6-D19 and clarification C]

No quantity is invented and no total is assumed. The part gets **no purchase line**, the reason is recorded in the
draft, and the reviewer escalates to a human. A draft with any such note is not passed and can never become a
purchase record.

| Condition | Treatment |
|---|---|
| MCP lookup failed, timed out or returned an invalid result | Escalate |
| Part not found; or more than one record for the part number | Escalate |
| The part's class is not the asset's class | Line dropped (revise), then escalate if it recurs |
| A required field missing, non-integer, negative; unit cost 0; minimum order quantity below 1 | Escalate |
| The tool's `at_or_below_reorder_point` disagrees with `on_hand` and `reorder_point` | Escalate (contradictory data) |
| Open-order lookup failed | Escalate |
| A line total or the draft total cannot be computed, or the total is 0 for a non-empty draft | Escalate; no record kind is chosen |

### 9.5 Possible duplicate procurement [APPROVED M6-D23]

For every part that would get a purchase line, the Procurement role calls `get_open_purchase_orders(part_number,
raised_within_days=30)` and reads the earlier M6 purchase records. The part gets **no purchase line** and the run
**escalates** to a human when any of these holds:

| Condition | Source |
|---|---|
| An order for the part with status `pending_approval`, `approved` or `in_transit` | ERP table, through MCP |
| An order for the part raised within the 30 days up to and including the reference date, **whatever its status** (received and cancelled included) | ERP table, through MCP |
| An earlier M6 purchase record (order or requisition) that contains the part | `m6_purchase_records` (the ERP table is never updated by M6, so the lookup alone would not see it) |
| The lookup failed, timed out, returned invalid data, or the part's identity cannot be verified (below) | — |

**Matching identifiers [APPROVED M6-D23; VERIFIED constraint].** The part is identified by its part number, verified
first through `find_spare_parts`: exactly one inventory record, and its `asset_code` equals the asset class of the run's
verified asset. Because **the ERP table records no asset**, an order cannot be attributed to a particular machine;
any order for the verified part counts as a match, for whichever machine it was raised. This can only cause more
escalations, never fewer. For earlier M6 purchase records, which do store the asset tag, the match is also by part
number, for the same reason.

**Missing or ambiguous data escalates**: more than one inventory record for the part, an asset-class mismatch, an
order row that fails the typed model, or a reference date that is not configured.

The existing orders that caused the escalation are listed in the draft for the human. The policy's minimum-stock and
consumption rules are not evaluated (the data has no consumption history).

### 9.6 `ProcurementDraft`

Frozen typed model: run ID, record ID, asset tag and class, recommendation hash, purchase lines (part number,
description, quantity, unit cost, line total, supplier ID and tier, lead time, on hand, reorder point, minimum order
quantity), "in stock" parts, notes (§9.4, §9.5), total in INR, record kind, required authorisation, attempt.
`draft_hash` = SHA-256 of its canonical JSON (the same canonical form M5 uses for the recommendation hash).

---

## 10. Mock purchase record: lifecycle and approval binding

### 10.1 What an approval releases in M6 [APPROVED M6-D10]

The M5 approved-recommendation record (unchanged) and, if a passed draft with purchase lines exists and was
confirmed, exactly one mock purchase order or requisition. This extends M5 decision D4 for the M6 flow only; the M5
flow still releases only the approved-recommendation record.

### 10.2 Lifecycle

```
no purchase lines ........................................... nothing stored, nothing to create
draft with lines --reviewer pass--> draft STORED (one per run, immutable)  -- before the review request
        |                                   |
        | reviewer escalate                 | operator approves with the draft hash:
        | (not passed)                      |   confirmation stored -> M5 decision (+ M5 approved record)
        v                                   v
 draft stored as "not passed";       mock purchase order / requisition created once
 can never become a record;                 |
 approval covers the recommendation only    operator rejects -> nothing created, ever
```

### 10.3 Binding the approval to the exact draft [APPROVED clarification B; VERIFIED feasible]

1. **Stored before approval is requested.** A draft with purchase lines is written to `m6_drafts` (step 7) before
   `request_review` (step 8) and therefore before the interrupt. Content, hash and reviewer verdict are stored.
2. **Deterministic hash.** `draft_hash` is recomputed from the stored draft whenever it is used; a hash held in a
   checkpoint or typed by a caller is only ever *compared*, never trusted.
3. **Immutable.** `m6_drafts` has one row per run and is append-only. A different draft for the same run is refused.
   A database trigger also refuses any draft insert once a decision exists for the run, so a draft can never be
   added or swapped after approval.
4. **Four values bound.** The M6 approve command requires run ID, record ID, recommendation hash **and draft hash**.
   M6 checks all four against stored data under the run lock, validates the decision content, and only then writes a
   **confirmation** row (`m6_confirmations`: run ID, recommendation hash, draft hash, approver, time). It then calls
   the unchanged M5 `ActionStore.record_decision`, which re-checks run, record and recommendation hash itself.
5. **The database enforces it.** The purchase-record insert is refused by a trigger unless, in the same database,
   there is: an `approve` row in the M5 `decisions` table for this run and recommendation hash; the stored draft for
   this run with this draft hash and verdict `pass`; and the confirmation for this run with this draft hash.
6. **A modified draft cannot reuse an approval.** The stored draft cannot change; a purchase record with any other
   draft hash fails the trigger; the purchase key includes the draft hash.
7. **Neither a checkpoint nor command input is proof.** The purchase node reads the decision, the draft and the
   confirmation from SQLite, recomputes both hashes, and inserts; the trigger checks again. A checkpoint that claims
   an approval, a draft or a purchase record that the database does not hold is refused, as in M5.

**Rejection.** No draft hash is needed to reject. A rejection writes the M5 decision only; no confirmation and no
purchase record can follow (the trigger needs `approve`; first decision wins).

**Approval through the M5 command line instead.** If the same record is approved with the M5 command, no confirmation
exists, so no purchase record can be created; the approval covers the recommendation only. This is the safe outcome.

**Residual point (documented, accepted for review).** The confirmation and the M5 decision are two transactions (the
M5 transaction is not changed). A crash between them leaves a confirmation without a decision: it authorises
nothing by itself (the trigger needs the decision); the repeated approve command adopts it and continues.

### 10.4 No duplicate procurement (R8)

| Situation | Protection |
|---|---|
| Same command repeated; resume after a crash | Deterministic key; unique index on the run; existing row returned (`created = false`) |
| Several processes at once | M5 run lock; without it, the unique index: one insert wins, the others adopt |
| A different draft for an approved run | Refused (one immutable draft; draft-after-decision trigger; key includes the draft hash) |
| The same record run again | Same run ID (derived from the record ID): same keys |
| An order already exists for the part | §9.5: escalated before a line is drafted |
| Rejection; approval without a passed, confirmed draft | Trigger and node precondition refuse |

---

## 11. Team state and database design

### 11.1 Team state [APPROVED M6-D7; fields PROPOSED] (`schemas/team.py`)

| Field | Content |
|---|---|
| `team_schema_version` | `1`; checked first on every load |
| `workflow` | The complete M5 `WorkflowStateDict`, validated by the unmodified M5 `validate_state` |
| `handoffs`, `attempt`, `revision_count` | §6 |
| `evidence` | What the Manual RAG role returned |
| `procurement_draft`, `draft_hash` | §9.6; null when there is nothing to buy |
| `reviews` | Reviewer verdicts in order (at most two) |
| `overlay` | Which overlay rule fired, if any |
| `draft_stored`, `purchase_record` | References to the stored draft and the created record (`created` / `existing`) |
| `team_status`, `team_errors` | Status and errors of the M6 steps |

Frozen typed model; unknown fields forbidden; plain JSON. Cross-field rules include: the embedded M5 state is valid
on its own; IDs agree everywhere; counters within the bounds of §6; the draft's recommendation hash equals the M5
recommendation hash; a purchase record requires an approved M5 state, a passed draft and matching hashes. The M5
state is embedded, never extended.

### 11.2 Database [APPROVED M6-D15; VERIFIED feasible]

New tables, indexes and triggers in the existing file `outputs/workflow_actions.sqlite3`, created by the new module
`tools/procurement_actions.py`. Nothing existing is altered: no `ALTER`, no change to M5 tables, indexes, triggers
or the M5 schema version. M6 objects are prefixed `m6_`.

| Object | Definition | Purpose |
|---|---|---|
| `m6_meta` | One row: M6 schema version | Version check for M6 objects only |
| `m6_drafts` | Primary key `run_id`; record ID; recommendation hash; draft hash; draft JSON; verdict (`pass` / `escalated`); created time | The one immutable draft of a run |
| trigger on `m6_drafts` insert | Refuse if any row exists in `decisions` for the run | No draft after a decision |
| `m6_confirmations` | Primary key `run_id`; recommendation hash; draft hash; approver; confirmed time | The operator confirmed this exact draft |
| trigger on `m6_confirmations` insert | Refuse unless the matching `m6_drafts` row (run, recommendation hash, draft hash, verdict `pass`) exists | No confirmation of an unknown or unpassed draft |
| `m6_purchase_records` | Primary key `purchase_key` = SHA-256("m6-purchase" \| run ID \| draft hash); unique `run_id`; record ID; recommendation hash; draft hash; kind; total; required authorisation; payload JSON; created time | The mock order or requisition |
| trigger on `m6_purchase_records` insert | Refuse unless: `decisions` has an `approve` row for the run and recommendation hash; `m6_drafts` has the run with this draft hash and verdict `pass`; `m6_confirmations` has the run with this draft hash | Approval evidence enforced by the database |
| `m6_purchase_lines` or JSON in the record | Part numbers of the record, queryable | §9.5 check for earlier M6 purchases of a part |
| update / delete triggers on all three tables | `RAISE(ABORT)` | Append-only |

Why the same file: a trigger can only see tables of its own database, and the approval evidence is in the M5
`decisions` table. **Verified** on a temporary copy of the M5 schema: the M6 triggers can read `decisions`; a
purchase insert is refused without the decision, without the draft, without the confirmation, and with a different
draft hash; it succeeds once with all three; a second insert for the run is refused; and the unmodified M5 store
opens, reads, reconciles and integrity-checks a database that contains the extra objects.

All M6 writes use `BEGIN IMMEDIATE` and the insert-or-adopt pattern of M5. A JSON-lines mirror
(`purchase_records.jsonl`) is regenerated from the table and is never authoritative. The M6 module has no function
that writes to `decisions` or `actions`.

---

## 12. M5 compatibility and protection

| M5 element | M6 use | Change to M5 |
|---|---|---|
| `WorkflowState` / `WorkflowStateDict` | Embedded whole; validated with `validate_state` | None |
| `workflows/graph.py` | The compiled M5 graph and `run_record` are not used. Four action functions are called as functions | None |
| `workflows/nodes.py`, `routing.py` | Called on the embedded state | None |
| `workflows/approvals.py` | `await_approval_node`, `execute_approved_node`, `record_rejection_node`, `verify_evidence` | None |
| `tools/workflow_actions.py` | `log_minor_issue`, `request_review`, `record_decision`, `decision_for_run`, `record_approved_recommendation` | None |
| M5 tables, constraints, triggers | Read by M6 triggers; never altered or weakened | None |
| `workflows/checkpoints.py` | `open_checkpointer` on a separate folder (`checkpoints/team/`); the M5 run functions are not used | None |
| `workflows/locks.py` | Same lock folder: an M5 and an M6 command cannot work on one run at once | None |
| `scripts/workflow.py`, `scripts/demo_workflow.py` | Untouched; M6 has `scripts/team_workflow.py` [APPROVED M6-D22] | None |
| M2 tools and repository | `find_spare_parts` called unchanged; the new lookup is in a new module | None |

**No change to M5 or M2 is required by this design** (the two integration points that could have needed one — the
overlay state and the shared database file — were verified, §19). If implementation finds otherwise, the phase stops
and the smallest change is proposed for approval.

**One record, one flow.** M5 and M6 derive the same run ID and action keys from a record. If a record is handled by
both in one state folder, the existing keys prevent a second review request, decision or approved record; a decision
taken in either flow stands; a purchase record needs the M6 confirmation (§10.3).

**Regression rule after every M6 phase.** The 607 M5 workflow tests and the full suite pass unchanged; the M5
demonstration passes with a byte-identical transcript; the SHA-256 of the 14 M5 source files (state, action store,
nine workflow modules, two scripts) equals the baseline recorded before M6.

---

## 13. Checkpointing, recovery and retry

### 13.1 Checkpoints, start, resume [PROPOSED]

LangGraph SQLite saver on `checkpoints/team/plantguard_workflow.sqlite3`, opened with the M5 helper (same handling of
missing, damaged and foreign files); thread = run ID; state saved before the next node starts. Start never overwrites
an existing team run; resume never starts one; a waiting run stays waiting unless the action database holds its
decision; a finished run is reported without running anything.

### 13.2 Crash recovery between approval and procurement [APPROVED clarification D]

Recovery always starts from the database, not from the checkpoint: the resume path reads the M5 decision, the stored
draft, the confirmation and any purchase record, and does only what that evidence allows. It has no code that writes
a decision or a confirmation.

| # | Crash point | On disk afterwards | Recovery | Purchase records |
|---|---|---|---|---|
| 1 | During a role, before the draft is stored | Earlier steps checkpointed; no M6 row | Resume re-runs that step. Lookups are read-only | 0 |
| 2 | After the draft row, before its checkpoint | Draft stored | Step re-runs; the same draft is adopted; a different one is a recorded conflict and the run fails safely | 0 |
| 3 | **Before approval**: run waiting, operator has not decided | Draft, review request | Resume keeps waiting; nothing runs | 0 |
| 4 | In the approve command, before the confirmation | As 3 | The command is repeated | 0 |
| 5 | After the confirmation, before the M5 decision | Confirmation, no decision | Resume keeps waiting (no decision). Repeating approve adopts the confirmation and records the decision. A rejection instead records `reject`; the confirmation is then inert | 0 |
| 6 | **After approval, before procurement creation** | Decision `approve`, M5 approved record, confirmation, no purchase record; checkpoint still waiting or at the approved step | Resume applies the stored decision (M5 behaviour), runs the purchase node, which verifies decision + draft + confirmation in SQLite and inserts once | 1 |
| 7 | **During procurement creation** (inside the transaction) | Transaction rolled back by SQLite | As 6 | 1 |
| 8 | **After procurement creation, before the checkpoint** | Purchase record exists; checkpoint behind | Purchase node runs again and adopts the row (`existing`) | 1 |
| 9 | After the final checkpoint, before the result is shown | Complete | Resume and repeated approve report the stored outcome; no node runs | 1 |
| 10 | **Repeated approval and resume** after completion | Complete | No node runs; rows unchanged; a different decision is refused (first decision wins) | 1 |
| 11 | **Concurrent procurement attempts** (several processes resume or approve at once) | — | The run lock admits one; the others are refused as busy or, after it, find the row. Without the lock, the unique index admits one insert and the others adopt | 1 |
| 12 | Approval recorded through the M5 command (no confirmation) | Decision, no confirmation | The purchase node finds no confirmation: no insert; the run completes with the recommendation approved only | 0 |
| 13 | MCP server dies mid-lookup | Nothing written | Typed failure; no line for the part; reviewer escalates | 0 |

Guarantees across all rows: at most one purchase record per run; never one without an `approve` decision, a passed
draft and a confirmation; recovery never creates a decision, a confirmation or an approval, and never asks M5 to.

The M5 decision transaction and the M6 purchase transaction are deliberately separate (M5 is not changed); rows 6–8
show that the gap is always closed by resume and never produces a second record.

### 13.3 Retry [PROPOSED]

A team run that ended `failed` gets a new attempt only through an explicit flag, under the M5 eligibility rules
(finished, failed, no decision, no approved record) plus: no confirmation and no purchase record. No automatic retry
of MCP calls, model calls or database writes exists in M6 (bounded retries are M7).

---

## 14. Security and threat model

| Threat | Safeguard |
|---|---|
| A tool runs that should not | Fixed allow-list in client and server; the client refuses a server offering anything else; every MCP tool is read-only |
| Procurement write through MCP | None exists (M6-D16); a source test forbids write statements and store imports in the MCP modules |
| Approval bypass | No M6 code writes a decision; purchase insert needs decision + passed draft + confirmation (trigger); reviewer cannot approve; overlay only adds human approval |
| Auto-log before the overlay | Structural: no action node precedes the overlay (§8.3); M5 store refuses a log for a non-auto-log state |
| Approving something other than what was shown | Four typed values compared with stored data; hashes recomputed; draft immutable; draft-after-decision trigger |
| Reusing an approval for a changed draft | One draft per run; key and trigger carry the draft hash |
| Duplicate purchase | Unique run index; run lock; adopt-on-repeat; existing-order escalation (§9.5) |
| Wrong asset or part | Parts must be named in cited evidence and belong to the asset's class |
| Invented quantity or price | Formula uses only looked-up fields; anything missing or contradictory escalates (§9.4) |
| Authorisation overstated | Above ₹200,000 a requisition only; authorisation recorded as required, never granted |
| Order splitting | One record per run with one total; existing orders escalate |
| Unsafe recommendation | M4 refusal and M5 routing unchanged; safety wording and quality flags escalate |
| Instructions hidden in documents or tool results | Evidence and MCP results are data; part numbers extracted by pattern; typed validation; M4 injection scan unchanged |
| Tampered server path | Client starts a fixed module with the current interpreter; arguments built by the client |
| Secrets | None needed; `.env` not read on the offline path; the server gets a minimal environment |
| Network exposure | stdio only; no listener; the command line blocks sockets as in M5 |
| Checkpoint or database tampering | State validated on load; evidence checked against the database; append-only tables; integrity check reports, never repairs |
| Runaway loop | Fixed transitions; 1 revision; 8 handoffs; counters validated |

Residual risks: the approver name is not authentication (M8); the mock tables and the corpus are trusted inputs; only
part numbers in the standard written form are found; confirmation and decision are two transactions (§10.3).

---

## 15. Dependency and cost plan

| Item | Fact or plan |
|---|---|
| New direct dependency | MCP Python SDK, package `mcp` [OFFICIAL: the README names "the MCP SDK"] |
| Version | Not known offline. `docs/m5_m8_dependency_plan.md` proposes `mcp>=1.10,<2`; the exact version comes from the P1 dry run |
| Expected transitive packages (to be confirmed) | `httpx-sse`, `sse-starlette`, `starlette`, `uvicorn`, `python-multipart`, `pywin32` (Windows) |
| Already installed | `anyio` 4.15.1, `httpx` 0.28.1, `pydantic` 2.14.2, `jsonschema` 4.26.0, `langgraph` 1.2.20 |
| Main risk | `pywin32` DLLs and post-install step under Smart App Control. stdio needs no web server. If the SDK cannot be imported, P1 stops and reports; no security setting is weakened |
| Existing pins | Must not change; P1 aborts otherwise |
| External services, credentials | None |
| Cost | $0. Network once, in P1, for the dry run and wheel download — with approval only |

---

## 16. Implementation roadmap P1–P8 [PROPOSED]

Every phase: inspect first; only the approved phase; offline; temporary folders; M5 regression rule (§12); integrity
checks; document; report; stop.

| Phase | Objective | Files | Tests | Done when | Approval |
|---|---|---|---|---|---|
| **P1 Dependencies** | Install the MCP SDK safely (§19.2) | `pyproject.toml`, `requirements-lock.txt` | Import under Smart App Control; two-process stdio call; full suite | No pin changed; lock = environment | **Required** |
| **P2 Typed contracts** | Team state and role contracts | `schemas/team.py` | Unit: every rule, bounds, hashes, embedded M5 validity; overlay shape re-verified as a test | M5 tests unchanged | Stop if an M5 change were needed |
| **P3 ERP lookup, MCP server and client** | Lookups locally and over MCP | `tools/erp_lookups.py`, `mcp/server.py`, `mcp/client.py` | Unit: lookup contract first (gate for exposure). Integration, real processes: parity for every tool and failure; allow-list both ways; timeout; killed server; malformed reply; no write path; no network | R3, R6, R7 shown by tests | No |
| **P4 Roles** | Five role classes | `agents/rag_agent.py`, `procurement_agent.py`, `safety_reviewer.py`, wrappers | Unit: each role; every reviewer check; quantity formula and every boundary of §9.3; every §9.4 condition; threshold at 199,999 / 200,000 / 200,001 and 1,000,000 / 1,000,001 | Deterministic, typed | No |
| **P5 Purchase store** | Draft, confirmation, purchase record | `tools/procurement_actions.py` | Unit: each trigger with and without evidence; append-only; draft-after-decision; real-process races; M5 store tests on a database containing the M6 objects | At most one record; none without evidence | **Required** (new write action) |
| **P6 Team graph** | Coordination on M5 approval and checkpoints | `workflows/team_graph.py`, `workflows/team_runner.py` | Integration: every transition; bounds; overlay never downgrades; **no M5 write before the overlay**; every crash row of §13.2 in real processes; M5 and M6 on one record | R2, R4, R8 shown by tests | No |
| **P7 Command line, demonstration, acceptance** | Operator interface and evidence | `scripts/team_workflow.py`, `scripts/demo_team_workflow.py`, `tests/acceptance/`, `tests/fixtures/team/` | Acceptance as real processes; demonstration end to end; M5 CLI and demo unchanged | R9, R10 shown | No |
| **P8 Documentation and regression** | Evidence and status | `docs/` | Full suite; integrity | Every row R1–R11 has executed evidence | No |

---

## 17. Test and acceptance strategy [PROPOSED]

| Level | What |
|---|---|
| Unit | Contracts; each role; each reviewer check; quantity formula and boundaries; threshold boundaries; purchase-store constraints and triggers; allow-list; ERP lookup contract |
| Integration | MCP as two real processes; local-versus-MCP parity; team-graph paths; overlay; M5 and M6 on one record |
| Concurrency | Several real processes creating the same purchase record; approve against reject; with and without the run lock |
| Recovery | Real processes killed at every row of §13.2, then resumed |
| Acceptance | The M6 command line as a real process; offline demonstration; one test per official requirement R1–R11 |
| Regression | M1–M5 tests unchanged; M5 transcript byte-identical; M5 file hashes unchanged |

**Negative tests that must exist.**

| Property | Test idea |
|---|---|
| No M5 auto-log before the overlay | A criticality-C event with a part at its reorder point: the action database has no `log_minor_issue` row at any point; the trace shows the overlay before the first write |
| Overlay never downgrades | Property test over routes: `human_approval`, `clarify`, `refuse` unchanged; `auto_log` only ever becomes `human_approval` |
| Approval bound to the draft | Wrong, missing, truncated or other-run draft hash refused, nothing written |
| No draft after a decision; no changed draft | Trigger tests; a second draft for the run refused |
| No record without evidence | Each of decision, draft, confirmation missing in turn → insert refused |
| No record after rejection, after an M5-CLI approval, or for an unpassed draft | Zero rows |
| Checkpoint is not proof | A forged checkpoint claiming approval or a purchase record is refused |
| Second revision impossible; ninth handoff impossible | Validator and edge tests |
| Reviewer cannot approve; MCP cannot write; unknown MCP tool refused | Contract and source tests |
| Nothing invented | Every §9.4 condition yields no line and an escalation |
| Policy boundaries | Totals of ₹199,999, ₹200,000 → purchase order; ₹200,001 → requisition; ₹1,000,000 → Maintenance Manager; ₹1,000,001 → Plant Head |

Demonstration situations [PROPOSED]: (1) minor event, nothing to buy: auto-logged; (2) minor criticality-C event with
a part at its reorder point: not auto-logged, human approval, one mock purchase order; (3) repeated approval and
resume: still one; (4) rejection: none; (5) reviewer sends a draft back once, then passes; (6) total above ₹200,000:
requisition; (7) existing open order: escalated, no line; (8) MCP failure: escalated, nothing bought; (9) wrong draft
hash refused.

---

## 18. Decision register and open questions

**Approved decisions (user, 2026-11-23).**

| ID | Decision |
|---|---|
| M6-D1 | Five specialist roles: Log Intake, Manual RAG, Maintenance Recommendation, Procurement, Safety Reviewer |
| M6-D2 | Both an MCP server and an MCP client |
| M6-D3 | MCP exposes existing inventory and ERP lookup business logic without duplicating it |
| M6-D4 | Local stdio transport only |
| M6-D5 | Deterministic role classes with offline fake providers |
| M6-D6 | At most one reviewer-requested revision, then human escalation |
| M6-D7 | A separate, versioned M6 state wrapping the M5 workflow state |
| M6-D8 | A separate M6 team graph; the accepted M5 graph is not modified |
| M6-D9 | Procurement prepares a draft and checks inventory through MCP |
| M6-D10 | A mock purchase-order record can be created only after a valid M5 human approval |
| M6-D11 | No real purchase, supplier communication, payment or external procurement operation |
| M6-D12 | No work-order creation in M6 |
| M6-D13 | M3 memory integration excluded until its pending dependencies are approved |
| M6-D14 (Q1) | Add a new read-only `get_open_purchase_orders`; do not modify M2 business logic; expose it through MCP only after its typed input and output are validated |
| M6-D15 (Q2) | Use the existing action database file with separate M6 tables, indexes and triggers; do not modify or weaken M5 tables, constraints or triggers; M6 constraints must verify the matching M5 approval evidence |
| M6-D16 (Q3) | Purchase-order and requisition creation is local only; no procurement write is ever exposed through MCP |
| M6-D17 (Q4) | Apply the policy's ₹200,000 threshold; above it, a requisition instead of a purchase order; boundary and wording taken from the indexed policy document (§9) |
| M6-D18 (Q5) | At most eight agent handoffs per run; one reviewer-requested revision; any further revision request or exceeded limit escalates to a human |
| M6-D19 (Q6) | Deterministic quantity from verified inventory, reorder-point and minimum-order-quantity fields only (§9.3); if data is missing, contradictory or ambiguous, no quantity is invented and the run is escalated |
| M6-D20 (Q7) | Every non-empty procurement draft requires human approval, even when M5 would auto-log the event |
| M6-D21 (Q8) | File names `agents/procurement_agent.py` and `agents/safety_reviewer.py` |
| M6-D22 (Q9) | A separate M6 command line; the M5 command line and its behaviour are not modified |

Mandatory clarifications recorded: A → §8.3; B → §10.3; C → §9; D → §13.2.

**Decisions of 2026-11-23, second set (owner).**

| ID | Decision |
|---|---|
| M6-D23 | Duplicate protection: escalate on a matching open order, and on a matching order raised within the previous 30 days regardless of status; match on verified asset and part identifiers; missing or ambiguous data escalates (§9.5; the ERP table has no asset field, so the asset is verified at class level through the part's inventory record) |
| M6-D24 | M5 approval and M6 procurement creation remain separate transactions, with safe recovery and reconciliation; approval evidence is never manufactured; at most one procurement record per approved run (§10.3, §13.2) |
| M6-D25 | The `get_open_purchase_orders` contract is derived from the actual table; no invented fields; read-only (§7) |
| M6-D26 | MCP over local stdio; Smart App Control and Windows security settings are never weakened; any Windows compatibility blocker is reported (§15) |
| M6-D27 | A separate M6 command line with the familiar commands `start`, `status`, `pending`, `approve`, `reject`, `resume`, `history`; the M5 command line stays unchanged |

**Open points.**

| ID | Point | State |
|---|---|---|
| O1 | Duplicate-procurement rule | Resolved by M6-D23 |
| O2 | Two transactions | Resolved by M6-D24 |
| O3 | ERP lookup contract | Resolved by M6-D25 (§7) |
| O4 | Exact MCP SDK version; whether `pywin32` loads under Smart App Control | Open until the combined dry run and smoke test (§19.2) |
| O5 | Command names | Resolved by M6-D27; the script name `scripts/team_workflow.py` is a proposal |

**Assumptions [ASSUMPTION].** The official rubric will not require model-driven agents or a live MCP service; a mock
purchase record satisfies "Procurement agent" with "no duplicate procurement"; the seeded tables are the
"inventory/ERP mocks" the README means.

---

## 19. Verification performed for this design, and the P1 plan

### 19.1 What was verified and how [VERIFIED]

Read-only: the policy text was read from the indexed corpus; the mock tables were read; one throwaway script ran the
unmodified M5 code against a temporary folder. No project file, database or dependency was changed.

| Point | Result |
|---|---|
| Policy §5 wording and boundaries | As quoted in §9.1 |
| Seeded orders and tiers | 117 orders; total = quantity × unit cost for all; automatic ≤ ₹192,000; Maintenance Manager ₹216,000–₹936,000; Plant Head ≥ ₹1,014,000; none exactly at a boundary |
| Inventory and supplier fields | 280 parts, one supplier row each; no null or negative values; reorder point never 0; 8 parts with zero stock; 63 at or below the reorder point; minimum order quantity 1–10; inventory unit cost = supplier quote for all parts |
| `find_spare_parts` result | Carries every field the formula needs |
| Overlay state | Accepted by M5 `validate_state`, `request_review_node` and `record_decision` |
| Auto-log refusal for an overlay state | `auto_log_node` fails without writing; `log_minor_issue` refuses |
| `risk_route_node` | Takes no store; writes nothing |
| M6 triggers beside M5 tables | All refusal and acceptance cases of §11.2 behave as designed |
| M5 store on a file with M6 objects | Opens, reads, reconciles, integrity check clean |

### 19.2 P1 dependency plan

P1 uses **one combined resolution for `mcp`, `fastapi` and `uvicorn`**, so that the web packages they share are
resolved once. The plan, the expected dependency tree, the Windows risks and the stop conditions are in
[m6_m8_completion_plan.md](m6_m8_completion_plan.md) §8. Nothing has been downloaded or installed.

---

## 20. Changes in revision 2 (2026-11-23)

| Section | Change |
|---|---|
| Status, labels | Revision 2; new label [VERIFIED] |
| §2, §7 | New read-only `get_open_purchase_orders` in a new module (D14); no procurement write over MCP (D16) |
| §4 | Numbered execution order with a "writes" column; the first write is after the overlay |
| §5 | File names fixed (D21); Log Intake includes the context lookup |
| §6 | Handoff bound 8 approved (D18) |
| §8.3 | Auto-log interception strategy and its verification (clarification A; D20) |
| §9 | Rewritten: quoted policy, inclusive boundary, compared value, record kinds and lifecycle, what the policy does not say; exact quantity formula and boundaries without an invented cap; "cannot be evaluated" table; conservative duplicate rule (D17, D19; clarification C) |
| §10.3, §11.2 | Approval bound to the exact draft: confirmation table, draft-after-decision trigger, three-way evidence trigger (clarification B; D15) |
| §13.2 | Crash-recovery table for approval and procurement (clarification D) |
| §14, §17 | Threats and mandatory negative tests extended |
| §18 | Q1–Q9 recorded as M6-D14 to M6-D22; remaining open points O1–O5 |
| §19 | Verification performed; P1 plan |

### Changes in revision 3 (2026-11-23)

| Section | Change |
|---|---|
| Status | Revision 3 |
| §7 | `get_open_purchase_orders` contract derived from the seeded table: its 13 fields, types, nulls and value sets; `raised_within_days` argument; no invented result fields (M6-D25) |
| §9.5 | Duplicate-procurement rule approved (M6-D23); the ERP table has no asset field, so matching is by verified part with the asset checked at class level |
| §18 | M6-D23 to M6-D27; O1, O2, O3, O5 resolved; O4 open until P1 |
| §19.2 | Points to the combined dependency plan |
