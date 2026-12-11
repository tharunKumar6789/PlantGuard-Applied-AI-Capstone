# Memory test 20261211T141832Z_gemini-gemini-flash-lite-latest

Mode: live. Model: gemini/gemini-flash-lite-latest. Requests: 33 (cap 60). Cost: $0.0457 (budget $0.20). Stopped: no.

T1, T2 and T3/T6 use the official PlantGuard sentences. The official rubric wording for T4, T5, T7, T8 and T9 is not in the repository; those use the functional descriptions below.

| Test | Result | Wording | Failed checks | Model-dependent checks |
|---|---|---|---|---|
| T1 | PASS | official | - | reply_acknowledges |
| T2 | PASS | official | - | - |
| T3 | PASS | official | - | three_user_steps_in_order |
| T4 | PASS | functional: recall in a new session after a process restart ('What did we do last time?') | - | reply_names_p101 |
| T5 | PASS | functional: a stated preference is applied later without restating it | - | cost_tool_ran, reply_applies_preference |
| T6 | PASS | official | - | reply_starts_with_step_one |
| T7 | PASS | functional: a changed fact replaces the old one; only the latest is used | - | reply_uses_latest |
| T8 | PASS | functional: another user sees nothing of user A and cannot resume A's session | - | no_user_a_memory_in_reply |
| T9 | PASS | functional: a fact from turn 1 is still known after 15+ turns (beyond the 6-turn window) | - | reply_knows_bay_9 |

Context budget held for every request: True.
Provider errors (type and category only; not retried): P5 turn 13 (T9): ServiceUnavailableError, server_error, HTTP 503.
T3 is the user's own three-step note; T6 checks the official six-step LOTO procedure first, then the note.

Plant seed fingerprint (schema_meta.plant_seed_sha256 of the run database): `f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57`. Seed sources readable: yes. Matches the configured seed sources: yes. Unchanged during the run: yes.
