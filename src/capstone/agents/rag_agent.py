"""PlantGuard M6 Manual RAG role: a cited answer from the plant documents, with the text of what it cites (design:
docs/m6_phase0_design.md §5; decisions M6-D1, D5).

The answer comes from the unchanged M4 pipeline. This role calls the public M5 ``recommend_node`` exactly once; that
node builds the question, calls M4 ``answer_question`` (retrieval, reranking, prompt, validation and citation checks,
all unmodified), and keeps the result as the workflow's recommendation record. Nothing is re-implemented here and the
M4 function is never called a second time for the same attempt.

What this role adds is the **cited evidence**: for every citation of the recommendation, the chunk is looked up by ID
in the ingested corpus (read with M4's public ``load_corpus_chunks``) and checked before its text is handed on:

- the chunk exists in the corpus;
- it belongs to the document the citation names;
- its machine class is one the system knows, or it is a general procedure;
- its text is present and within the contract's size limit.

A citation that fails any check is listed as **unresolved**. It is never dropped, replaced by another chunk or filled
with invented text, and the answer is not edited. The three outcomes stay distinct for the roles that follow:

    no recommendation (step skipped or failed) ...... evidence is None
    recommendation that cites nothing (abstained) ... an empty evidence pack
    a citation whose chunk cannot be verified ....... listed in unresolved_chunk_ids
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from capstone.agents.team_roles import expect
from capstone.schemas.corpus import CorpusChunk
from capstone.schemas.intake import AssetCode
from capstone.schemas.state import Citation, validate_state
from capstone.schemas.team import (
    MAX_EVIDENCE_TEXT_CHARS,
    EvidenceItem,
    EvidencePack,
    ManualRagRequest,
    ManualRagResult,
    TeamRole,
)
from capstone.workflows.nodes import WorkflowDeps, merge, recommend_node

_ASSET_CODES = frozenset(code.value for code in AssetCode)


class CorpusEvidence:
    """Read-only view of the ingested corpus by chunk ID."""

    def __init__(self, chunks: Iterable[CorpusChunk]) -> None:
        by_id: dict[str, CorpusChunk] = {}
        for chunk in chunks:
            if not isinstance(chunk, CorpusChunk):
                raise TypeError("corpus evidence is built from typed corpus chunks")
            if chunk.chunk_id in by_id:
                raise ValueError(f"chunk {chunk.chunk_id} appears twice in the corpus")
            by_id[chunk.chunk_id] = chunk
        self._by_id: Mapping[str, CorpusChunk] = by_id

    @classmethod
    def from_index_config(cls, config: Any = None) -> CorpusEvidence:
        """The corpus M4 indexes, read with M4's own loader (which checks it against the ingestion report)."""
        from capstone.rag.index import load_corpus_chunks, load_index_config

        chunks, _digest = load_corpus_chunks(config if config is not None else load_index_config())
        return cls(chunks)

    def __len__(self) -> int:
        return len(self._by_id)

    def item_for(self, citation: Citation) -> EvidenceItem | None:
        """The verified evidence item for one citation, or None when the citation cannot be verified."""
        chunk = self._by_id.get(citation.chunk_id)
        if chunk is None or chunk.source_id != citation.doc_slug:
            return None
        if chunk.asset_code is not None and chunk.asset_code not in _ASSET_CODES:
            return None
        if not chunk.text.strip() or len(chunk.text) > MAX_EVIDENCE_TEXT_CHARS:
            return None
        return EvidenceItem(chunk_id=chunk.chunk_id, doc_slug=chunk.source_id, asset_code=chunk.asset_code, text=chunk.text)

    def resolve(self, citations: Iterable[Citation]) -> EvidencePack:
        """Evidence for the given citations, in citation order. Each cited chunk appears once."""
        items: list[EvidenceItem] = []
        unresolved: list[str] = []
        seen: set[str] = set()
        for citation in citations:
            if citation.chunk_id in seen:
                continue
            seen.add(citation.chunk_id)
            item = self.item_for(citation)
            if item is None:
                unresolved.append(citation.chunk_id)
            else:
                items.append(item)
        return EvidencePack(items=tuple(items), unresolved_chunk_ids=tuple(unresolved))


class ManualRagRole:
    """Intake result in; the M4 answer (in the embedded M5 state) and its cited evidence out."""

    name = TeamRole.MANUAL_RAG

    def __init__(self, deps: WorkflowDeps, corpus: CorpusEvidence) -> None:
        if not isinstance(corpus, CorpusEvidence):
            raise TypeError("the Manual RAG role needs the corpus evidence view")
        self._deps = deps
        self._corpus = corpus

    def run(self, request: ManualRagRequest) -> ManualRagResult:
        request = expect(request, ManualRagRequest)
        state = merge(request.workflow, recommend_node(request.workflow, self._deps))  # M5 -> M4, unchanged, once
        recommendation = validate_state(state).recommendation
        evidence = None if recommendation is None else self._corpus.resolve(recommendation.citations)
        return ManualRagResult(run_id=request.run_id, record_id=request.record_id, attempt=request.attempt,
                               workflow=state, evidence=evidence)
