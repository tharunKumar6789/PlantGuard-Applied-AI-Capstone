"""Minimal, standard-library text extraction for the corpus PDFs (M3 Phase 2).

Scope: simple, unencrypted PDFs like the ReportLab files in ``data/plantguard/corpus/pdf`` (a flat or
nested page tree, content streams encoded with ASCII85 and/or Flate, text drawn with Tj/TJ/'/" and
single-byte WinAnsi fonts). It is **not** a general PDF parser: anything outside that scope raises
``PdfTextError`` instead of returning partial text. It is used only for page references and PDF chunker
tests; a maintained library such as ``pypdf`` can replace it once approved.
"""

from __future__ import annotations

import base64
import re
import zlib
from pathlib import Path

OBJECT = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
STREAM_START = re.compile(rb">>\s*stream\r?\n")
REF = re.compile(rb"(\d+)\s+\d+\s+R")
NEWLINE_OPERATORS = {"Td", "TD", "T*", "Tm", "'", '"', "ET"}
SHOW_OPERATORS = {"Tj", "TJ", "'", '"'}
ESCAPES = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f",
           ord("("): b"(", ord(")"): b")", ord("\\"): b"\\"}


class PdfTextError(ValueError):
    """The file is not a PDF this reader supports; no text is returned."""


def read_pdf_pages(path: Path) -> list[str]:
    return extract_pages(Path(path).read_bytes())


def extract_pages(data: bytes) -> list[str]:
    """Return the text of each page, in page order (lines separated by newlines)."""
    if not data.startswith(b"%PDF-"):
        raise PdfTextError("not a PDF file (missing %PDF- header)")
    if b"/Encrypt" in data:
        raise PdfTextError("encrypted PDFs are not supported")
    dicts, streams = _objects(data)
    root = re.search(rb"/Root\s+(\d+)\s+\d+\s+R", data)
    if not root or int(root.group(1)) not in dicts:
        raise PdfTextError("document catalog not found")
    pages_ref = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", dicts[int(root.group(1))])
    if not pages_ref:
        raise PdfTextError("page tree not found")
    pages = []
    for page in _page_objects(int(pages_ref.group(1)), dicts, set()):
        contents = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", dicts[page])
        refs = [int(r) for r in REF.findall(contents.group(1))] if contents else []
        content = b"\n".join(_decode(dicts[r], streams[r]) for r in refs if r in streams)
        if any(r not in streams for r in refs):
            raise PdfTextError(f"page object {page} refers to a missing content stream")
        pages.append(_text(content))
    if not pages:
        raise PdfTextError("the PDF has no pages")
    return pages


def _objects(data: bytes) -> tuple[dict[int, bytes], dict[int, bytes]]:
    dicts: dict[int, bytes] = {}
    streams: dict[int, bytes] = {}
    position = 0
    while match := OBJECT.search(data, position):
        number, start = int(match.group(1)), match.end()
        end = data.find(b"endobj", start)
        if end == -1:
            raise PdfTextError(f"object {number} is not terminated")
        stream = STREAM_START.search(data, start)
        if stream and stream.start() < end:
            header = data[start:stream.start() + 2]
            length = re.search(rb"/Length\s+(\d+)(?!\s+\d+\s+R)", header)
            if not length:
                raise PdfTextError(f"stream object {number} has no direct /Length")
            body_start = stream.end()
            body_end = body_start + int(length.group(1))
            if body_end > len(data):
                raise PdfTextError(f"stream object {number} is truncated")
            dicts[number], streams[number] = header, data[body_start:body_end]
            end = data.find(b"endobj", body_end)
            if end == -1:
                raise PdfTextError(f"object {number} is not terminated")
        else:
            dicts[number] = data[start:end]
        position = end + len(b"endobj")
    if not dicts:
        raise PdfTextError("no PDF objects found")
    return dicts, streams


def _page_objects(node: int, dicts: dict[int, bytes], visiting: set[int]) -> list[int]:
    if node in visiting or node not in dicts:
        raise PdfTextError(f"invalid page tree at object {node}")
    body = dicts[node]
    if re.search(rb"/Type\s*/Page\b(?!s)", body):
        return [node]
    kids = re.search(rb"/Kids\s*\[([^\]]*)\]", body)
    if not kids:
        raise PdfTextError(f"page tree node {node} has no /Kids")
    result: list[int] = []
    for kid in REF.findall(kids.group(1)):
        result.extend(_page_objects(int(kid), dicts, visiting | {node}))
    return result


def _decode(header: bytes, body: bytes) -> bytes:
    declared = re.search(rb"/Filter\s*(\[[^\]]*\]|/\w+)", header)
    filters = re.findall(rb"/(\w+)", declared.group(1)) if declared else []
    data = body
    for name in filters:
        if name in (b"ASCII85Decode", b"A85"):
            data = data.strip()
            try:
                data = base64.a85decode(data, adobe=data.endswith(b"~>"))
            except ValueError as error:
                raise PdfTextError(f"invalid ASCII85 data: {error}") from error
        elif name in (b"FlateDecode", b"Fl"):
            try:
                data = zlib.decompress(data)
            except zlib.error as error:
                raise PdfTextError(f"invalid Flate data: {error}") from error
        else:
            raise PdfTextError(f"unsupported stream filter {name.decode('ascii', 'replace')}")
    return data


def _literal(content: bytes, index: int) -> tuple[bytes, int]:
    """Parse a literal string starting just after "("; return its bytes and the index after ")"."""
    out = bytearray()
    depth = 1
    while index < len(content):
        char = content[index]
        if char == ord("\\"):
            index += 1
            if index >= len(content):
                break
            escaped = content[index]
            if escaped in ESCAPES:
                out += ESCAPES[escaped]
            elif 48 <= escaped <= 55:
                digits = re.match(rb"[0-7]{1,3}", content[index:index + 3]).group(0)
                out.append(int(digits, 8) & 0xFF)
                index += len(digits) - 1
            elif escaped == ord("\r"):
                if content[index + 1:index + 2] == b"\n":
                    index += 1
            elif escaped != ord("\n"):
                out.append(escaped)
        elif char == ord("("):
            depth += 1
            out.append(char)
        elif char == ord(")"):
            depth -= 1
            if depth == 0:
                return bytes(out), index + 1
            out.append(char)
        else:
            out.append(char)
        index += 1
    raise PdfTextError("unterminated string in a content stream")


def _text(content: bytes) -> str:
    lines: list[str] = []
    line: list[str] = []
    operands: list[bytes] = []
    index = 0
    while index < len(content):
        char = content[index:index + 1]
        if char == b"(":
            value, index = _literal(content, index + 1)
            operands.append(value)
            continue
        if char == b"<" and content[index:index + 2] != b"<<":
            end = content.find(b">", index)
            if end == -1:
                raise PdfTextError("unterminated hex string in a content stream")
            hex_text = re.sub(rb"\s", b"", content[index + 1:end])
            operands.append(bytes.fromhex((hex_text + b"0" * (len(hex_text) % 2)).decode("ascii")))
            index = end + 1
            continue
        token = re.match(rb"[A-Za-z'\"*]+", content[index:])
        if token:
            operator = token.group(0).decode("ascii")
            if operator in NEWLINE_OPERATORS and operator not in SHOW_OPERATORS and line:
                lines.append("".join(line))
                line = []
            if operator in SHOW_OPERATORS:
                if operator in {"'", '"'} and line:
                    lines.append("".join(line))
                    line = []
                line.extend(value.decode("cp1252", errors="replace") for value in operands)
            operands = []
            index += len(token.group(0))
            continue
        if char == b"%":
            newline = content.find(b"\n", index)
            index = len(content) if newline == -1 else newline + 1
            continue
        index += 1
    if line:
        lines.append("".join(line))
    return "\n".join(lines)
