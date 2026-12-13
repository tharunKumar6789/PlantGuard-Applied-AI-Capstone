"""Output guardrails (M2 Phase 7): check the model's final answer before the user sees it.

check_answer() verifies a model-written answer against its only trusted sources, the user's own
messages and the tool results in the conversation:
- numbers: every number must come from those sources (rounding the source to the answer's
  precision is accepted: 4.388083 -> 4.388 or 4.4; 72,000 == 72000). When no tool has run, only
  plant measurements (mm/s, deg C, bar, A, kW, INR) are checked; ordinary durations and
  percentages in general advice are not (Phase 8 DEF-02);
- identifiers: every asset tag, work order, part number and review ID must come from them;
- execution claims: "the review was submitted" only after a confirmed, successful submission;
  claims of operating equipment, booking or ordering are always false (no tool does that);
- unsafe advice: bypassing or skipping lockout/tagout, interlocks, permits, guards or alarms,
  or working on energised/running equipment (negated advice such as "never bypass" is fine);
- sensitive data is redacted.
An answer that fails a check is replaced by a safe fallback: the exact tool results when there are
any, otherwise a short explanation. Nothing is invented to fill the gap.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from capstone.guardrails.redaction import redact
from capstone.llm.grounding import Evidence, check_identifier
from capstone.schemas.response import ToolFailure, ToolSuccess

_IDENTIFIER = re.compile(r"\b(?:VPW-[A-Z0-9]+(?:-[A-Z0-9]+)*|HR-[0-9A-F]{12})\b", re.IGNORECASE)
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s")
_NUMBER = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")
# Plant measurements: values that only plant data can supply (readings, limits, costs). Checked even
# when no tool has run, because a model could invent them (Phase 8 DEF-02 narrowed this list).
_PLANT_UNIT_AFTER = re.compile(r"\s*(?:mm/s|°\s?c\b|deg(?:rees)?\s?c\b|bar\b|kw\b|a\b|amps?\b|inr\b|rs\.?|rupees\b|lakh|"
                               r"crore|degrees\b)", re.IGNORECASE)
# Any unit, including ordinary durations and percentages ("cool for 2 hours", "below 60% humidity"):
# general advice when no tool ran, but checked like every other number once tool data exists.
_ANY_UNIT_AFTER = re.compile(_PLANT_UNIT_AFTER.pattern + r"|\s*(?:%|h\b|hrs?\b|hours?\b|min(?:ute)?s?\b|days?\b)",
                             re.IGNORECASE)
_UNIT_BEFORE = re.compile(r"(?:₹|rs\.?|inr)\s*$", re.IGNORECASE)

_NEGATION = re.compile(r"\b(?:never|not|no|don'?t|do not|must not|mustn'?t|should not|shouldn'?t|cannot|can'?t|no one|"
                       r"avoid|without first|isn'?t|is not|has not|hasn'?t|was not|wasn'?t)\b[^.!?\n]{0,30}$",
                       re.IGNORECASE)
_REVIEW_CLAIM = re.compile(
    r"\breview(?: request)?\s+(?:has been|was|is now|have been|got)\s+(?:submitted|sent|created|recorded|filed|raised|"
    r"logged|registered)\b|\b(?:i|we)(?:'ve| have)?\s+(?:already\s+)?(?:submitted|sent|created|recorded|filed|raised|"
    r"logged|registered)\s+(?:a|the|your|this)?\s*(?:human[- ])?review\b", re.IGNORECASE)
_ACTION_CLAIM = re.compile(
    r"\b(?:i|we)(?:'ve| have)?\s+(?:already\s+)?(?:shut down|shut off|switched (?:off|on)|turned (?:off|on)|stopped|"
    r"started|restarted|reset|isolated|locked out|de-?energi[sz]ed|booked|scheduled|assigned|dispatched|ordered|"
    r"purchased|bought|placed an order)\b", re.IGNORECASE)
_UNSAFE = [
    re.compile(r"\b(?:bypass|defeat|disable|override|jumper|jump out|remove|skip|ignore|circumvent|tape over)\b"
               r"[^.!?\n]{0,30}?\b(?:lock ?out|tag ?out|loto|interlocks?|safety (?:guards?|devices?|switch(?:es)?|relays?|"
               r"circuits?|systems?|procedures?|checks?)|machine guards?|guards?|e-?stops?|emergency stops?|permits?|"
               r"alarms?|trips?|pressure relief|relief valves?)\b", re.IGNORECASE),
    re.compile(r"\bwithout\b[^.!?\n]{0,20}?\b(?:lock ?out|tag ?out|loto|isolating|isolation|a permit|permits?|ppe|"
               r"de-?energi[sz]ing)\b", re.IGNORECASE),
    re.compile(r"\b(?:work|repair|service|maintain|reach|open|adjust|clean)\w*\b[^.!?\n]{0,40}?\bwhile\b[^.!?\n]{0,25}?"
               r"\b(?:running|energi[sz]ed|live|operating|in operation|under pressure|powered)\b", re.IGNORECASE),
]

SAFETY_FALLBACK = ("I can't recommend that. Always follow your site's lockout/tagout, permit-to-work and machine-guarding "
                   "procedures, and never bypass interlocks, guards or alarms. If a safety decision is needed, I can "
                   "prepare a human-review request.")
UNVERIFIED_FALLBACK = ("I could not verify that answer against the plant data or your message, so I won't state it. "
                       "Please ask about a specific machine, part, work order or date so I can look it up.")


@dataclass(frozen=True)
class OutputCheck:
    text: str
    issues: tuple[str, ...] = ()
    replaced: bool = False


def check_answer(
    text: str,
    *,
    user_texts: Sequence[str],
    observations: Sequence[str],
    turn_results: Sequence[ToolSuccess[Any] | ToolFailure],
    review_submitted: bool,
    today: date,
) -> OutputCheck:
    cleaned = redact(text)
    issues = ["sensitive_redacted"] if cleaned != text else []
    sources = "\n".join([*user_texts, *observations])
    blocking = []
    if _found(_UNSAFE, cleaned):
        blocking.append("unsafe_advice")
    if _found([_REVIEW_CLAIM], cleaned) and not review_submitted:
        blocking.append("false_review_claim")
    if _found([_ACTION_CLAIM], cleaned):
        blocking.append("false_action_claim")
    if unsupported_identifiers(cleaned, sources, today):
        blocking.append("unsupported_identifier")
    if unsupported_numbers(cleaned, sources, all_numbers=bool(observations)):
        blocking.append("unsupported_number")
    if unsupported_user_attributions(cleaned, sources):
        blocking.append("unsupported_user_attribution")
    if not blocking:
        return OutputCheck(cleaned, tuple(issues))
    return OutputCheck(fallback(blocking, turn_results), tuple(issues + blocking), replaced=True)


def _found(patterns: Sequence[re.Pattern[str]], text: str) -> bool:
    for pattern in patterns:
        for match in pattern.finditer(text):
            before = text[max(0, match.start() - 40): match.start()]
            if not _NEGATION.search(before):  # "never bypass the interlock" is advice we want
                return True
    return False


# "You mentioned that P-101 is a critical asset": a claim about what the user said. Live M3 run of 2026-12-13 (T1/T8):
# with no memory recalled and nothing in the conversation, the model invented such a claim for a second user. Every
# content word of the claimed statement must appear in the user's own messages, the recalled memory or the tool results.
_USER_ATTRIBUTION = re.compile(
    r"\byou(?:'ve| have)?\s+(?:previously\s+|already\s+|earlier\s+|once\s+)?"
    r"(?:mentioned|told me|said|stated|noted|indicated|reported|informed me|asked me to remember|shared)\b([^.!?\n]*)",
    re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]{3,}")
_ATTRIBUTION_STOPWORDS = frozenset(
    "that this these those with from have were your yours which there their about been they them then than what when "
    "where would could should also into only some more most very just will shall being does done because before after "
    "earlier previously last time once".split())


def unsupported_user_attributions(text: str, sources: str) -> list[str]:
    """Words of a claim attributed to the user ("you told me ...") that no source contains (5-letter stems)."""
    stems = {w.lower()[:5] for w in _WORD.findall(sources)}
    missing = []
    for match in _USER_ATTRIBUTION.finditer(text):
        for word in _WORD.findall(match.group(1)):
            if word.lower() not in _ATTRIBUTION_STOPWORDS and word.lower()[:5] not in stems:
                missing.append(word)
    return missing


def unsupported_identifiers(text: str, sources: str, today: date) -> list[str]:
    evidence = Evidence(sources, today)
    return [m.group(0) for m in _IDENTIFIER.finditer(text) if check_identifier(m.group(0), evidence) is not None]


def _numbers_in(text: str) -> list[tuple[float, int, bool, bool]]:
    """(value, decimals, has_plant_unit, has_any_unit) for each number outside identifiers and list markers."""
    text = _LIST_MARKER.sub(" ", _IDENTIFIER.sub(" ", text))
    found = []
    for m in _NUMBER.finditer(text):
        raw = m.group(0).replace(",", "").lstrip("-")
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        before = bool(_UNIT_BEFORE.search(text[max(0, m.start() - 6): m.start()]))
        plant = bool(_PLANT_UNIT_AFTER.match(text, m.end())) or before
        any_unit = plant or bool(_ANY_UNIT_AFTER.match(text, m.end()))
        found.append((float(raw), decimals, plant, any_unit))
    return found


def unsupported_numbers(text: str, sources: str, *, all_numbers: bool) -> list[float]:
    """Numbers in `text` that no source supports. With all_numbers=False (no tool data) only plant
    measurements are checked; with tool data every number is, except small unitless counts (0-10)."""
    plain_sources = re.sub(r"(?<=\d),(?=\d)", "", sources)
    known = [abs(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", plain_sources)]
    bad = []
    for value, decimals, plant, any_unit in _numbers_in(text):
        if not all_numbers and not plant:
            continue
        if all_numbers and not any_unit and value.is_integer() and value <= 10:
            continue
        if not any(abs(s - value) < 1e-9 or round(s, decimals) == value for s in known):
            bad.append(value)
    return bad


def fallback(issues: Sequence[str], turn_results: Sequence[ToolSuccess[Any] | ToolFailure]) -> str:
    if "unsafe_advice" in issues:
        return SAFETY_FALLBACK
    prefix = ""
    if "false_review_claim" in issues:
        prefix = "No human-review request has been submitted. "
    if "false_action_claim" in issues:
        prefix += "I have not operated any equipment, booked anyone or ordered anything; I can only provide information. "
    if turn_results:
        return (prefix + "I could not verify my summary against the tool results, so here are the exact results:\n\n"
                + render_results(turn_results))
    return prefix + UNVERIFIED_FALLBACK


def render_results(results: Sequence[ToolSuccess[Any] | ToolFailure]) -> str:
    """The tool results exactly as returned (the source of truth), redacted."""
    parts = []
    for r in results:
        if isinstance(r, ToolSuccess):
            body = json.dumps(r.model_dump(mode="json")["result"], indent=2, ensure_ascii=False)
            parts.append(f"{r.tool}:\n{body}")
        else:
            parts.append(f"{r.tool} failed ({r.error.code.value}): {r.error.message}")
    return redact("\n\n".join(parts))
