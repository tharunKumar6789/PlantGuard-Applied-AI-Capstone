# PlantGuard M6 — P2 completion report (typed contracts)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-24. Phase: M6 P2 of the accepted design (`docs/m6_phase0_design.md` revision 3, §16), original numbering
P2–P8. Scope: typed contracts only. Test detail: [m6_p2_test_evidence.md](m6_p2_test_evidence.md).

## 1. Status

**M6 P2: COMPLETED (local).** Every acceptance check in section 7 passed. Nothing was committed or pushed.
P3 has not been started.

## 2. Pre-flight

| Check | Result |
|---|---|
| Design revision 3, P2 plan, P1 closure report and declaration record read | Done |
| Git | HEAD `7e43b8b`, 233 status entries, 0 staged (the accepted P1 state) |
| M5 integrity manifest | 37/37 identical |
| New backup of the P1-complete tree | `<team-archive>\backups\plantguard_pre_m6_p2_backup_20261124T104804Z.zip` — 603 files, 4,461,734 bytes, SHA-256 `2d0561dffa52fcf2…`; CRC test OK; every member's SHA-256 equals its source; `.env` and `.venv` excluded; sidecar `.manifest.json` beside it. The pre-P1 ZIP was not reused |
| ERP tables inspected before designing | `purchase_orders` (117 rows), `suppliers` (12), `part_suppliers` (280), `inventory` (280): fields, types, value sets, nulls |

**Actual ERP schema versus the design:** identical. `purchase_orders` has exactly the 13 fields of design §7, one field
set for all rows, and **no asset field**. No stop condition arose.

## 3. Files

| File | Status | Content |
|---|---|---|
| `src/capstone/schemas/erp.py` | new | Inventory/ERP contracts |
| `src/capstone/schemas/team.py` | new | Team contracts |
| `tests/unit/test_erp_contracts.py` | new | 166 tests |
| `tests/unit/test_team_contracts.py` | new | 304 tests |
| `docs/m6_p2_completion_report.md`, `docs/m6_p2_test_evidence.md` | new | This record |
| `docs/milestone_tracker.md` | edited | M6 row and M6 section: P1 and P2 status |

No other project file changed (compared file by file with the backup ZIP). No existing test was edited. No scaffold
stub was replaced (they belong to later phases).

## 4. Contract design

### 4.1 `schemas/erp.py`

| Part | Contract | Notes |
|---|---|---|
| Inventory lookup | `FindSparePartsArgs`, `FindSparePartsResult`, `SparePartItem`, `FIND_SPARE_PARTS` | **Re-exported** from the M2 module (same objects, tested with `is`); nothing copied |
| Purchase-order row | `PurchaseOrderRow` | Exactly the 13 table fields. Strict types, unknown fields refused, frozen, nullable columns must be present. Status: 5 values; approval tier: 3 values. All 117 seeded rows validate and serialise back unchanged |
| Row consistency | in `PurchaseOrderRow` | `total_inr = quantity × unit_cost_inr`; `received_on` set exactly when status is `received`; dates not before `raised_on`; `approved`/`in_transit`/`received` need `approved_by`; `pending_approval` has none. A contradictory row is refused |
| Supplier row | `SupplierRow` | Exactly the 7 fields of `suppliers`. Row contract only (see section 9) |
| Purchase-order lookup | `GetOpenPurchaseOrdersArgs` → `GetOpenPurchaseOrdersResult` | Arguments: `part_number` (existing pattern) and optional `raised_within_days` (1–365), nothing else. Result: the rows plus `total_matches`, `returned`, `truncated`; rows unique, for one part, ordered by `raised_on` then `po_id`. No invented result field |
| Tool contract | `GET_OPEN_PURCHASE_ORDERS` (`ToolSchema`), `ERP_MCP_TOOLS` | The two read-only tools of the design's allow-list. Not registered anywhere yet |
| Request/response | `parse_inventory_response`, `parse_purchase_order_response` | Validate the existing `ToolSuccess` / `ToolFailure` envelope for the expected tool; anything else raises `ErpContractError` (field names only, no row values) |
| Missing, ambiguous, contradictory data | `InventoryFinding`, `PurchaseOrderFinding`, `ErpIssueCode`, `inventory_finding()`, `purchase_order_finding()` | One verified record, or explicit issues: `no_response`, `invalid_response`, `lookup_failed`, `part_not_found`, `part_ambiguous`, `part_mismatch`, `asset_class_mismatch`, `unit_cost_zero`, `result_truncated`. A failed or unreadable lookup is never "in stock" or "nothing on order"; nothing is defaulted |

### 4.2 `schemas/team.py`

| Part | Contract | Design |
|---|---|---|
| Vocabulary | `TeamRole` (5), `HandoffPurpose` (6), `Verdict` (`pass`/`revise`/`escalate` — no approve), `RecordKind`, `RequiredAuthorisation`, `OverlayRule`, `NoteKind` | §5, §6, §8.1, §9.2 |
| Bounds | `MAX_REVISIONS = 1`, `MAX_HANDOFFS = 8`; `PERMITTED_TRANSITIONS` (read-only, the 7 transitions, one purpose each) | §6 |
| Handoff | `Handoff`: seq, from/to role (`human` only as a target), purpose, reason codes, attempt | §6 |
| Evidence | `EvidenceItem`, `EvidencePack`: cited chunk text; unresolved citations listed, never dropped | P2 decision 3 |
| Draft | `ProcurementLine`, `InStockPart`, `DraftNote`, `ProcurementDraft`, `draft_hash()` (M5's canonical JSON) | §9.6 |
| Policy boundaries | `record_kind_for()`, `required_authorisation_for()`: ₹200,000 inclusive → purchase order; above → requisition; ₹1,000,000 inclusive → Maintenance Manager; above → Plant Head | §9.2 |
| Verdict | `ReviewVerdict`, bound to the recommendation hash and draft hash it reviewed | §8.1 |
| Role requests/results | `LogIntakeRequest/Result`, `ManualRagRequest/Result`, `RecommendationRequest/Result`, `ProcurementRequest/Result`, `ReviewRequest` (→ `ReviewVerdict`); each carries run ID, record ID and attempt | §5 |
| Team state | `TeamState` / `TeamStateDict`, `team_schema_version = 1` checked first; embeds the complete M5 state, validated by the unmodified M5 `validate_state` | §11.1 |
| References | `Overlay`, `StoredDraftRef`, `PurchaseRecordRef`, `purchase_key_for()` | §8.3, §10, §11.2 |
| Run input/output | `TeamRunInput`, `TeamRunOutput`, `initial_team_state()`, `validate_team_state()`, `to_team_state_dict()`, `team_output()` | — |
| Errors | `TeamStateError`; `TeamError` (step, kind, short detail) | — |

Cross-field rules enforced by the team state (each has a failing-case test):

- IDs agree everywhere; the embedded M5 state is valid on its own and cannot carry extra fields.
- Handoffs count 1…n without gaps, start at Log Intake, each starts where the previous ended, at most 8, at most one
  revision, attempt 1 up to the revision and 2 after it; nothing follows a handoff to a human.
- Evidence covers exactly the chunks the recommendation cites.
- The draft belongs to this run, asset, asset class and recommendation; its hash is recomputed.
- At most two reviews; a second only after `revise`; the final review is bound to the current hashes; a draft with a
  "cannot evaluate" or "possible duplicate" note cannot be passed.
- `clarify` and `refuse` runs have no draft, review or later handoff.
- Overlay: only `auto_log` → `human_approval`; its rules equal the M6 reason codes on the route; each rule needs its
  cause. The overlay-shaped state is accepted by the unmodified M5 validator (re-proved as a test).
- No M5 action before the reviewer's final verdict; no auto-log with purchase lines or without `pass`; a draft with
  lines is stored before the review request.
- A purchase-record reference needs an approved M5 state, the stored draft the reviewer passed, matching run, record,
  recommendation hash, draft hash, kind, total and key.

Both modules do no I/O, start no process, import no MCP, registry, repository instance, store or role (tested by
parsing their source).

## 5. Not implemented (later phases, as instructed)

The lookup `get_open_purchase_orders` itself and its registration (P3); MCP server and client (P3); the five roles
(P4); purchase store and any database write (P5); team graph (P6); CLI (P7). The quantity formula of design §9.3 is
not in the contracts: the Procurement role computes it and the reviewer recomputes it (P4).

## 6. Frozen implementation

| Check | Result |
|---|---|
| M5 integrity manifest (14 frozen source + 23 support files) | **37/37 identical**; manifest file unchanged |
| M4 frozen configuration | differences `[]` |
| M1–M5 source files | 0 changed (603 pre-existing files identical to the backup ZIP) |
| M5 workflow tests inside the full run | **607 passed**, 0 failed |

## 7. Acceptance checks

| # | Check | Result |
|---|---|---|
| 1 | New P2 tests | **470 passed**, 0 failed (304 team, 166 ERP) |
| 2 | Full regression, one run | **4,084 passed, 0 failed, 3 xfailed, 32 deselected** (29 min 54 s) = 3,614 + 470 |
| 3 | M5 workflow tests within it | 607 passed (counted from the JUnit file; no separate M5 run) |
| 4 | `pip check` | No broken requirements found |
| 5 | Dependency consistency | Lock = `pip freeze` line for line (107); `test_dependency_declaration.py` 9 passed; both dependency files unchanged |
| 6 | M5 manifest | 37/37 |
| 7 | Changed and untracked files reviewed | Only the files of section 3 |
| 8 | No database or runtime artifact | `runtime/`, `data/`, `evaluation/reports/` identical to the backup ZIP; `runtime/outputs` still empty |

## 8. Git

HEAD `7e43b8b`; 0 staged; no commit, no push. Status entries 233 → 237 before the documents (4 new untracked source
and test files), 239 with the two new documents. `docs/milestone_tracker.md` was already listed as modified.
Tracked-file diff unchanged apart from the tracker.

## 9. Unresolved decisions and limitations

| # | Point | Detail |
|---|---|---|
| 1 | **Supplier lookup** | The instruction asked for supplier lookup inputs and outputs. The accepted design has no supplier lookup tool: supplier terms reach the team through `find_spare_parts`. I added a typed row contract for the `suppliers` table (`SupplierRow`) and **no** supplier lookup arguments or result. Adding a third MCP tool would be a design change needing approval |
| 2 | **Correlation identifier** | Not added. The design defines no correlation ID for M6; the run ID identifies a run and its thread. M7 tracing (decision M7-D, correlation ID) can derive one or add a field; adding a state field later means a `team_schema_version` change. Decide before P6 writes the first checkpoint |
| 3 | Row rules stricter than "as found" | `quantity ≥ 1` and the consistency rules of section 4.1 hold for all 117 seeded rows and are logical necessities, but go beyond the design's type table. A row that breaks one becomes a typed failure (escalation), never a guess |
| 4 | Result cap | `MAX_PURCHASE_ORDER_RESULTS = 50` gives `truncated` a meaning; the seeded maximum is 3 orders per part. To confirm in P3 |
| 5 | Details the design left [PROPOSED] | One purpose per transition; a revision handoff is recorded on attempt 1; `earlier_purchase_part_numbers` as a Procurement input (a role reads no database); the purchase-key text form `m6-purchase|run|draft hash`; evidence text limit 8,000 characters (largest corpus chunk: 1,491) |
| 6 | Contracts may still change | Role requests/results are fixed before the roles exist. Changes are free until P6 writes checkpoints |
| 7 | Not done | No mutation testing of the new tests. Linux not tested. The M5 demonstration transcript was not re-generated separately (its acceptance tests ran inside the full suite and passed) |
| 8 | Earlier documents | `docs/m6_p2_execution_plan.md` describes the declined merged numbering; it was left as written. Design §12's "separate M5 run" rule is superseded by the owner's decision of 2026-11-24 |

Still open for submission: M3 live-memory retest (paid, needs approval) and human confirmation of the M4 golden
reviewer scores.
