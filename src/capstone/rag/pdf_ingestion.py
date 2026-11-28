"""Experimental PDF ingestion and Markdown/PDF deduplication (M4 Phase 5; decision D7).

Markdown stays the primary corpus. This module turns PDF manuals and SOPs into ``PdfChunk`` records (a subclass of the
M3 ``CorpusChunk``, so the index, retrieval, reranking and answer code accept them unchanged) for a SEPARATE experimental
Qdrant collection (``plantguard_corpus_pdf``). Nothing here writes ``chunks.jsonl`` or the runtime index.

Extraction: the M3 standard-library reader (``pdf_text.py``; ReportLab-style PDFs, Flate/ASCII85, Tj/TJ text). No OCR
and no new dependency. Each page is classified: ``text``, ``empty`` (fewer than ``min_page_chars``), ``image_only``
(no text but draws XObjects: scanned) or ``garbled`` (printable share below ``min_printable_ratio``). A PDF without
any text page is reported as ``image_only``/``garbled``/``no_text`` and produces NO chunks: it is never treated as an
empty but successfully processed manual. Unreadable or malformed PDFs are reported as ``failed``.

Chunking: the M3 size-based ``chunk_pages`` (page ranges kept; limits from configs/rag.yaml), because ReportLab line
wrapping makes section headings in PDF text unreliable. Numbered headings found in the text become the heading path
where available. Chunk IDs are stable: ``pdf:<document>#p<first page>-<n>``.

Document identity (deduplication): a PDF is a ``copy`` of a Markdown document only when its document ID matches (or,
if either side has none, ``index.json`` pairs them), its revision and effective date do not conflict, and at least
``min_copy_agreement`` of the word tokens agree. A copy shares the Markdown document's slug, so evaluation and
``search_with_pdf`` count it once and prefer the Markdown chunk. A different revision, a doubtful match (``ambiguous``)
or an unrelated PDF keeps its own slug and stays separate; the reason is recorded.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from capstone.rag import pdf_text as pt
from capstone.rag.chunking import ChunkingConfig, chunk_pages
from capstone.rag.index import CorpusIndex, IndexConfig, load_index_config
from capstone.rag.ingestion import (DOC_REF, AssetRegistry, derive_asset_code, load_asset_registry,
                                    load_ingestion_config, token_agreement)
from capstone.rag.retrieval import (Evidence, HybridRetriever, RetrievalConfig, RetrievalError, RetrievalResult,
                                    load_retrieval_config, rrf_fuse)
from capstone.schemas.corpus import CorpusChunk, CorpusDocument

PDF_PREFIX = "pdf:"
PageStatus = Literal["text", "empty", "image_only", "garbled"]
DocumentStatus = Literal["ok", "failed", "image_only", "garbled", "no_text", "duplicate_file"]
IdentityKind = Literal["copy", "revision", "ambiguous", "pdf_only"]


class PdfIngestionError(RetrievalError):
    """The PDF configuration or the experimental index setup is invalid."""


# ====================================================================== configuration


@dataclass(frozen=True)
class PdfConfig:
    pdf_dir: Path = Path("data/plantguard/corpus/pdf")
    collection: str = "plantguard_corpus_pdf"
    min_copy_agreement: float = 0.95
    min_page_chars: int = 20
    min_printable_ratio: float = 0.9

    def __post_init__(self) -> None:
        def check(ok: bool, message: str) -> None:
            if not ok:
                raise PdfIngestionError(message)

        def number(value: Any, low: float, high: float) -> bool:
            return (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
                    and low <= value <= high)

        check(isinstance(self.pdf_dir, Path), "pdf.pdf_dir must be a path")
        check(isinstance(self.collection, str) and re.fullmatch(r"[a-z0-9_]{1,64}", self.collection) is not None,
              "pdf.collection must be 1-64 lowercase letters, digits or underscores")
        check(number(self.min_copy_agreement, 0.5, 1), "pdf.min_copy_agreement must be a number from 0.5 to 1")
        check(isinstance(self.min_page_chars, int) and not isinstance(self.min_page_chars, bool)
              and 0 <= self.min_page_chars <= 1000, "pdf.min_page_chars must be an integer from 0 to 1000")
        check(number(self.min_printable_ratio, 0, 1), "pdf.min_printable_ratio must be a number from 0 to 1")


def parse_pdf_config(data: Any, *, root: Path | None = None) -> PdfConfig:
    values = {} if data is None else data
    if not isinstance(values, dict):
        raise PdfIngestionError("'pdf' must be a mapping")
    unknown = sorted(set(values) - {f.name for f in dataclasses.fields(PdfConfig)})
    if unknown:
        raise PdfIngestionError(f"unknown keys in 'pdf': {unknown}")
    values = dict(values)
    raw = values.get("pdf_dir", str(PdfConfig.pdf_dir))
    if not isinstance(raw, str) or not raw.strip():
        raise PdfIngestionError("pdf.pdf_dir must be a path")
    path = Path(raw)
    values["pdf_dir"] = path if path.is_absolute() or root is None else root / path
    try:
        return PdfConfig(**values)
    except TypeError as error:
        raise PdfIngestionError(f"invalid section 'pdf': {error}") from None


def load_pdf_config(path: Path | str = Path("configs/retrieval.yaml"), root: Path | None = None) -> PdfConfig:
    from capstone.rag.ingestion import PROJECT_ROOT

    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except OSError as error:
        raise PdfIngestionError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    except yaml.YAMLError as error:
        raise PdfIngestionError(f"configuration {config_path.name} is not valid YAML") from error
    if not isinstance(data, dict):
        raise PdfIngestionError("configuration must be a mapping of sections")
    return parse_pdf_config(data.get("pdf"), root=root)


# ====================================================================== chunk schema


class PdfChunk(CorpusChunk):
    """A chunk of PDF text: the M3 chunk schema with ``source_format`` "pdf", a ``pdf:`` page-based ID and mandatory
    page numbers. All ``CorpusChunk`` consistency checks are repeated (this validator replaces the parent's)."""

    chunk_id: str = Field(pattern=r"^pdf:[a-z0-9]+(?:-[a-z0-9]+)*#p\d+-\d{2,}$")
    source_format: Literal["pdf"]  # type: ignore[assignment]
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)

    @model_validator(mode="after")
    def _consistent(self) -> PdfChunk:
        if self.char_count != len(self.text):
            raise ValueError("char_count must equal len(text)")
        if self.overlap_chars >= len(self.text):
            raise ValueError("overlap_chars must be shorter than the text")
        if self.page_end < self.page_start:
            raise ValueError("page_end must not precede page_start")
        if not self.chunk_id.startswith(f"{PDF_PREFIX}{self.doc_id}#p{self.page_start}-"):
            raise ValueError("chunk_id must be built from doc_id and page_start")
        if self.source_id != self.doc_id or self.pdf_path != self.source_path:
            raise ValueError("a PDF chunk's source_id/doc_id and source_path/pdf_path must agree")
        return self


# ====================================================================== page analysis and metadata


@dataclass(frozen=True)
class PdfPage:
    number: int
    text: str
    draws_images: bool
    status: PageStatus

    @property
    def chars(self) -> int:
        return len(self.text.strip())


@dataclass(frozen=True)
class PdfMetadata:
    title: str | None
    doc_ref: str | None
    revision: str | None
    effective_date: str | None


_DRAW_XOBJECT = re.compile(rb"/[^\s/\[\]()<>{}%]+\s+Do\b")
_REVISION = re.compile(r"\brevision\b\W{0,6}\s*([0-9]+(?:\.[0-9]+)*|[A-Z]\b)", re.IGNORECASE)
_REV_IN_REF = re.compile(r"-REV(\d+)$", re.IGNORECASE)
_DATE = re.compile(r"\beffective\s+date\b\W{0,6}\s*(\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.IGNORECASE)
_HEADING_LINE = re.compile(r"^\s*(?:#+\s*)?(\d{1,2})(?:\.\d{1,2})?\.?\s+([A-Z][A-Z0-9 &/(),:'’–-]{4,})\s*$")


def _page_draws_images(data: bytes) -> list[bool]:
    """Per page: does its content stream draw an XObject (image or form)? Uses the M3 reader's parser."""
    dicts, streams = pt._objects(data)
    root = re.search(rb"/Root\s+(\d+)\s+\d+\s+R", data)
    pages_ref = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", dicts[int(root.group(1))]) if root else None
    if not pages_ref:
        raise pt.PdfTextError("page tree not found")
    out = []
    for page in pt._page_objects(int(pages_ref.group(1)), dicts, set()):
        contents = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", dicts[page])
        refs = [int(r) for r in pt.REF.findall(contents.group(1))] if contents else []
        content = b"\n".join(pt._decode(dicts[r], streams[r]) for r in refs if r in streams)
        out.append(bool(_DRAW_XOBJECT.search(content)))
    return out


def _printable_ratio(text: str) -> float:
    visible = [ch for ch in text if not ch.isspace()]
    if not visible:
        return 1.0
    good = sum(1 for ch in visible if ch.isprintable() and ch != "�")
    return good / len(visible)


def analyse_pdf(data: bytes, config: PdfConfig | None = None) -> list[PdfPage]:
    """Text and status of every page. Raises ``pdf_text.PdfTextError`` for malformed or unsupported files."""
    config = config or PdfConfig()
    texts = pt.extract_pages(data)
    images = _page_draws_images(data)
    if len(images) != len(texts):
        raise pt.PdfTextError("page count mismatch between text and content analysis")
    pages = []
    for number, (text, draws) in enumerate(zip(texts, images), start=1):
        if len(text.strip()) < config.min_page_chars:
            status: PageStatus = "image_only" if draws else "empty"
        elif _printable_ratio(text) < config.min_printable_ratio:
            status = "garbled"
        else:
            status = "text"
        pages.append(PdfPage(number, text, draws, status))
    return pages


def _info_title(data: bytes) -> str | None:
    match = re.search(rb"/Title\s*\(", data)
    if not match:
        return None
    try:
        raw, _ = pt._literal(data, match.end())
    except pt.PdfTextError:
        return None
    title = " ".join(raw.decode("cp1252", errors="replace").split())
    return title or None


def _norm_revision(value: str | None) -> str | None:
    if not value:
        return None
    return ".".join(str(int(p)) if p.isdigit() else p.upper() for p in value.split("."))


def header_metadata(text: str, *, title: str | None = None) -> PdfMetadata:
    """Document ID, revision and effective date from the first part of a document (PDF or Markdown)."""
    head = " ".join(text[:2500].replace("*", " ").split())
    ref = DOC_REF.search(head)
    doc_ref = ref.group(1).upper() if ref else None
    rev = _REVISION.search(head)
    revision = rev.group(1) if rev else (_REV_IN_REF.search(doc_ref).group(1) if doc_ref and _REV_IN_REF.search(
        doc_ref) else None)
    date = _DATE.search(head)
    return PdfMetadata(title=title, doc_ref=doc_ref, revision=_norm_revision(revision),
                       effective_date=" ".join(date.group(1).lower().split()) if date else None)


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "document"


# ====================================================================== document identity


@dataclass(frozen=True)
class MarkdownDocument:
    slug: str
    title: str
    category: str
    doc_ref: str | None
    revision: str | None
    effective_date: str | None
    text: str
    pdf_path: str | None


def load_markdown_documents(index_config: IndexConfig | None = None, *, root: Path | None = None
                            ) -> list[MarkdownDocument]:
    """The ingested Markdown documents (documents.jsonl + their source files). Read-only."""
    from capstone.rag.ingestion import PROJECT_ROOT

    base = Path(root) if root is not None else PROJECT_ROOT
    config = index_config or load_index_config(root=base)
    out = []
    for line in config.documents_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        doc = CorpusDocument.model_validate_json(line)
        text = (base / doc.source_path).read_text(encoding="utf-8")
        meta = header_metadata(text)
        out.append(MarkdownDocument(doc.slug, doc.title, doc.category, (doc.doc_ref or meta.doc_ref or "").upper()
                                    or None, meta.revision, meta.effective_date, text, doc.pdf_path))
    return out


@dataclass(frozen=True)
class Identity:
    kind: IdentityKind
    slug: str  # document identity used for doc_id/source_id of the PDF chunks
    markdown_slug: str | None  # the Markdown document it was compared with
    agreement: float | None
    reasons: tuple[str, ...]


def _unique(slug: str, taken: set[str]) -> str:
    candidate, n = slug, 2
    while candidate in taken:
        candidate, n = f"{slug}-{n}", n + 1
    return candidate


def resolve_identity(*, file_stem: str, rel_path: str, meta: PdfMetadata, pages: Sequence[str],
                     markdown: Sequence[MarkdownDocument], min_agreement: float, taken: set[str]) -> Identity:
    """Decide whether a PDF is a copy of a Markdown document, another revision of it, a doubtful match or a separate
    PDF-only document. Never merges on a filename alone and never merges conflicting revisions."""
    markdown_slugs = {d.slug for d in markdown}
    by_ref = [d for d in markdown if meta.doc_ref and d.doc_ref == meta.doc_ref]
    paired = [d for d in markdown if d.pdf_path == rel_path]
    reasons: list[str] = []
    if len(by_ref) > 1:
        slug = _unique(f"{slugify(file_stem)}-pdf", taken | markdown_slugs)
        return Identity("ambiguous", slug, None, None, (f"document ID {meta.doc_ref} is shared by "
                                                         f"{', '.join(d.slug for d in by_ref)}",))
    candidate = by_ref[0] if by_ref else None
    if candidate is not None:
        reasons.append(f"document ID {meta.doc_ref} matches")
    elif paired:
        other = paired[0]
        if meta.doc_ref and other.doc_ref and meta.doc_ref != other.doc_ref:
            reasons.append(f"index.json pairs it with {other.slug}, but document ID {meta.doc_ref} != {other.doc_ref}")
        else:
            candidate = other
            reasons.append("paired in index.json (a document ID is missing on one side)")
    if candidate is None:
        base = slugify(file_stem)
        slug = _unique(base if base not in markdown_slugs else f"{base}-pdf", taken | markdown_slugs)
        if not reasons:
            reasons.append("no Markdown document has its document ID")
        return Identity("pdf_only", slug, None, None, tuple(reasons))

    conflicts = []
    if meta.revision and candidate.revision and meta.revision != candidate.revision:
        conflicts.append(f"revision {meta.revision} != {candidate.revision}")
    if meta.effective_date and candidate.effective_date and meta.effective_date != candidate.effective_date:
        conflicts.append(f"effective date {meta.effective_date} != {candidate.effective_date}")
    if conflicts:
        tag = slugify(meta.revision or meta.effective_date or "x")
        slug = _unique(f"{candidate.slug}-rev-{tag}", taken | markdown_slugs)
        return Identity("revision", slug, candidate.slug, None, tuple(reasons + conflicts))
    agreement = token_agreement(candidate.text, list(pages))
    reasons.append(f"token agreement {agreement:.4f}")
    if agreement < min_agreement:
        slug = _unique(f"{candidate.slug}-pdf-unverified", taken | markdown_slugs)
        return Identity("ambiguous", slug, candidate.slug, agreement,
                        tuple(reasons + [f"below the copy threshold {min_agreement}"]))
    if candidate.slug in taken:
        slug = _unique(f"{candidate.slug}-pdf-duplicate", taken | markdown_slugs)
        return Identity("ambiguous", slug, candidate.slug, agreement,
                        tuple(reasons + ["another PDF is already the copy of this document"]))
    return Identity("copy", candidate.slug, candidate.slug, agreement, tuple(reasons))


# ====================================================================== build


@dataclass(frozen=True)
class PdfDocumentReport:
    file: str
    sha256: str
    status: DocumentStatus
    pages: int = 0
    page_status: dict[str, int] = field(default_factory=dict)
    chunks: int = 0
    identity: Identity | None = None
    metadata: PdfMetadata | None = None
    asset_code: str | None = None
    issues: tuple[str, ...] = ()
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        out = dataclasses.asdict(self)
        return out


@dataclass
class PdfBuild:
    documents: list[PdfDocumentReport] = field(default_factory=list)
    chunks: list[PdfChunk] = field(default_factory=list)

    @property
    def sha256(self) -> str:
        """Fingerprint of the chunk set (recorded in the experimental collection's payloads)."""
        body = "\n".join(c.model_dump_json() for c in self.chunks)
        return hashlib.sha256(body.encode("utf-8")).hexdigest()

    @property
    def identities(self) -> dict[str, Identity]:
        return {d.identity.slug: d.identity for d in self.documents if d.identity is not None and d.chunks}

    def copies_of_markdown(self) -> frozenset[str]:
        return frozenset(slug for slug, ident in self.identities.items() if ident.kind == "copy")


def _headings(words: list[str], pages: Sequence[str]) -> list[tuple[int, str, str]]:
    """(position in the joined word text, section number, heading line) of numbered headings in the PDF text."""
    joined = " ".join(words)
    found, cursor = [], 0
    for page in pages:
        for line in page.splitlines():
            match = _HEADING_LINE.match(line)
            if not match:
                continue
            heading = " ".join(line.replace("#", " ").split())
            position = joined.find(heading, cursor)
            if position >= 0:
                found.append((position, match.group(1), heading))
                cursor = position + 1
    return found


def ingest_pdf(data: bytes, *, file_name: str, rel_path: str, markdown: Sequence[MarkdownDocument],
               config: PdfConfig, chunking: ChunkingConfig, registry: AssetRegistry, taken: set[str]
               ) -> tuple[PdfDocumentReport, list[PdfChunk]]:
    """One PDF -> a report and its chunks (none unless at least one page has usable text)."""
    sha = hashlib.sha256(data).hexdigest()
    try:
        pages = analyse_pdf(data, config)
    except pt.PdfTextError as error:
        return PdfDocumentReport(rel_path, sha, "failed", error=str(error)[:200]), []
    counts = Counter(p.status for p in pages)
    issues = [f"{n} {status.replace('_', '-')} page(s)" for status, n in sorted(counts.items()) if status != "text"]
    if not counts.get("text"):
        status: DocumentStatus = ("image_only" if counts.get("image_only") else
                                  "garbled" if counts.get("garbled") else "no_text")
        return PdfDocumentReport(rel_path, sha, status, len(pages), dict(counts), issues=tuple(
            issues + ["no extractable text (no OCR): not ingested"])), []

    usable = [p.text if p.status == "text" else "" for p in pages]
    first_line = next((line.strip() for page in usable for line in page.splitlines() if line.strip()), None)
    meta = header_metadata("\n".join(usable), title=_info_title(data) or first_line)
    identity = resolve_identity(file_stem=Path(file_name).stem, rel_path=rel_path, meta=meta, pages=usable,
                                markdown=markdown, min_agreement=config.min_copy_agreement, taken=taken)
    taken.add(identity.slug)
    matched = next((d for d in markdown if d.slug == identity.markdown_slug), None)
    title = (matched.title if matched and identity.kind == "copy" else meta.title) or identity.slug
    header = " ".join(usable[0].split()) if usable else ""
    asset_code, _, conflict = derive_asset_code(identity.slug if identity.kind != "pdf_only" else slugify(
        Path(file_name).stem), title, header, registry)
    if conflict:
        issues.append(f"asset class not set: {conflict}")
    category = matched.category if matched else ("equipment_manual" if asset_code else "unclassified")

    words = [(piece, number) for number, page in enumerate(usable, start=1) for piece in page.split()]
    joined_words = [w for w, _ in words]
    joined = " ".join(joined_words)
    headings = _headings(joined_words, usable)
    chunks: list[PdfChunk] = []
    per_page: Counter[int] = Counter()
    cursor = 0
    for piece in chunk_pages(usable, chunking):
        position = joined.find(piece.text, cursor)
        if position >= 0:
            cursor = position + 1
        start = (position if position >= 0 else 0) + piece.overlap_chars
        before = [h for h in headings if h[0] <= start]
        inside = [h for h in headings if start < h[0] < start + len(piece.text)]
        current = before[-1] if before else (inside[0] if inside else None)
        per_page[piece.page_start] += 1
        codes, tags = registry.mentions(piece.text)
        chunks.append(PdfChunk(
            chunk_id=f"{PDF_PREFIX}{identity.slug}#p{piece.page_start}-{per_page[piece.page_start]:02d}",
            doc_id=identity.slug, source_id=identity.slug, chunk_index=len(chunks),
            section_number=current[1] if current else "0", part=per_page[piece.page_start], title=title,
            doc_ref=meta.doc_ref, category=category, section_heading=current[2] if current else None,
            heading_path=[current[2]] if current else [], asset_code=asset_code,
            asset_tags=list(registry.tags_by_code.get(asset_code, ())) if asset_code else [],
            applies_to="asset_class" if asset_code else "general", asset_codes_mentioned=codes,
            asset_tags_mentioned=tags, source_format="pdf", source_path=rel_path, pdf_path=rel_path,
            page_start=piece.page_start, page_end=piece.page_end, text=piece.text, char_count=len(piece.text),
            overlap_chars=piece.overlap_chars, oversize=len(piece.text) > chunking.max_chars,
            content_sha256=hashlib.sha256(piece.text.encode("utf-8")).hexdigest()))
    report = PdfDocumentReport(rel_path, sha, "ok", len(pages), dict(counts), len(chunks), identity, meta, asset_code,
                               tuple(issues))
    return report, chunks


def build_pdf_corpus(paths: Sequence[Path] | None = None, *, config: PdfConfig | None = None,
                     markdown: Sequence[MarkdownDocument] | None = None, root: Path | None = None) -> PdfBuild:
    """Ingest PDFs (default: every ``*.pdf`` in ``pdf.pdf_dir``, sorted). Reads files only; writes nothing."""
    from capstone.rag.ingestion import PROJECT_ROOT

    base = Path(root) if root is not None else PROJECT_ROOT
    config = config or load_pdf_config(root=base)
    ingestion = load_ingestion_config(root=base)
    registry = load_asset_registry(ingestion.asset_classes_path, ingestion.assets_path)
    markdown = list(markdown) if markdown is not None else load_markdown_documents(root=base)
    files = sorted(paths) if paths is not None else sorted(config.pdf_dir.glob("*.pdf"))
    build, taken, seen = PdfBuild(), set(), {}
    for path in files:
        data = Path(path).read_bytes()
        try:
            rel = Path(path).resolve().relative_to(base.resolve()).as_posix()
        except ValueError:
            rel = Path(path).name
        sha = hashlib.sha256(data).hexdigest()
        if sha in seen:
            build.documents.append(PdfDocumentReport(rel, sha, "duplicate_file", issues=(
                f"identical bytes to {seen[sha]}; skipped",)))
            continue
        seen[sha] = rel
        report, chunks = ingest_pdf(data, file_name=Path(path).name, rel_path=rel, markdown=markdown, config=config,
                                    chunking=ingestion.chunking, registry=registry, taken=taken)
        build.documents.append(report)
        build.chunks.extend(chunks)
    ids = [c.chunk_id for c in build.chunks]
    if len(set(ids)) != len(ids):
        raise PdfIngestionError("duplicate PDF chunk IDs")
    return build


# ====================================================================== experimental index and retrieval


def experimental_index_config(path: Path, *, config: PdfConfig | None = None,
                              markdown: IndexConfig | None = None) -> IndexConfig:
    """IndexConfig for the experimental PDF collection. Refuses the Markdown collection name and the runtime index
    folder: P5 builds the experimental collection only in a separate (test or temporary) folder."""
    config = config or load_pdf_config()
    markdown = markdown or load_index_config()
    if config.collection == markdown.collection:
        raise PdfIngestionError("the PDF collection must differ from the Markdown collection")
    if Path(path).resolve() == markdown.path.resolve():
        raise PdfIngestionError("P5 does not write to the runtime index folder; use a separate folder")
    unused = Path(path) / "not-used"
    return IndexConfig(path=Path(path), collection=config.collection, chunks_path=unused, documents_path=unused,
                       report_path=unused, top_k=markdown.top_k, max_top_k=markdown.max_top_k,
                       score_threshold=markdown.score_threshold)


def build_experimental_index(client: Any, index_config: IndexConfig, embedder: Any, build: PdfBuild) -> CorpusIndex:
    """Embed and store the PDF chunks in the experimental collection (use an offline embedder in P5)."""
    if not build.chunks:
        raise PdfIngestionError("no PDF chunks to index")
    index = CorpusIndex(client, index_config, embedder)
    index.build(build.chunks, build.sha256)
    return index


def pdf_retriever(build: PdfBuild, *, index: CorpusIndex | None = None, config: RetrievalConfig | None = None,
                  root: Path | None = None) -> HybridRetriever:
    """P2 hybrid retrieval over the PDF chunks (lexical-only when no experimental index is given)."""
    config = config or load_retrieval_config(root=root)
    if index is None:
        config = dataclasses.replace(config, dense=dataclasses.replace(config.dense, enabled=False))
    from capstone.rag.retrieval import load_asset_registry as load_registry

    registry = load_registry(config.asset_detection.registry_path) if config.asset_detection.enabled else None
    return HybridRetriever(build.chunks, config=config, registry=registry, index=index)


@dataclass(frozen=True)
class CombinedResult:
    evidence: tuple[Evidence, ...]
    suppressed: tuple[tuple[str, str], ...]  # (PDF chunk ID, Markdown document slug) dropped as copies (audit)
    markdown: RetrievalResult
    pdf: RetrievalResult


def search_with_pdf(markdown: HybridRetriever, pdf: HybridRetriever, build: PdfBuild, question: str,
                    *, top_k: int | None = None) -> CombinedResult:
    """Markdown (primary) + experimental PDF retrieval without double counting: PDF chunks of documents that are
    copies of a Markdown document are dropped (listed in ``suppressed``); other PDF chunks (PDF-only documents,
    other revisions, unverified matches) stay. The two ranked lists are fused with RRF; Evidence is unchanged except
    its rank."""
    limit = top_k or markdown.config.top_k
    md = markdown.search(question, top_k=markdown.config.max_top_k)
    pdf_result = pdf.search(question, top_k=pdf.config.max_top_k)
    copies = build.copies_of_markdown()
    suppressed = tuple((e.chunk_id, e.source_id) for e in pdf_result.evidence if e.source_id in copies)
    kept = [e for e in pdf_result.evidence if e.source_id not in copies]
    fused = rrf_fuse({"markdown": [(e.chunk_id, e.fused_score) for e in md.evidence],
                      "pdf": [(e.chunk_id, e.fused_score) for e in kept]},
                     k=markdown.config.fusion.k)
    by_id = {e.chunk_id: e for e in [*md.evidence, *kept]}
    evidence = tuple(dataclasses.replace(by_id[f.chunk_id], rank=rank)
                     for rank, f in enumerate(fused[:limit], start=1))
    return CombinedResult(evidence, suppressed, md, pdf_result)


def build_report(build: PdfBuild) -> dict[str, Any]:
    """Counts for documentation and evaluation (no text content)."""
    pages = Counter()
    for d in build.documents:
        pages.update(d.page_status)
    chunks = build.chunks
    fields_present = {
        "chunk_id": len(chunks), "doc_id": sum(bool(c.doc_id) for c in chunks),
        "source_path": sum(bool(c.source_path) for c in chunks), "source_format_pdf": sum(
            c.source_format == "pdf" for c in chunks), "page_start": sum(c.page_start is not None for c in chunks),
        "title": sum(bool(c.title) for c in chunks), "doc_ref": sum(bool(c.doc_ref) for c in chunks),
        "heading_path": sum(bool(c.heading_path) for c in chunks),
        "asset_code_on_manual_chunks": sum(bool(c.asset_code) for c in chunks if c.category == "equipment_manual"),
        "manual_chunks": sum(c.category == "equipment_manual" for c in chunks)}
    return {
        "pdfs": len(build.documents), "status": dict(Counter(d.status for d in build.documents)),
        "pages": sum(d.pages for d in build.documents), "page_status": dict(pages), "chunks": len(chunks),
        "metadata_completeness": {k: f"{v}/{len(chunks)}" if not k.startswith("asset") else v
                                  for k, v in fields_present.items()},
        "identities": {d.file: {"status": d.status, "kind": d.identity.kind if d.identity else None,
                                "slug": d.identity.slug if d.identity else None,
                                "markdown_slug": d.identity.markdown_slug if d.identity else None,
                                "agreement": d.identity.agreement if d.identity else None,
                                "reasons": list(d.identity.reasons) if d.identity else [],
                                "pages": d.pages, "chunks": d.chunks, "issues": list(d.issues), "error": d.error}
                       for d in build.documents},
        "chunk_set_sha256": build.sha256,
    }


def chunks_jsonl(build: PdfBuild) -> str:
    """The PDF chunks as JSON lines (for an explicitly requested export; P5 itself writes none)."""
    return "".join(json.dumps(c.model_dump(mode="json"), ensure_ascii=False) + "\n" for c in build.chunks)
