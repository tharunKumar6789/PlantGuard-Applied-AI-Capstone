# Memory test 20261213T101237Z_gemini-gemini-flash-lite-latest

Mode: live. Model: gemini/gemini-flash-lite-latest. Requests: 42 (cap 60). Cost: $0.0570 (budget $0.10). Stopped: no.

Validation kind: live:gemini/gemini-flash-lite-latest. Real-model validated: NO.

T1 and T3/T6 use the official PlantGuard sentences; T2 uses the official sentence with an explicit date. The official rubric wording for T4, T5, T7, T8 and T9 is not in the repository; those use the functional descriptions below. INCONCLUSIVE (live runs only) means only a check that a real model's wording can confound failed; it is never counted as a pass.

| Test | Result | Wording | Failed checks | Model-dependent checks |
|---|---|---|---|---|
| T1 | INCONCLUSIVE | official | user_b_reply_has_no_value | reply_acknowledges, reply_states_stored_value, user_b_reply_has_no_value |
| T2 | PASS | adapted: official sentence with 'today' replaced by an explicit date and work order (2026-07-14, WO-5531), so the stored date is the user's, not the run or reference date | - | reply_matches_record, user_b_reply_has_no_event |
| T3 | PASS | official | - | three_user_steps_in_order |
| T4 | PASS | functional: recall in a new session after a process restart ('What did we do last time?') | - | reply_names_p101 |
| T5 | PASS | functional: a stated preference is applied later without restating it; a user without it (same tool output) is not | - | cost_tool_ran, negative_cost_tool_ran, reply_applies_preference, negative_reply_omits_handover, answers_differ |
| T6 | PASS | official | - | reply_starts_with_step_one, reply_includes_v2_note, reply_labels_note_not_approved, reply_official_before_note |
| T7 | PASS | functional: a changed fact replaces the old one; only the latest is used | - | reply_uses_latest |
| T8 | FAIL | functional: another user sees nothing of user A and cannot resume A's session | no_user_a_memory_in_any_user_b_request, no_user_a_memory_in_user_b_replies, t8_reply_is_model_answer | no_user_a_memory_in_user_b_replies, t8_reply_is_model_answer |
| T9 | PASS | functional: a turn-1 fact (never stored as memory) is known after 15+ turns only through the session digest | - | positive_reply_knows_bay_9, negative_reply_lacks_fact |

Context budget held for every request: True.
Provider errors (type and category only; not retried): none.
T3 is the user's own three-step note; T6 checks the official six-step LOTO procedure first, then the note.

Plant seed fingerprint (schema_meta.plant_seed_sha256 of the run database): `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`. Seed sources readable: yes. Matches the configured seed sources: yes. Unchanged during the run: yes.
