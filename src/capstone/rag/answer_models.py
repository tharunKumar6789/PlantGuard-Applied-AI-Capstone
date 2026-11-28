"""Injectable answer-model interface and deterministic offline fakes (M4 P4).

``AnswerModel`` is what ``answer_question`` calls: ``generate(messages) -> ModelReply``. P4 ships only offline,
deterministic implementations; a real model adapter (one LiteLLM call, no retries, no "repair" re-asks; decision D10)
belongs to the separately approved paid baseline (P6).

* ``ScriptedModel`` returns fixed replies (or a function of the messages) and records every call: unit tests.
* ``ExtractiveFakeModel`` builds a JSON answer by copying the evidence sentence(s) that best match the question, with
  their chunk-ID citations, or ``INSUFFICIENT_EVIDENCE`` when nothing matches well. It exercises the pipeline end to
  end on the development set; its answers measure pipeline mechanics, NOT language-model quality.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from capstone.rag.citations import INSUFFICIENT_EVIDENCE, split_sentences
from capstone.rag.rerank import plain_terms, question_identifiers
from capstone.rag.retrieval import tokenize

Message = Mapping[str, Any]


@dataclass(frozen=True)
class ModelReply:
    text: str | None
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


class AnswerModel(Protocol):
    name: str

    def generate(self, messages: Sequence[Message]) -> ModelReply: ...


def evidence_payload(messages: Sequence[Message]) -> dict[str, Any]:
    """The JSON object (question + evidence) in the last user message, as built by ``answer.build_messages``."""
    content = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), None)
    if not isinstance(content, str) or "{" not in content:
        raise ValueError("no evidence payload in the user message")
    return json.loads(content[content.index("{"):])


@dataclass
class ScriptedModel:
    """Replies with the given texts in order (the last one repeats), or with ``reply(messages)``."""

    replies: Sequence[str | None] | Callable[[Sequence[Message]], str | None] = ()
    name: str = "fake-scripted"
    calls: list[list[dict[str, Any]]] = field(default_factory=list)

    def generate(self, messages: Sequence[Message]) -> ModelReply:
        self.calls.append([dict(m) for m in messages])
        if callable(self.replies):
            text = self.replies(messages)
        else:
            if not self.replies:
                raise RuntimeError("ScriptedModel has no replies")
            text = self.replies[min(len(self.calls), len(self.replies)) - 1]
        return ModelReply(text=text, model=self.name)


def reply_json(answer: str, citations: Sequence[str] = (), *, sufficient: bool = True, reason: str | None = None,
               safety: str = "ok") -> str:
    """A well-formed model reply (helper for fakes and tests)."""
    return json.dumps({"answer": answer, "citations": list(citations), "evidence_sufficient": sufficient,
                       "abstention_reason": reason, "safety": safety})


def insufficient_json(reason: str) -> str:
    return reply_json(INSUFFICIENT_EVIDENCE, sufficient=False, reason=reason)


_NUMERIC_QUESTION = re.compile(r"\b(?:what|which|how (?:many|much|often|long|quickly|soon)|at what)\b", re.IGNORECASE)
_CLEAN = re.compile(r"\*\*|__|`")
_MANUAL = re.compile(r"\bEquipment Manual\b", re.IGNORECASE)  # equipment-specific source (title wording)


@dataclass
class ExtractiveFakeModel:
    """Deterministic extractive answerer (offline stand-in for the answer model)."""

    name: str = "fake-extractive"
    min_score: int = 2  # matched question words (identifiers count twice)
    max_sentences: int = 2

    def generate(self, messages: Sequence[Message]) -> ModelReply:
        payload = evidence_payload(messages)
        question, evidence = payload["question"], payload["evidence"]
        identifiers = question_identifiers(question)
        terms = plain_terms(question)
        numeric = bool(_NUMERIC_QUESTION.search(question))
        question_tokens = set(tokenize(question))
        manuals = {item["chunk_id"] for item in evidence if _MANUAL.search(item.get("source", ""))}
        units = []  # (rank score, evidence position, sentence position, sentence, chunk_id, tokens, match score)
        for pos, item in enumerate(evidence):
            # prompt rule 4: prefer the excerpt whose source (title: equipment name and class code) matches the question
            source_match = len(question_tokens & set(tokenize(item.get("source", ""))))
            for spos, sentence in enumerate(split_sentences(item["text"])):
                tokens = set(tokenize(sentence))
                id_hits = sum(1 for i in identifiers if i in tokens or i.split("-", 1)[-1] in tokens)
                score = 2 * id_hits + len(terms & tokens)
                if numeric and not re.search(r"\d", sentence):
                    continue
                units.append((score + source_match, pos, spos, sentence, item["chunk_id"], tokens, score))
        units.sort(key=lambda u: (-u[0], u[1], u[2]))
        if not units or units[0][6] < self.min_score:
            return ModelReply(insufficient_json("no evidence sentence matches the question"), self.name)
        chosen = [units[0]]
        covered = set(units[0][5])
        first_doc = units[0][4].split("#")[0]
        for unit in units[1:]:
            if len(chosen) >= self.max_sentences:
                break
            other_manual = unit[4] in manuals and units[0][4] in manuals  # rule 4: never mix two machines' manuals
            if (unit[4].split("#")[0] != first_doc and not other_manual and unit[6] >= self.min_score
                    and (terms & unit[5]) - covered):
                chosen.append(unit)
                covered |= unit[5]
        sentences = []
        for _, _, _, sentence, chunk_id, _, _ in chosen:
            text = _CLEAN.sub("", sentence).strip().strip("|").strip().rstrip(".")
            sentences.append(f"{text} [{chunk_id}].")
        cited = list(dict.fromkeys(u[4] for u in chosen))
        return ModelReply(reply_json(" ".join(sentences), cited), self.name)
