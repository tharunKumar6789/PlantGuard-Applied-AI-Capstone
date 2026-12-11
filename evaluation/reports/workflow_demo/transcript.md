# PlantGuard M5 workflow demonstration (offline)

Outcome: **PASSED**. 31 commands, each in its own process. Stand-in models only; no API call, no network. Timestamps, checkpoint IDs and the state folder are shown as placeholders.

## 1. A minor criticality-C event is auto-logged

**Step 1 - completed and logged, no human needed**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/minor_belt_auto_log.json
exit code 0
run RUN-DE0877C70C1B  record PLANTGUARD-90001  status completed  outcome logged  route auto_log  reasons ['minor_c_asset']
approval not_required  actions [('log_minor_issue', 'created')]  graph invocations 1
recommendation (answered): Measure belt tracking deviation relative to idler centerlines [manual-conv-belt#s3-01].
```
- checked: route auto_log, outcome logged
- checked: criticality C, no approval required
- checked: answered with a citation
- checked: one log entry in the database, no decision

**Step 2 - the same event again is refused; nothing is duplicated**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/minor_belt_auto_log.json
exit code 3
refused: RunAlreadyExists: RUN-DE0877C70C1B already exists (status completed); it was not overwritten. Use resume or a decision command for an existing run
```
- checked: RunAlreadyExists; still one log entry

**Step 3 - resume of the finished run runs nothing**

```
$ python scripts/workflow.py --state-dir <state> --json resume RUN-DE0877C70C1B
exit code 0
run RUN-DE0877C70C1B  record PLANTGUARD-90001  status completed  outcome logged  route auto_log  reasons ['minor_c_asset']
approval not_required  actions [('log_minor_issue', 'created')]  graph invocations 0
recommendation (answered): Measure belt tracking deviation relative to idler centerlines [manual-conv-belt#s3-01].
```
- checked: 0 graph invocations; outcome unchanged

## 2. A critical event reaches human approval

**Step 4 - stops and waits for a human**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/critical_compressor_approve.json
exit code 0
run RUN-E97EDCB2B1C5  record PLANTGUARD-90002  status awaiting_approval  outcome None  route human_approval  reasons ['criticality_a']
approval pending  actions [('request_human_review', 'created')]  graph invocations 1
recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
WAITING: allowed ['approve', 'reject']  hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a
```
- checked: status awaiting_approval, approval pending
- checked: criticality A is the reason
- checked: an answered recommendation: approve or reject
- checked: one review request, one queue line, nothing approved

**Step 5 - another process lists the waiting run**

```
$ python scripts/workflow.py --state-dir <state> --json pending
exit code 0
pending ['RUN-E97EDCB2B1C5']  total runs 2
```
- checked: exactly this run is pending

**Step 6 - another process shows the same recommendation**

```
$ python scripts/workflow.py --state-dir <state> --json status RUN-E97EDCB2B1C5
exit code 0
run RUN-E97EDCB2B1C5  record PLANTGUARD-90002  status awaiting_approval  outcome None  route human_approval  reasons ['criticality_a']
approval pending  actions [('request_human_review', 'created')]  graph invocations 0
recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
WAITING: allowed ['approve', 'reject']  hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a
```
- checked: same request, same hash, after a restart

**Step 7 - resume without a decision keeps waiting**

```
$ python scripts/workflow.py --state-dir <state> --json resume RUN-E97EDCB2B1C5
exit code 0
run RUN-E97EDCB2B1C5  record PLANTGUARD-90002  status awaiting_approval  outcome None  route human_approval  reasons ['criticality_a']
approval pending  actions [('request_human_review', 'created')]  graph invocations 0
recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
WAITING: allowed ['approve', 'reject']  hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a
```
- checked: still waiting; 0 invocations; no decision

## 7. Wrong hash and unknown run ID are refused

**Step 8 - approval with a wrong hash is refused**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-E97EDCB2B1C5 --record-id PLANTGUARD-90002 --hash 9999999999999999999999999999999999999999999999999999999999999999 --approver Asha Rao
exit code 3
refused: DecisionRejected: the decision is not for the recommendation on file
```
- checked: DecisionRejected; no decision written

**Step 9 - approval naming another record is refused**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-E97EDCB2B1C5 --record-id PLANTGUARD-99999 --hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a --approver Asha Rao
exit code 3
refused: DecisionRejected: the decision does not belong to this run and record
```
- checked: DecisionRejected; no decision written

**Step 10 - a decision for an unknown run is refused**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-000000000000 --record-id PLANTGUARD-99999 --hash 9999999999999999999999999999999999999999999999999999999999999999 --approver Asha Rao
exit code 3
refused: RunNotFound: no checkpoint exists for RUN-000000000000
```
- checked: RunNotFound

**Step 11 - resume of an unknown run is refused and starts nothing**

```
$ python scripts/workflow.py --state-dir <state> --json resume RUN-000000000000
exit code 3
refused: RunNotFound: no checkpoint exists for RUN-000000000000
```
- checked: RunNotFound

**Step 12 - the list of runs is unchanged**

```
$ python scripts/workflow.py --state-dir <state> --json pending
exit code 0
pending ['RUN-E97EDCB2B1C5']  total runs 2
```
- checked: still two runs, one pending: nothing was started

## 3. Approval and successful resume

**Step 13 - approved: the recommendation is recorded once**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-E97EDCB2B1C5 --record-id PLANTGUARD-90002 --hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a --approver Asha Rao --note Proceed at the next stop.
exit code 0
run RUN-E97EDCB2B1C5  record PLANTGUARD-90002  status completed  outcome approved_recorded  route human_approval  reasons ['criticality_a']
approval approved  actions [('request_human_review', 'created'), ('approved', 'existing')]  graph invocations 1
recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
decision: approve by Asha Rao  note: 'Proceed at the next stop.'
```
- checked: completed, approved_recorded
- checked: approver recorded; the approved recommendation is the one shown
- checked: one decision, one approved record, one review request

**Step 14 - the same approval again changes nothing**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-E97EDCB2B1C5 --record-id PLANTGUARD-90002 --hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a --approver Someone Else
exit code 0
run RUN-E97EDCB2B1C5  record PLANTGUARD-90002  status completed  outcome approved_recorded  route human_approval  reasons ['criticality_a']
approval approved  actions [('request_human_review', 'created'), ('approved', 'existing')]  graph invocations 0
recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
decision: approve by Asha Rao  note: 'Proceed at the next stop.'
```
- checked: 0 invocations; the first approver stands

**Step 15 - resume after completion runs nothing**

```
$ python scripts/workflow.py --state-dir <state> --json resume RUN-E97EDCB2B1C5
exit code 0
run RUN-E97EDCB2B1C5  record PLANTGUARD-90002  status completed  outcome approved_recorded  route human_approval  reasons ['criticality_a']
approval approved  actions [('request_human_review', 'created'), ('approved', 'existing')]  graph invocations 0
recommendation (answered): Top up compressor fluid to sight-glass midpoint and clean cooler fins with compressed air [manual-air-comp#s4-01].
decision: approve by Asha Rao  note: 'Proceed at the next stop.'
```
- checked: 0 invocations; still one decision and one approved record

**Step 16 - a later rejection is refused: the first decision stands**

```
$ python scripts/workflow.py --state-dir <state> --json reject RUN-E97EDCB2B1C5 --record-id PLANTGUARD-90002 --hash 477059608f01d1f7f306c8f36bbde653aaeca25ed8522896330b7f2ad2cc068a --approver Asha Rao --reason Changed my mind.
exit code 3
refused: DecisionConflict: decision_conflict: this run was already decided (approve); the first valid decision stands and nothing was written
```
- checked: DecisionConflict; nothing changed

## 4. A rejected recommendation

**Step 17 - a second critical event waits for a human**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/critical_compressor_reject.json
exit code 0
run RUN-F4C544C530E8  record PLANTGUARD-90003  status awaiting_approval  outcome None  route human_approval  reasons ['criticality_a']
approval pending  actions [('request_human_review', 'created')]  graph invocations 1
recommendation (answered): Check foundation bolt torque and realign drive coupling to within 0.05 mm [manual-air-comp#s4-01].
WAITING: allowed ['approve', 'reject']  hash 94abf7053d41eba5a8eee451b0439f20ff586c10a5a79101f6698300a1b66924
```
- checked: waiting

**Step 18 - a rejection with a blank reason is refused**

```
$ python scripts/workflow.py --state-dir <state> --json reject RUN-F4C544C530E8 --record-id PLANTGUARD-90003 --hash 94abf7053d41eba5a8eee451b0439f20ff586c10a5a79101f6698300a1b66924 --approver Asha Rao --reason    
exit code 3
refused: DecisionRejected: invalid decision: 1 validation error for ApprovalDecision Value error, a rejection needs a note
```
- checked: DecisionRejected; no new decision

**Step 19 - rejected: the reason is recorded, nothing is released**

```
$ python scripts/workflow.py --state-dir <state> --json reject RUN-F4C544C530E8 --record-id PLANTGUARD-90003 --hash 94abf7053d41eba5a8eee451b0439f20ff586c10a5a79101f6698300a1b66924 --approver Asha Rao --reason Vibration is within limits; monitor for one more shift.
exit code 0
run RUN-F4C544C530E8  record PLANTGUARD-90003  status completed  outcome rejected  route human_approval  reasons ['criticality_a']
approval rejected  actions [('request_human_review', 'created')]  graph invocations 1
recommendation (answered): Check foundation bolt torque and realign drive coupling to within 0.05 mm [manual-air-comp#s4-01].
decision: reject by Asha Rao  note: 'Vibration is within limits; monitor for one more shift.'
```
- checked: completed, rejected, reason kept
- checked: no approved record for the rejected run

**Step 20 - an approval after the rejection is refused**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-F4C544C530E8 --record-id PLANTGUARD-90003 --hash 94abf7053d41eba5a8eee451b0439f20ff586c10a5a79101f6698300a1b66924 --approver Asha Rao
exit code 3
refused: DecisionConflict: decision_conflict: this run was already decided (reject); the first valid decision stands and nothing was written
```
- checked: DecisionConflict; still one approved record

## 5. An abstained recommendation can only be rejected

**Step 21 - the answer model finds no sufficient evidence: waits for a human**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/abstained_reject_only.json
exit code 0
run RUN-902D12B45590  record PLANTGUARD-90004  status awaiting_approval  outcome None  route human_approval  reasons ['uncertain_no_recommendation']
approval pending  actions [('request_human_review', 'created')]  graph invocations 1
recommendation (abstained): The retrieved documents do not contain the answer, so I won't guess.
WAITING: allowed ['reject']  hash 40ec310cef84e70f1c7d0a225628b760d98c5bcc704a79ebca45d44cbe844d7a
```
- checked: waiting, recommendation abstained
- checked: reject is the only allowed decision

**Step 22 - approval of a non-actionable recommendation is refused**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-902D12B45590 --record-id PLANTGUARD-90004 --hash 40ec310cef84e70f1c7d0a225628b760d98c5bcc704a79ebca45d44cbe844d7a --approver Asha Rao
exit code 3
refused: DecisionRejected: only an answered recommendation can be approved; this run can only be rejected
```
- checked: DecisionRejected; nothing written

**Step 23 - rejected with a reason and closed**

```
$ python scripts/workflow.py --state-dir <state> --json reject RUN-902D12B45590 --record-id PLANTGUARD-90004 --hash 40ec310cef84e70f1c7d0a225628b760d98c5bcc704a79ebca45d44cbe844d7a --approver Asha Rao --reason No usable recommendation; inspect on site.
exit code 0
run RUN-902D12B45590  record PLANTGUARD-90004  status completed  outcome rejected  route human_approval  reasons ['uncertain_no_recommendation']
approval rejected  actions [('request_human_review', 'created')]  graph invocations 1
recommendation (abstained): The retrieved documents do not contain the answer, so I won't guess.
decision: reject by Asha Rao  note: 'No usable recommendation; inspect on site.'
```
- checked: rejected; still one approved record

## 6. Review-queue failure and explicit retry

*The review queue file is replaced by a folder of the same name: the queue cannot be written.*

**Step 25 - the review request is stored but its queue line is not: the run FAILS and is not shown as waiting**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/queue_failure_retry.json
exit code 1
run RUN-F8A2B61E7F83  record PLANTGUARD-90005  status failed  outcome None  route human_approval  reasons ['criticality_a']
approval pending  actions [('request_human_review', 'created')]  graph invocations 1
recommendation (answered): Isolate plant leaks, then inspect and rebuild Give valve [manual-air-comp#s4-01].
error: request_review / review_queue_unavailable
```
- checked: status failed, not waiting
- checked: error request_review / review_queue_unavailable
- checked: the request is in the database; no decision

**Step 26 - a failed run cannot be approved**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-F8A2B61E7F83 --record-id PLANTGUARD-90005 --hash 6a012a8872728232bc4fc42a320e02b557dff6975a8df851008c1e3dec66bd6c --approver Asha Rao
exit code 3
refused: DecisionRejected: the run is not waiting for a decision (status failed)
```
- checked: DecisionRejected; nothing approved

*The queue file is restored: the queue is writable again.*

**Step 28 - a plain start does not restart the failed run**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/queue_failure_retry.json
exit code 3
refused: RunAlreadyExists: RUN-F8A2B61E7F83 already exists (status failed); it was not overwritten. Use resume or a decision command for an existing run
```
- checked: RunAlreadyExists: retry is opt-in

**Step 29 - explicit retry: same run, now waiting for a human**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/queue_failure_retry.json --retry-failed
exit code 0
run RUN-F8A2B61E7F83  record PLANTGUARD-90005  status awaiting_approval  outcome None  route human_approval  reasons ['criticality_a']
approval pending  actions [('request_human_review', 'existing')]  graph invocations 1
recommendation (answered): Isolate plant leaks, then inspect and rebuild Give valve [manual-air-comp#s4-01].
WAITING: allowed ['approve', 'reject']  hash 6a012a8872728232bc4fc42a320e02b557dff6975a8df851008c1e3dec66bd6c
```
- checked: same run ID, waiting
- checked: the stored request was adopted: no duplicate request, one queue line for it

**Step 30 - the history shows both attempts and the retry record**

```
$ python scripts/workflow.py --state-dir <state> --json history RUN-F8A2B61E7F83
exit code 0
attempt 1: status failed  errors [['request_review', 'review_queue_unavailable']]  latest False  retry records 0
attempt 2: status awaiting_approval  errors []  latest True  retry records 1
```
- checked: attempt 1 failed (kept), attempt 2 is the latest state
- checked: the retry record points at the failed attempt's final checkpoint

**Step 31 - a waiting run cannot be retried again**

```
$ python scripts/workflow.py --state-dir <state> --json start --offline-scenario tests/fixtures/workflow/queue_failure_retry.json --retry-failed
exit code 3
refused: RunAlreadyExists: RUN-F8A2B61E7F83 cannot be retried: the run is not finished (status awaiting_approval); use resume or a decision command. It was not overwritten
```
- checked: RunAlreadyExists

**Step 32 - the retried run is approved once**

```
$ python scripts/workflow.py --state-dir <state> --json approve RUN-F8A2B61E7F83 --record-id PLANTGUARD-90005 --hash 6a012a8872728232bc4fc42a320e02b557dff6975a8df851008c1e3dec66bd6c --approver Ravi Kumar
exit code 0
run RUN-F8A2B61E7F83  record PLANTGUARD-90005  status completed  outcome approved_recorded  route human_approval  reasons ['criticality_a']
approval approved  actions [('request_human_review', 'existing'), ('approved', 'existing')]  graph invocations 1
recommendation (answered): Isolate plant leaks, then inspect and rebuild Give valve [manual-air-comp#s4-01].
decision: approve by Ravi Kumar  note: ''
```
- checked: approved_recorded; two approved records and four decisions in total

## Summary

**Step 33 - nothing is left pending**

```
$ python scripts/workflow.py --state-dir <state> --json pending
exit code 0
pending []  total runs 5
```
- checked: five runs, none pending, none unreadable
- checked: 1 log entry, 4 review requests, 2 approved records, 4 decisions, 4 queue lines

