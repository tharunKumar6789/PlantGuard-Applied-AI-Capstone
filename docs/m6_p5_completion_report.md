# PlantGuard M6 — P5 completion report (procurement store)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Phase: M6 P5 of the accepted design (`docs/m6_phase0_design.md` revision 3, §9–§13) and of
`docs/m6_p5_execution_plan.md` revision 4. Numbering as accepted: P5 procurement store, P6 team graph, P7 integration
and acceptance, P8 closure. Test detail: [m6_p5_test_evidence.md](m6_p5_test_evidence.md).

## 1. Status

**M6 P5: COMPLETED (local).** Every acceptance check in section 7 passed on the first full regression run. Nothing
was committed or pushed. P6 had not been started when this report was written.

## 2. Pre-flight and backup

| Check | Result |
|---|---|
| Git before P5 | HEAD `7e43b8b`, 265 status entries, 0 staged |
| M5 manifest, M4 freeze before P5 | 37/37 identical; no differences |
| Backup | `<team-archive>\backups\plantguard_pre_m6_p5_implementation_backup_20261125T112148Z.zip` — 630 files, 4,628,185 bytes, SHA-256 `9b6f1abf51bd284e9433a411cdd9cd81b3d72ac552bf53147ff00e71600decea`; CRC test OK; every member equals its source; `.env` and `.venv` excluded. Re-verified after the phase |

## 3. Files

| File | Change |
|---|---|
| `src/capstone/tools/procurement_actions.py` | **new** — the store (one module) |
| `tests/unit/procurement_helpers.py` | new — shared builders |
| `tests/unit/test_procurement_store.py` | new — 173 tests |
| `tests/integration/test_procurement_store_concurrency.py` | new — 10 real-process tests |
| `tests/integration/test_procurement_store_m5.py` | new — 7 M5-compatibility tests |
| `docs/m6_p5_execution_plan.md` | revision 4: section 16 (the two safeguards as built), decisions P5-D16 and P5-D17 |
| `docs/m6_p5_completion_report.md`, `docs/m6_p5_test_evidence.md`, `docs/milestone_tracker.md` | this report, the evidence, the status row |

No other file changed. No existing test was modified. No dependency changed.

## 4. What was built

**Mock only.** A purchase record is a row in the local action database. Nothing is ordered, no supplier is
contacted, nothing is paid, the mock ERP tables are never written, and the module is not reachable through MCP.

**Database.** Seven new tables in the M5 action database file, all prefixed `m6_`, all append-only, created with
`CREATE` only after the unchanged M5 store has created its own schema: `m6_meta`, `m6_drafts`, `m6_confirmations`,
`m6_rechecks`, `m6_purchase_records`, `m6_purchase_lines`, `m6_events`; one unique index; four guard triggers;
fourteen append-only triggers (26 objects). No M5 object and no `user_version` is touched; the module has no
statement that writes `decisions` or `actions`.

**Interface** (`ProcurementStore(actions, lookups)`):

| Method | Purpose |
|---|---|
| `store_draft(team_state)` | the one immutable draft of a run (canonical text, hash recomputed), only with lines, after the final review, only for a run waiting for a human; refused once a decision exists |
| `approval_presentation(run_id)` | the complete stored draft as text with its recomputed hash, for the approver |
| `confirm_draft(run, record, recommendation hash, draft hash, approver)` | records that the approver named this exact draft; refused after a decision, for another hash, for an unpassed draft, for a second approver |
| `ensure_purchase_record(run_id)` | creates the mock record or returns the existing one; takes the run ID only |
| reads | `stored_draft`, `confirmation`, `rechecks`, `purchase_record(s)`, `purchased_part_numbers`, `events` |
| `refresh_mirror`, `reconcile`, `integrity_violations` | export and report; never repair, never create evidence |

**What authorises a record** — checked in Python from the database and again by the purchase trigger:

1. the stored draft of the run, passed by the Safety Reviewer, hash recomputed;
2. a confirmation of that exact hash, written before any decision;
3. the M5 `approve` decision for the same run, record and recommendation hash, by the same recorded approver, with
   its M5 approved action;
4. a re-check made by the store itself after the approval, verified, and at most 300 seconds old at creation.

**The two safeguards** (plan §16). *Exact-draft approval*: the M5 command line cannot show a draft without being
modified, so an M6-only presentation and confirmation interface is provided; equal approver names alone authorise
nothing. *Authentic re-check*: no public method accepts a re-check result, flag or time; the store looks up every
part of the stored draft through the two read-only lookups and records the result in `m6_rechecks`; the trigger
requires that row, bound to run, record and draft hash, with `decided_at <= checked_at <= created_at <= valid_until`.

**Policy.** The thresholds (P2 functions, unchanged) choose only the kind of record and the policy level. The level
`automatic` never replaces the human approval; every boundary total is refused without one.

**Duplicates.** One record per run; one M6 record per part number with no time condition (unique index); both
decided inside `BEGIN IMMEDIATE`, insert or adopt. A part in an M6 record cannot be purchased again through M6; any
release needs a separately approved lifecycle design.

**Outcomes.** `created`, `existing`, `not_approved`, `approved_but_not_created`, `nothing_to_create`. A refusal after
a valid approval writes one `purchase_refused` event with a reason code and never touches the M5 rows.

## 5. Limits, stated plainly

- The approver name is a typed audit value, not authentication (as in M5; authentication is M8).
- A program that writes rows directly into the SQLite file is outside what a local store can prevent. The triggers
  still refuse such rows without an approval and a passed draft, and `integrity_violations()` reports records without
  their evidence.
- The lookups are whatever the caller that builds the store passes in; the tests pass stand-ins, P6 and P7 pass the
  real registry or the MCP client.
- A finished run that ended `approved_but_not_created` is not retried; a purchase then needs a new, human-raised
  maintenance record (P5-D10).
- No retry of a failed team run and no lifecycle (receiving, cancellation) exist.

## 6. Frozen components

| Component | Result |
|---|---|
| M5 integrity manifest | 37/37 identical |
| M4 frozen configuration | no differences |
| P2 contracts (`schemas/team.py`, `schemas/erp.py`) | unchanged |
| P3 (`tools/erp_lookups.py`, `mcp/server.py`, `mcp/client.py`) | unchanged |
| P4 (five role modules and two pointer modules) | unchanged |
| P0 design, `pyproject.toml`, `requirements-lock.txt` | unchanged |
| Existing tests | none modified |

## 7. Acceptance

| # | Check | Result |
|---|---|---|
| 1 | New P5 tests | 190 passed |
| 2 | Full regression, one run | **4,762 passed, 0 failed, 3 xfailed, 32 deselected**, exit code 0 |
| 3 | M5 workflow tests within it | 607 passed |
| 4 | M5 manifest | 37/37 |
| 5 | M4 freeze | no differences |
| 6 | P2, P3, P4 files | unchanged (15 files compared with the backup) |
| 7 | `pip check`; lock = environment | clean; 107 pins equal line for line |
| 8 | Secrets | none. The scan pattern matches only the dummy keys in the IDs of the existing M2 redaction tests (`sk-proj-xxxx…`, `AIzaAAAA…`), identical in the P4 evidence |
| 9 | Runtime artefacts | `runtime/outputs` holds only `.gitkeep`; no stray database, journal or mirror file |
| 10 | Git | HEAD `7e43b8b`, 0 staged, 270 status entries (265 + 5 new files); no commit, no push |
| 11 | Backups | all seven ZIPs pass their CRC test; hashes equal their records |

## 8. Open

Later phases: P6 team graph, P7 command line and acceptance, P8 closure. Unchanged submission items: M3 live-memory
retest (paid, needs approval) and human confirmation of the M4 golden reviewer scores.
