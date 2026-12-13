# PlantGuard M6 team workflow — offline demonstration

Outcome: **PASSED**. 16 commands, each in its own process. Lookups: mcp. Stand-in models; no API call; mock purchase records only.

## 1. Nothing to buy: reviewed, then auto-logged

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp start --offline-scenario tests/fixtures/team/minor_belt_nothing_to_buy.json` → exit code 0
- checked: the run completes with outcome 'logged'
- checked: four handoffs, in the designed order
- checked: the Safety Reviewer passed; every cited part is in stock; nothing to buy
- checked: one M5 log entry, no purchase record
- run RUN-5589FC19FAA2: status completed, route auto_log, outcome logged

## 2. Parts to buy: never auto-logged; approval is bound to the exact draft; rejection buys nothing

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp start --offline-scenario tests/fixtures/team/minor_robot_rejected.json` → exit code 0
- checked: a criticality-C event with parts to buy is turned from auto_log into human_approval and waits
- checked: it was not auto-logged
- checked: the draft has two lines; above INR 200,000 it is a requisition
- checked: the approver is shown the complete draft and its hash
- run RUN-0CC978BE35E7: status awaiting_approval, route human_approval, outcome None

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp approve RUN-0CC978BE35E7 --record-id PLANTGUARD-96003 --hash 8329016f26b615d64b35afea235410207b90ae48002e0a248337bd6b61a2329c --approver Asha Rao` → exit code 3
- checked: an approval without the draft hash is refused
- refused: DecisionRejected: this run has a procurement draft: to approve, confirm the draft hash shown in the approval request; to decline the purchase, reject the run

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp approve RUN-0CC978BE35E7 --record-id PLANTGUARD-96003 --hash 8329016f26b615d64b35afea235410207b90ae48002e0a248337bd6b61a2329c --approver Asha Rao --draft-hash dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd` → exit code 3
- checked: an approval with another draft hash is refused
- checked: nothing was written by either
- refused: DecisionRejected: the draft hash is not the hash of this run's stored procurement draft

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp reject RUN-0CC978BE35E7 --record-id PLANTGUARD-96003 --hash 8329016f26b615d64b35afea235410207b90ae48002e0a248337bd6b61a2329c --approver Asha Rao --reason Not this week.` → exit code 0
- checked: the rejection closes the run; nothing is bought
- checked: no purchase record exists
- run RUN-0CC978BE35E7: status completed, route human_approval, outcome rejected

## 3. Approved with the draft hash: exactly one mock requisition

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp start --offline-scenario tests/fixtures/team/minor_robot_parts_to_buy.json` → exit code 0
- checked: the rejected run bought nothing, so the same parts are drafted for this run
- run RUN-9AE4A306EE08: status awaiting_approval, route human_approval, outcome None

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp approve RUN-9AE4A306EE08 --record-id PLANTGUARD-96002 --hash 8329016f26b615d64b35afea235410207b90ae48002e0a248337bd6b61a2329c --approver Asha Rao --draft-hash 4f1ce053cdaebf225b0191c2ff22b5b9ef8c9182505ffabbf711a6071f882662` → exit code 0
- checked: the approval with the exact draft hash completes the run
- checked: one mock requisition for the draft total; policy level maintenance_manager
- checked: no error
- run RUN-9AE4A306EE08: status completed, route human_approval, outcome approved_recorded

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp approve RUN-9AE4A306EE08 --record-id PLANTGUARD-96002 --hash 8329016f26b615d64b35afea235410207b90ae48002e0a248337bd6b61a2329c --approver Asha Rao --draft-hash 4f1ce053cdaebf225b0191c2ff22b5b9ef8c9182505ffabbf711a6071f882662` → exit code 0
- checked: the same approval again changes nothing
- run RUN-9AE4A306EE08: status completed, route human_approval, outcome approved_recorded

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp resume RUN-9AE4A306EE08` → exit code 0
- checked: resume changes nothing
- run RUN-9AE4A306EE08: status completed, route human_approval, outcome approved_recorded

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp reject RUN-9AE4A306EE08 --record-id PLANTGUARD-96002 --hash 8329016f26b615d64b35afea235410207b90ae48002e0a248337bd6b61a2329c --approver Asha Rao --reason Changed my mind.` → exit code 3
- checked: the first decision stands
- checked: exactly one purchase record with two lines exists
- checked: stock and orders were re-checked once, after the approval, and agreed with the draft
- refused: DecisionConflict: decision_conflict: this run was already decided (approve); the first valid decision stands and nothing was written

## 4. Existing open order: escalated, nothing bought

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp start --offline-scenario tests/fixtures/team/minor_belt_existing_order.json` → exit code 0
- checked: the Safety Reviewer escalates: a cited part already has an open order
- checked: handed to a human; no purchase line was drafted
- checked: there is no draft to confirm
- run RUN-07844D62057C: status awaiting_approval, route human_approval, outcome None

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp approve RUN-07844D62057C --record-id PLANTGUARD-96004 --hash 36beb62bceb9d304c4d75e29e0e7d59f5f8be4bd282e25d2a9ee735041acf6cf --approver Asha Rao` → exit code 0
- checked: the human approves the recommendation; nothing is bought
- run RUN-07844D62057C: status completed, route human_approval, outcome approved_recorded

## 5. A part already bought through M6 is not drafted again

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp start --offline-scenario tests/fixtures/team/minor_robot_duplicate.json` → exit code 0
- checked: the parts bought in part 3 get no purchase line in a later run
- checked: the run is escalated to a human
- checked: still exactly one purchase record
- run RUN-A648C7D96586: status awaiting_approval, route human_approval, outcome None

## 6. Pending runs and refusals

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp pending` → exit code 0
- checked: five team runs are stored; one is waiting

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp status RUN-000000000000` → exit code 3
- checked: an unknown run is refused
- refused: RunNotFound: no team checkpoint exists for RUN-000000000000

`python scripts/team_workflow.py --state-dir <state> --json --lookups mcp start --offline-scenario tests/fixtures/team/minor_belt_nothing_to_buy.json` → exit code 3
- checked: an existing run is never restarted
- checked: 1 log entry, 4 review requests, 3 decisions, 2 stored drafts, 1 confirmation, 1 purchase record
- refused: RunAlreadyExists: RUN-5589FC19FAA2 already exists (status completed); it was not overwritten. Use resume or a decision command for an existing run
