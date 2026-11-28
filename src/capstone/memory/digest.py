"""A1: deterministic extractive digest of trimmed turns (M3 Phase 4a; Decision 6). No LLM, no store.

When turns leave the DEF-04 context window, the user's own sentences from them that carry facts (an asset
tag or class, a user-named subject such as P-101, a number or a date) are kept verbatim, after redaction:

- only ``role == "user"`` messages are read; assistant text, tool results and documents never appear;
- whole sentences only: no paraphrase, merging, reordering or cutting, so nothing is invented;
- newest sentences are kept first when over budget, then shown oldest first as ``[turn n] <sentence>``.

Sentences without subjects, numbers or dates are dropped: a known, documented limit of extractive digests.
Wired into the agent's window in Phase 4b. Design: docs/m3_phase4_memory_proposal.md §10.1.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from capstone.guardrails.input_checks import normalize, sentences
from capstone.guardrails.redaction import redact
from capstone.llm.grounding import MONTHS, WEEKDAYS

DIGEST_HEADER = "Earlier in this session (your own words, verbatim):"
CHARS_PER_TOKEN = 3

_TAG = re.compile(r"\bvpw(?:[-_][a-z0-9]+)+", re.IGNORECASE)
_CLASS = re.compile(r"\b[A-Z]{3,}-[A-Z]{3,}\b")  # PUMP-CENT, HYD-PRESS (as written in capitals)
_NAMED = re.compile(r"\b[A-Za-z]{1,4}-?\d{2,}\b")  # P-101, P101, WO42
_NUMBER = re.compile(r"\d")
# Month names except "may" (also an ordinary verb: "you may check").
_DATE_WORDS = re.compile(r"\b(?:today|tomorrow|yesterday|" + "|".join(WEEKDAYS) + "|"
                         + "|".join(sorted((m for m in MONTHS if m != "may"), key=len, reverse=True)) + r")\b",
                         re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Characters / 3, rounded up (the DEF-04 estimate)."""
    return -(-len(text) // CHARS_PER_TOKEN)


@dataclass(frozen=True)
class Digest:
    lines: tuple[str, ...]
    text: str  # "" when nothing qualifies
    tokens: int
    dropped: int  # qualifying sentences left out because of the budget


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, Mapping) and p.get("type", "text") == "text")
    return ""


def carries_fact(sentence: str, subjects: Iterable[str] = ()) -> bool:
    if _TAG.search(sentence) or _CLASS.search(sentence) or _NAMED.search(sentence) or _NUMBER.search(sentence):
        return True
    if _DATE_WORDS.search(sentence):
        return True
    upper = sentence.upper()
    return any(s and re.search(r"(?<![A-Z0-9])" + re.escape(s.upper()) + r"(?![A-Z0-9])", upper) for s in subjects)


def build_digest(trimmed: Sequence[Mapping[str, Any]], *, first_turn: int = 1, max_tokens: int = 300,
                 subjects: Iterable[str] = (), today: date | None = None) -> Digest:
    """Digest of the messages that left the window. ``trimmed`` is the oldest part of the session's message
    list in order; its first user message is turn ``first_turn``. ``today`` is unused (kept for symmetry with
    grounding; dates are recognised by form, not resolved)."""
    del today
    subjects = tuple(subjects)
    candidates: list[tuple[int, str]] = []
    turn = first_turn - 1
    for message in trimmed:
        if not isinstance(message, Mapping) or message.get("role") != "user":
            continue
        turn += 1
        for sentence in sentences(normalize(_text(message.get("content")))):
            sentence = re.sub(r"\s+", " ", sentence).strip()
            if sentence and carries_fact(sentence, subjects):
                candidates.append((turn, redact(sentence)))

    header_tokens = estimate_tokens(DIGEST_HEADER + "\n")
    if not candidates or header_tokens >= max_tokens:
        return Digest((), "", 0, len(candidates))
    kept: list[tuple[int, str]] = []
    used = header_tokens
    for turn_no, sentence in reversed(candidates):  # newest first under the budget
        line = f"[turn {turn_no}] {sentence}"
        cost = estimate_tokens(line + "\n")
        if used + cost > max_tokens:
            break  # never cut a sentence, never skip to an older one (keeps the newest unbroken)
        kept.append((turn_no, line))
        used += cost
    if not kept:
        return Digest((), "", 0, len(candidates))
    lines = tuple(line for _, line in reversed(kept))  # shown oldest first
    text = DIGEST_HEADER + "\n" + "\n".join(lines)
    return Digest(lines, text, estimate_tokens(text), len(candidates) - len(kept))
