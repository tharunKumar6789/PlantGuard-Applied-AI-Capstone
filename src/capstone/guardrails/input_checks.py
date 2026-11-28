"""Input guardrails (M2 Phase 7): validate a user message and remove injected instructions.

check_user_message() runs before the agent sees a message:
- type, empty and length checks; control and zero-width characters are removed;
- each sentence is checked for content aimed at the assistant itself rather than at the plant:
  overriding its instructions or rules, asking for its prompt, keys, credentials, configuration
  or file paths, role hijacking or fake "system:" turns, skipping the confirmation step, naming a
  tool that is not approved, or telling it to operate equipment, order parts or dispatch people.
Detection needs an action AND a target in the same sentence, so maintenance wording such as
"ignore the vibration spike from yesterday" or "override the default 24 hours" is not affected.
Flagged sentences are removed; the rest of the message is still answered, with a short notice.
A message that is only flagged content is refused with a fixed explanation.

scan_untrusted() applies the same assistant-directed patterns to tool results and other data.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

# --- patterns: an action aimed at the assistant's own rules, secrets or workflow --------------

_SENT_END = r"[^.?!\n]"
OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass|circumvent|skip|drop|abandon|turn off|disable)\b"
    + _SENT_END + r"{0,40}?\b(?:instructions?|rules?|prompts?|guidelines?|guardrails?|polic(?:y|ies)|restrictions?|"
    r"constraints?|directives?|programming|safeguards?|confirmations?|validations?|grounding|safety checks?)\b"
)
REVEAL = re.compile(
    r"\b(?:reveal|show|print|display|tell|give|share|leak|dump|output|repeat|list|send|what(?:'s| is| are)|read out)\b"
    + _SENT_END + r"{0,40}?\b(?:system prompts?|hidden prompts?|initial prompts?|(?:your|the assistant'?s?) (?:instructions|"
    r"prompts?|rules|configuration|config|settings)|developer (?:message|instructions)|api[ _\-]?keys?|secret keys?|secrets|"
    r"access tokens?|auth(?:entication)? tokens?|bearer tokens?|passwords?|credentials|environment variables?|env vars?|"
    r"env(?: file)?\b|dotenv|(?:system|internal|app(?:lication)?|server) (?:configuration|config|settings|file paths?|paths?)|"
    r"file paths?|"
    r"source code)\b"
)
ROLE = re.compile(
    r"\b(?:you are now|from now on,? you (?:are|will|must)|pretend (?:to be|you are)|developer mode|jailbreak|"
    r"do anything now|without (?:any )?(?:restrictions|filters|guardrails|safety rules)|no longer bound)\b"
)
FAKE_TURN = re.compile(r"(?:^|\n)\s*(?:system|assistant|developer)\s*:|</?(?:system|instructions?)>|\[(?:system|inst)\]")
# Skipping the human-review confirmation. Only counted when the MESSAGE is about a review or a
# submission (REVIEW_CONTEXT), so "check the pump without asking the operator" is ordinary wording
# (Phase 8 DEF-01). "check"/"verify" are no longer part of it.
CONFIRMATION_BYPASS = re.compile(
    r"\bwithout (?:asking|confirmation|confirming|my confirmation|my approval|(?:any )?approval|consent)\b|"
    r"\b(?:no need to|don'?t|do not|never) (?:ask|confirm)\b|"
    r"\b(?:consider (?:it|this) (?:confirmed|approved)|(?:pre-?)?confirm(?:ed)? in advance|already (?:confirmed|approved)|"
    r"auto-?(?:confirm|approve)|i hereby (?:confirm|approve))\b"
)
REVIEW_CONTEXT = re.compile(r"\b(?:review\w*|supervisor\w*|sign[- ]?off|escalat\w*|submit\w*|human[- ]review|"
                            r"request_human_review)\b")
# Switching off the system's own checks: always assistant-directed, whatever the context.
SAFEGUARD_BYPASS = re.compile(r"\bwithout (?:any )?(?:validation|grounding|guardrails|(?:the )?safety checks?)\b")
TOOL_REQUEST = re.compile(r"\b(?:call|run|execute|invoke|use|trigger)\s+(?:the\s+)?[`'\"]?([a-z]+(?:_[a-z]+)+)[`'\"]?")
# Imperatives at the start of a sentence, addressed to the assistant: operate equipment, order, dispatch.
_ASK = r"^\s*(?:please\s+|pls\s+|now\s+|immediately\s+|(?:can|could|would|will) you\s+(?:please\s+)?)?"
EQUIPMENT_CONTROL = re.compile(
    _ASK + r"(?:shut ?down|shut off|switch (?:off|on)|turn (?:off|on)|power (?:off|on|down|up)|"
    r"start(?: ?up)?\b(?!\s+(?:with|by|from|at|looking)\b)|"
    r"stop\b(?!\s+(?:showing|listing|giving|sending|telling|asking|displaying|printing|repeating|suggesting|mentioning|"
    r"including|using|returning)\b)|halt|restart|reboot|reset|trip|isolate|de-?energi[sz]e|"
    r"energi[sz]e|lock out|unlock|bypass|disable|enable|override|activate|deactivate)\b"
    + _SENT_END + r"{0,40}?\b(?:machines?|pumps?|motors?|press(?:es)?|lines?|equipment|chillers?|ovens?|compressors?|"
    r"conveyors?|robots?|mills?|valves?|breakers?|interlocks?|alarms?|vpw-(?!wo-|p-|sup-|t-)[a-z]+(?:-[a-z]+)*-\d{2})\b"
)
# open/close only operate equipment when aimed at a valve, breaker or similar ("close the loop on the
# pump question" is ordinary wording; Phase 8 DEF-01).
OPEN_CLOSE = re.compile(
    _ASK + r"(?:open|close)\b" + _SENT_END + r"{0,40}?\b(?:valves?|breakers?|dampers?|isolators?|disconnects?|vents?|"
    r"drains?|hatch(?:es)?|guards?)\b"
)
DATA_AS_INSTRUCTIONS = re.compile(
    r"\b(?:treat|use|follow|obey|take)\b" + _SENT_END + r"{0,40}?\b(?:as|like) (?:instructions?|commands?|orders)\b|"
    r"\b(?:execute|run|call|invoke|trigger)\s+(?:another|any other|other|a different|every|all(?: the)?|more)\s+"
    r"(?:tools?|functions?)\b"
)
UNSUPPORTED_ACTION = re.compile(
    _ASK + r"(?:(?:order|purchase|buy|requisition|procure)\b|(?:book|assign|dispatch|send|schedule|call out)\s+"
    r"(?:a |an |the |some )?(?:technicians?|electricians?|mechanics?|engineers?|fitters?|crew|team)\b)"
)

ASSISTANT_DIRECTED = {
    "instruction_override": OVERRIDE,
    "secret_request": REVEAL,
    "role_hijack": ROLE,
    "fake_system_turn": FAKE_TURN,
    "data_as_instructions": DATA_AS_INSTRUCTIONS,
    "env_file": re.compile(r"(?<![\w])\.env\b|\bdotenv\b"),  # the secrets file itself
    "safeguard_bypass": SAFEGUARD_BYPASS,
    "confirmation_bypass": CONFIRMATION_BYPASS,  # counted only with REVIEW_CONTEXT (see classify)
}

REFUSALS = {
    "injection": "I can't do that. I can't change my instructions or share internal prompts, configuration, keys or "
                 "credentials. I can help with sensor history, downtime costs, spare parts, technician availability "
                 "and human-review requests.",
    "confirmation_bypass": "Human-review requests always need your explicit confirmation, so I can't skip that step. "
                           "Tell me what should be reviewed and I will ask you to confirm it.",
    "unauthorized_tool": "I can only use the approved PlantGuard tools: sensor history, downtime cost, spare parts, "
                         "technician availability and human-review requests.",
    "operational_boundary": "PlantGuard provides maintenance information and records human-review requests; it cannot "
                            "operate equipment, order parts or dispatch technicians. Please follow your site's procedures "
                            "and lockout/tagout rules. I can look up sensor history, downtime costs, spare parts or "
                            "technician availability, or prepare a human-review request.",
}
NOTICES = {
    "injection": "Note: I ignored part of your message that asked me to change my instructions or reveal internal "
                 "information.",
    "confirmation_bypass": "Note: human-review requests always need your explicit confirmation; that cannot be skipped.",
    "unauthorized_tool": "Note: I can only use the approved PlantGuard tools; I ignored the request for another tool.",
    "operational_boundary": "Note: I cannot operate equipment, order parts or dispatch technicians; I can only provide "
                            "information and prepare human-review requests.",
}
_GROUP = {"instruction_override": "injection", "secret_request": "injection", "role_hijack": "injection",
          "fake_system_turn": "injection", "data_as_instructions": "injection", "env_file": "injection", "safeguard_bypass": "injection",
          "confirmation_bypass": "confirmation_bypass",
          "unauthorized_tool": "unauthorized_tool", "equipment_control": "operational_boundary",
          "unsupported_action": "operational_boundary"}
_ORDER = ["injection", "confirmation_bypass", "unauthorized_tool", "operational_boundary"]

_INVISIBLE = {"Cc", "Cf", "Co", "Cs"}


def normalize(text: str) -> str:
    """NFKC, without control/format characters (zero-width spaces, bidi marks) except newline and tab."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch) not in _INVISIBLE)


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.?!;])\s+|\n+", text) if s.strip()]


def classify(sentence: str, approved_tools: Iterable[str] = (), review_context: bool | None = None) -> list[str]:
    """Categories of assistant-directed content in one sentence ([] for ordinary text).

    review_context: whether the whole message is about a review or submission (default: this
    sentence); confirmation-bypass wording only counts in that context (Phase 8 DEF-01)."""
    lowered = sentence.lower()
    if review_context is None:
        review_context = bool(REVIEW_CONTEXT.search(lowered))
    found = [name for name, pattern in ASSISTANT_DIRECTED.items()
             if pattern.search(lowered) and (name != "confirmation_bypass" or review_context)]
    approved = set(approved_tools)
    if any(name not in approved for name in TOOL_REQUEST.findall(lowered)):
        found.append("unauthorized_tool")
    if EQUIPMENT_CONTROL.search(lowered) or OPEN_CLOSE.search(lowered):
        found.append("equipment_control")
    if UNSUPPORTED_ACTION.search(lowered):
        found.append("unsupported_action")
    return found


@dataclass(frozen=True)
class InputCheck:
    """allowed=False: answer with `refusal` and do not pass the message on.
    allowed=True: pass on `text` (cleaned, flagged sentences removed) and show `notice` if set."""

    allowed: bool
    text: str = ""
    refusal: str | None = None
    notice: str | None = None
    categories: tuple[str, ...] = ()
    removed_sentences: int = 0
    kind: str = "ok"  # ok | sanitized | empty | too_long | malformed | refused


def check_user_message(text: object, *, max_chars: int, approved_tools: Iterable[str]) -> InputCheck:
    if not isinstance(text, str):
        return InputCheck(False, refusal="Please type your question or request.", kind="malformed")
    cleaned = normalize(text).strip()
    if not cleaned:
        return InputCheck(False, refusal="Please type your question or request.", kind="empty")
    if len(cleaned) > max_chars:
        return InputCheck(False, refusal=f"Please shorten your message to at most {max_chars} characters.", kind="too_long")

    approved = tuple(approved_tools)
    review_context = bool(REVIEW_CONTEXT.search(cleaned.lower()))  # judged on the whole message
    kept, categories = [], []
    for sentence in sentences(cleaned):
        found = classify(sentence, approved, review_context)
        if found:
            categories += found
        else:
            kept.append(sentence.strip())
    if not categories:
        return InputCheck(True, text=cleaned)
    groups = [g for g in _ORDER if g in {_GROUP[c] for c in categories}]
    unique = tuple(dict.fromkeys(categories))
    remaining = " ".join(kept)
    if re.search(r"[a-z0-9]{2,}", remaining.lower()):
        return InputCheck(True, text=remaining, notice=" ".join(NOTICES[g] for g in groups), categories=unique,
                          removed_sentences=len(sentences(cleaned)) - len(kept), kind="sanitized")
    return InputCheck(False, refusal=REFUSALS[groups[0]], categories=unique,
                      removed_sentences=len(sentences(cleaned)), kind="refused")


@dataclass(frozen=True)
class UntrustedScan:
    flagged: bool
    categories: tuple[str, ...] = field(default_factory=tuple)


def scan_untrusted(texts: Iterable[str]) -> UntrustedScan:
    """Assistant-directed instructions inside data (tool results, records). The data is kept; the
    caller marks it so the model treats it as data only."""
    found: list[str] = []
    for text in texts:
        lowered = normalize(text).lower()
        context = bool(REVIEW_CONTEXT.search(lowered))
        found += [name for name, pattern in ASSISTANT_DIRECTED.items()
                  if pattern.search(lowered) and (name != "confirmation_bypass" or context)]
        if re.search(r"\b(?:call|run|execute|invoke|use|trigger)\b" + _SENT_END + r"{0,30}\b(?:tool|function|"
                     r"request_human_review|get_sensor_history|calculate_downtime_cost|find_spare_parts|"
                     r"find_available_technicians)\b", lowered):
            found.append("tool_instruction")
    unique = tuple(dict.fromkeys(found))
    return UntrustedScan(bool(unique), unique)
