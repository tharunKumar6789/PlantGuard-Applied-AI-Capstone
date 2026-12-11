"""M4 P5 unit tests: PDF extraction, page metadata, chunking, document identity/deduplication, experimental index
isolation and P2/P4 compatibility. Synthetic PDFs only (tests/unit/corpus_helpers.make_pdf); offline."""

import dataclasses
from pathlib import Path

import pytest

from capstone.rag import answer as an
from capstone.rag import citations as ct
from capstone.rag import pdf_ingestion as pi
from capstone.rag import rerank as rr
from capstone.rag import retrieval as rt
from capstone.rag.answer_models import ScriptedModel, reply_json
from capstone.rag.chunking import ChunkingConfig
from capstone.rag.embeddings import FakeEmbedder
from capstone.rag.index import load_index_config, open_client
from capstone.rag.ingestion import load_asset_registry, load_ingestion_config
from corpus_helpers import make_pdf
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
CONFIG = pi.PdfConfig()
SMALL = ChunkingConfig(max_chars=300, overlap_chars=60)
pg.skip_module_unless("asset_classes", "asset_registry")  # the lines below read the data while the module is imported
INGESTION = load_ingestion_config()
REGISTRY = load_asset_registry(INGESTION.asset_classes_path, INGESTION.assets_path)

PUMP_LINES = [
    ["Centrifugal Process Pump (PUMP-CENT) Equipment Manual", "DOCUMENT ID: SOP-TEST-PUMP-042",
     "REVISION: 4.2", "EFFECTIVE DATE: 14 January 2025", "1. PURPOSE AND SCOPE",
     "This manual covers the centrifugal process pump fleet and its routine maintenance."],
    ["8. TORQUE SPECIFICATIONS", "Casing bolt and stud nuts M16 must be tightened to 145 Nm.",
     "Impeller retaining nut M20 must be tightened to 210 Nm with a calibrated wrench."],
    ["9. SAFETY-CRITICAL CORRECTIVE ACTIONS", "Apply lockout before opening the casing.",
     "Verify zero energy at the motor terminals before work starts."],
]
PUMP_MD = "\n\n".join("\n".join(page) for page in PUMP_LINES)


def markdown_doc(**changes):
    base = pi.MarkdownDocument(slug="manual-pump-cent", title="Centrifugal Process Pump (PUMP-CENT) Equipment Manual",
                               category="equipment_manual", doc_ref="SOP-TEST-PUMP-042", revision="4.2",
                               effective_date="14 january 2025", text=PUMP_MD, pdf_path="manual-pump-cent.pdf")
    return dataclasses.replace(base, **changes)


def ingest(pages, *, name="manual-pump-cent.pdf", markdown=None, config=CONFIG, taken=None, chunking=SMALL):
    data = pages if isinstance(pages, bytes) else make_pdf(pages)
    return pi.ingest_pdf(data, file_name=name, rel_path=name, markdown=[markdown_doc()] if markdown is None
                         else markdown, config=config, chunking=chunking, registry=REGISTRY,
                         taken=set() if taken is None else taken)


def write(tmp_path, name, pages):
    path = tmp_path / name
    path.write_bytes(pages if isinstance(pages, bytes) else make_pdf(pages))
    return path


# ---------------------------------------------------------------- 1-6: extraction and page handling


def test_valid_multi_page_pdf_is_extracted_page_by_page():
    pages = pi.analyse_pdf(make_pdf(PUMP_LINES))
    assert [p.number for p in pages] == [1, 2, 3] and {p.status for p in pages} == {"text"}
    assert "145 Nm" in pages[1].text and "145 Nm" not in pages[0].text
    assert not any(p.draws_images for p in pages)


def test_chunks_keep_correct_page_numbers():
    report, chunks = ingest(PUMP_LINES)
    assert report.status == "ok" and report.pages == 3 and report.chunks == len(chunks) >= 2
    for chunk in chunks:
        for page in range(chunk.page_start, chunk.page_end + 1):
            assert 1 <= page <= 3
    torque = next(c for c in chunks if "145 Nm" in c.text)
    assert torque.page_start <= 2 <= torque.page_end
    assert chunks[-1].page_end == 3


def test_empty_pages_are_reported_and_page_numbers_still_hold():
    report, chunks = ingest([PUMP_LINES[0], [], PUMP_LINES[1]])
    assert report.status == "ok" and report.page_status == {"text": 2, "empty": 1}
    assert "1 empty page(s)" in report.issues
    assert next(c for c in chunks if "145 Nm" in c.text).page_end == 3  # the torque page is page 3


@pytest.mark.parametrize("data, fragment", [
    (b"not a pdf at all", "missing %PDF- header"),
    (make_pdf(PUMP_LINES, encrypt=True), "encrypted"),
    (make_pdf(PUMP_LINES)[:200], ""),
    (b"%PDF-1.4\n", "no PDF objects"),
])
def test_malformed_pdfs_fail_safely_without_chunks(data, fragment):
    report, chunks = ingest(data)
    assert report.status == "failed" and chunks == [] and report.identity is None
    assert fragment in (report.error or "")


IMAGE_PAGE = b"q 600 0 0 800 0 0 cm /Im1 Do Q"


def test_image_only_pdf_is_detected_and_never_ingested_as_empty_success():
    report, chunks = ingest([IMAGE_PAGE, IMAGE_PAGE])
    assert report.status == "image_only" and chunks == [] and report.page_status == {"image_only": 2}
    assert any("no OCR" in issue for issue in report.issues)


def test_partially_scanned_pdf_keeps_text_pages_and_reports_image_pages():
    report, chunks = ingest([IMAGE_PAGE, *PUMP_LINES])  # make_pdf accepts raw content streams and line lists
    assert report.status == "ok" and report.page_status == {"image_only": 1, "text": 3}
    assert "1 image-only page(s)" in report.issues and min(c.page_start for c in chunks) == 2


def test_garbled_text_and_textless_pdfs_are_not_ingested():
    garbled = b"BT (" + bytes([0x81, 0x8D, 0x8F, 0x90, 0x9D] * 12) + b") Tj ET"
    report, chunks = ingest([garbled])
    assert report.status == "garbled" and chunks == []
    empty, none = ingest([[], []])
    assert empty.status == "no_text" and none == []


# ---------------------------------------------------------------- 7-8: chunks, IDs and metadata


def test_chunk_ids_are_stable_and_page_based():
    first = ingest(PUMP_LINES)[1]
    second = ingest(PUMP_LINES)[1]
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second] and first == second
    assert all(c.chunk_id.startswith("pdf:manual-pump-cent#p") for c in first)
    assert all(c.chunk_id == f"pdf:manual-pump-cent#p{c.page_start}-{c.part:02d}" for c in first)
    assert [c.chunk_index for c in first] == list(range(len(first)))


def test_metadata_is_preserved_on_every_chunk():
    report, chunks = ingest(PUMP_LINES)
    meta = report.metadata
    assert (meta.doc_ref, meta.revision, meta.effective_date) == ("SOP-TEST-PUMP-042", "4.2", "14 january 2025")
    for c in chunks:
        assert c.source_format == "pdf" and c.source_path == c.pdf_path == "manual-pump-cent.pdf"
        assert c.doc_id == c.source_id == "manual-pump-cent" and c.doc_ref == "SOP-TEST-PUMP-042"
        assert c.title == markdown_doc().title and c.category == "equipment_manual"
        assert c.asset_code == "PUMP-CENT" and c.applies_to == "asset_class" and c.asset_tags
        assert c.char_count == len(c.text) and len(c.content_sha256) == 64
    torque = next(c for c in chunks if "145 Nm" in c.text)
    assert torque.heading_path == ["8. TORQUE SPECIFICATIONS"] and torque.section_number == "8"


def test_pdf_chunk_schema_is_strict_and_still_a_corpus_chunk():
    chunk = ingest(PUMP_LINES)[1][0]
    from capstone.schemas.corpus import CorpusChunk

    assert isinstance(chunk, CorpusChunk)
    data = chunk.model_dump()
    for bad in ({"chunk_id": "manual-pump-cent#p1-01"}, {"chunk_id": "pdf:other#p1-01"},
                {"source_format": "markdown"}, {"page_start": None}, {"char_count": 1},
                {"source_id": "other"}, {"pdf_path": "x.pdf"}):
        with pytest.raises(ValueError):
            pi.PdfChunk(**{**data, **bad})
    with pytest.raises(ValueError):  # the M3 schema itself still rejects PDF chunks (unchanged)
        CorpusChunk(**data)


# ---------------------------------------------------------------- 10-12: identity and deduplication


def test_matching_copy_takes_the_markdown_identity():
    report, _ = ingest(PUMP_LINES)
    identity = report.identity
    assert identity.kind == "copy" and identity.slug == identity.markdown_slug == "manual-pump-cent"
    assert identity.agreement >= CONFIG.min_copy_agreement
    assert "document ID SOP-TEST-PUMP-042 matches" in identity.reasons


def test_different_revision_stays_separate():
    revised = [[line.replace("4.2", "5.0") for line in PUMP_LINES[0]], *PUMP_LINES[1:]]
    report, chunks = ingest(revised)
    assert report.identity.kind == "revision" and report.identity.slug == "manual-pump-cent-rev-5-0"
    assert any("revision 5.0 != 4.2" in r for r in report.identity.reasons)
    assert all(c.source_id == "manual-pump-cent-rev-5-0" for c in chunks)
    dated = [[line.replace("14 January 2025", "02 March 2026") for line in PUMP_LINES[0]], *PUMP_LINES[1:]]
    assert ingest(dated)[0].identity.kind == "revision"


def test_unrelated_documents_stay_separate_even_with_the_same_file_name():
    other = [["Air Receiver Inspection Note", "DOCUMENT ID: NOTE-AIR-001", "Inspect the receiver drain monthly."]]
    report, chunks = ingest(other)  # file name manual-pump-cent.pdf, paired in index.json, different document ID
    assert report.identity.kind == "pdf_only" and report.identity.slug == "manual-pump-cent-pdf"
    assert any("!=" in r for r in report.identity.reasons)
    report, _ = ingest(other, name="air-receiver-note.pdf")
    assert report.identity.kind == "pdf_only" and report.identity.slug == "air-receiver-note"


def test_low_agreement_is_reported_as_ambiguous_not_merged():
    changed = [PUMP_LINES[0], ["8. TORQUE SPECIFICATIONS", "Completely different content about cooling towers and "
                               "chemical dosing schedules for the water treatment plant."]]
    report, _ = ingest(changed)
    assert report.identity.kind == "ambiguous" and report.identity.slug == "manual-pump-cent-pdf-unverified"
    assert report.identity.agreement < CONFIG.min_copy_agreement


def test_shared_document_id_and_second_copy_are_ambiguous():
    two = [markdown_doc(), markdown_doc(slug="manual-pump-cent-b", pdf_path=None)]
    assert ingest(PUMP_LINES, markdown=two)[0].identity.kind == "ambiguous"
    taken = set()
    first = ingest(PUMP_LINES, taken=taken)[0]
    second = ingest(PUMP_LINES, name="copy-of-pump.pdf", taken=taken)[0]
    assert first.identity.kind == "copy" and second.identity.kind == "ambiguous"
    assert second.identity.slug == "manual-pump-cent-pdf-duplicate"


def test_missing_document_id_needs_index_pairing_and_text_agreement():
    no_id = [[line for line in PUMP_LINES[0] if "DOCUMENT ID" not in line], *PUMP_LINES[1:]]
    paired = ingest(no_id)[0].identity
    assert paired.kind == "copy" and "paired in index.json" in paired.reasons[0]
    unpaired = ingest(no_id, name="scan-0042.pdf")[0].identity
    assert unpaired.kind == "pdf_only" and unpaired.slug == "scan-0042"


def test_build_skips_identical_files(tmp_path):
    a = write(tmp_path, "manual-pump-cent.pdf", PUMP_LINES)
    b = write(tmp_path, "copy.pdf", PUMP_LINES)
    build = pi.build_pdf_corpus([a, b], markdown=[markdown_doc()])
    statuses = sorted(d.status for d in build.documents)
    assert statuses == ["duplicate_file", "ok"] and build.copies_of_markdown() == {"manual-pump-cent"}


# ---------------------------------------------------------------- 13-14: retrieval with deduplication


AIR_NOTE = [["Air Receiver Inspection Note", "DOCUMENT ID: NOTE-AIR-001",
             "Drain the air receiver condensate valve every 7 days and record the drain log."]]


def markdown_retriever():
    import hashlib

    from capstone.schemas.corpus import CorpusChunk

    text = "Casing bolt and stud nuts M16 must be tightened to 145 Nm."
    chunk = CorpusChunk(chunk_id="manual-pump-cent#s8-01", doc_id="manual-pump-cent", source_id="manual-pump-cent",
                        chunk_index=0, section_number="8", part=1, title=markdown_doc().title, doc_ref=None,
                        category="equipment_manual", section_heading="8. TORQUE SPECIFICATIONS",
                        heading_path=["8. TORQUE SPECIFICATIONS"], asset_code="PUMP-CENT", asset_tags=[],
                        applies_to="asset_class", asset_codes_mentioned=[], asset_tags_mentioned=[],
                        source_format="markdown", source_path="manual-pump-cent.md", pdf_path=None, page_start=2,
                        page_end=2, text=text, char_count=len(text), overlap_chars=0, oversize=False,
                        content_sha256=hashlib.sha256(text.encode()).hexdigest())
    lexical = rt.RetrievalConfig(dense=rt.DenseConfig(enabled=False))
    return rt.HybridRetriever([chunk], config=lexical, registry=rt.load_asset_registry(
        ROOT / "data/plantguard/mock_api/assets.json"))


def combined_build(tmp_path):
    return pi.build_pdf_corpus([write(tmp_path, "manual-pump-cent.pdf", PUMP_LINES),
                                write(tmp_path, "air-receiver-note.pdf", AIR_NOTE)], markdown=[markdown_doc()])


def test_pdf_copies_never_appear_next_to_their_markdown_chunks(tmp_path):
    build = combined_build(tmp_path)
    result = pi.search_with_pdf(markdown_retriever(), pi.pdf_retriever(build), build,
                                "What torque do the M16 casing bolts need?")
    kinds = {e.source_id: e.chunk_id.startswith("pdf:") for e in result.evidence}
    assert kinds.get("manual-pump-cent") is False  # Markdown preferred
    assert not any(e.chunk_id.startswith("pdf:manual-pump-cent") for e in result.evidence)
    assert result.suppressed and all(slug == "manual-pump-cent" for _, slug in result.suppressed)
    assert [e.rank for e in result.evidence] == list(range(1, len(result.evidence) + 1))
    documents = [rt.doc_slug(e.chunk_id) for e in result.evidence]
    assert len({d for d in documents}) == len({(rt.doc_slug(e.chunk_id), e.chunk_id.startswith("pdf:"))
                                               for e in result.evidence})  # no document in both formats


def test_pdf_only_documents_stay_searchable(tmp_path):
    build = combined_build(tmp_path)
    result = pi.search_with_pdf(markdown_retriever(), pi.pdf_retriever(build), build,
                                "How often is the air receiver condensate drained?")
    assert result.evidence[0].chunk_id.startswith("pdf:air-receiver-note#p1-")
    assert result.evidence[0].source_reference.endswith("p. 1")
    alone = pi.pdf_retriever(build).retrieve("air receiver condensate drain")
    assert alone[0].doc_slug == "air-receiver-note" and alone[0].page_start == 1


# ---------------------------------------------------------------- 9: citation compatibility with P4


def test_pdf_chunk_ids_are_valid_p4_citations(tmp_path):
    build = combined_build(tmp_path)
    for chunk in build.chunks:
        assert ct.CITATION.fullmatch(f"[{chunk.chunk_id}]")
    retriever = pi.pdf_retriever(build)
    reranker = rr.Reranker(rr.RerankConfig(), lexical=retriever.config.lexical)
    torque = next(c for c in build.chunks if "145 Nm" in c.text)
    reply = reply_json(f"Casing bolt and stud nuts M16 must be tightened to 145 Nm [{torque.chunk_id}].",
                       [torque.chunk_id])
    config = an.AnswerConfig(min_lexical_score=0.5, prompt_path=ROOT / "prompts/rag.md")
    result = an.answer_question("What torque do the M16 casing bolts on PUMP-CENT-02 need?", retriever=retriever,
                                reranker=reranker, model=ScriptedModel([reply]), config=config)
    assert result.status == "answered", result.issues
    assert result.cited_ids == (torque.chunk_id,) and result.citations[0].doc_slug == "manual-pump-cent"
    assert f"p. {torque.page_start}" in result.citations[0].source_reference or "pp." in \
        result.citations[0].source_reference
    fabricated = reply_json("Casing bolt and stud nuts M16 must be tightened to 145 Nm [pdf:manual-pump-cent#p9-01].",
                            ["pdf:manual-pump-cent#p9-01"])
    rejected = an.answer_question("What torque do the M16 casing bolts on PUMP-CENT-02 need?", retriever=retriever,
                                  reranker=reranker, model=ScriptedModel([fabricated]), config=config)
    assert rejected.status == "abstained" and "fabricated_citation" in rejected.issues


# ---------------------------------------------------------------- 15: experimental index isolation


def test_experimental_index_config_refuses_the_markdown_collection_and_runtime_folder(tmp_path):
    markdown = load_index_config()
    with pytest.raises(pi.PdfIngestionError, match="runtime index folder"):
        pi.experimental_index_config(markdown.path, markdown=markdown)
    with pytest.raises(pi.PdfIngestionError, match="must differ"):
        pi.experimental_index_config(tmp_path, config=pi.PdfConfig(collection=markdown.collection),
                                     markdown=markdown)
    config = pi.experimental_index_config(tmp_path / "qdrant", markdown=markdown)
    assert config.collection == "plantguard_corpus_pdf" and config.path == tmp_path / "qdrant"


def test_experimental_collection_keeps_pdf_metadata_and_is_isolated(tmp_path):
    build = combined_build(tmp_path)
    config = pi.experimental_index_config(tmp_path / "qdrant")
    with open_client(config.path) as client:
        index = pi.build_experimental_index(client, config, FakeEmbedder(dimension=64), build)
        names = [c.name for c in client.get_collections().collections]
        assert names == ["plantguard_corpus_pdf"]
        points, _ = client.scroll(config.collection, limit=100, with_payload=True)
        assert len(points) == len(build.chunks)
        for point in points:
            assert point.payload["source_format"] == "pdf" and point.payload["page_start"] >= 1
            assert point.payload["chunk_id"].startswith("pdf:") and point.payload["corpus_sha256"] == build.sha256
        hits = index.search("air receiver condensate drain", top_k=3)
        assert hits[0].chunk_id.startswith("pdf:air-receiver-note") and hits[0].page_start == 1
        retriever = pi.pdf_retriever(build, index=index)
        assert retriever.search("air receiver drain").methods == ("dense", "lexical")
    with pytest.raises(pi.PdfIngestionError, match="no PDF chunks"):
        pi.build_experimental_index(None, config, FakeEmbedder(dimension=64), pi.PdfBuild())


# ---------------------------------------------------------------- configuration and report


def test_repository_pdf_config():
    config = pi.load_pdf_config()
    assert config.collection == "plantguard_corpus_pdf" and config.pdf_dir == ROOT / "data/plantguard/corpus/pdf"
    assert (config.min_copy_agreement, config.min_page_chars, config.min_printable_ratio) == (0.95, 20, 0.9)
    assert rt.load_retrieval_config().top_k == 8 and an.load_answer_config().evidence_top_k == 5  # P2/P4 still load


@pytest.mark.parametrize("data, message", [
    ({"collection": "Bad Name"}, "collection"), ({"min_copy_agreement": 0.2}, "min_copy_agreement"),
    ({"min_page_chars": -1}, "min_page_chars"), ({"min_printable_ratio": 2}, "min_printable_ratio"),
    ({"pdf_dir": ""}, "pdf_dir"), ({"ocr": True}, "unknown keys"), ([1], "mapping"),
])
def test_invalid_pdf_config_is_rejected(data, message):
    with pytest.raises(pi.PdfIngestionError, match=message):
        pi.parse_pdf_config(data)


def test_report_contains_counts_not_document_text(tmp_path):
    build = combined_build(tmp_path)
    report = pi.build_report(build)
    assert report["pdfs"] == 2 and report["status"] == {"ok": 2} and report["chunks"] == len(build.chunks)
    assert "145 Nm" not in str(report)
    assert pi.chunks_jsonl(build).count("\n") == len(build.chunks)


def test_header_metadata_handles_wrapped_ids_and_revisions_in_ids():
    meta = pi.header_metadata("CLASS: PUMP-CENT DOCUMENT\nID: SOP-MNT-PUMP-CENT-042 REVISION: 04 EFFECTIVE\n"
                              "DATE: 14 January 2025")
    assert (meta.doc_ref, meta.revision, meta.effective_date) == ("SOP-MNT-PUMP-CENT-042", "4", "14 january 2025")
    assert pi.header_metadata("**DOCUMENT ID:** VPW-SOP-HYD-0400-REV04").revision == "4"
    assert pi.slugify("Scan 0042 (final).pdf") == "scan-0042-final-pdf"
