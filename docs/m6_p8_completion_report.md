# PlantGuard M6 — P8 completion report and M6 closure

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Phase: M6 P8 (documentation and regression closure). Test detail and the requirement mapping:
[m6_p8_test_evidence.md](m6_p8_test_evidence.md). Guide to M6: [m6_architecture.md](m6_architecture.md).

## 1. Status

**M6 P8: COMPLETED (local). M6 (P0–P8): COMPLETED (local).** Nothing was committed or pushed; that waits for M1–M8.

## 2. P8 work

Backup before P8: `<team-archive>\backups\plantguard_pre_m6_p8_backup_20261125T152351Z.zip` —
657 files, SHA-256 `f190d220999e747f45686756d286a75cf91e5bc1fde7a0b04df7e6a18b8bac4d`, verified, intact afterwards.

| File | Change |
|---|---|
| `docs/m6_architecture.md` | **new** — architecture, the five roles, MCP, the graph and its bounds, approval and duplicate protection, command line, demonstration, setup, test commands, limitations |
| `README.md` | one M6 entry in the status list, pointing to that guide |
| `docs/m6_p8_completion_report.md`, `docs/m6_p8_test_evidence.md`, `docs/milestone_tracker.md` | this report, the evidence and mapping, the status row (written after the final regression; documents only) |

No source, test, script, fixture or dependency changed in P8.

## 3. M6 phase summary

| Phase | Content | Result |
|---|---|---|
| P0 | Design, revision 3 (`m6_phase0_design.md`) | accepted |
| P1 | Dependencies: `mcp==1.30.0`, `fastapi`, `uvicorn` pinned; lock = environment | accepted |
| P2 | Typed contracts (`schemas/team.py`, `schemas/erp.py`) | accepted; 470 tests |
| P3 | Read-only ERP lookup, MCP server and client | accepted; 224 tests |
| P4 | Five specialist roles | accepted; 264 tests |
| P5 | Procurement store | accepted; 190 tests |
| P6 | Team graph and runner | accepted; 63 tests (+1 in P7); one timing defect corrected in P7 |
| P7 | Command line, demonstration, acceptance | accepted; 15 tests; first full regression failed (6 errors), second passed |
| P8 | Documentation and closure | completed; final full regression passed |

M6 test files together: 1,227 tests (plus 9 dependency-declaration tests from P1).

## 4. Final acceptance

| Check | Result |
|---|---|
| Documentation validation | 29 referenced paths and 5 scenario files exist; both command lines show the documented options; no problem |
| Final full regression | **4,841 passed, 0 failed, 3 xfailed, 32 deselected**, exit code 0 |
| M5 workflow tests within it | 607 passed |
| M5 manifest / M4 freeze | 37/37 identical / no differences |
| P2–P7 files (36 compared with the backup) | unchanged |
| `pip check`; lock = environment | clean; equal |
| Secrets; runtime artefacts | none (only the dummy keys in existing test IDs); `runtime/outputs` holds only `.gitkeep` |
| Git | HEAD `7e43b8b`, 0 staged, 287 status entries (before these three report files); no commit, no push |
| Backups | all ten ZIPs pass CRC with their recorded hashes |

## 5. Known limitations and open items

- Mock purchasing only; offline only; no live model call was made for M6, so no live latency or cost was measured.
- The approver name is an audit value, not authentication (M8).
- A part in an M6 purchase record can never be purchased again through M6; there is no receiving or cancellation
  lifecycle. A changed draft needs a new human-raised maintenance record.
- No retry of a failed team run or of a run that ended `approved_but_not_created`.
- Direct edits of the SQLite file are outside what a local store can prevent; they are narrowed by triggers and
  reported by `integrity_violations()`.
- Developed and tested on one Windows 11 machine; no other platform was run.
- One "approve racing reject" failure in the first P6 focused run: consistent with the timing defect corrected in
  P7, but **its cause is not confirmed**.
- The P7 test of an approval through the M5 command line is conditional and does not independently prove that path;
  the unconditional P6 test does.
- Unchanged, outside M6: the M3 live-memory retest (paid, needs approval) and human confirmation of the M4 golden
  reviewer scores. M7 and M8 are not started.
