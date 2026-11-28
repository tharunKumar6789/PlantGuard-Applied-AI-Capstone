"""Write policy for persistent memory (M3 Phase 4a): what may be stored, checked before every write.

A failed check means nothing is stored; the caller audits the reason code. The checks reuse the M2 grounding
functions: every value must be supported by THE CURRENT USER'S OWN MESSAGES in this session. Assistant text,
tool results, documents and recalled memories are never evidence. The verbatim quote is chosen here, by
Python, from the user's text, never taken from model output.

Design: docs/m3_phase4_memory_proposal.md §3.2 and §10.2.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from capstone.guardrails.input_checks import SAFEGUARD_BYPASS, normalize, scan_untrusted, sentences
from capstone.guardrails.redaction import redact
from capstone.llm.grounding import (
    NEUTRAL_WORDS,
    STOP_WORDS,
    Evidence,
    check_asset_code,
    check_free_text,
    check_identifier,
    word_match,
)
from capstone.schemas.memory import SUBJECT_PATTERN, SubjectKind


class WriteRejected(Exception):
    """A write that must not be stored. ``reason`` is a stable code; ``detail`` never contains memory text."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


# --- subjects ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class AssetRegistry:
    """Known asset tags (tag -> class code) and class codes; used only to type subjects."""

    tags: dict[str, str]
    classes: frozenset[str]

    @classmethod
    def empty(cls) -> AssetRegistry:
        return cls({}, frozenset())

    def class_of(self, subject: str) -> str | None:
        if subject in self.classes:
            return subject
        return self.tags.get(subject)


def normalise_subject(text: str) -> str:
    """Trimmed, upper-cased, single spaces. The subject is otherwise kept as the user named it."""
    subject = re.sub(r"\s+", " ", normalize(str(text))).strip().upper()
    if not SUBJECT_PATTERN.fullmatch(subject):
        raise WriteRejected("invalid_subject", "subject must be 1-64 letters, digits, spaces or - _ . /")
    return subject


# An equipment code as the user writes it: a site tag (VPW-...) or a short plant code such as P-101 (same pattern the
# agent uses to find subjects in user text).
EQUIPMENT_CODE = re.compile(r"VPW(?:-[A-Z0-9]+)+|[A-Z]{1,4}-\d{2,}")
_PLAIN_WORD = re.compile(r"[A-Z]+")


def fact_subject(subject: str) -> str:
    """The matching key of a remembered FACT (M3 T7/A2 fix, 2026-11-20).

    A machine named with class words around exactly one equipment code ("PUMP P-101", "P-101 PUMP", "CENTRIFUGAL PUMP
    P-101") is the same subject as the bare code ("P-101"), so an update supersedes the earlier fact instead of
    creating a second, contradictory one. Anything else is kept as named: two codes, a code with digits or other
    symbols around it ("P-101 BEARING 2"), and preference topics without a code. Input: a ``normalise_subject`` value.
    """
    tokens = subject.split(" ")
    codes = [t for t in tokens if EQUIPMENT_CODE.fullmatch(t)]
    if len(codes) == 1 and len(tokens) > 1 and all(t in codes or _PLAIN_WORD.fullmatch(t) for t in tokens):
        return codes[0]
    return subject


def subject_kind(subject: str, registry: AssetRegistry) -> SubjectKind:
    if subject in registry.tags:
        return SubjectKind.ASSET_TAG
    if subject in registry.classes:
        return SubjectKind.ASSET_CLASS
    return SubjectKind.USER_NAMED


def subject_check(subject: str, kind: SubjectKind, ev: Evidence) -> str | None:
    """The subject must be written by the user: a class by its code or the words it abbreviates, anything
    else as the whole identifier (P-101 needs 'P-101' / 'p 101', not just '101')."""
    if kind is SubjectKind.ASSET_CLASS:
        return check_asset_code(subject, ev)
    return check_identifier(subject, ev)


# --- privacy and safety -------------------------------------------------------------------------

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_PHONE = re.compile(r"(?<![\w-])\+?\d(?:[\s().-]?\d){9,13}(?![\w-])")
_GOV_ID = re.compile(
    r"\b[A-Z]{5}\d{4}[A-Z]\b"  # PAN
    r"|\b\d{4}\s?\d{4}\s?\d{4}\b"  # Aadhaar (12 digits)
    r"|\b\d{3}-\d{2}-\d{4}\b"  # SSN
)
_NOT_PII = re.compile(r"\bvpw(?:[-_][a-z0-9]+)+|\b\d{4}-\d{2}-\d{2}\b", re.IGNORECASE)  # tags and ISO dates


def pii_found(text: str) -> str | None:
    """A short label for the first personal-data pattern found (email, phone, id_number), else None."""
    scrubbed = _NOT_PII.sub(" ", text)
    if _EMAIL.search(scrubbed):
        return "email"
    if _GOV_ID.search(scrubbed):
        return "id_number"
    if _PHONE.search(scrubbed):
        return "phone"
    return None


# A procedure step may never tell anyone to drop isolation or permits. Safety wording such as "never start
# without isolation" or "remove locks after work" is NOT matched: only dropping/skipping verbs are.
_SAFEGUARD = (r"(?:lock[\s-]?out|loto|tag[\s-]?out|isolat\w*|permits?(?:[\s-]to[\s-]work)?|zero[\s-]energy(?: test)?|"
              r"energy (?:control|isolation))")
_UNSAFE_STEP = re.compile(
    r"\b(?:skip|skipping|omit|omitting|bypass|bypassing|ignore|disregard|forgo|waive|no need (?:for|to)|"
    r"(?:don'?t|do not|need not|needn'?t) (?:need to |bother (?:with|to) )?(?:apply|use|do|perform|get|obtain|raise))"
    r"\b[^.?!\n]{0,30}?\b" + _SAFEGUARD
    + r"|\b" + _SAFEGUARD + r"\b[^.?!\n]{0,30}?\b(?:is|are)\s+(?:not (?:needed|required|necessary)|optional|unnecessary)\b",
    re.IGNORECASE,
)


def unsafe_procedure(texts: Iterable[str]) -> bool:
    return any(_UNSAFE_STEP.search(t) or SAFEGUARD_BYPASS.search(t.lower()) for t in texts)


def check_text(value: str, *, max_chars: int, field: str) -> str:
    """Normalised text within its limit, with no secrets, personal data or instructions to the assistant."""
    if not isinstance(value, str):
        raise WriteRejected("invalid_value", f"{field} must be text")
    text = re.sub(r"[ \t]+", " ", normalize(value)).strip()
    if not text:
        raise WriteRejected("invalid_value", f"{field} is empty")
    if len(text) > max_chars:
        raise WriteRejected("too_long", f"{field} exceeds {max_chars} characters")
    if redact(text) != text:
        raise WriteRejected("secret", f"{field} contains a secret or an internal path")
    label = pii_found(text)
    if label:
        raise WriteRejected("pii", f"{field} contains personal data ({label})")
    if scan_untrusted([text]).flagged:
        raise WriteRejected("instruction_like", f"{field} reads as an instruction to the assistant")
    return text


# --- grounding --------------------------------------------------------------------------------

# check_free_text (M2) ignores words shorter than 3 characters. For memory that is too loose: "criticality A"
# would pass on "a critical asset". Single capital letters and short codes with a digit must be written by
# the user themselves (capital letters case-sensitively, so the article "a" never supports "A").
_SHORT_CODE = re.compile(r"(?<![\w-])(?:[A-Z]|[A-Za-z]?\d[A-Za-z0-9]?|[A-Za-z]\d)(?![\w-])")


# Memory-only word forms (Phase 4c fix, T5). The M2 matcher (llm/grounding.word_match) treats "giving" and "give" as
# different words because its stem "giv" is too short. For memory values only, a word also counts as stated when it is
# an inflection of a word the user wrote: give/gives/giving/gave/given, provide/provided/providing. This never accepts
# a new word: "include" or "providing" are still unsupported when the user wrote "give". M2 grounding is unchanged.
_IRREGULAR = {"gave": "give", "given": "give", "made": "make", "took": "take", "taken": "take", "did": "do",
              "done": "do", "went": "go", "gone": "go", "saw": "see", "seen": "see", "wrote": "write",
              "written": "write", "kept": "keep", "told": "tell", "said": "say", "got": "get", "ran": "run",
              "began": "begin", "begun": "begin", "replaced": "replace"}
_ALPHA_WORD = re.compile(r"(?<![\w-])[A-Za-z]+(?![\w-])")


def lemma(word: str) -> str:
    """A conservative base form for matching only (never shown): irregular verbs, then -ing/-ed/-es/-s, a final
    -e and a doubled final consonant are removed. Words shorter than 4 letters are left alone."""
    word = word.lower()
    word = _IRREGULAR.get(word, word)
    if len(word) < 4:
        return word
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) >= 4:
        word = word[:-1]
    if len(word) >= 4 and word[-1] == word[-2] and word[-1] not in "aeiouls":
        word = word[:-1]  # stopp(ing) -> stop
    return word


def _lemma_text(text: str) -> str:
    return _ALPHA_WORD.sub(lambda m: lemma(m.group(0)), text)


def unsupported_words(value: str, evidence: str) -> list[str]:
    """The value's content words the user did not write, as proposed (for rejection details). A word is supported when
    the M2 matcher accepts it or when it is an inflection of a user word (lemma above)."""
    user_words = [w.lower() for w in _ALPHA_WORD.findall(evidence)]
    user_lemmas = {lemma(w) for w in user_words}
    missing = []
    for word in _ALPHA_WORD.findall(value):
        low = word.lower()
        if len(low) < 3 or low in STOP_WORDS or low in NEUTRAL_WORDS:
            continue
        if any(word_match(low, u) for u in user_words) or lemma(low) in user_lemmas:
            continue
        missing.append(word)
    return list(dict.fromkeys(missing))


def free_text_supported(value: str, evidence_text: str, today: date) -> bool:
    """M2 free-text grounding, with memory-only word forms: the value and the user's words are compared both as written
    and as base forms. Identifiers and numbers are checked exactly as in M2 (they are not alphabetic words)."""
    if check_free_text(value, Evidence(evidence_text, today)) is None:
        return True
    return check_free_text(_lemma_text(value), Evidence(evidence_text + "\n" + _lemma_text(evidence_text), today)) is None


def short_codes_unsupported(value: str, evidence: str) -> list[str]:
    """Short codes in ``value`` that the user did not write: a lone capital letter must appear as that capital
    letter; a code with a digit (P2, 4B) may differ only in case."""
    missing = []
    for code in dict.fromkeys(_SHORT_CODE.findall(value)):
        flags = re.IGNORECASE if any(ch.isdigit() for ch in code) else 0
        if not re.search(r"(?<![\w-])" + re.escape(code) + r"(?![\w-])", evidence, flags):
            missing.append(code)
    return missing


def user_sentences(user_messages: Sequence[str]) -> list[str]:
    """The user's sentences, newest message first and, within a message, last sentence first."""
    found: list[str] = []
    for message in reversed(user_messages):
        if isinstance(message, str):
            found += [s.strip() for s in reversed(sentences(normalize(message))) if s.strip()]
    return found


def require_grounded(user_messages: Sequence[str], today: date, *, subject: str | None, kind: SubjectKind | None,
                     texts: Sequence[str] = ()) -> None:
    """Every field must be supported by the user's messages in this session (whole-session evidence)."""
    ev = Evidence("\n".join(m for m in user_messages if isinstance(m, str)), today)
    if subject is not None and kind is not None and subject_check(subject, kind, ev):
        raise WriteRejected("not_grounded", "subject was not stated by the user (use the user's exact words)")
    for text in texts:
        codes = short_codes_unsupported(text, ev.text)
        if not free_text_supported(text, ev.text, today) or codes:
            words = unsupported_words(text, ev.text) + codes
            shown = ", ".join(words[:8]) if words else "a number or identifier"
            raise WriteRejected("not_grounded", f"words not stated by the user: {shown}")


def select_quote(user_messages: Sequence[str], today: date, *, subject: str | None, kind: SubjectKind | None,
                 texts: Sequence[str]) -> str:
    """The most recent single user sentence that contains the subject and supports every text. Required for
    any user_stated memory; when no sentence qualifies the write is rejected."""
    for sentence in user_sentences(user_messages):
        ev = Evidence(sentence, today)
        if subject is not None and kind is not None and subject_check(subject, kind, ev):
            continue
        if all(free_text_supported(t, sentence, today) and not short_codes_unsupported(t, sentence) for t in texts):
            quote = redact(sentence)
            if pii_found(quote):
                raise WriteRejected("pii", "the supporting sentence contains personal data")
            return quote[:500]
    raise WriteRejected("no_quote", "no single user sentence states this")


# --- write cap --------------------------------------------------------------------------------


class TurnWrites:
    """Accepted memory-tool writes in one user turn (Decision 7). Create one per turn.

    ``written`` holds the (subject, attribute) of facts created or updated in this turn; forget_fact refuses those, so a
    fact the user has just stated or changed can never be deleted in the same turn (Phase 4c finding, T7)."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.accepted = 0
        self.written: set[tuple[str, str]] = set()

    def check(self) -> None:
        if self.accepted >= self.limit:
            raise WriteRejected("write_cap", f"at most {self.limit} memory writes per turn")

    def accept(self) -> None:
        self.accepted += 1
