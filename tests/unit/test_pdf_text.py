"""M3 Phase 2: the standard-library PDF text reader (offline, synthetic PDFs only)."""

import zlib

import pytest

from capstone.rag.pdf_text import PdfTextError, extract_pages, read_pdf_pages
from corpus_helpers import make_pdf


@pytest.mark.parametrize("filters", [("ASCII85Decode", "FlateDecode"), ("FlateDecode",), ("ASCII85Decode",), ()])
def test_pages_are_extracted_in_order_for_each_supported_encoding(filters):
    data = make_pdf([["Page one, line one", "line two"], ["Page two"]], filters=filters)
    assert extract_pages(data) == ["Page one, line one\nline two", "Page two"]


def test_nested_page_tree_keeps_page_order():
    data = make_pdf([["first"], ["second"], ["third"]], nested=True)
    assert extract_pages(data) == ["first", "second", "third"]


def test_escapes_parentheses_and_winansi_characters():
    data = make_pdf([["Pump (P-101) \\ back-slash", "Temp 38 – 66 °C"]])
    assert extract_pages(data) == ["Pump (P-101) \\ back-slash\nTemp 38 – 66 °C"]


def test_octal_escapes_tj_arrays_hex_strings_and_quote_operator():
    stream = b"BT (A\\101\\102) Tj T* [(Hel) -20 (lo)] TJ T* <576F726C64> Tj (next) ' ET"
    assert extract_pages(make_pdf([stream], filters=())) == ["AAB\nHello\nWorld\nnext"]


def test_comments_and_line_continuations_in_content_streams():
    stream = b"BT % a comment (not text) Tj\n(split \\\nline) Tj ET"
    assert extract_pages(make_pdf([stream], filters=())) == ["split line"]


def test_read_pdf_pages_reads_from_disk(tmp_path):
    path = tmp_path / "doc.pdf"
    path.write_bytes(make_pdf([["hello"]]))
    assert read_pdf_pages(path) == ["hello"]


@pytest.mark.parametrize("data, message", [
    (b"not a pdf", "missing %PDF- header"),
    (make_pdf([["x"]], encrypt=True), "encrypted"),
    (b"%PDF-1.4\n%%EOF", "no PDF objects"),
    (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer << >>", "catalog not found"),
    (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer << /Root 1 0 R >>", "page tree not found"),
    (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [ ] >>\n"
     b"endobj\ntrailer << /Root 1 0 R >>", "has no pages"),
    (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages >>\nendobj\n"
     b"trailer << /Root 1 0 R >>", "no /Kids"),
    (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [ 2 0 R ] >>\n"
     b"endobj\ntrailer << /Root 1 0 R >>", "invalid page tree"),
    (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog", "not terminated"),
])
def test_unsupported_or_malformed_files_raise_instead_of_returning_partial_text(data, message):
    with pytest.raises(PdfTextError, match=message):
        extract_pages(data)


def test_unsupported_filter_is_rejected():
    data = make_pdf([["x"]], filters=())
    data = data.replace(b"<< /Length", b"<< /Filter /DCTDecode /Length", 1)
    with pytest.raises(PdfTextError, match="unsupported stream filter DCTDecode"):
        extract_pages(data)


def test_corrupt_compressed_stream_is_rejected():
    good = zlib.compress(b"BT (x) Tj ET")
    original = make_pdf([b"BT (x) Tj ET"], filters=("FlateDecode",))
    assert good in original
    data = original.replace(good, b"\x00" * len(good))
    with pytest.raises(PdfTextError, match="invalid Flate data"):
        extract_pages(data)


def test_truncated_stream_and_missing_length_are_rejected():
    data = make_pdf([["hello world"]], filters=())
    with pytest.raises(PdfTextError, match="truncated"):
        extract_pages(data.replace(b"/Length ", b"/Length 9", 1))
    with pytest.raises(PdfTextError, match="no direct /Length"):
        extract_pages(data.replace(b"/Length ", b"/Len ", 1))


def test_unterminated_string_is_rejected():
    with pytest.raises(PdfTextError, match="unterminated string"):
        extract_pages(make_pdf([b"BT (never closed Tj ET"], filters=()))


def test_page_with_missing_content_stream_is_rejected():
    data = make_pdf([["x"]], filters=()).replace(b"/Contents 3 0 R", b"/Contents 77 0 R")
    with pytest.raises(PdfTextError, match="missing content stream"):
        extract_pages(data)
