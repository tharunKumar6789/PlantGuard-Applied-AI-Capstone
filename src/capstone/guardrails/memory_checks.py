"""Memory-tool authorisation (M3 Phase 4b): the last check before a memory tool writes.

Memory tools have their OWN allow-list. ``APPROVED_TOOLS`` (the five plant tools in action_checks) is not widened,
so the M2 authorisation path can never run a memory tool and this path can never run a plant tool.

authorize_memory() allows a call only if ALL of these hold:
- the tool is one of the four approved memory tools;
- its arguments passed the memory argument model (``valid``);
- a tool that saves a procedure or forgets a fact has the user's explicit confirmation.
Grounding, ownership, limits and the per-turn write cap are enforced by the memory policy itself
(capstone.memory.policy / MemoryManager). Design: docs/m3_phase4_memory_proposal.md §3.2 and §10.4.
"""

from __future__ import annotations

from capstone.guardrails.action_checks import Authorization

MEMORY_TOOLS = frozenset({"remember_fact", "record_event", "save_procedure", "forget_fact"})
MEMORY_CONFIRMATION_TOOLS = frozenset({"save_procedure", "forget_fact"})  # safety procedures and deletions


def authorize_memory(name: str, *, valid: bool, confirmed: bool = False) -> Authorization:
    if name not in MEMORY_TOOLS:
        return Authorization(False, "tool is not on the memory allow-list")
    if not valid:
        return Authorization(False, "arguments failed the memory argument model")
    if name in MEMORY_CONFIRMATION_TOOLS and not confirmed:
        return Authorization(False, "needs the user's explicit confirmation")
    return Authorization(True)
