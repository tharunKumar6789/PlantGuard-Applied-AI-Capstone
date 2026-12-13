# PlantGuard M6 — P5 execution plan (procurement store)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

**Revision 4, 2026-11-25** — implementation approved by the project owner ("Accelerated P5 Completion"), with two
safeguards resolved in **section 16**: the exact-draft confirmation interface and the store-performed re-check.
Where sections 10, 10.1 and 13 differ from section 16, **section 16 applies** (the re-check is no longer supplied by
P6; the store makes it itself). Decisions P5-D1 to P5-D17 are in section 0.1; changes are listed in section 15.

*Revision 3 header, kept for the record:* revised after the project owner's reviews of revisions 1 and 2. Planning
only; no application code, database, test or dependency was changed by revisions 1 to 3.

Sources: `docs/m6_phase0_design.md` revision 3 (§9–§13), the P2, P3 and P4 completion reports, the M5 action store
and approval code as inspected, the indexed policy document, and two throw-away probes run in a temporary folder (none
for revision 3: its database rule, the unique part index, was already executed in the first probe).

Labels: **[VERIFIED]** inspected in code or data, or executed in a probe · **[DESIGN]** decided in the accepted P0
design · **[OWNER]** project-owner decision of 2026-11-25 (section 0.1) · **[RECOMMENDED]** proposed here ·
**[OPEN]** unresolved technical question (section 13).

---

## 0. Pre-flight

| Check | Result |
|---|---|
| Git | HEAD `7e43b8b`, 0 staged; only this document differs from the planning backup |
| M5 integrity manifest | 37/37 identical |
| M4 frozen configuration | no differences |
| Planning backup | `<team-archive>\backups\plantguard_pre_m6_p5_planning_backup_20261125T084242Z.zip` — 629 files, SHA-256 `980c5dfccc7409a6…`, verified when created; preserved, as are all earlier backups |

### 0.1 Project-owner decisions (2026-11-25)

| ID | Decision | Where applied |
|---|---|---|
| **P5-D1** | A draft confirmation is refused if an M5 decision already exists for that run | §2 trigger, §3, §8 |
| **P5-D2** | The confirming approver must match the approver recorded in the M5 human approval decision | §2 trigger, §3 |
| **P5-D3** | Add an append-only `m6_events` audit table for procurement events, including refused creation attempts. No secrets and no unnecessary sensitive data | §2, §9 |
| **P5-D4** | A changed draft cannot reuse an earlier approval. A new run and a fresh approval are required | §4 |
| **P5-D5** | P6 must re-check stock and purchase-order information immediately before procurement creation | §7, §10 |
| **P5-D6** | The M6 database trigger **and** the application-level validation must both verify every approval binding: run ID, record ID, recommendation hash, procurement draft hash, approver identity | §2, §3 |
| **P5-D7** | At most one procurement record per run, with atomic protection against concurrent duplicate attempts | §2, §7 |
| **P5-D8** | **Policy correction.** Human approval is mandatory for every non-empty draft (accepted P0 decision M6-D20). The procurement policy only decides purchase order versus requisition and the authorisation level; its thresholds can never bypass human approval. P0 and P2 are not modified | §5, §6 |
| **P5-D9** | **Duplicate correction.** Keep: the existing purchase-order duplicate checks, conservative part-number matching, inventory asset-class verification, at most one record per run, atomic protection against concurrent attempts for the same part, escalation for ambiguous or missing data. *(Its first sentence — no permanent restriction without a lifecycle policy — led to the 30-day window of revision 2, which P5-D11 rejects.)* | §2, §7 |
| **P5-D10** | **New run.** A changed procurement draft requires a new maintenance record, raised by a human, hence a new run and a fresh human approval. P6 has no automatic re-run and creates no maintenance record | §4 |
| **P5-D11** | **No expiry.** The 30-day window is rejected. As in the accepted P0 decision, every earlier M6 procurement record remains a duplicate candidate **indefinitely**; a part never becomes eligible because time has passed; the duplicate rule has no time condition. Existing ERP orders are still checked; M6 records stay visible to later M6 checks; concurrent attempts for the same part are handled atomically. Any exception through receiving, cancellation or fulfilment needs a separately approved lifecycle design | §2, §7 |
| **P5-D12** | **P2 unchanged.** `automatic` names the policy authorisation level only. It never bypasses the mandatory human approval of a non-empty draft; every non-empty draft needs valid M5 human approval | §5, §6 |
| **P5-D13** | **Pre-creation re-check.** P6 must supply a typed, validated re-check result bound to the exact draft hash. It must be fresh, cover inventory and existing purchase orders, and cannot be reused for a changed draft. Missing, ambiguous or contradictory evidence prevents creation. The store refuses creation without a valid result | §10 |
| **P5-D14** | **Timestamps.** One canonical UTC format for all M6 records, validated before persistence, compared consistently. No 30-day expiry | §9.1 |
| **P5-D15** | **Approved but not created.** A distinct P6 outcome (`approved_but_not_created`): the M5 approval evidence is preserved, no procurement record is created, an M6 audit event is recorded with the reason, and no M5 decision is ever fabricated, modified or overwritten | §8.1 |

| **P5-D16** | **Exact-draft approval (owner, "Accelerated P5 Completion").** The approver is shown the complete draft and its canonical SHA-256 hash and confirms that exact hash; the confirmation records run, record, recommendation hash, draft hash and approver; the M5 approval must follow it, by the same approver; all five bindings are verified independently at creation; missing, stale, changed or mismatched evidence is refused. Matching names alone are never treated as proof of draft approval. M5 source, schema and command line are not modified | §16.1 |
| **P5-D17** | **Authentic re-check (owner, same message).** The re-check is made by a trusted service inside the store, never accepted from a caller: it reads inventory and ERP orders through the existing read-only lookups, covers every part of the stored draft, is bound to run, record and the recomputed draft hash, records parts, evidence, outcome and UTC time, runs after the M5 approval, and is refused when incomplete, inconsistent or older than **300 seconds** at creation | §16.2 |

Implementation was approved on 2026-11-25. Former open points A1 and T1 are closed (T1: 300 seconds).

---

## 1. Existing database architecture [VERIFIED]

**File.** `runtime/outputs/workflow_actions.sqlite3`, created by `tools/workflow_actions.ActionStore`. It does **not
exist** in the project today: `runtime/outputs/` is empty (M5 was only ever run in temporary folders). There are no
existing approval records and no procurement table of any kind. The findings come from the code and from a database
created by the unmodified M5 store in a temporary folder.

**Settings.** `PRAGMA user_version = 1` (the M5 schema version), journal mode `delete`, `foreign_keys = ON`,
`synchronous = FULL`, busy timeout 30 s, one connection per operation. SQLite 3.50.4.

**Objects (9).**

| Object | Definition |
|---|---|
| table `decisions` | `decision_key` TEXT PK (64 chars) · `run_id` TEXT NOT NULL **UNIQUE** · `record_id` TEXT NOT NULL · `recommendation_hash` TEXT NOT NULL (64) · `decision` IN (`approve`, `reject`) · `approver` TEXT NOT NULL, not blank · `note` TEXT NOT NULL DEFAULT '' · `decided_at` TEXT NOT NULL |
| table `actions` | `action_key` TEXT PK (64) · `action_type` IN (`log_minor_issue`, `request_human_review`, `approved`) · `run_id`, `record_id` NOT NULL · `recommendation_hash` (64 or NULL; required except for a review request) · `decision_key` REFERENCES `decisions` (set exactly for `approved`) · `review_id` (set exactly for a review request) · `payload_json` (valid JSON) · `created_at` |
| index `ux_actions_one_per_record` | UNIQUE (`action_type`, `record_id`) for `log_minor_issue` and `approved` |
| index `ux_actions_one_review_per_run` | UNIQUE (`run_id`) for `request_human_review` |
| trigger `actions_approved_needs_decision` | an `approved` action is refused unless a `decisions` row exists with the same decision key, run, record and recommendation hash and `decision = 'approve'` |
| 4 triggers `*_no_update`, `*_no_delete` | both tables are append-only |

**Identifiers.** Run ID = `RUN-` + first 12 hex digits (upper case) of SHA-256(record ID): one record, one run.
Keys are SHA-256 of `|`-joined text: decision key = (`decision`, run ID, recommendation hash); approved-action key =
(`approved`, record ID). Recommendation hash = SHA-256 of the canonical JSON of the recommendation.

**Approval evidence and its validation.**

- `ActionStore.record_decision` is the **only** code that writes a decision. It accepts one only for a pending
  human-approval state with a recorded review request, recomputes the recommendation hash itself, and writes the
  decision and (for an approval) the approved action in **one** `BEGIN IMMEDIATE` transaction. First decision wins;
  the same decision again returns the existing rows; a different one is `DecisionConflict`.
- `decide_run` (checkpoints) is the M5 caller: the operator supplies run ID, record ID and recommendation hash.
- `verify_evidence` (approvals) refuses a checkpoint that claims a decision or approved action the database does not
  hold. `integrity_violations()` reports approved actions without a matching decision; nothing is repaired.
- Public reads usable by M6: `decision_for_run(run_id)`, `action(key)`, `actions(run_id)`, `review_request(run_id)`,
  `approved_action_key(record_id)`, `integrity_violations()`, `initialize()`.

**Transactions.** Every M5 write is one `BEGIN IMMEDIATE` on its own connection; any failure rolls back. Exactly-once
comes from constraints (insert; on a constraint error adopt the existing row), never from check-then-write.

**Duplicate protection in M5.** The unique indexes above; `decisions.run_id` UNIQUE; the per-run file lock
(`workflows/locks.run_lock`; released by the operating system when a process dies), which only avoids wasted work.

**Tolerance of extra objects — probe results.**

| Probe | Result |
|---|---|
| Unmodified M5 store on a file that also holds the M6 objects of section 2 | Opens; `integrity_violations()` empty; `reconcile()` clean; reads work |
| M5 rows of `sqlite_master` and `user_version` before and after creating the M6 objects | Identical; `user_version` still 1 |
| Unmodified M5 store on a **new** file that holds only M6 objects | **Refused**: "the file is not an empty or PlantGuard action database" |

Consequence: the M6 store must let M5 create its schema first (the public `ActionStore.initialize()`), then add its
own objects, and must never set `user_version`.

**Mock ERP table.** `runtime/mock_api/purchase_orders.json`: 13 fields, no asset field, read-only. M6 never writes
to it; an M6 purchase record is a separate local record.

---

## 2. Proposed new tables and constraints

All in the same file (a trigger can only read tables of its own database, and the approval evidence is in
`decisions`) [DESIGN M6-D15]. Prefix `m6_`. `CREATE` only: no `ALTER`, no change to any M5 object or to
`user_version`. Every table append-only (UPDATE and DELETE refused by triggers). Every statement below was executed
in the revision-2 probe.

| Object | Definition | Purpose | Basis |
|---|---|---|---|
| `m6_meta` | one row: `schema_version = 1` | version check for M6 objects only | [DESIGN] |
| `m6_drafts` | `run_id` PK · `record_id` · `recommendation_hash` (64) · `draft_hash` (64) · `draft_json` (valid JSON, canonical text) · `verdict` IN (`pass`, `escalated`) · `created_at` | the one immutable draft of a run | [DESIGN] |
| trigger on `m6_drafts` insert | refuse if any `decisions` row exists for the run | no draft added or swapped after a decision | [DESIGN] |
| `m6_confirmations` | `run_id` PK · **`record_id`** · `recommendation_hash` · `draft_hash` · `approver` (not blank) · `confirmed_at` | the operator named this exact draft when approving | [DESIGN]; `record_id` added for P5-D6 |
| trigger on `m6_confirmations` insert | (a) refuse if a `decisions` row already exists for the run; (b) refuse unless the `m6_drafts` row with the same run, **record**, recommendation hash and draft hash exists with verdict `pass` | a confirmation can only belong to this run's own passed draft, and can never be attached to an approval that already exists | [OWNER P5-D1], [DESIGN] |
| `m6_purchase_records` | `purchase_key` PK (64) · `run_id` **UNIQUE** · `record_id` · `recommendation_hash` · `draft_hash` · **`approver`** · `kind` IN (`purchase_order`, `purchase_requisition`) · `total_inr` > 0 · `required_authorisation` IN (`automatic`, `maintenance_manager`, `plant_head`) · `payload_json` · `created_at` | the mock order or requisition; at most one per run | [DESIGN], [OWNER P5-D7]; `approver` added for P5-D6 |
| CHECKs on `m6_purchase_records` | kind and authorisation level must agree with `total_inr` (section 6); numbers written into the SQL from the P2 constants | a record whose kind or level contradicts its total cannot exist | [RECOMMENDED] |
| trigger on `m6_purchase_records` insert — **all five bindings** | three refusals, each on run ID + record ID + recommendation hash: **(1)** no `decisions` row with `decision = 'approve'` **and `approver = NEW.approver`** → `m6_approval_evidence_missing`; **(2)** no `m6_drafts` row with `draft_hash = NEW.draft_hash` and verdict `pass` → `m6_passed_draft_missing`; **(3)** no `m6_confirmations` row with `draft_hash = NEW.draft_hash` **and `approver = NEW.approver`** → `m6_confirmation_missing` | the database itself enforces run, record, recommendation hash, draft hash and approver identity | [OWNER P5-D2, P5-D6] |
| `m6_purchase_lines` | (`purchase_key`, `part_number`) PK · `quantity` > 0 | which parts each record contains; the list later M6 duplicate checks read | [DESIGN] |
| **unique index on `m6_purchase_lines(part_number)`** | a part can be in at most one M6 purchase record; **no time condition** | the atomic form of the P0 rule "an earlier M6 procurement record is a duplicate candidate": of two concurrent creations for the same part, exactly one commits. No expiry | [OWNER P5-D7, P5-D11]; [VERIFIED in the first probe] |
| `m6_events` | autoincrement `event_id` · `run_id` · `kind` IN (`draft_stored`, `draft_confirmed`, `purchase_created`, `purchase_refused`) · `reason` (a code, or NULL) · `draft_hash` (or NULL) · `at` | append-only audit trail, including refused creation attempts | [OWNER P5-D3] |

`m6_events` holds identifiers, codes, hashes and times only: no approver name, no free text, no draft content, no
recommendation text, no secret.

Every time column of an M6 table has a CHECK for the canonical format of section 9.1 [OWNER P5-D14].

**Revision-2 probe outcomes [VERIFIED].**

| Attempt | Database answer |
|---|---|
| Confirmation naming another record | refused (`m6_confirmation_without_passed_draft`) |
| Purchase before any decision | refused (`m6_approval_evidence_missing`) |
| Purchase claiming an approver other than the one in the M5 decision | refused |
| Purchase with a changed draft hash | refused (`m6_passed_draft_missing`) |
| Purchase for run 2 when only run 1 has an approval | refused — an approval of another run authorises nothing |
| Confirmed by one person, decided by another: purchase as the confirmer | refused (decision approver differs) |
| …same: purchase as the decider | refused (`m6_confirmation_missing`) |
| Confirmation after a decision exists (e.g. approved through the M5 command line) | refused (`m6_confirmation_after_decision`) |
| Purchase without a confirmation | refused |
| Purchase with all evidence | accepted once; a second record for the run refused (UNIQUE) |
| Same part in a second run's record (unique index; first probe) | refused (`UNIQUE constraint failed: m6_purchase_lines.part_number`), whatever the time between the two |
| Unmodified M5 store afterwards | opens; integrity check empty; reconcile clean |

The revision-2 probe also exercised a 30-day window trigger. That trigger is **not** part of the plan any more
(P5-D11); the probe result is mentioned only for the record.

---

## 3. Approval verification flow

**What counts as human approval** [VERIFIED / DESIGN]: only a row in the M5 `decisions` table with
`decision = 'approve'` for this run, record and recommendation hash, written by the unchanged M5 `record_decision`.
Not a reviewer `pass`, not an M5 `log_minor_issue` action, not a checkpoint field, not a caller's value, not a mirror
file, and never the policy level `automatic` (section 5).

**Bindings checked twice** [OWNER P5-D6] — by the M6 store in Python from the database, then again by the trigger
inside the purchase transaction:

| Binding | Application check | Trigger check |
|---|---|---|
| Run ID | draft, confirmation and M5 decision all carry this run ID | all three sub-queries match `NEW.run_id` |
| Record ID | equal in draft row, draft content, confirmation and decision; run ID is derived from it | all three match `NEW.record_id` |
| Recommendation hash | equal in draft row, draft content, confirmation, decision and the M5 approved action | all three match `NEW.recommendation_hash` |
| Draft hash | **recomputed** from the stored draft; equals the draft row's column and the confirmation's | draft row and confirmation match `NEW.draft_hash` |
| Approver identity | confirmation approver = M5 decision approver | decision and confirmation both match `NEW.approver` |

Application-only checks (not expressible in SQLite): the stored draft parses as a `ProcurementDraft`, its text is the
canonical form, its hash recomputes to the stored value (SQLite has no SHA-256), it has purchase lines, kind and
authorisation recompute from the total, the M5 approved action exists and M5 `integrity_violations()` does not list
it.

M6 never writes `decisions` or `actions`. Missing evidence is reported (`ApprovalEvidenceMissing`), never created.

### 3.1 Sequence: confirmation → M5 decision → M6 creation [reviewed]

```
operator: approve <run> <record> <recommendation hash> <draft hash> <approver>          (P7 command)
 1  M6 checks the four values against the stored draft (recomputing both hashes); no decision exists yet
 2  T2  M6 writes the confirmation          (refused if a decision exists, or the draft is not this run's passed draft)
 3  T3  M5 record_decision, unchanged       (re-checks run, record and recommendation hash itself; writes decision
                                             + approved action)
 4      P6 re-checks stock and orders with fresh read-only lookups -> typed result      [OWNER P5-D5, P5-D13]
 5  T4  M6 creates the purchase record      (application checks + trigger; insert or adopt)
```

| Requirement | How it is met |
|---|---|
| A confirmation cannot be attached to an unrelated approval | The confirmation's key is the run ID; it needs this run's own passed draft (same record and hashes); none can be written once any decision exists for the run |
| An M5 approval from another run cannot authorise this draft | Every trigger condition matches run ID **and** record ID **and** recommendation hash; `decisions.run_id` is unique |
| A changed draft cannot pass the trigger | The draft row is immutable and unique per run; confirmation and purchase must carry its exact hash |
| The trigger enforces the same critical bindings as the code | Table above; each binding has a test in which the application check is bypassed |
| The person who confirmed is the person who approved | Step 3 is refused by the M6 command when a confirmation by another approver exists (application); the trigger refuses the purchase if the names differ (database) |
| An approval given through the M5 command line | No confirmation exists and none can be added afterwards: the approval covers the recommendation only; no purchase record. This is the safe outcome |

Limit, stated plainly: the approver name is a typed audit value, not authentication (M5 decision D6; authentication
is M8). "Approver identity" therefore means "the same recorded name on the confirmation and on the M5 decision".

---

## 4. Canonical draft hash and changed drafts

[VERIFIED — implemented and tested in P2; reused unchanged.]

- Serialization: `ProcurementDraft.model_dump(mode="json")` → M5 `canonical_json()` (`json.dumps(sort_keys=True,
  separators=(",", ":"), ensure_ascii=False, allow_nan=False)`) → UTF-8 bytes.
- Hash: SHA-256 hex digest (`schemas/team.draft_hash`). It covers every field: run, record, asset tag and class,
  recommendation hash, all lines (part, description, quantity, unit cost, total, supplier, tier, lead time, stock
  figures), in-stock parts, notes, total, kind, authorisation, attempt.
- Stored: `draft_json` holds exactly that canonical text; `draft_hash` the digest.
- On every use (confirmation, purchase, recovery, read): parse → validate → recompute → compare with the column, the
  confirmation and whatever a caller supplied. A caller's or checkpoint's hash is only ever compared.

**A changed draft** [OWNER P5-D4]: a different draft has a different hash. It cannot replace the stored draft (one
per run, append-only, none after a decision), cannot be confirmed, and cannot pass the purchase trigger. An earlier
approval is therefore never reused. A changed draft needs **a new maintenance record, a new run and a fresh human
approval** [OWNER P5-D4, P5-D10]. A run ID is derived from the record ID, so a new run can only come from a new
record. That record is raised by a person: P6 has **no automatic re-run and never creates a maintenance record**.
The earlier run stays as it is, with its approval, its draft and its events.

---

## 5. Procurement policy interpretation

### 5.1 Two separate questions [OWNER P5-D8]

| Question | Answer | Decided by |
|---|---|---|
| Does this draft need a human approval before anything is created? | **Yes, always, for every non-empty draft**, whatever its total | Accepted P0 decision M6-D20 (and M6-D10). Enforced by the P4 overlay rule (`m6_procurement_requires_approval`), by the store's application checks and by the purchase trigger |
| Which kind of record, and which authorisation level does the policy require for it? | From the draft total (section 6) | The procurement policy, through the existing P2 functions |

The policy thresholds never answer the first question. In particular the policy sentence "System may generate and
approve automatically" (up to ₹200,000) is **not applied** by M6: M6 is stricter and creates nothing without a human
approval. No M6 code path creates a record from a policy level.

### 5.2 Source text [VERIFIED]

Indexed corpus document `spares-procurement` (VPW-SOP-MNT-042), chunk `spares-procurement#s5-01`, section "5.0
Purchase authorisation thresholds and automation":

> | Order Value Threshold (INR) | Generation Mechanism | Required Authorisation Level |
> | **Up to ₹200,000** | System may generate and approve automatically | **Reorder System (Automated)** |
> | **Above ₹200,000 and up to ₹1,000,000** | Manual PO generation mandatory | **Maintenance Manager** (Single Signature) |
> | **Above ₹1,000,000** | Manual PO generation mandatory | **Plant Head** (Countersigned by Finance Controller) |
>
> 5.1 … No purchase order exceeding ₹200,000 may be raised automatically under any circumstances. If an automated
> replenishment calculation yields a total purchase requirement exceeding ₹200,000, the ERP will restrict output to a
> Purchase Requisition (PR) and block automated PO creation. …
>
> 5.2 … Splitting single requisitions into multiple line items or consecutive sub-₹200,000 purchase orders within a
> 30-day window to bypass approval thresholds constitutes an immediate compliance violation.

| Point | Reading | Basis |
|---|---|---|
| ₹200,000 | Inclusive: "up to" includes it; "exceeding" / "above" start at ₹200,001 | wording |
| Amount compared | The order value = the "total purchase requirement": the total of the whole draft, whole rupees | §5.1 wording |
| ₹1,000,000 | Inclusive for the Maintenance Manager level; Plant Head strictly above | wording |
| Splitting | One record per run with one total; never several records for one draft | §5.2 |

Not stated by the policy, so not claimed: taxes, freight, other currencies, the anchoring of the 30-day window, what
happens after an order is received.

## 6. Purchase order or requisition

Applies only **after** the mandatory human approval of section 5.1.

| Draft total | Human approval | Record kind | Policy authorisation level, stored in `required_authorisation` |
|---|---|---|---|
| ₹1 – ₹200,000 | **required** | mock `purchase_order` | policy level "Reorder System (Automated)" — P2 value `automatic` |
| ₹200,001 – ₹1,000,000 | **required** | mock `purchase_requisition` | Maintenance Manager — `maintenance_manager` |
| above ₹1,000,000 | **required** | mock `purchase_requisition` | Plant Head — `plant_head` |
| 0, negative, not a whole number, no lines | — | none; refused | — |

- Single definition: the existing P2 functions `record_kind_for` and `required_authorisation_for` [VERIFIED];
  unchanged. The store recomputes and the table CHECKs refuse a contradiction.
- `required_authorisation` records the level the **policy** names for that value. It is recorded as *required*,
  never as *granted*, and it is not the M6 approval.
- **`automatic` describes the policy authorisation level only** [OWNER P5-D12]. It does not bypass the mandatory
  human approval of a non-empty draft: every non-empty draft still needs a valid M5 human approval, and a record with
  level `automatic` is refused by the store and by the trigger exactly like any other when that approval is missing.
- P2 contracts and implementation stay unchanged. So that the stored value cannot be misread, the record payload also
  carries `human_approval: "required_and_recorded"` with the M5 decision key, and command output (P7) labels the
  field "policy authorisation level".
- A record is `created` and immutable. M6 never converts a requisition into an order and never records a sign-off.

Boundary tests: 199,999 · 200,000 · 200,001 · 1,000,000 · 1,000,001 — each with its expected kind and level accepted,
every other combination refused by the store and by the CHECK, **and each refused without a human approval** (the
lowest level included).

---

## 7. Duplicate protection

### 7.1 Layers

| Layer | When | Rule | Basis |
|---|---|---|---|
| A. Existing ERP orders | Drafting (P4, unchanged) | Part verified through `find_spare_parts` (one record, the asset's own class); `get_open_purchase_orders(part, raised_within_days=30)` — the approved lookup arguments; **any** order returned for the part → no line, possible duplicate, the reviewer escalates. The ERP table has no asset field, so matching is by part number, conservatively | [DESIGN M6-D23], [VERIFIED P4] |
| B. Earlier M6 records | Drafting (P4 input, supplied by P6) | The store's `purchased_part_numbers()` — **every** part of **every** M6 record, with no time limit — feeds `earlier_purchase_part_numbers` of the Procurement request: such a part gets no line, a possible-duplicate note, and the run escalates | [DESIGN §9.5], [OWNER P5-D11] |
| C. Fresh re-check | Immediately before creation (P6) | Inventory and ERP orders looked up again; the result is typed and bound to the draft hash (section 10.1). Disagreement, an order for a drafted part, or a failed lookup → no record | [OWNER P5-D5, P5-D13] |
| D. One record per run | Creation (database) | Deterministic key and UNIQUE `run_id`: insert, or adopt the existing row | [OWNER P5-D7] |
| E. One M6 record per part | Creation (database, inside T4) | Unique index on `m6_purchase_lines(part_number)`, no time condition: a second record containing the part is refused and its whole transaction rolled back | [OWNER P5-D7, P5-D11] |
| F. Ambiguous or missing data | Any | Unreadable database, incomplete M6 objects, a stored draft that fails validation, a record without its lines, a failed lookup → nothing is created; reported; escalated; never repaired | [OWNER P5-D9] |

`BEGIN IMMEDIATE` takes the database write lock before anything is read, so layers D and E are atomic across
processes: of two simultaneous attempts one commits and the other sees its rows. Layer E does not depend on layer B
having run: even if two runs draft the same part at the same moment and both are approved, only one record is created.

### 7.2 Situations

| Situation | Outcome |
|---|---|
| Existing matching order in the ERP table | Layer A: no line, escalation |
| Part already in an earlier M6 record, however old | Layer B: no line, escalation |
| Duplicate request; lost response; repeated recovery | Layer D: the existing record is returned, `created = false` |
| Repeated approval submission | M5: same decision → existing rows; different → `DecisionConflict`. M6: same confirmation → existing; another draft hash or approver → refused |
| Concurrent writes for one run | Layer D: one row |
| Two runs with the same part, both approved | Layer E: one record; the other run ends `approved_but_not_created` (section 8.1) |
| Interrupted transaction | SQLite rolls back record, lines and event together; re-run inserts once |
| Ambiguous order history | Layer F |

### 7.3 How M6 records take part in later checks, and the limits [OWNER P5-D11]

- An M6 purchase record is local. It is **never** written to the mock ERP table, so `get_open_purchase_orders` never
  returns it. Layers B and E are how M6 sees its own earlier purchases; both read `m6_purchase_lines`, which is
  append-only, so a record stays visible to every later check.
- **No expiry.** Every earlier M6 record remains a duplicate candidate indefinitely. A part does not become eligible
  again because 30 days, or any other time, have elapsed. Neither layer B nor layer E has a time condition.
- The ERP check (layer A) is unchanged and still runs for every part that would get a line.
- The mock has **no receiving process**: an M6 record never becomes received, cancelled or fulfilled. The consequence
  is accepted: **a part contained in an M6 purchase record cannot be purchased again through M6.** A later run that
  needs the part escalates to a human (layer B), and creation is refused should it get that far (layer E).
- **Any exception** — releasing a part after receipt, cancellation or fulfilment — **needs a separately approved
  lifecycle design.** None is planned here; no table, column or code path for it is prepared.
- A rejected run, an escalated draft, a run approved through the M5 command line and a run that ended
  `approved_but_not_created` create no record and therefore never block a part.

---

## 8. Crash recovery

Recovery starts from the database, never from a checkpoint or command input. One idempotent store method,
`ensure_purchase_record(...)`, reads the draft, the confirmation and the M5 decision, re-validates and recomputes
everything of section 3, and then inserts or adopts. It has no code that writes a decision or a confirmation.

| # | Interruption | On disk | Recovery | Records |
|---|---|---|---|---|
| 1 | Before the draft is stored | nothing from M6 | the step runs again | 0 |
| 2 | After the draft row, before the caller learns of it | draft | `store_draft` again adopts the same draft; a different one is a conflict | 0 |
| 3 | Waiting for the operator | draft, M5 review request | nothing runs | 0 |
| 4 | After the confirmation, before the M5 decision | confirmation, no decision | authorises nothing. Approve again **by the same approver** adopts the confirmation, then M5 records the decision. Another approver is refused by the M6 command. A rejection makes the confirmation inert | 0 |
| 5 | **After M5 approval, before M6 validation** | decision, M5 approved action, confirmation | `ensure_purchase_record`: P6 re-check, then validation, then one insert | 1 |
| 6 | **During the M6 transaction** | SQLite rolls back record, lines and event | as 5 | 1 |
| 7 | **After persistence, before the response** | record exists | adopts it (`created = false`); no second record, no second event of creation | 1 |
| 8 | Repeated recovery; database reopened; process restarted | complete | adopts; rows unchanged | 1 |
| 9 | Approval through the M5 command line | decision, no confirmation | no record; a confirmation can no longer be added (P5-D1) | 0 |
| 10 | Draft row altered outside the module | hash no longer matches | refused; integrity violation reported | 0 |
| 11 | Fresh re-check fails or disagrees after approval; or the part is already in another M6 record | decision, confirmation | no record; `purchase_refused` event with the reason; outcome `approved_but_not_created` (section 8.1); a new record and run are needed for a purchase (P5-D10) | 0 |

Guarantees: at most one record per run; never one without an `approve` decision, a passed draft and a confirmation by
the same approver; the draft hash is recomputed on every recovery; recovery never creates approval evidence.

Row 7 and row 11 interact: once a record exists, recovery adopts it **without** a new re-check (the purchase already
happened); the re-check applies only when no record exists yet.

### 8.1 Outcome `approved_but_not_created` [OWNER P5-D15]

A run whose recommendation was validly approved but whose procurement record was **not** created has its own,
distinct outcome. It is defined here because the store produces the facts; reporting it is P6.

| Aspect | Rule |
|---|---|
| When | An `approve` decision exists for the run, the run has a stored draft with purchase lines, and creation was prevented: no confirmation (approved through the M5 command line), approver mismatch, draft not passed, hash mismatch, re-check missing / stale / for another hash / not `verified`, part already in another M6 record, or the store unavailable |
| M5 evidence | **Preserved exactly.** The decision row and the approved-recommendation action stay as written. M6 never fabricates, modifies or overwrites a decision; it has no code that writes `decisions` or `actions`, and both tables are append-only |
| M5 state | Unchanged: the embedded M5 state still ends `approved_recorded`. The approval covers the recommendation |
| Procurement record | None. `ensure_purchase_record` returns a typed refusal: `created = false`, no record, a **reason code** |
| Audit | One `purchase_refused` event: run ID, reason code, draft hash, time (no names, no text) |
| Explanation | The reason code (for example `confirmation_missing`, `approver_mismatch`, `recheck_missing`, `recheck_stale`, `recheck_not_verified`, `recheck_for_other_draft`, `duplicate_part`, `draft_not_passed`, `draft_hash_mismatch`) and a fixed sentence per code are returned to the caller and shown to the operator |
| Where P6 reports it | In the P6 run result and the team state's error list (`TeamError`, kind `approved_but_not_created`, detail = reason code), derived from the database: decision present, record absent, refusal event present. No P2 or M5 field is added or changed. If P6 finds that a dedicated state field is needed, that is a P2 contract change needing separate approval |
| Repeat | Re-running recovery repeats the same refusal (one more event per attempt) until the cause is removed; it never creates a second record and never touches the decision |
| Way forward | A person raises a new maintenance record (P5-D10) |

---

## 9. Transaction boundaries

| Transaction | Owner | Content |
|---|---|---|
| T1 store draft | M6 | `m6_drafts` row + `draft_stored` event |
| T2 confirmation | M6 | `m6_confirmations` row + `draft_confirmed` event |
| T3 decision | **M5, unchanged** | `decisions` row (+ `actions` approved row) |
| T4 purchase | M6 | `m6_purchase_records` row + all `m6_purchase_lines` rows + `purchase_created` event — all or nothing |
| T5 refusal | M6 | one `purchase_refused` event (written after T4 has rolled back, or when validation refuses before T4) |

Each is one `BEGIN IMMEDIATE` on its own connection with the M5 pragmas (`foreign_keys = ON`, `synchronous = FULL`,
30 s busy timeout). T3 and T4 stay separate [DESIGN M6-D24]. A refused attempt repeated by recovery writes one
refusal event per attempt; events are a log, not a state, and never decide anything. Mirrors
(`purchase_records.jsonl`) are regenerated after a commit by atomic replace, are never read to decide anything, and a
failed mirror write does not fail the purchase.

### 9.1 Canonical timestamp format [OWNER P5-D14]

| Item | Rule |
|---|---|
| Format | `YYYY-MM-DDTHH:MM:SS+00:00` — UTC, whole seconds, 25 characters. This is the form the M5 store already writes (`datetime.astimezone(UTC).isoformat(timespec="seconds")`) [VERIFIED] |
| Applies to | every time column of every M6 table (`created_at`, `confirmed_at`, `at`) and the `checked_at` of the re-check result |
| Source | the store's injected clock (the M5 store's clock), never a caller's string. A caller-supplied time (only the re-check's `checked_at`) must already be in the canonical format |
| Validation before persistence | one function: must parse as an aware datetime, be UTC, and re-format to exactly the same 25 characters; otherwise the write is refused |
| Database | a CHECK on each time column: length 25 and the fixed pattern (`GLOB`), so a malformed time cannot be stored even past the application |
| Comparison | fixed-width UTC strings order exactly like the instants they denote, so plain string comparison is used everywhere (application and SQL). No `julianday()`, no local time, no arithmetic on durations inside triggers |
| Use | ordering of events, "re-check not older than the decision", freshness of the re-check. **Not** used for any duplicate expiry: there is none |

---

## 10. Proposed modules and interfaces

**One new module**: `src/capstone/tools/procurement_actions.py` [DESIGN name]. No other source file changes in P5.
Verifier, hash check, duplicate handling and reconciliation are methods of one store class; separate modules would
add indirection without a second user.

```text
class ProcurementStore:                      # constructed from an M5 ActionStore (same file, mirror folder, clock)
    initialize()                             # M5 initialize() first, then the M6 objects; idempotent
    store_draft(team_state) -> DraftResult                                   # T1; draft with lines + final review
    stored_draft(run_id) -> StoredDraft | None                               # read; validates, recomputes the hash
    confirm_draft(run_id, record_id, recommendation_hash, draft_hash, approver) -> ConfirmationResult      # T2
    confirmation(run_id) -> StoredConfirmation | None                        # read
    ensure_purchase_record(run_id, recheck) -> PurchaseResult                # T4/T5; insert or adopt; recovery entry
    purchase_record(run_id) -> StoredPurchase | None                         # read
    purchased_part_numbers() -> tuple[str, ...]                              # read; every part of every M6 record
    events(run_id=None) -> tuple[...]                                        # read
    refresh_mirror(); reconcile(run_id=None) -> report                       # report, never repair
    integrity_violations() -> tuple[str, ...]                                # records without evidence, bad hashes
```

### 10.1 Pre-creation re-check result [OWNER P5-D5, P5-D13]

The store has no lookups and cannot verify stock or orders itself. P6 performs the re-check and hands the store a
typed, validated result; **without a valid one the store refuses creation.**

| Field | Content |
|---|---|
| `run_id`, `record_id` | the run being purchased |
| `draft_hash` | the exact hash of the draft that was re-checked |
| `outcome` | `verified`, or `not_verified` |
| `reason_codes` | empty for `verified`; otherwise the reviewer-style codes (for example `stock_lookup_unverified`, `order_lookup_unverified`, `line_differs_from_inventory`, `quantity_mismatch`, `price_mismatch`, `possible_duplicate_procurement`) |
| `inventory_checked`, `orders_checked` | both must be true: every line's part looked up through `find_spare_parts`, and its orders through `get_open_purchase_orders` |
| `parts_checked` | the part numbers that were looked up; must equal the draft's line parts |
| `checked_at` | canonical UTC timestamp (section 9.1) |

It is a frozen, strictly validated model defined in the store module (P2 is not changed).

| Store rule | Refusal reason |
|---|---|
| No result supplied | `recheck_missing` |
| Not a valid result (wrong type, missing field, malformed time) | `recheck_invalid` |
| `run_id` / `record_id` differ from the run | `recheck_for_other_run` |
| `draft_hash` differs from the **recomputed** hash of the stored draft | `recheck_for_other_draft` — a result can never be reused for a changed draft |
| `parts_checked` differ from the draft's line parts, or a `*_checked` flag is false | `recheck_incomplete` |
| `outcome` is not `verified` (missing, ambiguous or contradictory evidence) | `recheck_not_verified` |
| `checked_at` is earlier than the M5 decision's `decided_at`, later than now, or older than the freshness limit | `recheck_stale` |

Freshness: the result must be made **after** the approval and shortly before creation. Proposed limit: 300 seconds
between `checked_at` and the store's clock (a constant; value to confirm at implementation review). Each creation
attempt needs its own result; an old one is refused, not extended.

What P6 must do to produce it (P6, not P5): for every line, a fresh `find_spare_parts` and a fresh
`get_open_purchase_orders` through the read-only lookups, judged by the same verification the P4 Safety Reviewer
applies — any disagreement with the approved draft, any order for a drafted part, any failed or unreadable lookup →
`not_verified`. The re-check never edits the draft.

The store records the outcome in the `purchase_created` or `purchase_refused` event (codes only). When a record
already exists, it is adopted and no re-check is needed (section 8, row 7).

Errors (same style as M5): `ProcurementRejected`, `ApprovalEvidenceMissing`, `DraftConflict`, `DuplicatePurchase`,
`StoreUnavailable`.

Reused, not duplicated: M5 `ActionStore` reads and `initialize`; P2 `ProcurementDraft`, `draft_hash`,
`purchase_key_for`, `record_kind_for`, `required_authorisation_for`, `validate_team_state`, `StoredDraftRef`,
`PurchaseRecordRef` — all unchanged. The store has no approval rule of its own: "approved" means "M5 says so".

Not in P5: the approve command and the wiring of section 3.1 (P6 graph node, P7 command line); any lookup; any MCP
exposure. **MCP stays read-only**: the server and client modules must not import the store (existing P3 source tests
plus a new one), and the allow-list stays the two lookups.

Payload of a purchase record [RECOMMENDED]: `mock: true`, kind, policy authorisation level, total, asset tag and
class, the lines as in the draft, draft hash, recommendation hash, `human_approval: "required_and_recorded"` with the
M5 decision key and decision time. The approver name is in the record's own `approver` column (needed for the
binding) and in the M5 decision; it is not copied into events.

---

## 11. Test matrix

All offline, temporary folders only. New files: `tests/unit/test_procurement_store.py`,
`tests/integration/test_procurement_store_concurrency.py` (real processes),
`tests/integration/test_procurement_store_m5.py`.

| Area | Case | Expected |
|---|---|---|
| **Approval** | valid approval + passed draft + confirmation by the same approver + verified re-check | one record, `created = true` |
| | no decision | refused by the store **and**, with the store check bypassed, by the trigger; 0 rows |
| | rejected run | refused; confirmation inert |
| | decision of another run / record / recommendation hash | refused (each; store and trigger separately) |
| | confirmation with another draft hash; no confirmation | refused (each; store and trigger) |
| | **approver differs** between confirmation and decision | refused (store and trigger) |
| | **confirmation attempted after a decision** (M5-path approval) | refused; 0 records |
| | `log_minor_issue` action present, no decision | refused — an automatic action is not approval |
| | reviewer `pass` without a decision | refused |
| | total ≤ ₹200,000 (policy level `automatic`) without a human approval | refused — the threshold never bypasses approval |
| **Draft integrity** | unchanged draft | accepted; hash equal |
| | stored draft altered in quantity / price / part number / supplier (written past the triggers in the test) | hash mismatch → refused; integrity violation |
| | same content, other key order or whitespace as input | same hash; stored text canonical |
| | stored text not canonical | refused |
| | second draft for the run; draft after a decision | refused |
| | changed draft with the earlier approval (stale approval) | refused at confirmation and at the trigger; needs a new run |
| | draft without lines; escalated draft | never purchasable |
| **Policy** | totals 199,999 · 200,000 · 200,001 · 1,000,000 · 1,000,001 | order/`automatic` · order/`automatic` · requisition/`maintenance_manager` · requisition/`maintenance_manager` · requisition/`plant_head` — all with human approval |
| | each wrong kind or level for each total | refused by store and by CHECK |
| | total 0, negative, kind missing | refused |
| | two lines whose sum crosses a threshold | one requisition |
| | payload | carries `human_approval: required_and_recorded` at every level |
| **Duplicates** | `ensure_purchase_record` twice | second `created = false`; one row; one creation event |
| | 8 processes at once for one run, with and without the run lock | one row; every process reports it |
| | approve against reject concurrently | one decision (M5); at most one record |
| | two runs, same part, concurrent creation | one record; the other refused with an event; nothing half-written |
| | same part in another run 1 day, 31 days and 10 years after the first record (injected clock) | refused every time: **no expiry** |
| | `purchased_part_numbers()` after a record, at any later time | contains its parts |
| | schema has no time condition in any duplicate rule (the DDL is inspected) | pass |
| | M6 objects incomplete; unreadable file; record without lines | `StoreUnavailable` / violation; nothing created |
| **Re-check (P5-D13)** | each rule of section 10.1: missing; invalid; other run; other draft hash; incomplete parts or flags; `not_verified`; earlier than the decision; in the future; older than the freshness limit | refused with its reason code; `purchase_refused` event; 0 records |
| | exactly at the freshness limit; one second beyond | accepted; refused |
| | a `verified` result reused after the draft hash differs | refused |
| | record already exists, no re-check value | existing record adopted |
| **Timestamps (P5-D14)** | every written time is the canonical 25-character UTC form | pass |
| | naive time, other offset, fractional seconds, `Z` suffix, date only, text | refused by the validator; and by the CHECK when written past it |
| | string order equals time order across the day, month and year boundaries | pass |
| **Outcome (P5-D15)** | each refusal reason after a valid approval | typed refusal with the reason; no record; one refusal event; M5 `decisions` and `actions` rows byte-identical before and after |
| | repeated attempts | still no record; decision untouched |
| **Recovery** | process killed before T4, inside T4, after T4 | after restart: exactly one record |
| | repeated recovery ×N; new store object on the same file | one record; rows byte-identical |
| | approval still valid after restart; draft hash recomputed on recovery | verified |
| | confirmation without decision after a crash; approve again by the same / another approver | completes / refused |
| **Events** | each event kind written in the same transaction as its row; refusal events for each refusal reason | present, append-only |
| | event content | no approver name, no draft text, no secret |
| **Preservation** | M5 rows of `sqlite_master` and `user_version` before and after M6 creation | identical |
| | M5 store operations (log, review request, decision, reconcile, integrity) on a file with M6 objects | unchanged behaviour |
| | M6 `initialize()` on an empty folder, then M5 | both usable |
| | update / delete on every M6 table | refused |
| | source: no SQL writing `decisions` or `actions`; no network, MCP, subprocess or lookup import; MCP modules do not import the store | pass |
| | project `runtime/` after the tests | unchanged |

Estimated: 150–190 unit tests, 15–20 real-process tests, 15–20 M5-compatibility tests; under 3 minutes of new test
time. One full regression run at the end (30–45 minutes; laptop on power, lid open).

---

## 12. M5 preservation strategy

| Measure | How |
|---|---|
| No M5 file is edited (code, CLI, tests) | 37-file manifest before and after; M4 freeze check |
| No M5 database object is altered | `CREATE` only, prefix `m6_`; a test compares the M5 rows of `sqlite_master` and `user_version` before and after |
| M5 creates its schema first | `ProcurementStore.initialize()` calls `ActionStore.initialize()` before anything else |
| M5 behaviour unchanged with M6 objects present | compatibility tests + the 607 M5 tests in the full run |
| M6 writes no M5 table | source test; triggers only read `decisions` |
| The production database is not created by tests | temporary folders only; `runtime/outputs` checked empty after the run |
| P0 design text, P2, P3, P4 unchanged | file comparison with the implementation backup |

---

## 13. Open points and risks

All questions of revision 2 are decided:

| Rev. 2 question | Resolution |
|---|---|
| Q1 new run | P5-D10: a person raises a new record; no automatic re-run |
| Q2 window for M6 records | P5-D11: rejected; no expiry |
| Q3 the P2 value `automatic` | P5-D12: P2 unchanged; meaning documented |
| Q4 form of the re-check | P5-D13: typed, validated, bound to the draft hash (section 10.1) |
| Q5 timestamp comparison | P5-D14: one canonical format, string comparison (section 9.1) |
| Q6 approved, nothing purchased | P5-D15: outcome `approved_but_not_created` (section 8.1) |

Still open:

| ID | Point | Proposal |
|---|---|---|
| **A1** | **Approval to implement P5** (a new write action) | Required before any code |
| T1 | Freshness limit of the re-check result | 300 seconds; a named constant; confirm at implementation review |
| T2 | Whether P6 will need a dedicated team-state field for `approved_but_not_created` | Not planned: reported through the P6 run result and the existing error list. A new field would be a P2 change needing separate approval |
| T3 | Lifecycle (receiving, cancellation, fulfilment) that would release a part | Out of scope; needs its own approved design (P5-D11) |

Risks: the production database file gets M6 tables the first time the M6 store is used there (never by tests);
trigger text is part of the safety case and must be reviewed line by line; thresholds also appear in SQL CHECKs
(generated from the P2 constants, with a test that they agree); the approver name is a typed audit value, not
authentication (M8); with no expiry, parts accumulate in `m6_purchase_lines` and can never be bought again through
M6 until a lifecycle design exists; a laptop standby can spoil the full run; the socket-block finding of P4
concerns P7.

---

## 14. Implementation sequence (only after approval)

| Step | Work | Gate |
|---|---|---|
| 0 | Pre-flight: Git, M5 manifest, M4 freeze, new implementation backup ZIP | all equal |
| 1 | Schema creation and version check; M5-first ordering; append-only triggers | M5 objects and `user_version` identical; M5 store works on the file |
| 2 | `store_draft`, `stored_draft` with canonical text and hash recomputation; events | draft-integrity tests |
| 3 | `confirm_draft`, `confirmation` (P5-D1, P5-D2) | confirmation tests |
| 4 | `ensure_purchase_record`: five bindings, policy checks, lines with the unique part index, re-check result, typed refusals and refusal events, canonical timestamps | approval, policy, duplicate, re-check, timestamp and outcome tests; trigger tests with the store check bypassed |
| 5 | Reads, mirror, `reconcile`, `integrity_violations` | tampering tests |
| 6 | Real-process concurrency and kill/restart tests | exactly one record in every case |
| 7 | M5 compatibility tests; source tests | green |
| 8 | One full regression run; integrity checks; completion report, test evidence, tracker | acceptance |

Stop conditions: any need to edit an M5, P0, P2, P3 or P4 file; any M5 object changed; a constraint that cannot be
expressed without altering M5; a regression.

---

## 15. Changes

### Revision 4 (from revision 3)

| Section | Change |
|---|---|
| Header, §0.1 | Implementation approved; decisions P5-D16 and P5-D17 added; A1 and T1 closed |
| New §16 | The two safeguards as implemented: the M6-only presentation and confirmation interface; the store-performed re-check with its own table, trigger and 300-second validity |
| §10, §10.1 | Superseded where they differ: `ensure_purchase_record(run_id)` takes the run ID only; there is no caller-supplied re-check result and no `recheck_missing` / `recheck_invalid` / `recheck_for_other_run` / `recheck_for_other_draft` refusal (those states can no longer be constructed); the store module now uses the two read-only lookups |
| §2 | One more table, `m6_rechecks`, with its guard trigger; `m6_purchase_records` gains `recheck_id`; the purchase trigger gains a fourth refusal (`m6_recheck_missing`) and the rule "confirmed not later than decided" |

### Revision 3 (from revision 2)

| Section | Change |
|---|---|
| Header, §0.1 | Revision 3; decisions P5-D10 to P5-D15 added; P5-D9 annotated |
| §2 | **The 30-day window trigger is removed.** A unique index on `m6_purchase_lines(part_number)` with no time condition replaces it; `created_at` dropped from the lines table; canonical-format CHECK on every time column |
| §4 | Changed draft: new maintenance record raised by a person, new run, fresh approval; no automatic re-run or record creation in P6 |
| §6 | `automatic` documented as the policy level only; P2 unchanged; the question of renaming it is closed |
| §7 | Layer B reads every M6 record with no time limit; layer E is the unique index; §7.3 rewritten: no expiry, accepted consequence, lifecycle design required for any exception |
| §8, new §8.1 | Outcome `approved_but_not_created` defined: when, what is preserved, what is recorded, reason codes, how P6 reports it without changing P2 or M5 |
| New §9.1 | Canonical UTC timestamp format, validation, database CHECK, string comparison; `julianday()` no longer used |
| §10, new §10.1 | `purchased_part_numbers()` (all records) replaces the windowed read; the re-check result is specified field by field with the store's refusal rules and the freshness rule |
| §11 | Window cases replaced by no-expiry cases; new re-check, timestamp and outcome cases |
| §13 | Questions Q1–Q6 resolved; remaining: implementation approval and three small technical points |

### Revision 2 (from revision 1)

| Section | Change |
|---|---|
| Header, §0.1 | Revision 2; decision register P5-D1 to P5-D9 added |
| §2 | `record_id` added to `m6_confirmations`; `approver` added to `m6_purchase_records`; the purchase trigger now checks approver identity on both the decision and the confirmation; "no confirmation after a decision" is now a decided rule; **the permanent unique index on part number is removed** and replaced by a 30-day in-transaction trigger; `m6_events` is now decided, with fixed event kinds and no sensitive content; new probe table |
| §3 | Binding table (application and trigger) for all five bindings; the confirmation → decision → creation sequence reviewed against the six requirements; approver limit stated |
| §4 | Changed draft: needs a new run and fresh approval (was "nothing is created") |
| §5, §6 | **Policy correction**: human approval is mandatory for every non-empty draft; the thresholds decide only kind and policy level; the value `automatic` is explained and guarded by an explicit payload field; boundary tests also assert refusal without approval |
| §7 | Rewritten as six layers; how M6 records take part in later checks; limits from the missing receiving process |
| §8 | Rows for the same-approver rule and for a failed pre-creation re-check |
| §9 | Refusal-event transaction |
| §10 | `recent_purchase_parts` replaces the all-time list; re-check value on `ensure_purchase_record`; payload without the approver in events |
| §11 | New cases: approver mismatch, late confirmation, threshold without approval, window boundaries, re-check, events |
| §13 | Former owner decisions O1–O8 resolved (O1–O4, O6 decided; O3 reversed; O5 changed; O7 kept as design); new technical questions Q1–Q7 |

Still open for submission, unchanged: M3 live-memory retest (paid, needs approval) and human confirmation of the M4
golden reviewer scores.

---

## 16. The two safeguards as implemented (revision 4)

Module: `src/capstone/tools/procurement_actions.py`. No M5 file, table, trigger or command is changed.

### 16.1 Exact procurement-draft approval [OWNER P5-D16]

The existing M5 command line shows a recommendation and takes run, record and recommendation hash. It knows nothing
of a procurement draft and cannot be made to show one without modifying it, so it is **not used** for this step. The
store provides an M6-only interface instead; the command that calls it is P7.

| Step | Interface | What is enforced |
|---|---|---|
| 1. Show | `approval_presentation(run_id)` → the complete stored draft as text (every line with quantity, unit cost, line total, supplier, tier, lead time, stock figures; in-stock parts; notes; total; record kind; policy level; "Human approval: REQUIRED") and the draft hash, **recomputed** from the stored draft | The text is generated from the database row, never from a checkpoint or a caller's copy; a draft that no longer matches its hash cannot be shown |
| 2. Confirm | `confirm_draft(run_id, record_id, recommendation_hash, draft_hash, approver)` | All four values must equal the stored draft's; the draft must have been passed by the reviewer; a review request must exist; **no decision may exist yet**; one confirmation per run; a second approver is a conflict |
| 3. Record | row in `m6_confirmations`: run ID, record ID, recommendation hash, draft hash, approver, time; plus a `draft_confirmed` event | Trigger: refused after a decision; refused unless it names this run's own passed draft |
| 4. Approve | the unchanged M5 `record_decision` (through `decide_run`) | M5's own checks. Because a confirmation cannot be written once a decision exists, a valid confirmation always precedes the decision; the purchase trigger also requires `confirmed_at <= decided_at` |
| 5. Same person | — | Application: confirmation approver = decision approver, else `approver_mismatch`. Trigger: both rows must carry the record's approver |
| 6. Create | `ensure_purchase_record(run_id)` | The five bindings (run, record, recommendation hash, draft hash, approver) are checked in Python from the database and again by the trigger; additionally the M5 approved action must exist and be consistent |
| 7. Refuse | — | Missing, changed or mismatched evidence → typed refusal, a `purchase_refused` event, no record, M5 rows untouched |

What is and is not claimed. The proof that *this draft* was approved is the confirmation row: it carries the draft
hash, can only be written before the decision, and only for the run's one immutable draft. **Equal approver names on
two rows are not treated as proof of anything by themselves** (test: a decision by the same name without a
confirmation creates nothing). The approver name is a typed audit value, not authentication (as in M5; authentication
is M8). An approval given through the M5 command line alone is valid for the recommendation and creates no purchase
record (`approved_but_not_created`, reason `confirmation_missing`).

### 16.2 Authentic pre-creation re-check [OWNER P5-D17]

| Requirement | Implementation |
|---|---|
| No caller-constructed booleans | `ensure_purchase_record` takes the run ID and nothing else. No public method has a parameter for a re-check result, a flag or a time (asserted by a test over every public signature) |
| Trusted internal service | The store holds the two read-only lookups (`ErpLookups`: in process, or the MCP client). `_recheck` reads the stored draft from the database, performs the lookups itself and writes the result. Without lookups: `recheck_unavailable`, nothing created |
| Inventory through the approved business logic | `find_spare_parts` for every purchase line and every in-stock part, judged by the P2 function `inventory_finding` (one record, the part asked, the asset's own class, usable cost) |
| ERP orders through the read-only lookup | `get_open_purchase_orders(part, raised_within_days=30)` for every purchase line, judged by `purchase_order_finding` |
| Every part of the exact stored draft | Lines and in-stock parts, in draft order; the list of checked parts must equal the draft's, otherwise `recheck_incomplete` |
| Consistency | Any difference between the draft and what is seen now — price, description, supplier, tier, lead time, stock figures, quantity by the formula, a part no longer in stock, a part of another class — any order returned for a line's part, and any failed, empty, invalid or ambiguous lookup → `not_verified` with the reviewer's reason codes |
| Store-verifiable, bound result | Row in `m6_rechecks`: run ID, record ID, the **recomputed** draft hash, outcome, reason codes, one evidence entry per part (lookup used, verified or not, stock figures, unit cost, number of orders found, issue codes), `checked_at`, `valid_until`. The purchase record names its `recheck_id`; the purchase trigger requires that row to match run, record and draft hash, to be `verified`, and to satisfy `decided_at <= checked_at <= created_at <= valid_until` |
| After the M5 approval | Application: evidence of approval is checked first, then `checked_at >= decided_at` or `recheck_before_approval`. Database: the `m6_rechecks` trigger refuses a row unless an `approve` decision for the run and record exists with `decided_at <= checked_at` |
| Not older than 300 seconds | `valid_until = checked_at + 300 s`, enforced by a CHECK on the row (so no longer validity can be stored), by the application at creation, and by the purchase trigger. `checked_at` is taken **before** the lookups start, so the evidence is never older than stated. A stale re-check is refused (`recheck_stale`), never extended; every attempt makes its own |
| No new dependency, no cryptography | Plain SQLite constraints and the existing lookups. No signature or token is used |

Limit, stated plainly: the guarantee is about the store's interface and its database rules. A program that opens the
SQLite file directly and writes its own rows is outside what any local, single-user store can prevent; the triggers
still refuse such a re-check row unless an approval and the passed draft exist and its validity is exactly 300
seconds, and `integrity_violations()` reports records without their evidence. The lookups are whatever the caller
that builds the store passes in (P6/P7 pass the real registry or the MCP client); the tests pass stand-ins.

Refusal reasons actually produced: `approval_missing`, `run_rejected`, `approval_for_other_record`,
`approval_for_other_recommendation`, `approved_action_missing`, `draft_not_passed`, `draft_invalid`,
`draft_not_canonical`, `draft_hash_mismatch`, `draft_binding_mismatch`, `confirmation_missing`,
`confirmation_for_other_draft`, `approver_mismatch`, `confirmation_after_decision`, `policy_mismatch`,
`recheck_unavailable`, `recheck_before_approval`, `recheck_not_verified`, `recheck_incomplete`, `recheck_stale`,
`duplicate_part`, `constraint_violation`. Outcomes: `created`, `existing`, `not_approved`,
`approved_but_not_created`, `nothing_to_create`.
