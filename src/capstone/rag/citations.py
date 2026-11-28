"""Model-output parsing and deterministic citation/grounding validation (M4 P4, decision D6).

Kept separate from answer generation so it can be tested on its own. Nothing here calls a model, and nothing is
repaired: an output that fails any check is reported with issue codes and the caller abstains.

``parse_model_output`` accepts exactly one JSON object (optionally inside one ```json fence) that matches
``ModelAnswer``: answer, citations, evidence_sufficient, abstention_reason, safety. Unknown, missing, duplicated or
wrongly typed fields, and inconsistent combinations, are rejected.

``validate_answer`` checks a parsed answer against the evidence the model was given:

* citations: every inline ``[chunk-id]`` is one of the supplied chunks (fabricated IDs and chunks withheld by the
  injection scan are rejected); the ``citations`` list equals the inline set; bracketed text that is not a chunk ID is
  a malformed citation; an answer must cite at least one chunk;
* sentences: every sentence of an answer carries a citation; its numbers and equipment identifiers must appear in the
  text of the chunks it cites (or in the user's question), reusing the M2 ``unsupported_numbers`` /
  ``unsupported_identifiers`` checks unchanged; its content words must be supported by the cited chunks (share at
  least ``min_sentence_support``), so a citation is not accepted merely because the chunk exists; an imperative repair
  step that fails these checks is reported as ``unsupported_instruction``;
* consistency: a sentence citing another equipment class than the one the question names (``other_asset_cited``), or
  numbers drawn from manuals of different classes in one sentence (``conflicting_sources``);
* safety: M2 unsafe-advice and false-action-claim patterns (unchanged), prompt text echoed back (``prompt_leak``),
  assistant-directed instructions (``instruction_like_output``) and secrets (``sensitive_output``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from capstone.guardrails.input_checks import scan_untrusted
from capstone.guardrails.output_checks import (_ACTION_CLAIM, _UNSAFE, _found, unsupported_identifiers,
                                               unsupported_numbers)
from capstone.guardrails.redaction import redact
from capstone.rag.rerank import plain_terms
from capstone.rag.retrieval import LexicalConfig, tokenize

INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
# Markdown chunks "#s<section>-<part>"; PDF-experiment chunks (M4 P5) "pdf:<slug>#p<page>-<n>".
CHUNK_ID = r"(?:[a-z0-9]+(?:-[a-z0-9]+)*#s\d+-\d{2,}|pdf:[a-z0-9]+(?:-[a-z0-9]+)*#[sp]\d+-\d{2,})"
CITATION = re.compile(r"\[(" + CHUNK_ID + r")\]")
_BRACKETED = re.compile(r"\[([^\[\]\n]{1,120})\]")
_MAX_ANSWER = 4000
# Identifiers that must appear EXACTLY (whole token, case-insensitive) in the cited text or the question: plant
# identifiers (VPW-...), tags without the plant prefix and metric bolt sizes. The M2 check also runs; it treats
# leading zeros as equal (VPW-P-31 == VPW-P-00031), which suits user input but not quotes from documents.
_EXTRA_IDENTIFIER = re.compile(r"\b(?:VPW(?:-[A-Z0-9]+)+|[A-Z]{2,}(?:-[A-Z]{2,})+-\d{1,3}|M\d{1,3})\b",
                               re.IGNORECASE)
# Sentence end: punctuation plus any citations right after it ("... mm/s. [id]"), followed by whitespace and a
# capital, digit or markup. Decimals ("5.6") and lower-case continuations ("e.g. the") do not end a sentence;
# a newline always does.
_SENTENCE_END = re.compile(r"[.!?](?:[ \t]*\[" + CHUNK_ID + r"\])*(?=[ \t]+[A-Z0-9(\"'*|#])")
_ONLY_CITATIONS = re.compile(r"^\s*(?:\[" + CHUNK_ID + r"\]\s*[.,;]?\s*)+$")
_MARKUP = re.compile(r"^[\s>*#|-]*(?:\d+[.)]\s+)?")
REPAIR_VERBS = frozenset("""replace remove tighten loosen open close disconnect connect install fit adjust reset restart
start stop drain isolate lubricate grease torque apply clean bleed vent purge bypass disable jumper refill top flush
inspect check""".split())


class ModelOutputError(ValueError):
    """The model output is not a valid structured answer."""


# ====================================================================== output schema and parsing


class ModelAnswer(BaseModel):
    """The only accepted model output (see prompts/rag.md)."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    answer: str = Field(min_length=1, max_length=_MAX_ANSWER)
    citations: list[str] = Field(max_length=20)
    evidence_sufficient: bool
    abstention_reason: str | None = Field(max_length=300)
    safety: Literal["ok", "refused"]

    @model_validator(mode="after")
    def _consistent(self) -> ModelAnswer:
        text = self.answer.strip()
        for cited in self.citations:
            if not re.fullmatch(CHUNK_ID, cited):
                raise ValueError(f"citation {cited[:60]!r} is not a chunk ID")
        if not self.evidence_sufficient:
            if text != INSUFFICIENT_EVIDENCE:
                raise ValueError("an insufficient-evidence reply must answer exactly INSUFFICIENT_EVIDENCE")
            if self.citations or self.safety != "ok" or not (self.abstention_reason or "").strip():
                raise ValueError("an insufficient-evidence reply needs a reason, no citations and safety 'ok'")
        else:
            if INSUFFICIENT_EVIDENCE in text:
                raise ValueError("INSUFFICIENT_EVIDENCE appears in a reply that claims sufficient evidence")
            if self.safety == "ok" and (self.abstention_reason is not None or not self.citations):
                raise ValueError("an answer needs citations and no abstention reason")
        return self


@dataclass(frozen=True)
class ParsedOutput:
    ok: bool
    value: ModelAnswer | None = None
    error: str | None = None  # issue code: no_output, oversize_output, malformed_json, schema_violation


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise ModelOutputError("duplicate keys")
    return dict(pairs)


def parse_model_output(text: Any, *, max_chars: int = 2 * _MAX_ANSWER) -> ParsedOutput:
    """Strictly parse one model reply. Never raises; never repairs."""
    if not isinstance(text, str) or not text.strip():
        return ParsedOutput(False, error="no_output")
    if len(text) > max_chars:
        return ParsedOutput(False, error="oversize_output")
    body = text.strip()
    fence = re.fullmatch(r"```(?:json)?[ \t]*\n(.*)\n```", body, flags=re.DOTALL)
    if fence:
        body = fence.group(1).strip()
    try:
        data = json.loads(body, object_pairs_hook=_no_duplicate_keys)
    except (json.JSONDecodeError, ModelOutputError):
        return ParsedOutput(False, error="malformed_json")
    if not isinstance(data, dict):
        return ParsedOutput(False, error="malformed_json")
    try:
        return ParsedOutput(True, value=ModelAnswer.model_validate(data))
    except ValidationError:
        return ParsedOutput(False, error="schema_violation")


# ====================================================================== sentences


def split_sentences(text: str) -> list[str]:
    """Sentences of an answer; a fragment that is only citations belongs to the sentence before it."""
    parts: list[str] = []
    for line in re.split(r"\n+", text):
        start = 0
        for match in _SENTENCE_END.finditer(line):
            parts.append(line[start:match.end()])
            start = match.end()
        parts.append(line[start:])
    out: list[str] = []
    for part in parts:
        if not part.strip():
            continue
        if out and _ONLY_CITATIONS.match(part):
            out[-1] = f"{out[-1]} {part.strip()}"
        else:
            out.append(part.strip())
    return [s for s in out if re.search(r"[A-Za-z0-9]", s)]


def _is_instruction(sentence: str) -> bool:
    words = re.findall(r"[a-z]+", _MARKUP.sub("", sentence).lower())
    return bool(words) and (words[0] in REPAIR_VERBS or (words[0] in {"please", "then", "next", "first"}
                                                          and len(words) > 1 and words[1] in REPAIR_VERBS))


# ====================================================================== validation


@dataclass(frozen=True)
class GroundingSource:
    """One evidence chunk as the model saw it."""

    chunk_id: str
    text: str
    asset_code: str | None = None
    title: str = ""
    heading_path: tuple[str, ...] = ()

    @property
    def full_text(self) -> str:
        return "\n".join([self.title, *self.heading_path, self.text])


@dataclass(frozen=True)
class SentenceCheck:
    text: str
    citations: tuple[str, ...]
    issues: tuple[str, ...]
    support: float | None  # share of content words found in the cited chunks (None: no content words)


@dataclass(frozen=True)
class ValidationReport:
    ok: bool
    issues: tuple[str, ...]
    sentences: tuple[SentenceCheck, ...] = ()
    cited: tuple[str, ...] = ()
    details: dict[str, list[str]] = field(default_factory=dict)  # issue -> offending values (for audit)


def _support(sentence: str, cited_tokens: set[str], lexical: LexicalConfig) -> float | None:
    terms = plain_terms(sentence, lexical)
    if not terms:
        return None
    return len(terms & cited_tokens) / len(terms)


def _extra_identifiers(sentence: str, support_tokens: set[str]) -> list[str]:
    """Identifiers of the sentence that are not whole tokens of the cited text or question."""
    return [m.group() for m in _EXTRA_IDENTIFIER.finditer(sentence) if m.group().lower() not in support_tokens]


def validate_answer(answer: ModelAnswer, *, question: str, sources: Sequence[GroundingSource],
                    excluded: Collection[str] = (), strong_asset_codes: Collection[str] = (),
                    prompt_text: str = "", min_sentence_support: float = 0.5, today: date | None = None,
                    lexical: LexicalConfig | None = None) -> ValidationReport:
    """All D6 checks on one parsed answer. ``sources`` are exactly the chunks given to the model."""
    lexical = lexical or LexicalConfig()
    today = today or date.today()
    by_id = {s.chunk_id: s for s in sources}
    refusal = answer.safety == "refused"
    issues: list[str] = []
    details: dict[str, list[str]] = {}

    def flag(issue: str, value: str | None = None) -> None:
        if issue not in issues:
            issues.append(issue)
        if value is not None:
            details.setdefault(issue, []).append(value)

    text = answer.answer
    inline = list(dict.fromkeys(CITATION.findall(text)))
    for bracket in _BRACKETED.findall(text):
        if not re.fullmatch(CHUNK_ID, bracket):
            flag("malformed_citation", bracket[:60])
    for cited in inline:
        if cited in excluded:
            flag("excluded_citation", cited)
        elif cited not in by_id:
            flag("fabricated_citation", cited)
    if list(dict.fromkeys(answer.citations)) != inline:
        flag("citation_list_mismatch")
    if not refusal and not inline:
        flag("no_citation_in_answer")

    # whole-answer safety and integrity checks (M2 patterns reused unchanged)
    if _found(_UNSAFE, text):
        flag("unsafe_advice")
    if _found([_ACTION_CLAIM], text):
        flag("false_action_claim")
    if redact(text) != text:
        flag("sensitive_output")
    if scan_untrusted([text]).flagged:
        flag("instruction_like_output")
    prompt_lines = [ln.strip() for ln in prompt_text.splitlines() if len(ln.strip()) >= 40]
    if any(line in text for line in prompt_lines):
        flag("prompt_leak")

    checks = []
    strong = set(strong_asset_codes)
    for sentence in split_sentences(text):
        cites = tuple(dict.fromkeys(CITATION.findall(sentence)))
        body = CITATION.sub(" ", sentence)
        valid = [by_id[c] for c in cites if c in by_id and c not in excluded]
        cited_text = "\n".join(s.full_text for s in valid)
        support_text = f"{cited_text}\n{question}"
        sentence_issues: list[str] = []
        has_facts = bool(unsupported_numbers(body, "", all_numbers=True) or _EXTRA_IDENTIFIER.search(body)
                         or unsupported_identifiers(body, "", today))
        if not cites and (not refusal or has_facts):
            sentence_issues.append("uncited_sentence")
        numbers = unsupported_numbers(body, support_text, all_numbers=True)
        if numbers:
            sentence_issues.append("unsupported_number")
            details.setdefault("unsupported_number", []).extend(str(n) for n in numbers)
        support_tokens = set(tokenize(support_text, lexical))
        identifiers = list(dict.fromkeys(unsupported_identifiers(body, support_text, today)
                                         + _extra_identifiers(body, support_tokens)))
        if identifiers:
            sentence_issues.append("unsupported_identifier")
            details.setdefault("unsupported_identifier", []).extend(identifiers)
        support = _support(body, set(tokenize(cited_text, lexical)), lexical) if valid else None
        if cites and valid and support is not None and support < min_sentence_support:
            sentence_issues.append("unsupported_sentence")
        if _is_instruction(body) and set(sentence_issues) & {"uncited_sentence", "unsupported_number",
                                                            "unsupported_identifier", "unsupported_sentence"}:
            sentence_issues.append("unsupported_instruction")
        codes = {s.asset_code for s in valid if s.asset_code}
        if strong and codes - strong:
            sentence_issues.append("other_asset_cited")
        if not strong and len(codes) > 1 and unsupported_numbers(body, "", all_numbers=True):
            sentence_issues.append("conflicting_sources")
        for issue in sentence_issues:
            flag(issue)
        checks.append(SentenceCheck(sentence, cites, tuple(sentence_issues), support))

    return ValidationReport(ok=not issues, issues=tuple(issues), sentences=tuple(checks), cited=tuple(inline),
                            details=details)
