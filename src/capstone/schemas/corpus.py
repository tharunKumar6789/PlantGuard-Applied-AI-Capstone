"""Typed records for the processed document corpus (M3 Phase 2).

``documents.jsonl`` holds one ``CorpusDocument`` per ingested document and ``chunks.jsonl`` one
``CorpusChunk`` per chunk. Both are produced only from ``data/<domain>/corpus/`` plus the plant asset
registry; they never contain memory records, evaluation labels or golden-set data.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SLUG = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
SHA256 = r"^[0-9a-f]{64}$"


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class IndexEntry(_Record):
    """One entry of ``corpus/index.json`` as published with the dataset."""

    slug: str = Field(pattern=SLUG)
    title: str = Field(min_length=1)
    section: str = Field(min_length=1)
    markdown: str = Field(min_length=1)
    pdf: str | None = None
    chars: int | None = Field(default=None, ge=0)


class CorpusDocument(_Record):
    doc_id: str = Field(pattern=SLUG)
    source_id: str = Field(pattern=SLUG)  # citation key; the dataset slug
    slug: str = Field(pattern=SLUG)
    title: str = Field(min_length=1)  # from index.json
    title_in_file: str | None  # first "# " heading of the Markdown file
    category: str = Field(min_length=1)  # index.json "section" (safety, operations, ...)
    doc_ref: str | None  # in-document ID ("Document ID" / "Document Ref"), when stated
    asset_code: str | None
    asset_code_evidence: list[Literal["slug", "title", "header"]]
    asset_tags: list[str]  # from the asset registry, for asset_code
    applies_to: Literal["asset_class", "general"]
    asset_codes_mentioned: list[str]
    asset_tags_mentioned: list[str]
    source_format: Literal["markdown"]
    source_path: str
    pdf_path: str | None
    pdf_page_count: int | None = Field(ge=1)
    pdf_token_agreement: float | None = Field(ge=0.0, le=1.0)
    char_count: int = Field(ge=1)
    index_chars: int | None
    content_sha256: str = Field(pattern=SHA256)
    section_count: int = Field(ge=1)
    chunk_count: int = Field(ge=1)
    chunks_with_pages: int = Field(ge=0)


class CorpusChunk(_Record):
    chunk_id: str = Field(pattern=r"^[a-z0-9-]+#s\d+-\d{2,}$")
    doc_id: str = Field(pattern=SLUG)
    source_id: str = Field(pattern=SLUG)
    chunk_index: int = Field(ge=0)
    section_number: str = Field(pattern=r"^\d+$")  # "0" = preamble before the first numbered section
    part: int = Field(ge=1)
    title: str = Field(min_length=1)
    doc_ref: str | None
    category: str = Field(min_length=1)
    section_heading: str | None
    heading_path: list[str]
    asset_code: str | None
    asset_tags: list[str]
    applies_to: Literal["asset_class", "general"]
    asset_codes_mentioned: list[str]
    asset_tags_mentioned: list[str]
    source_format: Literal["markdown"]
    source_path: str
    pdf_path: str | None
    page_start: int | None = Field(ge=1)
    page_end: int | None = Field(ge=1)
    text: str = Field(min_length=1)
    char_count: int = Field(ge=1)
    overlap_chars: int = Field(ge=0)
    oversize: bool
    content_sha256: str = Field(pattern=SHA256)

    @model_validator(mode="after")
    def _consistent(self) -> CorpusChunk:
        if self.char_count != len(self.text):
            raise ValueError("char_count must equal len(text)")
        if self.overlap_chars >= len(self.text):
            raise ValueError("overlap_chars must be shorter than the text")
        if (self.page_start is None) != (self.page_end is None):
            raise ValueError("page_start and page_end must both be set or both be null")
        if self.page_start is not None and self.page_end < self.page_start:
            raise ValueError("page_end must not precede page_start")
        if not self.chunk_id.startswith(f"{self.doc_id}#s{self.section_number}-"):
            raise ValueError("chunk_id must be built from doc_id and section_number")
        return self
