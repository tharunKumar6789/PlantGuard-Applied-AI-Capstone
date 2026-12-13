# PlantGuard M6 — P6 completion report (team graph)

> `<team-archive>` in this document = the team's local folder outside the repository (a sibling of the project folder) that holds backups, installation records, run states and staging. It is not distributed.

Date: 2026-11-25. Phase: M6 P6 of the accepted design (`docs/m6_phase0_design.md` revision 3, §4, §6, §8.3, §10,
§12, §13) on the P5 store as built (`docs/m6_p5_execution_plan.md` revision 4). Test detail:
[m6_p6_test_evidence.md](m6_p6_test_evidence.md).

## 1. Status

**M6 P6: COMPLETED (local).** All acceptance checks in section 6 passed. Nothing was committed or pushed.

## 2. Backup and files

Backup before P6: `<team-archive>\backups\plantguard_pre_m6_p6_backup_20261125T122630Z.zip` —
637 files, SHA-256 `f1011481ba552554ec040cb9f51ce179990340df95482ae334883880e1dd5f7c`, CRC and every member verified.

| File | Change |
|---|---|
| `src/capstone/workflows/team_graph.py` | **new** — the graph |
| `src/capstone/workflows/team_runner.py` | **new** — persistent start, resume, decisions, listing |
| `tests/integration/team_run_helpers.py` | new — shared builders |
| `tests/integration/test_team_graph.py` | new — 46 in-process tests |
| `tests/integration/test_team_graph_over_mcp.py` | new — 5 tests through the real MCP server |
| `tests/integration/test_team_graph_recovery.py` | new — 12 real-process tests |

No other source or test file changed. No dependency changed.

## 3. What was built

```
log_intake -> manual_rag -> maintenance_recommendation -+-> clarify / refuse (M5 nodes) -> end
                                 ^                      v
                                 +---- revise ---- procurement <-- revise --+
                                 |                      v                   |
                                 +---------------- safety_reviewer ---------+
                                                        v  pass / escalate
                                  apply_overlay -> store_draft -> auto_log (M5) -> end
                                                             \-> request_review (M5) -> await_approval (M5, interrupt)
                                        execute_approved (M5) -> create_purchase_record -> end    record_rejection (M5) -> end
```

- **Roles.** The five P4 role classes are called as they are; the graph holds no drafting, review or routing logic of
  its own. Every transfer is recorded with the P4 `record_handoff`.
- **Bounds.** At most 8 handoffs and 1 revision. The P2 contract refuses a ninth handoff and a second revision; the
  edge after the reviewer additionally turns a revision that is no longer possible into an escalation.
- **Safety Reviewer.** Pass, revise or escalate. It writes nothing and approves nothing.
- **Overlay.** Escalate-only: `auto_log` becomes `human_approval` when the reviewer escalated or the draft has a
  purchase line. No other route is ever changed. It runs before the first database write.
- **M5.** The compiled M5 graph is not used. M5 node functions are called on the embedded, unchanged M5 state; every
  M5 side effect is M5's own code. The team state is the separate, versioned P2 `TeamState`. Team checkpoints are in
  their own folder (`checkpoints/team/`); the run lock is shared with M5.
- **Approval.** `decide_team_run` requires the exact draft hash to approve a run with a passed draft: P5
  `confirm_draft` first, then the unchanged M5 `record_decision`, then resume. Without the hash the approval is
  refused and nothing is written. A rejection needs no hash.
- **Purchase.** After `execute_approved`, the node calls P5 `ensure_purchase_record(run_id)`. All five bindings, the
  store's own re-check after the approval, the 300-second limit, idempotent creation and the audit events are P5's
  and are not bypassed or repeated here.
- **`approved_but_not_created`.** A valid approval whose record was not created ends `completed` with a team error
  of that kind and the P5 reason code. The M5 approval stands. M5 and P2 were not changed for it.
- **A checkpoint is not proof.** Before a stored run is reported or continued, its claimed decision, approved action,
  stored draft and purchase record are compared with the action database; a mismatch is refused.
- **Lookups.** Whatever `ErpLookups` the caller passes: the P3 MCP client or the in-process registry. Both give the
  same run (tested on the real seeded tables). MCP stays read-only; neither new module imports it.

One addition to the draft design: when no recommendation was generated, M5's own abstention record
(`ensure_decidable`) is set before the Safety Reviewer runs rather than at the review request, so that the verdict is
bound to the recommendation hash the human decides on.

## 4. Not built

No retry of a failed team run (design §13.3 was a proposal; bounded retries are M7). A finished run that ended
`approved_but_not_created` is not retried: a purchase then needs a new, human-raised maintenance record.

## 5. Known open observation

In the first focused run, which was interrupted by Windows Modern Standby, the test "approve racing reject" failed
once just after wake-up: the run was approved and no purchase record had been created. It did not recur in five
immediate reruns, in the second focused run or in the full regression. **The cause is not confirmed.** A clock
adjustment after wake-up, which the store refuses by design, is a possible explanation only. The output is kept
(`run1_interrupted_by_standby__*`), and the test now prints the full result if it fails again.

## 6. Acceptance

| Check | Result |
|---|---|
| New P6 tests (second focused run) | 63 passed |
| Full regression, one run | **4,825 passed, 0 failed, 3 xfailed, 32 deselected**, exit code 0 |
| M5 workflow tests within it | 607 passed |
| M5 manifest / M4 freeze | 37/37 identical / no differences |
| P2–P5 files (21 compared with the backup) | unchanged; no existing test modified |
| `pip check`; lock = environment | clean; equal |
| Secrets; runtime artefacts | none (only the dummy keys in existing test IDs); `runtime/outputs` holds only `.gitkeep` |
| Git | HEAD `7e43b8b`, 0 staged, 278 status entries; no commit, no push |
| Backups | all eight ZIPs pass CRC with their recorded hashes |

## 7. Correction after acceptance (2026-11-25, found in P7)

The P7 demonstration exposed a timing defect in `team_runner.decide_team_run`: the decision time was read before the
draft confirmation was written, so a second boundary between the two dated the confirmation after the decision and
the P5 store refused the purchase (`approved_but_not_created` / `confirmation_after_decision`). Corrected in P7 by
rebuilding the decision request immediately before the unchanged M5 `record_decision` (5 lines); one test added
(`test_the_decision_is_never_dated_before_the_confirmation_however_slow_the_command_is`). The defect could only
prevent a purchase, never create one. After the correction: 64 P6 team tests passed; full suite 4,841 passed
([m6_p7_completion_report.md](m6_p7_completion_report.md) §4).

The observation of section 5 is consistent with this defect, but that run recorded no reason code: its cause remains
**not confirmed**.
