"""Deterministic, structure-aware chunking of corpus documents (M3 Phase 2).

Markdown documents are split by their numbered sections ("4. NORMAL OPERATING RANGES", "1.0 PURPOSE").
A section that fits in ``max_chars`` is one chunk. A longer section is packed into several chunks at
block boundaries (paragraphs, tables, subsection headings), preferring to start a new chunk at a numbered
subsection. A single block that is still too long is split by lines, then sentences, then words; table
rows are split with the table header repeated. Consecutive chunks of the same section share up to
``overlap_chars`` characters of whole sentences or paragraphs (never table rows).

The same input and configuration always give the same chunks: no randomness, clocks or model calls.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
NUMBERED = re.compile(r"^(\d+)(?:\.(\d+))?\.?(?=\s|$)")
RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
TABLE_ROW = re.compile(r"^\s*\|")
TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}")
SENTENCE_END = re.compile(r"(?<=[.;:!?])\s+")
PREAMBLE = "0"
SEPARATOR = "\n\n"


class ChunkingError(ValueError):
    """The document structure cannot be chunked safely (for example, a repeated section number)."""


@dataclass(frozen=True)
class ChunkingConfig:
    """Size limits, in characters. ``overlap_chars`` applies only between parts of one section."""

    max_chars: int = 1500
    overlap_chars: int = 200

    def __post_init__(self) -> None:
        if isinstance(self.max_chars, bool) or not isinstance(self.max_chars, int) or self.max_chars < 200:
            raise ValueError("max_chars must be an integer of at least 200")
        if isinstance(self.overlap_chars, bool) or not isinstance(self.overlap_chars, int):
            raise ValueError("overlap_chars must be an integer")
        if not 0 <= self.overlap_chars <= self.max_chars // 2:
            raise ValueError("overlap_chars must be between 0 and half of max_chars")


@dataclass(frozen=True)
class Block:
    """One heading line, paragraph (run of non-blank lines) or table, with the heading path in force."""

    kind: str  # "heading" | "paragraph" | "table"
    text: str
    heading_path: tuple[str, ...]
    numbered_subsection: bool = False  # heading of a numbered subsection such as "5.2 Minor Overhaul"


@dataclass(frozen=True)
class Section:
    """A numbered top-level section, or the preamble (number "0") before the first one."""

    number: str
    heading: str | None
    blocks: tuple[Block, ...]


@dataclass(frozen=True)
class ParsedDocument:
    title: str | None  # text of the first "# " heading, when the document starts with one
    sections: tuple[Section, ...]

    @property
    def preamble(self) -> Section | None:
        return next((s for s in self.sections if s.number == PREAMBLE), None)


@dataclass(frozen=True)
class TextChunk:
    section_number: str
    part: int  # 1-based position within the section
    text: str
    heading_path: tuple[str, ...]
    overlap_chars: int  # text[:overlap_chars] repeats the end of the previous part of the same section
    oversize: bool  # True only if a single unsplittable piece exceeds max_chars

    @property
    def body(self) -> str:
        """The text without the overlap prefix."""
        return self.text[self.overlap_chars + len(SEPARATOR):] if self.overlap_chars else self.text


@dataclass(frozen=True)
class PageChunk:
    """A chunk of plain page text (PDF), with the pages it spans (1-based)."""

    text: str
    page_start: int
    page_end: int
    overlap_chars: int


def clean_heading(raw: str) -> str:
    text = raw.replace("**", "").replace("__", "").strip()
    return text.rstrip(":").strip()


def parse_markdown(text: str) -> ParsedDocument:
    """Split Markdown into a title, an optional preamble and numbered sections of blocks."""
    lines = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    title = None
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start < len(lines):
        match = HEADING.match(lines[start])
        if match and len(match.group(1)) == 1:
            title = clean_heading(match.group(2)) or None
            start += 1

    sections: list[Section] = []
    seen: set[str] = set()
    number, heading = PREAMBLE, None
    blocks: list[Block] = []
    top: tuple[str, ...] = ()
    sub: tuple[str, ...] = ()
    pending: list[str] = []
    pending_kind = "paragraph"

    def path() -> tuple[str, ...]:
        return top + sub

    def flush() -> None:
        nonlocal pending
        if pending:
            blocks.append(Block(pending_kind, "\n".join(pending), path()))
            pending = []

    def close_section() -> None:
        if blocks:
            sections.append(Section(number, heading, tuple(blocks)))

    for line in lines[start:]:
        if not line.strip() or RULE.match(line):
            flush()
            continue
        match = HEADING.match(line)
        if match:
            flush()
            name = clean_heading(match.group(2))
            numbered = NUMBERED.match(name)
            if numbered and numbered.group(2) in (None, "0") and name:
                close_section()
                number, heading = numbered.group(1), name
                if number in seen:
                    raise ChunkingError(f"section number {number} appears more than once")
                seen.add(number)
                blocks, top, sub = [], (name,), ()
                blocks.append(Block("heading", line.rstrip(), path()))
            elif numbered and number != PREAMBLE:
                sub = (name,)
                blocks.append(Block("heading", line.rstrip(), path(), numbered_subsection=True))
            else:
                if number != PREAMBLE and name:
                    sub = sub[:1] + (name,) if sub and NUMBERED.match(sub[0]) else (name,)
                blocks.append(Block("heading", line.rstrip(), path()))
            continue
        kind = "table" if TABLE_ROW.match(line) else "paragraph"
        if pending and kind != pending_kind:
            flush()
        pending_kind = kind
        pending.append(line.rstrip())
    flush()
    close_section()
    return ParsedDocument(title, tuple(sections))


@dataclass(frozen=True)
class _Unit:
    text: str
    heading_path: tuple[str, ...]
    is_table: bool
    starts_subsection: bool


def _units(section: Section) -> list[_Unit]:
    """Attach each heading to the block after it so a chunk never ends with a bare heading."""
    units: list[_Unit] = []
    heads: list[Block] = []
    for block in section.blocks:
        if block.kind == "heading":
            heads.append(block)
            continue
        text = SEPARATOR.join([h.text for h in heads] + [block.text])
        starts = any(h.numbered_subsection for h in heads)
        units.append(_Unit(text, block.heading_path, block.kind == "table" and not heads, starts))
        heads = []
    if heads:
        units.append(_Unit(SEPARATOR.join(h.text for h in heads), heads[-1].heading_path, False,
                           any(h.numbered_subsection for h in heads)))
    return units


def _split_words(text: str, limit: int) -> list[str]:
    pieces, current = [], ""
    for word in text.split(" "):
        candidate = f"{current} {word}" if current else word
        if len(candidate) <= limit or not current:
            current = candidate
        else:
            pieces.append(current)
            current = word
    if current:
        pieces.append(current)
    return pieces


def _split_line(line: str, limit: int) -> list[str]:
    if len(line) <= limit:
        return [line]
    pieces, current = [], ""
    for sentence in SENTENCE_END.split(line):
        parts = _split_words(sentence, limit) if len(sentence) > limit else [sentence]
        for part in parts:
            candidate = f"{current} {part}" if current else part
            if len(candidate) <= limit or not current:
                current = candidate
            else:
                pieces.append(current)
                current = part
    if current:
        pieces.append(current)
    return pieces


def _split_unit(unit: _Unit, limit: int) -> list[_Unit]:
    """Split one oversized unit by lines (repeating a table header), then sentences, then words."""
    lines = unit.text.split("\n")
    pieces: list[str] = []
    current: list[str] = []
    header: list[str] = []
    for index, line in enumerate(lines):
        is_row = bool(TABLE_ROW.match(line))
        if is_row and not header and index + 1 < len(lines) and TABLE_SEPARATOR.match(lines[index + 1]):
            header = [line, lines[index + 1]]
        if not is_row:
            header = []
        for part in _split_line(line, limit):
            candidate = "\n".join(current + [part])
            if current and len(candidate) > limit:
                pieces.append("\n".join(current))
                repeat = header if is_row and header and part not in header else []
                current = repeat + [part] if len("\n".join(repeat + [part])) <= limit else [part]
            else:
                current.append(part)
    if current:
        pieces.append("\n".join(current))
    return [_Unit(p, unit.heading_path, unit.is_table, unit.starts_subsection and i == 0)
            for i, p in enumerate(pieces)]


def _overlap(previous: list[_Unit], budget: int) -> str:
    """Trailing whole paragraphs, else trailing sentences, of the previous chunk within ``budget``."""
    if budget <= 0 or not previous:
        return ""
    taken: list[str] = []
    for unit in reversed(previous):
        if unit.is_table or "\n|" in unit.text or unit.text.lstrip().startswith("|"):
            break
        candidate = SEPARATOR.join([unit.text] + taken)
        if len(candidate) > budget:
            break
        taken.insert(0, unit.text)
    if taken:
        return SEPARATOR.join(taken)
    last = previous[-1]
    if last.is_table or "|" in last.text.split("\n")[-1]:
        return ""
    line = last.text.split("\n")[-1]
    starts = [0] + [m.end() for m in SENTENCE_END.finditer(line)]
    fitting = [s for s in starts if len(line) - s <= budget and line[s:].strip()]
    return line[fitting[0]:] if fitting else ""


def chunk_section(section: Section, config: ChunkingConfig) -> list[TextChunk]:
    units = _units(section)
    if not units:
        return []
    whole = SEPARATOR.join(u.text for u in units)
    if len(whole) <= config.max_chars:
        return [TextChunk(section.number, 1, whole, units[0].heading_path, 0, False)]

    expanded: list[_Unit] = []
    for unit in units:
        expanded.extend(_split_unit(unit, config.max_chars) if len(unit.text) > config.max_chars else [unit])

    groups: list[list[_Unit]] = []
    current: list[_Unit] = []
    for unit in expanded:
        size = len(SEPARATOR.join([u.text for u in current] + [unit.text]))
        early_break = unit.starts_subsection and len(SEPARATOR.join(u.text for u in current)) >= config.max_chars // 2
        if current and (size > config.max_chars or early_break):
            groups.append(current)
            current = []
        current.append(unit)
    if current:
        groups.append(current)

    chunks: list[TextChunk] = []
    for part, group in enumerate(groups, start=1):
        body = SEPARATOR.join(u.text for u in group)
        prefix = ""
        if part > 1:
            budget = min(config.overlap_chars, config.max_chars - len(body) - len(SEPARATOR))
            prefix = _overlap(groups[part - 2], budget)
        text = f"{prefix}{SEPARATOR}{body}" if prefix else body
        chunks.append(TextChunk(section.number, part, text, group[0].heading_path, len(prefix),
                                len(text) > config.max_chars))
    return chunks


def chunk_markdown(text: str, config: ChunkingConfig) -> tuple[ParsedDocument, list[TextChunk]]:
    parsed = parse_markdown(text)
    chunks: list[TextChunk] = []
    for section in parsed.sections:
        chunks.extend(chunk_section(section, config))
    return parsed, chunks


def chunk_pages(pages: list[str], config: ChunkingConfig) -> list[PageChunk]:
    """Size-based chunking of plain page text (for PDFs, which carry no reliable heading markup).

    Words are packed up to ``max_chars``; consecutive chunks share up to ``overlap_chars`` characters of
    trailing words. Each chunk records the first and last page its words come from.
    """
    words: list[tuple[str, int]] = []
    for number, page in enumerate(pages, start=1):
        for word in page.split():
            for piece in (word[i:i + config.max_chars] for i in range(0, len(word), config.max_chars)):
                words.append((piece, number))
    chunks: list[PageChunk] = []
    start = 0
    while start < len(words):
        end, size = start, -1
        while end < len(words) and size + 1 + len(words[end][0]) <= config.max_chars:
            size += 1 + len(words[end][0])
            end += 1
        end = max(end, start + 1)
        overlap_words = 0
        if chunks and config.overlap_chars:
            back, used = start, -1
            while back > 0:
                candidate = used + 1 + len(words[back - 1][0])
                if candidate > config.overlap_chars:
                    break
                used, back = candidate, back - 1
            overlap_words = start - back
        first = start - overlap_words
        while first < start and len(" ".join(w for w, _ in words[first:end])) > config.max_chars:
            first += 1
        text = " ".join(w for w, _ in words[first:end])
        overlap = len(" ".join(w for w, _ in words[first:start]))
        chunks.append(PageChunk(text, words[first][1], words[end - 1][1], overlap))
        start = end
    return chunks
