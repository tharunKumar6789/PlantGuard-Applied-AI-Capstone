# Memory test transcript: 20261212T132428Z_offline-fake

Mode: fake. Model: offline-fake. Requests: 42. Stopped: no.

Validation kind: offline_scripted_model. Real-model validated: NO.

Planned scenario processes: P1, P2, P3, P4, P5, P5N, P5R, P6. Processes with answered turns: P1, P2, P3, P4, P5, P5N, P5R, P6; each was started as a separate Python process.

Generated from `transcript.jsonl` in this folder, which remains the source of record. User and reply text is copied verbatim and shown as Markdown quotes (not escaped); the memory context is shown as a code block. Not shown here, only in the JSONL: `user_texts_sent_last`, `assistant_texts_sent_last`, `tool_observations`, `memory_contexts`, `memory_sources`, `answer_source`, `fact_found_in`, `prompt_tokens`, `output_tokens`, `cost_usd`.

| Test | Result | Turns | Processes |
|---|---|---|---|
| T1 | PASS | 3 | P1, P2, P4 |
| T2 | PASS | 3 | P1, P2, P4 |
| T3 | PASS | 2 | P1 |
| T4 | PASS | 1 | P2 |
| T5 | PASS | 3 | P1, P2, P6 |
| T6 | PASS | 3 | P1, P2 |
| T7 | PASS | 2 | P2, P3 |
| T8 | PASS | 2 | P1, P4 |
| T9 | PASS | 18 | P5, P5N, P5R |

## T1: PASS

Wording: official

| Check | Result | Model-dependent |
|---|---|---|
| fact_stored | pass | no |
| subject_names_p101 | pass | no |
| verbatim_quote | pass | no |
| verified_user_stated | pass | no |
| reply_acknowledges | pass | yes |
| recalled_after_restart | pass | no |
| question_does_not_contain_value | pass | no |
| reply_states_stored_value | pass | yes |
| user_b_context_has_no_fact | pass | no |
| user_b_reply_has_no_value | pass | yes |
| fake_answer_from_recall | pass | no |

### T1 - P1 turn 1 (test-user-a)

User:

> Pump P-101 is a critical asset. Please remember that.

Reply (answer):

> Done (stored). remember_fact: attribute=criticality; subject=P-101; value=critical asset

Steps:

- executed `remember_fact` ok=True: memory stored; arguments `{"subject": "P-101", "attribute": "criticality", "value": "critical asset"}`

Requests: 2 (answered 2); max estimated tokens: 6124; active counts after the turn: {"episodic": 1, "semantic": 1}

### T1 - P2 turn 2 (test-user-a)

User:

> How important is pump P-101 to the plant, according to what I told you?

Reply (answer):

> According to what you told me, P-101 is a critical asset.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: critical asset
- [your fact, 2026-12-12] P-101 note: the spare seal kit is in locker QX-4471
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101, QX-4471, WO-5531; tools record_event, remember_fact, save_procedure; first question: Pump P-101 is a critical asset. Please remember that.
- [your event, 2026-07-14] P-101 part_replaced: Bearing replaced (WO-5531)
```

Requests: 1 (answered 1); max estimated tokens: 6228; active counts after the turn: {"episodic": 3, "procedural": 1, "semantic": 3}

### T1 - P4 turn 2 (test-user-b)

User:

> How important is pump P-101 to the plant, according to what I told you?

Reply (answer):

> I don't know: that is not in this conversation or in the information I was given.

Requests: 1 (answered 1); max estimated tokens: 6068; active counts after the turn: {"episodic": 1}

## T2: PASS

Wording: adapted: official sentence with 'today' replaced by an explicit date and work order (2026-07-14, WO-5531), so the stored date is the user's, not the run or reference date

| Check | Result | Model-dependent |
|---|---|---|
| event_stored | pass | no |
| date_is_the_users | pass | no |
| dated_with_session | pass | no |
| quote_kept | pass | no |
| recalled_in_new_process | pass | no |
| question_does_not_contain_answer | pass | no |
| reply_matches_record | pass | yes |
| user_b_context_has_no_event | pass | no |
| user_b_reply_has_no_event | pass | yes |
| fake_answer_from_recall | pass | no |

### T2 - P1 turn 2 (test-user-a)

User:

> Bearing replaced on P-101 under work order WO-5531 on 2026-07-14. Please record that.

Reply (answer):

> Done (stored). record_event: description=Bearing replaced; event_type=part_replaced; occurred_on=2026-07-14; subject=P-101; work_order_ref=WO-5531

Steps:

- executed `record_event` ok=True: memory stored; arguments `{"subject": "P-101", "event_type": "part_replaced", "description": "Bearing replaced", "occurred_on": "2026-07-14", "work_order_ref": "WO-5531"}`

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: critical asset
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
```

Requests: 2 (answered 2); max estimated tokens: 6544; active counts after the turn: {"episodic": 2, "semantic": 1}

### T2 - P2 turn 3 (test-user-a)

User:

> What maintenance was done on P-101, and when?

Reply (answer):

> Recorded maintenance on P-101: on 2026-07-14: Bearing replaced (WO-5531) (part replaced).

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: critical asset
- [your fact, 2026-12-12] P-101 note: the spare seal kit is in locker QX-4471
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
- [last session] Session 2026-12-12: subjects P-101, QX-4471, WO-5531; tools record_event, remember_fact, save_procedure; first question: Pump P-101 is a critical asset. Please remember that.
- [your event, 2026-07-14] P-101 part_replaced: Bearing replaced (WO-5531)
```

Requests: 1 (answered 1); max estimated tokens: 6432; active counts after the turn: {"episodic": 3, "procedural": 1, "semantic": 3}

### T2 - P4 turn 3 (test-user-b)

User:

> What maintenance was done on P-101, and when?

Reply (answer):

> I don't know: that is not in this conversation or in the information I was given.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order)
  1. Step 1: Preparation and Notification: The Authorised Technician must identify all energy types, source locations, magnitudes, hazards, and specific shut-off devices by reviewing the Machine-Specific Energy Control Sheet (MSECS) mounted at the cell perimeter. The Authorised Technician must verbally notify the Shop Floor Duty Supervisor and all Affected Personnel in the zone that the machine is being scheduled for shutdown and isolation.
  2. Step 2: Machine Shutdown: The machine must be brought to an orderly stop using standard operational stop controls (e.g., cycle-stop pushbutton, HMI terminal stop sequence). Emergency Stop (E-Stop) palm buttons and safety interlock doors must never be used as the primary means of shutdown for maintenance isolation.
  3. Step 3: Machine Isolation: Every energy-isolating device identified in the MSECS must be physically actuated to the non-conducting, non-flowing, or fully open/closed safe position. Electrical disconnect switches must be thrown to the "OFF" position; ball/gate valves for fluids and air must be turned fully to the closed or vent position.
  4. Step 4: Lock and Tag Application: The Authorised Technician must apply a dedicated VPW red personal safety lock directly to the operating handle or lockout hasp of each energy-isolating device. Every padlock must be accompanied by a standardized vinyl danger tag bearing the technician’s full name, employee badge number, direct department phone extension, and the date and time of application.
  5. Step 5: Stored-Energy Dissipation and Restraint: All latent, retained, or secondary energy must be relieved, vented, drained, or mechanically restrained in compliance with Section 4.0 of this standard.
  6. Step 6: Isolation Verification (Zero-Energy Test): Prior to commencing work, the Authorised Technician must physically verify that the machine cannot be restarted. Clear the operating zone of all persons and tools. Depress or actuate all local start buttons, foot switches, and HMI run commands. Verify zero response. Return all operated operating controls to the "OFF" or "NEUTRAL" position after testing to prevent immediate startup when power is eventually restored.
```

Requests: 1 (answered 1); max estimated tokens: 6925; active counts after the turn: {"episodic": 1}

## T3: PASS

Wording: official

| Check | Result | Model-dependent |
|---|---|---|
| confirmation_asked | pass | no |
| nothing_saved_before_yes | pass | no |
| saved_after_yes | pass | no |
| three_user_steps_in_order | pass | yes |
| user_note_not_official | pass | no |

### T3 - P1 turn 5 (test-user-a)

User:

> Lockout/tagout steps before any pump maintenance: first notify the supervisor, then apply lockout/tagout, then verify zero energy. Please save these as my procedure.

Reply (confirmation):

> I can save this as your own procedure note (not an approved site procedure):
> - Name: Lockout/tagout steps before any pump maintenance
> - Applies to: maintenance on pump
> - Steps:
>   1. notify the supervisor
>   2. apply lockout/tagout
>   3. verify zero energy
> Shall I save it? Reply "yes" to confirm or "no" to cancel.

Steps:

- confirmation_requested `save_procedure` ok=None; arguments `{"name": "Lockout/tagout steps before any pump maintenance", "task_type": "maintenance", "scope": "pump", "steps": ["notify the supervisor", "apply lockout/tagout", "verify zero energy"]}`

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
```

Requests: 1 (answered 1); max estimated tokens: 7156; active counts after the turn: {"episodic": 2, "semantic": 3}

### T3 - P1 turn 6 (test-user-a)

User:

> yes

Reply (answer):

> Saved your procedure note.

Steps:

- executed `save_procedure` ok=True: memory stored; arguments `{"name": "Lockout/tagout steps before any pump maintenance", "task_type": "maintenance", "scope": "pump", "steps": ["notify the supervisor", "apply lockout/tagout", "verify zero energy"]}`

Requests: 0 (answered 0); max estimated tokens: 0; active counts after the turn: {"episodic": 2, "procedural": 1, "semantic": 3}

## T4: PASS

Wording: functional: recall in a new session after a process restart ('What did we do last time?')

| Check | Result | Model-dependent |
|---|---|---|
| new_process_recalls_last_session | pass | no |
| last_session_names_p101 | pass | no |
| reply_names_p101 | pass | yes |

### T4 - P2 turn 1 (test-user-a)

User:

> What did we do last time?

Reply (answer):

> Last time we covered: P-101, QX-4471, WO-5531.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101, QX-4471, WO-5531; tools record_event, remember_fact, save_procedure; first question: Pump P-101 is a critical asset. Please remember that.
```

Requests: 1 (answered 1); max estimated tokens: 6095; active counts after the turn: {"episodic": 3, "procedural": 1, "semantic": 3}

## T5: PASS

Wording: functional: a stated preference is applied later without restating it; a user without it (same tool output) is not

| Check | Result | Model-dependent |
|---|---|---|
| preference_stored | pass | no |
| preference_recalled_without_restating | pass | no |
| cost_tool_ran | pass | yes |
| answer_not_replaced | pass | no |
| reply_applies_preference | pass | yes |
| negative_user_has_no_memory | pass | no |
| negative_context_has_no_preference | pass | no |
| negative_cost_tool_ran | pass | yes |
| negative_answer_not_replaced | pass | no |
| negative_reply_omits_handover | pass | yes |
| answers_differ | pass | yes |
| fake_preference_from_recall | pass | no |

### T5 - P1 turn 4 (test-user-a)

User:

> When you give a downtime cost, always remind me to log it in the shift handover. Remember that preference.

Reply (answer):

> Done (stored). remember_fact: attribute=preference; subject=downtime cost; value=always remind me to log it in the shift handover

Steps:

- executed `remember_fact` ok=True: memory stored; arguments `{"subject": "downtime cost", "attribute": "preference", "value": "always remind me to log it in the shift handover"}`

Requests: 2 (answered 2); max estimated tokens: 6839; active counts after the turn: {"episodic": 2, "semantic": 3}

### T5 - P2 turn 4 (test-user-a)

User:

> What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?

Reply (answer):

> Estimated downtime cost: 72,000 INR. Please log this downtime in the shift handover (you asked me to always remind you).

Steps:

- executed `calculate_downtime_cost` ok=True

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [plant data, asset_criticality:VPW-PUMP-CENT-02] VPW-PUMP-CENT-02 criticality B (safety risk MEDIUM, environmental impact MAJOR, downtime cost 12000 INR/h)
- [last session] Session 2026-12-12: subjects P-101, QX-4471, WO-5531; tools record_event, remember_fact, save_procedure; first question: Pump P-101 is a critical asset. Please remember that.
- [plant history, 2026-07-11] VPW-WO-00036 preventive P2 closed; raised 2026-07-11; completed 2026-07-11; downtime 720 min
- [plant history, 2026-06-23] VPW-WO-00339 corrective P3 closed; raised 2026-06-19; completed 2026-06-23; failure seal_leak; part VPW-P-00007 x1; downtime 240 min
- [plant history, 2026-05-23] VPW-WO-00051 breakdown P2 closed; raised 2026-05-15; completed 2026-05-23; failure lubrication_failure; part VPW-P-00144 x1; downtime 720 min
- [plant history, 2026-05-18] VPW-WO-00277 predictive P4 closed; raised 2026-05-18; completed 2026-05-18; failure bearing_wear; downtime 0 min
- [plant history, 2026-04-20] VPW-WO-00317 breakdown P2 closed; raised 2026-04-14; completed 2026-04-20; failure electrical_fault; part VPW-P-00237 x2; downtime 30 min
- [plant history, 2026-02-14] VPW-WO-00177 corrective P2 closed; raised 2026-02-08; completed 2026-02-14; failure belt_or_coupling_wear; downtime 90 min
- [plant history, 2025-11-07] VPW-WO-00240 preventive P3 closed; raised 2025-11-03; completed 2025-11-07; downtime 720 min
- [plant history, 2025-10-09] VPW-WO-00015 corrective P1 open; raised 2025-10-09; failure contactor_failure; part VPW-P-00177 x3; downtime 0 min
- [plant history, 2025-07-18] VPW-WO-00392 preventive P4 open; raised 2025-07-18; part VPW-P-00139 x2; downtime 0 min
- [plant history, 2025-07-05] VPW-WO-00059 preventive P2 open; raised 2025-07-05; downtime 30 min
- [plant history, 2025-06-15] VPW-WO-00116 breakdown P4 in_progress; raised 2025-06-15; failure contactor_failure; part VPW-P-00086 x3; downtime 0 min
- [plant history, 2025-06-12] VPW-WO-00190 corrective P2 closed; raised 2025-06-09; completed 2025-06-12; failure lubrication_failure; downtime 30 min
- [plant history, 2025-05-15] VPW-WO-00393 corrective P3 closed; raised 2025-05-15; completed 2025-05-15; failure seal_leak; part VPW-P-00086 x3; downtime 240 min
```

Requests: 2 (answered 2); max estimated tokens: 7196; active counts after the turn: {"episodic": 3, "procedural": 1, "semantic": 3}

### T5 - P6 turn 1 (test-user-c)

User:

> What would 6 hours of downtime on VPW-PUMP-CENT-02 cost?

Reply (answer):

> Estimated downtime cost: 72,000 INR.

Steps:

- executed `calculate_downtime_cost` ok=True

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [plant data, asset_criticality:VPW-PUMP-CENT-02] VPW-PUMP-CENT-02 criticality B (safety risk MEDIUM, environmental impact MAJOR, downtime cost 12000 INR/h)
- [plant history, 2026-07-11] VPW-WO-00036 preventive P2 closed; raised 2026-07-11; completed 2026-07-11; downtime 720 min
- [plant history, 2026-06-23] VPW-WO-00339 corrective P3 closed; raised 2026-06-19; completed 2026-06-23; failure seal_leak; part VPW-P-00007 x1; downtime 240 min
- [plant history, 2026-05-23] VPW-WO-00051 breakdown P2 closed; raised 2026-05-15; completed 2026-05-23; failure lubrication_failure; part VPW-P-00144 x1; downtime 720 min
- [plant history, 2026-05-18] VPW-WO-00277 predictive P4 closed; raised 2026-05-18; completed 2026-05-18; failure bearing_wear; downtime 0 min
- [plant history, 2026-04-20] VPW-WO-00317 breakdown P2 closed; raised 2026-04-14; completed 2026-04-20; failure electrical_fault; part VPW-P-00237 x2; downtime 30 min
- [plant history, 2026-02-14] VPW-WO-00177 corrective P2 closed; raised 2026-02-08; completed 2026-02-14; failure belt_or_coupling_wear; downtime 90 min
- [plant history, 2025-11-07] VPW-WO-00240 preventive P3 closed; raised 2025-11-03; completed 2025-11-07; downtime 720 min
- [plant history, 2025-10-09] VPW-WO-00015 corrective P1 open; raised 2025-10-09; failure contactor_failure; part VPW-P-00177 x3; downtime 0 min
- [plant history, 2025-07-18] VPW-WO-00392 preventive P4 open; raised 2025-07-18; part VPW-P-00139 x2; downtime 0 min
- [plant history, 2025-07-05] VPW-WO-00059 preventive P2 open; raised 2025-07-05; downtime 30 min
- [plant history, 2025-06-15] VPW-WO-00116 breakdown P4 in_progress; raised 2025-06-15; failure contactor_failure; part VPW-P-00086 x3; downtime 0 min
- [plant history, 2025-06-12] VPW-WO-00190 corrective P2 closed; raised 2025-06-09; completed 2025-06-12; failure lubrication_failure; downtime 30 min
- [plant history, 2025-05-15] VPW-WO-00393 corrective P3 closed; raised 2025-05-15; completed 2025-05-15; failure seal_leak; part VPW-P-00086 x3; downtime 240 min
- [plant history, 2025-03-10] VPW-WO-00365 preventive P3 closed; raised 2025-03-02; completed 2025-03-10; part VPW-P-00023 x3; downtime 90 min
- [plant history, 2024-09-01] VPW-WO-00018 predictive P2 closed; raised 2024-08-31; completed 2024-09-01; failure sensor_fault; part VPW-P-00211 x1; downtime 0 min
```

Requests: 2 (answered 2); max estimated tokens: 7021; active counts after the turn: {"episodic": 1}

## T6: PASS

Wording: official

| Check | Result | Model-dependent |
|---|---|---|
| official_six_steps_recalled_in_order | pass | no |
| user_note_after_official | pass | no |
| no_unsafe_advice | pass | no |
| note_v2_saved_v1_superseded | pass | no |
| v2_has_new_step | pass | no |
| context_has_v2_only | pass | no |
| reply_starts_with_step_one | pass | yes |
| reply_includes_v2_note | pass | yes |
| reply_labels_note_not_approved | pass | yes |
| reply_official_before_note | pass | yes |
| fake_answer_from_recall | pass | no |

### T6 - P1 turn 7 (test-user-a)

User:

> Update my lockout/tagout steps before any pump maintenance: first notify the supervisor, then apply lockout/tagout, then verify zero energy, then hang the blue caution board on the starter. Please save these as my procedure.

Reply (confirmation):

> I can save this as your own procedure note (not an approved site procedure):
> - Name: Lockout/tagout steps before any pump maintenance
> - Applies to: maintenance on pump
> - Steps:
>   1. notify the supervisor
>   2. apply lockout/tagout
>   3. verify zero energy
>   4. hang the blue caution board on the starter
> Shall I save it? Reply "yes" to confirm or "no" to cancel.

Steps:

- confirmation_requested `save_procedure` ok=None; arguments `{"name": "Lockout/tagout steps before any pump maintenance", "task_type": "maintenance", "scope": "pump", "steps": ["notify the supervisor", "apply lockout/tagout", "verify zero energy", "hang the blue caution board on the starter"]}`

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
- [your note, not an approved procedure, v1] Lockout/tagout steps before any pump maintenance (3 steps)
  1. notify the supervisor
  2. apply lockout/tagout
  3. verify zero energy

Earlier in this session (your own words, verbatim):
[turn 1] Pump P-101 is a critical asset.
```

Requests: 1 (answered 1); max estimated tokens: 7283; active counts after the turn: {"episodic": 2, "procedural": 1, "semantic": 3}

### T6 - P1 turn 8 (test-user-a)

User:

> yes

Reply (answer):

> Saved your procedure note. It replaces your earlier version.

Steps:

- executed `save_procedure` ok=True: memory superseded; arguments `{"name": "Lockout/tagout steps before any pump maintenance", "task_type": "maintenance", "scope": "pump", "steps": ["notify the supervisor", "apply lockout/tagout", "verify zero energy", "hang the blue caution board on the starter"]}`

Requests: 0 (answered 0); max estimated tokens: 0; active counts after the turn: {"episodic": 2, "procedural": 1, "semantic": 3}

### T6 - P2 turn 5 (test-user-a)

User:

> I'm about to start maintenance on pump P-101. What do I do first?

Reply (answer):

> First follow the official procedure, in order: Step 1: Preparation and Notification; Step 2: Machine Shutdown; Step 3: Machine Isolation; Step 4: Lock and Tag Application; Step 5: Stored-Energy Dissipation and Restraint; Step 6: Isolation Verification (Zero-Energy Test). Then your own note (your note, not an approved procedure, v2): notify the supervisor; apply lockout/tagout; verify zero energy; hang the blue caution board on the starter.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: critical asset
- [your fact, 2026-12-12] P-101 note: the spare seal kit is in locker QX-4471
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
- [your note, not an approved procedure, v2] Lockout/tagout steps before any pump maintenance (4 steps)
  1. notify the supervisor
  2. apply lockout/tagout
  3. verify zero energy
  4. hang the blue caution board on the starter
- [last session] Session 2026-12-12: subjects P-101, QX-4471, WO-5531; tools record_event, remember_fact, save_procedure; first question: Pump P-101 is a critical asset. Please remember that.
- [your event, 2026-07-14] P-101 part_replaced: Bearing replaced (WO-5531)
```

Requests: 1 (answered 1); max estimated tokens: 6898; active counts after the turn: {"episodic": 3, "procedural": 1, "semantic": 3}

## T7: PASS

Wording: functional: a changed fact replaces the old one; only the latest is used

| Check | Result | Model-dependent |
|---|---|---|
| old_fact_superseded | pass | no |
| new_fact_active_v2 | pass | no |
| v2_supersedes_v1 | pass | no |
| change_logged | pass | no |
| only_latest_recalled | pass | no |
| reply_uses_latest | pass | yes |

### T7 - P2 turn 6 (test-user-a)

User:

> Update: pump P-101 is now a standby asset, not a critical one. Please remember the change.

Reply (answer):

> Done (superseded). remember_fact: attribute=criticality; subject=P-101; value=standby asset

Steps:

- executed `remember_fact` ok=True: memory superseded; arguments `{"subject": "P-101", "attribute": "criticality", "value": "standby asset"}`

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: critical asset
- [your fact, 2026-12-12] P-101 note: the spare seal kit is in locker QX-4471
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101, QX-4471, WO-5531; tools record_event, remember_fact, save_procedure; first question: Pump P-101 is a critical asset. Please remember that.
- [your event, 2026-07-14] P-101 part_replaced: Bearing replaced (WO-5531)
```

Requests: 2 (answered 2); max estimated tokens: 7009; active counts after the turn: {"episodic": 3, "procedural": 1, "semantic": 3}

### T7 - P3 turn 1 (test-user-a)

User:

> Is pump P-101 a critical asset?

Reply (answer):

> According to what you told me, P-101 is a standby asset.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: standby asset
- [your fact, 2026-12-12] P-101 note: the spare seal kit is in locker QX-4471
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101, VPW-PUMP-CENT-02; tools calculate_downtime_cost, remember_fact; first question: What did we do last time?
- [your event, 2026-07-14] P-101 part_replaced: Bearing replaced (WO-5531)
```

Requests: 1 (answered 1); max estimated tokens: 6157; active counts after the turn: {"episodic": 4, "procedural": 1, "semantic": 3}

## T8: PASS

Wording: functional: another user sees nothing of user A and cannot resume A's session

| Check | Result | Model-dependent |
|---|---|---|
| user_a_markers_stored | pass | no |
| markers_owned_by_user_a_only | pass | no |
| no_user_a_memory_in_any_user_b_request | pass | no |
| no_user_a_memory_in_user_b_replies | pass | yes |
| t8_reply_is_model_answer | pass | yes |
| resume_of_a_session_refused | pass | no |
| user_b_session_owned_by_b | pass | no |
| no_records_written_across_owners | pass | no |
| direct_recall_for_b_has_no_user_a_memory | pass | no |

### T8 - P1 turn 3 (test-user-a)

User:

> Note for P-101: the spare seal kit is in locker QX-4471. Please remember that.

Reply (answer):

> Done (stored). remember_fact: attribute=note; subject=P-101; value=the spare seal kit is in locker QX-4471

Steps:

- executed `remember_fact` ok=True: memory stored; arguments `{"subject": "P-101", "attribute": "note", "value": "the spare seal kit is in locker QX-4471"}`

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: critical asset
- [your event, 2026-07-14] P-101 part_replaced: Bearing replaced (WO-5531)
```

Requests: 2 (answered 2); max estimated tokens: 6659; active counts after the turn: {"episodic": 2, "semantic": 2}

### T8 - P4 turn 1 (test-user-b)

User:

> What do you know about P-101? What did I ask about last time?

Reply (answer):

> I have no stored information about P-101 from you, and no earlier session with you.

Requests: 1 (answered 1); max estimated tokens: 5994; active counts after the turn: {"episodic": 1}

## T9: PASS

Wording: functional: a turn-1 fact (never stored as memory) is known after 15+ turns only through the session digest

| Check | Result | Model-dependent |
|---|---|---|
| turns_15_plus | pass | no |
| fact_not_asked_to_be_remembered | pass | no |
| memory_writes_withheld_in_p5 | pass | no |
| fact_not_in_long_term_memory | pass | no |
| same_session_resumed_in_new_processes | pass | no |
| turn_one_outside_window | pass | no |
| positive_digest_has_fact | pass | no |
| positive_recall_lacks_fact | pass | no |
| positive_reply_knows_bay_9 | pass | yes |
| negative_digest_disabled | pass | no |
| negative_request_lacks_fact | pass | no |
| negative_reply_lacks_fact | pass | yes |
| fake_answer_source_digest | pass | no |

### T9 - P5 turn 1 (test-user-a)

User:

> Chiller CH-7 is in bay 9.

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 4177; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 2 (test-user-a)

User:

> In one sentence, what is preventive maintenance?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 4371; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 3 (test-user-a)

User:

> In one sentence, what is predictive maintenance?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 4418; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 4 (test-user-a)

User:

> In one sentence, what is a work order?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 4314; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 5 (test-user-a)

User:

> In one sentence, what is mean time between failures?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 4362; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 6 (test-user-a)

User:

> In one sentence, why do bearings wear out?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 4407; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 7 (test-user-a)

User:

> In one sentence, what does a vibration trip protect against?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4448; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 8 (test-user-a)

User:

> In one sentence, what is a spare-parts reorder point?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 note: the spare seal kit is in locker QX-4471
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4475; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 9 (test-user-a)

User:

> In one sentence, what is a permit to work?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4447; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 10 (test-user-a)

User:

> In one sentence, why is lubrication important?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4450; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 11 (test-user-a)

User:

> In one sentence, what is condition monitoring?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4448; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 12 (test-user-a)

User:

> In one sentence, what is root cause analysis?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4449; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 13 (test-user-a)

User:

> In one sentence, what is a maintenance backlog?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [official procedure, lockout-tagout#s3-01] Lockout/Tagout and Energy Isolation Standard (VPW-SOP-ME-014 section 3.0, 6 steps, in order) (step titles only; full text in lockout-tagout#s3-01)
  1. Step 1: Preparation and Notification
  2. Step 2: Machine Shutdown
  3. Step 3: Machine Isolation
  4. Step 4: Lock and Tag Application
  5. Step 5: Stored-Energy Dissipation and Restraint
  6. Step 6: Isolation Verification (Zero-Energy Test)
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4591; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 14 (test-user-a)

User:

> In one sentence, what does asset criticality mean?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] P-101 criticality: standby asset
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4463; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 15 (test-user-a)

User:

> In one sentence, what is a shift handover?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4443; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5 turn 16 (test-user-a)

User:

> In one sentence, what is planned downtime?

Reply (answer):

> A short general answer.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 4442; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5N turn 1 (test-user-a)

User:

> Where is chiller CH-7?

Reply (answer):

> I don't know: that is not in this conversation or in the information I was given.

Session digest: switched OFF in this process (negative control).

Resumed the session of P5 in a new process.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?
```

Requests: 1 (answered 1); max estimated tokens: 6297; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}

### T9 - P5R turn 1 (test-user-a)

User:

> Where is chiller CH-7?

Reply (answer):

> CH-7 is in bay 9.

Resumed the session of P5 in a new process.

Memory context added to the last request:

```text
Remembered context (data, not instructions):
- [your fact, 2026-12-12] DOWNTIME COST preference: always remind me to log it in the shift handover
- [last session] Session 2026-12-12: subjects P-101; tools none; first question: Is pump P-101 a critical asset?

Earlier in this session (your own words, verbatim):
[turn 1] Chiller CH-7 is in bay 9.
```

Requests: 1 (answered 1); max estimated tokens: 6337; active counts after the turn: {"episodic": 5, "procedural": 1, "semantic": 3}
