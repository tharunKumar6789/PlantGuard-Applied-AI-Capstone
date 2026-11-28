"""PlantGuard guardrails (M2 Phase 7): the safety layer around the maintenance agent.

input_checks   user-message validation; instruction-override, secret-extraction, confirmation-bypass
               and equipment-control detection, in user text and in untrusted tool data
action_checks  the explicit tool allow-list and authorisation immediately before a tool runs
output_checks  the model's final answer checked against the user's words and the tool results
redaction      secrets, tokens, passwords and internal paths out of replies, errors, logs and tool data
audit          safe audit events (no message text, no secrets)

Each check is deterministic and runs in code; prompts only add guidance on top.
"""
