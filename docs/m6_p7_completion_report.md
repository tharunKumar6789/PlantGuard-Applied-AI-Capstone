# PlantGuard M6 — P7 completion report (command line, demonstration, acceptance)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Phase: M6 P7 of the accepted design (`docs/m6_phase0_design.md` §16, §17). Test detail:
[m6_p7_test_evidence.md](m6_p7_test_evidence.md).

## 1. Status

**M6 P7: COMPLETED (local).** The first full regression failed (6 errors) because of a timing defect in the P6
runner, found by the P7 demonstration. It was corrected and the second full regression passed. Nothing was committed
or pushed.

## 2. Backup and files

Backup before P7: `<team-archive>\backups\plantguard_pre_m6_p7_backup_20261125T134940Z.zip` —
645 files, SHA-256 `15631f340a326dfcbceddfd6ad13ff4ef2e16bc45d11e058c2ceef3a1b16f552`, verified, intact after the phase.

| File | Change |
|---|---|
| `scripts/team_workflow.py` | **new** — operator command line |
| `scripts/demo_team_workflow.py` | **new** — demonstration |
| `tests/fixtures/team/*.json` (5) | new — offline scenarios |
| `tests/acceptance/test_team_workflow_cli.py` | new — 15 acceptance tests |
| `evaluation/reports/team_workflow_demo/transcript.md`, `.json` | new — demonstration transcript |
| `src/capstone/workflows/team_runner.py` | **P6 file corrected** (5 lines, section 4) |
| `tests/integration/test_team_graph.py` | one test added for that correction |

No M1–M5 file, no P2–P5 file and no dependency changed.

## 3. What was built

- **Command line**: `start`, `pending`, `status`, `approve`, `reject`, `resume`, with `--state-dir`, `--json` and
  `--lookups {mcp,local}`. It parses arguments, calls the P6 runner and prints; it contains no rule of its own and no
  database statement. Built on the M5 offline dependencies (same stores and folders), the P3 MCP client (default) or
  the in-process registry, the P5 store and the P6 runner. The record ID, the recommendation hash and the draft hash
  are never filled in for the approver. The process refuses every network connection except loopback, which the MCP
  client's event loop needs on Windows.
- **Demonstration**: 16 commands, each its own process, on the real seeded tables through the MCP server: nothing to
  buy → reviewed and auto-logged; parts to buy → never auto-logged, approval without or with the wrong draft hash
  refused, rejection buys nothing; approval with the exact hash → one mock requisition (₹274,800, policy level
  Maintenance Manager), unchanged by repeated approval and resume; existing open order → escalated; parts already
  bought → not drafted again. The transcript is byte-identical between runs.
- **Acceptance tests** mapped to the official requirements R1–R11.

## 4. Defect found and corrected

| Item | Detail |
|---|---|
| Symptom | In the first full regression the demonstration's approval ended `approved_but_not_created` with reason `confirmation_after_decision`; the six tests sharing the demonstration fixture errored |
| Cause (confirmed) | `decide_team_run` read the decision time when it first validated the request, **before** the draft confirmation was written. When a second boundary fell between the two, the confirmation was dated one second after the decision and the P5 store correctly refused the purchase. Timing-dependent; more likely under load |
| Correction | The decision request is rebuilt immediately before the unchanged M5 `record_decision`, after the confirmation is on disk (5 lines in `team_runner.py`). No P5 rule, trigger or check was changed |
| Proof | A new test with a clock that advances one second per reading fails on the old runner with exactly this error and passes on the corrected one |
| Safety | The defect could only prevent a purchase, never create one |

The single unexplained "approve racing reject" failure of the first P6 focused run is **consistent** with this
defect, but that run recorded no reason code. Its cause therefore stays **unconfirmed**.

## 5. Acceptance

| Check | Result |
|---|---|
| P7 acceptance tests and P6 team tests after the correction | 79 passed (15 + 64) |
| Full regression, run 2 | **4,841 passed, 0 failed, 3 xfailed, 32 deselected**, exit code 0 |
| M5 workflow tests within it | 607 passed |
| M5 manifest / M4 freeze | 37/37 identical / no differences |
| P2–P6 files (30 compared with the backup) | unchanged except the two documented files |
| `pip check`; lock = environment | clean; equal |
| Secrets; runtime artefacts | none (only the dummy keys in existing test IDs); `runtime/outputs` holds only `.gitkeep` |
| Git | HEAD `7e43b8b`, 0 staged, 284 status entries; no commit, no push |
| Backups | all nine ZIPs pass CRC with their recorded hashes |
