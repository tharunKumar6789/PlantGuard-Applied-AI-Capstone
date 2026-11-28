"""Corpus discovery, validation, metadata and chunk generation (M3 Phase 2).

Inputs (read-only): ``<corpus_dir>/index.json``, the Markdown files it lists, their PDFs (page references
only) and the plant asset registry (``asset_classes.csv``, ``assets.csv``) for asset metadata. Every
document path must resolve inside ``corpus_dir``; nothing outside it (evaluation data, golden sets,
memory, runtime state) is read.

Outputs: ``documents.jsonl``, ``chunks.jsonl`` and ``ingestion_report.json`` in ``output_dir``. Output is
byte-identical for identical inputs and configuration (no timestamps, fixed ordering).

Markdown is the indexed source. PDFs are the same documents in another format, so they add page numbers
to the Markdown chunks instead of a second copy of every chunk.
"""

from __future__ import annotations

import csv
import difflib
import hashlib
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from capstone.rag.chunking import ChunkingConfig, ChunkingError, ParsedDocument, chunk_markdown
from capstone.rag.pdf_text import PdfTextError, read_pdf_pages
from capstone.schemas.corpus import CorpusChunk, CorpusDocument, IndexEntry

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = Path("configs/rag.yaml")
OUTPUT_FILES = ("documents.jsonl", "chunks.jsonl", "ingestion_report.json")
REPORT_SCHEMA_VERSION = 1
TOKEN = re.compile(r"[a-z0-9]+")
DOC_REF = re.compile(r"\bdocument\s+(?:id|ref)\b\s*:?\s*([A-Za-z0-9][A-Za-z0-9-]*[A-Za-z0-9])", re.IGNORECASE)
HEADER_ASSET_CLASS = re.compile(r"\basset\s+class\b\s*:\s*([A-Za-z][A-Za-z0-9-]*[A-Za-z0-9])", re.IGNORECASE)
TITLE_CODE = re.compile(r"\(([A-Z][A-Z0-9-]*[A-Z0-9])\)")
MANUAL_PREFIX = "manual-"
WINDOW = 8


class IngestionError(ValueError):
    """The corpus as a whole cannot be ingested (malformed index, duplicate slugs, unsafe paths)."""


@dataclass(frozen=True)
class IngestionConfig:
    root: Path
    corpus_dir: Path
    assets_path: Path
    asset_classes_path: Path
    output_dir: Path
    chunking: ChunkingConfig = ChunkingConfig()
    pdf_page_references: bool = True
    index_file: str = "index.json"


@dataclass(frozen=True)
class Issue:
    severity: str  # "error": document skipped | "warning": document kept
    code: str
    subject: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "code": self.code, "subject": self.subject, "message": self.message}


@dataclass
class CorpusBuild:
    documents: list[CorpusDocument] = field(default_factory=list)
    chunks: list[CorpusChunk] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    duplicates: list[dict[str, str]] = field(default_factory=list)
    inputs: dict[str, str] = field(default_factory=dict)
    index_entries: int = 0

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]


# ---------------------------------------------------------------- configuration

_CONFIG_KEYS = {"ingestion": {"corpus_dir", "assets_path", "asset_classes_path", "output_dir", "pdf_page_references"},
                "chunking": {"max_chars", "overlap_chars"}}


def load_ingestion_config(path: Path | str = DEFAULT_CONFIG_PATH, root: Path | None = None) -> IngestionConfig:
    root = Path(root) if root is not None else PROJECT_ROOT
    config_path = Path(path) if Path(path).is_absolute() else root / path
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except OSError as error:
        raise IngestionError(f"cannot read configuration {config_path.name}: {error.strerror}") from error
    if not isinstance(data, dict):
        raise IngestionError("configuration must be a mapping")
    for section, keys in _CONFIG_KEYS.items():
        block = data.get(section)
        if not isinstance(block, dict):
            raise IngestionError(f"configuration section '{section}' is missing")
        unknown = set(block) - keys
        if unknown:
            raise IngestionError(f"unknown keys in '{section}': {sorted(unknown)}")
    ing, chk = data["ingestion"], data["chunking"]
    missing = {"corpus_dir", "assets_path", "asset_classes_path", "output_dir"} - set(ing)
    if missing:
        raise IngestionError(f"missing keys in 'ingestion': {sorted(missing)}")
    flag = ing.get("pdf_page_references", True)
    if not isinstance(flag, bool):
        raise IngestionError("pdf_page_references must be true or false")
    try:
        chunking = ChunkingConfig(**chk)
    except (TypeError, ValueError) as error:
        raise IngestionError(f"invalid chunking configuration: {error}") from error
    return IngestionConfig(root=root, corpus_dir=root / ing["corpus_dir"], assets_path=root / ing["assets_path"],
                           asset_classes_path=root / ing["asset_classes_path"], output_dir=root / ing["output_dir"],
                           chunking=chunking, pdf_page_references=flag)


# ---------------------------------------------------------------- helpers

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tokens(text: str) -> list[str]:
    return TOKEN.findall(text.lower())


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _inside(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


@dataclass(frozen=True)
class AssetRegistry:
    codes: frozenset[str]
    tags_by_code: dict[str, tuple[str, ...]]

    @property
    def all_tags(self) -> frozenset[str]:
        return frozenset(t for tags in self.tags_by_code.values() for t in tags)

    def mentions(self, text: str) -> tuple[list[str], list[str]]:
        codes = sorted(c for c in self.codes if re.search(rf"(?<![A-Za-z0-9-]){re.escape(c)}(?![A-Za-z0-9-])", text))
        tags = sorted(t for t in self.all_tags if re.search(rf"(?<![A-Za-z0-9-]){re.escape(t)}(?![A-Za-z0-9-])", text))
        return codes, tags


def load_asset_registry(asset_classes_path: Path, assets_path: Path) -> AssetRegistry:
    def rows(path: Path, required: set[str]) -> list[dict[str, str]]:
        try:
            with path.open(encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                if not required <= set(reader.fieldnames or []):
                    raise IngestionError(f"{path.name} must have columns {sorted(required)}")
                return list(reader)
        except OSError as error:
            raise IngestionError(f"cannot read {path.name}: {error.strerror}") from error

    codes = frozenset(r["asset_code"].strip() for r in rows(asset_classes_path, {"asset_code"}) if r["asset_code"].strip())
    tags: dict[str, list[str]] = {}
    for row in rows(assets_path, {"asset_tag", "asset_code"}):
        code, tag = row["asset_code"].strip(), row["asset_tag"].strip()
        if code in codes and tag:
            tags.setdefault(code, []).append(tag)
    return AssetRegistry(codes, {c: tuple(sorted(set(t))) for c, t in tags.items()})


def load_index(corpus_dir: Path, index_file: str = "index.json") -> list[IndexEntry]:
    path = corpus_dir / index_file
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise IngestionError(f"cannot read {index_file}: {error.strerror}") from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise IngestionError(f"{index_file} is not valid UTF-8 JSON: {error}") from error
    if not isinstance(data, list):
        raise IngestionError(f"{index_file} must be a JSON list of documents")
    entries: list[IndexEntry] = []
    for position, item in enumerate(data):
        try:
            entries.append(IndexEntry.model_validate(item))
        except ValidationError as error:
            fields = sorted({".".join(str(p) for p in e["loc"]) or "entry" for e in error.errors()})
            raise IngestionError(f"{index_file} entry {position} is malformed (fields: {fields})") from error
    slugs = [e.slug for e in entries]
    repeated = sorted({s for s in slugs if slugs.count(s) > 1})
    if repeated:
        raise IngestionError(f"duplicate slugs in {index_file}: {repeated}")
    paths = [e.markdown for e in entries]
    shared = sorted({p for p in paths if paths.count(p) > 1})
    if shared:
        raise IngestionError(f"several {index_file} entries point to the same file: {shared}")
    return entries


def _resolve(corpus_dir: Path, relative: str, suffix: str, slug: str) -> Path:
    path = corpus_dir.parent / relative
    if not _inside(path, corpus_dir):
        raise IngestionError(f"{slug}: path {relative!r} is outside the corpus directory")
    if path.suffix.lower() != suffix:
        raise IngestionError(f"{slug}: path {relative!r} must end with {suffix}")
    return path


def derive_asset_code(slug: str, title: str, header: str, registry: AssetRegistry
                      ) -> tuple[str | None, list[str], str | None]:
    """Asset class from the slug ("manual-x"), the title "(X)" and the header "Asset class: X".

    Returns (code, evidence, conflict). A code is set only when every stated value is a known class and
    they all agree; otherwise it stays null and the conflict is reported (nothing is guessed).
    """
    stated: dict[str, str] = {}
    if slug.startswith(MANUAL_PREFIX):
        stated["slug"] = slug[len(MANUAL_PREFIX):].upper()
    title_codes = [c for c in TITLE_CODE.findall(title) if c in registry.codes]
    if title_codes:
        stated["title"] = title_codes[0]
    header_match = HEADER_ASSET_CLASS.search(header)
    if header_match:
        stated["header"] = header_match.group(1).upper()
    if not stated:
        return None, [], None
    values = set(stated.values())
    if len(values) > 1 or not values <= registry.codes:
        detail = ", ".join(f"{k}={v}" for k, v in sorted(stated.items()))
        return None, [], f"asset class sources disagree or are unknown ({detail})"
    return values.pop(), sorted(stated), None


class PageLocator:
    """Finds the PDF pages that contain a chunk, by matching normalised word tokens."""

    def __init__(self, pages: list[str]):
        self.tokens: list[str] = []
        self.pages: list[int] = []
        for number, page in enumerate(pages, start=1):
            page_tokens = tokens(page)
            self.tokens.extend(page_tokens)
            self.pages.extend([number] * len(page_tokens))
        self.positions: dict[str, list[int]] = {}
        for index, token in enumerate(self.tokens):
            self.positions.setdefault(token, []).append(index)

    def _find(self, window: list[str], start: int) -> int | None:
        for index in self.positions.get(window[0], []):
            if index >= start and self.tokens[index:index + len(window)] == window:
                return index
        return None

    def locate(self, text: str, start: int = 0) -> tuple[int, int, int] | None:
        """Return (page_start, page_end, token_position) or None when the text is not found."""
        chunk_tokens = tokens(text)
        if not chunk_tokens:
            return None
        width = min(WINDOW, len(chunk_tokens))
        begin = self._find(chunk_tokens[:width], start)
        if begin is None:
            return None
        tail = chunk_tokens[-width:]
        aligned = begin + len(chunk_tokens) - width
        if self.tokens[aligned:aligned + width] == tail:
            end = aligned
        else:
            end = self._find(tail, begin)
            if end is None:
                return None
        return self.pages[begin], self.pages[end + width - 1], begin


def token_agreement(markdown: str, pages: list[str]) -> float:
    matcher = difflib.SequenceMatcher(None, tokens(markdown), tokens("\n".join(pages)), autojunk=False)
    return round(matcher.ratio(), 4)


# ---------------------------------------------------------------- build

def _preamble_text(parsed: ParsedDocument) -> str:
    preamble = parsed.preamble
    return "\n".join(b.text for b in preamble.blocks).replace("*", "") if preamble else ""


def build_corpus(config: IngestionConfig) -> CorpusBuild:
    build = CorpusBuild()
    registry = load_asset_registry(config.asset_classes_path, config.assets_path)
    entries = load_index(config.corpus_dir, config.index_file)
    for path in (config.corpus_dir / config.index_file, config.asset_classes_path, config.assets_path):
        build.inputs[_relative(path, config.root)] = sha256_bytes(path.read_bytes())
    build.index_entries = len(entries)
    resolved = {e.slug: (_resolve(config.corpus_dir, e.markdown, ".md", e.slug),
                         _resolve(config.corpus_dir, e.pdf, ".pdf", e.slug) if e.pdf else None) for e in entries}

    listed = {p.resolve() for p, _ in resolved.values()}
    for path in sorted(config.corpus_dir.rglob("*.md")):
        if path.resolve() not in listed:
            build.issues.append(Issue("warning", "unindexed_file", _relative(path, config.root),
                                      "Markdown file is not listed in the index; skipped"))

    seen_documents: dict[str, str] = {}
    seen_chunks: dict[str, str] = {}
    for entry in entries:
        markdown_path, pdf_path = resolved[entry.slug]
        document = _ingest_document(entry, markdown_path, pdf_path, config, registry, build, seen_documents)
        if document is None:
            continue
        doc, chunks = document
        kept: list[CorpusChunk] = []
        for chunk in chunks:
            first = seen_chunks.get(chunk.content_sha256)
            if first is not None:
                build.duplicates.append({"chunk_id": chunk.chunk_id, "duplicate_of": first})
                build.issues.append(Issue("warning", "duplicate_chunk", chunk.chunk_id,
                                          f"identical text to {first}; dropped"))
                continue
            seen_chunks[chunk.content_sha256] = chunk.chunk_id
            kept.append(chunk.model_copy(update={"chunk_index": len(kept)}))
        build.documents.append(doc.model_copy(update={
            "chunk_count": len(kept), "chunks_with_pages": sum(c.page_start is not None for c in kept)}))
        build.chunks.extend(kept)
    return build


def _ingest_document(entry: IndexEntry, markdown_path: Path, pdf_path: Path | None, config: IngestionConfig,
                     registry: AssetRegistry, build: CorpusBuild, seen_documents: dict[str, str]
                     ) -> tuple[CorpusDocument, list[CorpusChunk]] | None:
    slug = entry.slug

    def problem(severity: str, code: str, message: str) -> None:
        build.issues.append(Issue(severity, code, slug, message))

    if not markdown_path.is_file():
        problem("error", "missing_file", "Markdown file listed in the index does not exist; skipped")
        return None
    raw = markdown_path.read_bytes()
    build.inputs[_relative(markdown_path, config.root)] = sha256_bytes(raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        problem("error", "not_utf8", "Markdown file is not valid UTF-8; skipped")
        return None
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        problem("error", "empty_document", "Markdown file has no text; skipped")
        return None
    content_hash = sha256_bytes(text.encode("utf-8"))
    if content_hash in seen_documents:
        problem("error", "duplicate_document", f"same content as {seen_documents[content_hash]}; skipped")
        return None
    try:
        parsed, text_chunks = chunk_markdown(text, config.chunking)
    except ChunkingError as error:
        problem("error", "malformed_structure", f"{error}; skipped")
        return None
    if not text_chunks:
        problem("error", "empty_document", "Markdown file has a title but no content; skipped")
        return None
    seen_documents[content_hash] = slug

    if parsed.title is None:
        problem("warning", "no_title_heading", "the file does not start with a '# ' title")
    elif parsed.title != entry.title:
        problem("warning", "title_mismatch", "the file's title heading differs from the index title")
    # index.json "chars" counts the text after the title line, without surrounding whitespace (verified
    # against all 13 published documents); a difference means the file is not the published version.
    body_chars = len((text.lstrip().split("\n", 1)[1] if parsed.title is not None and "\n" in text.lstrip()
                      else ("" if parsed.title is not None else text)).strip())
    if entry.chars is not None and entry.chars != body_chars:
        problem("warning", "chars_mismatch", f"index chars {entry.chars} != body characters {body_chars}")

    header = _preamble_text(parsed)
    doc_ref_match = DOC_REF.search(header)
    doc_ref = doc_ref_match.group(1) if doc_ref_match else None
    asset_code, evidence, conflict = derive_asset_code(slug, entry.title, header, registry)
    if conflict:
        problem("warning", "asset_code_conflict", conflict)
    asset_tags = list(registry.tags_by_code.get(asset_code, ())) if asset_code else []
    applies_to = "asset_class" if asset_code else "general"

    pages: list[str] | None = None
    if pdf_path is not None:
        if not pdf_path.is_file():
            problem("warning", "missing_pdf", "PDF listed in the index does not exist; no page references")
            pdf_path = None
        elif config.pdf_page_references:
            pdf_bytes = pdf_path.read_bytes()
            build.inputs[_relative(pdf_path, config.root)] = sha256_bytes(pdf_bytes)
            try:
                pages = read_pdf_pages(pdf_path)
            except PdfTextError as error:
                problem("warning", "pdf_unreadable", f"{error}; no page references")
    locator = PageLocator(pages) if pages else None

    common = {"doc_id": slug, "source_id": slug, "title": entry.title, "doc_ref": doc_ref,
              "category": entry.section, "asset_code": asset_code, "asset_tags": asset_tags,
              "applies_to": applies_to, "source_format": "markdown",
              "source_path": _relative(markdown_path, config.root),
              "pdf_path": _relative(pdf_path, config.root) if pdf_path else None}
    headings = {s.number: s.heading for s in parsed.sections}
    chunks: list[CorpusChunk] = []
    cursor = 0
    unmatched = 0
    for index, piece in enumerate(text_chunks):
        page_start = page_end = None
        if locator is not None:
            found = locator.locate(piece.body, cursor)
            if found:
                page_start, page_end, cursor = found
            else:
                unmatched += 1
        codes, tags = registry.mentions(piece.text)
        chunks.append(CorpusChunk(
            chunk_id=f"{slug}#s{piece.section_number}-{piece.part:02d}", chunk_index=index,
            section_number=piece.section_number, part=piece.part, section_heading=headings[piece.section_number],
            heading_path=list(piece.heading_path), asset_codes_mentioned=codes, asset_tags_mentioned=tags,
            page_start=page_start, page_end=page_end, text=piece.text, char_count=len(piece.text),
            overlap_chars=piece.overlap_chars, oversize=piece.oversize,
            content_sha256=sha256_bytes(piece.text.encode("utf-8")), **common))
    if unmatched:
        problem("warning", "pages_not_found", f"{unmatched} chunk(s) could not be located in the PDF")
    if any(c.oversize for c in chunks):
        problem("warning", "oversize_chunk", "a chunk exceeds max_chars (unsplittable content)")

    doc_codes, doc_tags = registry.mentions(text)
    document = CorpusDocument(
        slug=slug, title_in_file=parsed.title, asset_code_evidence=evidence, asset_codes_mentioned=doc_codes,
        asset_tags_mentioned=doc_tags, pdf_page_count=len(pages) if pages else None,
        pdf_token_agreement=token_agreement(text, pages) if pages else None, char_count=len(text),
        index_chars=entry.chars, content_sha256=content_hash, section_count=len(parsed.sections),
        chunk_count=len(chunks), chunks_with_pages=sum(c.page_start is not None for c in chunks), **common)
    return document, chunks


# ---------------------------------------------------------------- output

def _jsonl(records: Iterable[Any]) -> bytes:
    return "".join(json.dumps(r.model_dump(mode="json"), ensure_ascii=False) + "\n" for r in records).encode("utf-8")


def _coverage(chunks: list[CorpusChunk]) -> dict[str, int]:
    fields = ["doc_ref", "section_heading", "asset_code", "page_start"]
    lists = ["heading_path", "asset_tags", "asset_codes_mentioned", "asset_tags_mentioned"]
    coverage = {f: sum(getattr(c, f) is not None for c in chunks) for f in fields}
    coverage |= {f: sum(bool(getattr(c, f)) for c in chunks) for f in lists}
    return coverage


def serialise(build: CorpusBuild, config: IngestionConfig) -> dict[str, bytes]:
    documents = _jsonl(build.documents)
    chunks = _jsonl(build.chunks)
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "config": {"corpus_dir": _relative(config.corpus_dir, config.root),
                   "assets_path": _relative(config.assets_path, config.root),
                   "asset_classes_path": _relative(config.asset_classes_path, config.root),
                   "max_chars": config.chunking.max_chars, "overlap_chars": config.chunking.overlap_chars,
                   "pdf_page_references": config.pdf_page_references},
        "inputs": dict(sorted(build.inputs.items())),
        "counts": {"index_entries": build.index_entries, "documents": len(build.documents),
                   "chunks": len(build.chunks), "errors": len(build.errors), "warnings": len(build.warnings),
                   "duplicate_chunks_dropped": len(build.duplicates),
                   "chunks_by_document": {d.doc_id: d.chunk_count for d in build.documents}},
        "chunk_chars": ({"min": min(c.char_count for c in build.chunks),
                         "max": max(c.char_count for c in build.chunks),
                         "mean": round(sum(c.char_count for c in build.chunks) / len(build.chunks), 1)}
                        if build.chunks else None),
        "metadata_coverage": _coverage(build.chunks),
        "issues": [i.as_dict() for i in build.issues],
        "duplicates": build.duplicates,
        "outputs": {"documents.jsonl": sha256_bytes(documents), "chunks.jsonl": sha256_bytes(chunks)},
    }
    return {"documents.jsonl": documents, "chunks.jsonl": chunks,
            "ingestion_report.json": (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8")}


def write_outputs(files: dict[str, bytes], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        temporary = output_dir / f".{name}.tmp"
        temporary.write_bytes(data)
        os.replace(temporary, output_dir / name)


def load_chunks(path: Path) -> list[CorpusChunk]:
    return [CorpusChunk.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def load_documents(path: Path) -> list[CorpusDocument]:
    return [CorpusDocument.model_validate_json(line)
            for line in path.read_text(encoding="utf-8").splitlines() if line]
