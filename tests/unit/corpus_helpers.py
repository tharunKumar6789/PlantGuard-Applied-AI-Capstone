"""Builders for small, synthetic corpora and PDFs used by the M3 ingestion tests (no real data)."""

from __future__ import annotations

import base64
import json
import zlib
from pathlib import Path

from capstone.rag.chunking import ChunkingConfig
from capstone.rag.ingestion import IngestionConfig


def _escape(text: str) -> bytes:
    raw = text.encode("cp1252")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def content_stream(lines: list[str]) -> bytes:
    body = [b"BT /F1 10 Tf 12 TL 72 720 Td"]
    for line in lines:
        body.append(b"(" + _escape(line) + b") Tj T*")
    body.append(b"ET")
    return b"\n".join(body)


def make_pdf(pages: list[list[str]] | list[bytes], filters: tuple[str, ...] = ("ASCII85Decode", "FlateDecode"),
             nested: bool = False, encrypt: bool = False) -> bytes:
    """A minimal PDF with one content stream per page, encoded like ReportLab's output."""
    objects: dict[int, bytes] = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    page_ids, next_id = [], 3
    streams = [p if isinstance(p, bytes) else content_stream(p) for p in pages]
    for stream in streams:
        data = stream
        for name in reversed(filters):
            if name == "FlateDecode":
                data = zlib.compress(data)
            elif name == "ASCII85Decode":
                data = base64.a85encode(data) + b"~>"
        filter_text = (b" /Filter [ " + b" ".join(b"/" + f.encode() for f in filters) + b" ]") if filters else b""
        content_id, page_id = next_id, next_id + 1
        next_id += 2
        objects[content_id] = (b"<< /Length " + str(len(data)).encode() + filter_text + b" >>\nstream\n"
                               + data + b"\nendstream")
        objects[page_id] = b"<< /Type /Page /Parent 2 0 R /Contents " + str(content_id).encode() + b" 0 R >>"
        page_ids.append(page_id)
    if nested and len(page_ids) > 1:
        middle = next_id
        objects[middle] = (b"<< /Type /Pages /Parent 2 0 R /Kids [ " + b" ".join(f"{p} 0 R".encode()
                           for p in page_ids[1:]) + b" ] /Count " + str(len(page_ids) - 1).encode() + b" >>")
        kids = [page_ids[0], middle]
    else:
        kids = page_ids
    objects[2] = (b"<< /Type /Pages /Kids [ " + b" ".join(f"{k} 0 R".encode() for k in kids)
                  + b" ] /Count " + str(len(page_ids)).encode() + b" >>")
    out = b"%PDF-1.4\n"
    for number in sorted(objects):
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    trailer = b"/Root 1 0 R" + (b" /Encrypt 99 0 R" if encrypt else b"")
    return out + b"trailer\n<< " + trailer + b" >>\n%%EOF\n"


ASSET_CLASSES = "asset_code,description\nPUMP-CENT,Centrifugal Process Pump\nAIR-COMP,Rotary Screw Air Compressor\n"
ASSETS = ("asset_tag,asset_code,description\nVPW-PUMP-CENT-02,PUMP-CENT,Pump\nVPW-PUMP-CENT-01,PUMP-CENT,Pump\n"
          "VPW-AIR-COMP-01,AIR-COMP,Compressor\n")

PUMP_MANUAL = """# Centrifugal Process Pump (PUMP-CENT) Equipment Manual and SOP

**ASSET CLASS:** PUMP-CENT (Centrifugal Process Pump)
**DOCUMENT ID:** SOP-TEST-PUMP-001

---

## 1. PURPOSE AND SCOPE
This manual covers asset class PUMP-CENT, including tag VPW-PUMP-CENT-02.

## 2. ALARM SETPOINTS
### Table 2.1: Thresholds
| Parameter | Warning | Trip |
| :--- | :--- | :--- |
| Vibration | 5.0 mm/s | 8.0 mm/s |

## 3. MAINTENANCE
### 3.1 Routine Inspection
Inspect the mechanical seal flush lines for leaks.
"""

LOTO_SOP = """# Lockout Standard

**Document Ref:** VPW-SOP-TEST-014

### 1.0 PURPOSE
Applies to every isolation task at the plant, including AIR-COMP units.

### 2.0 SIX-STEP SEQUENCE
1. Prepare. 2. Notify. 3. Shut down. 4. Isolate. 5. Lock and tag. 6. Verify zero energy.
"""


def entry(slug: str, title: str, section: str = "safety", pdf: bool = True, chars: int | None = None) -> dict:
    item = {"slug": slug, "title": title, "section": section, "markdown": f"corpus/markdown/{slug}.md"}
    if pdf:
        item["pdf"] = f"corpus/pdf/{slug}.pdf"
    if chars is not None:
        item["chars"] = chars
    return item


def pdf_pages_for(markdown: str) -> list[list[str]]:
    """One page per top-level block of text, similar to how the corpus PDFs paginate sections."""
    pages, current = [], []
    for line in markdown.splitlines():
        if line.startswith(("## 2", "## 3", "### 2.0")) and current:
            pages.append(current)
            current = []
        if line.strip():
            current.append(line.replace("**", "").replace("#", "").strip())
    pages.append(current)
    return pages


def make_corpus(root: Path, documents: dict[str, str] | None = None, index: list | None = None,
                pdfs: dict[str, bytes] | None = None, max_chars: int = 1500, overlap_chars: int = 200,
                pdf_page_references: bool = True) -> IngestionConfig:
    """Write a corpus under ``root/data/demo`` and return a matching configuration."""
    documents = {"manual-pump-cent": PUMP_MANUAL, "lockout": LOTO_SOP} if documents is None else documents
    corpus = root / "data" / "demo" / "corpus"
    (corpus / "markdown").mkdir(parents=True, exist_ok=True)
    (corpus / "pdf").mkdir(parents=True, exist_ok=True)
    for slug, text in documents.items():
        (corpus / "markdown" / f"{slug}.md").write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
    if pdfs is None:
        pdfs = {slug: make_pdf(pdf_pages_for(text)) for slug, text in documents.items() if isinstance(text, str)}
    for slug, data in pdfs.items():
        (corpus / "pdf" / f"{slug}.pdf").write_bytes(data)
    if index is None:
        titles = {"manual-pump-cent": "Centrifugal Process Pump (PUMP-CENT) Equipment Manual and SOP",
                  "lockout": "Lockout Standard"}
        index = [entry(slug, titles.get(slug, slug.replace("-", " ").title())) for slug in documents]
    (corpus / "index.json").write_text(json.dumps(index) if not isinstance(index, str) else index, encoding="utf-8")
    registry = root / "data" / "demo" / "mock_api"
    registry.mkdir(parents=True, exist_ok=True)
    (registry / "asset_classes.csv").write_text(ASSET_CLASSES, encoding="utf-8")
    (registry / "assets.csv").write_text(ASSETS, encoding="utf-8")
    return IngestionConfig(root=root, corpus_dir=corpus, assets_path=registry / "assets.csv",
                           asset_classes_path=registry / "asset_classes.csv",
                           output_dir=root / "data" / "processed" / "demo",
                           chunking=ChunkingConfig(max_chars=max_chars, overlap_chars=overlap_chars),
                           pdf_page_references=pdf_page_references)
