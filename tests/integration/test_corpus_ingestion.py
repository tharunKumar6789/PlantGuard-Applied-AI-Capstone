"""M3 Phase 2 on the real PlantGuard corpus: offline, read-only (nothing is written to data/)."""

import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from capstone.rag.chunking import chunk_pages, parse_markdown
from capstone.rag.ingestion import build_corpus, load_index, load_ingestion_config, serialise, tokens
from capstone.rag.pdf_text import read_pdf_pages

ROOT = Path(__file__).resolve().parents[2]
CONFIG = load_ingestion_config()
CORPUS = CONFIG.corpus_dir
pytestmark = pytest.mark.skipif(not (CORPUS / "index.json").is_file(), reason="PlantGuard corpus not present")


def body(chunk):
    """Chunk text without the overlap repeated from the previous part."""
    return chunk.text[chunk.overlap_chars + 2:] if chunk.overlap_chars else chunk.text


@pytest.fixture(scope="module")
def build():
    return build_corpus(CONFIG)


@pytest.fixture(scope="module")
def index():
    return load_index(CORPUS)


def test_every_indexed_document_is_ingested_without_issues(build, index):
    assert [d.doc_id for d in build.documents] == [e.slug for e in index]
    assert len(build.documents) == 13
    assert build.issues == [] and build.duplicates == []


def test_chunk_ids_are_unique_and_well_formed(build):
    ids = [c.chunk_id for c in build.chunks]
    assert len(ids) == len(set(ids)) == len(build.chunks)
    for document in build.documents:
        mine = [c for c in build.chunks if c.doc_id == document.doc_id]
        assert [c.chunk_index for c in mine] == list(range(len(mine))) and len(mine) == document.chunk_count


def test_rebuild_is_byte_identical(build):
    assert serialise(build, CONFIG) == serialise(build_corpus(CONFIG), CONFIG)


def test_chunks_respect_the_size_limit(build):
    assert all(c.char_count <= CONFIG.chunking.max_chars and not c.oversize for c in build.chunks)
    assert all(c.overlap_chars <= CONFIG.chunking.overlap_chars for c in build.chunks)


def test_every_numbered_section_is_covered_without_loss(build, index):
    """Each section's lines all appear in its chunks, in order, and the chunks add nothing else.

    Lines can repeat only through the overlap or a repeated table header when a long table is split.
    """
    for entry in index:
        parsed = parse_markdown((CORPUS.parent / entry.markdown).read_text(encoding="utf-8"))
        for section in parsed.sections:
            expected = [line for b in section.blocks for line in b.text.splitlines()]
            parts = [c for c in build.chunks if c.doc_id == entry.slug and c.section_number == section.number]
            lines = [line for c in parts for line in body(c).splitlines() if line]
            assert set(lines) == set(expected), f"{entry.slug} section {section.number}"
            remaining = iter(lines)  # the section's lines occur in the chunks as an in-order subsequence
            assert all(any(line == seen for seen in remaining) for line in expected), \
                f"{entry.slug} section {section.number} order"


def test_every_chunk_line_comes_from_its_own_source_file(build):
    sources = {d.doc_id: {line.rstrip() for line in (ROOT / d.source_path).read_text(encoding="utf-8").splitlines()}
               for d in build.documents}  # chunk lines keep their text but not trailing spaces
    for chunk in build.chunks:
        assert all(line in sources[chunk.doc_id] for line in body(chunk).splitlines() if line), chunk.chunk_id
        overlap = chunk.text[:chunk.overlap_chars]
        assert overlap in (ROOT / chunk.source_path).read_text(encoding="utf-8"), chunk.chunk_id


def test_titles_and_categories_match_the_index(build, index):
    by_slug = {e.slug: e for e in index}
    for document in build.documents:
        entry = by_slug[document.doc_id]
        assert (document.title, document.category, document.title_in_file) == (entry.title, entry.section, entry.title)
        assert document.index_chars == entry.chars and document.doc_ref


def test_equipment_manuals_carry_their_asset_class_and_registry_tags(build):
    with (ROOT / "data/plantguard/mock_api/assets.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for document in build.documents:
        if document.doc_id.startswith("manual-"):
            code = document.doc_id.removeprefix("manual-").upper()
            assert document.asset_code == code and document.applies_to == "asset_class"
            assert document.asset_code_evidence == ["header", "slug", "title"]
            assert document.asset_tags == sorted(r["asset_tag"] for r in rows if r["asset_code"] == code)
            assert document.asset_tags
        else:
            assert document.asset_code is None and document.applies_to == "general" and document.asset_tags == []
    for chunk in build.chunks:
        document = next(d for d in build.documents if d.doc_id == chunk.doc_id)
        assert (chunk.asset_code, chunk.asset_tags, chunk.applies_to) == (
            document.asset_code, document.asset_tags, document.applies_to)


def test_every_chunk_has_a_valid_page_reference(build):
    for document in build.documents:
        assert document.pdf_page_count and document.chunks_with_pages == document.chunk_count
        assert document.pdf_token_agreement >= 0.99
    page_counts = {d.doc_id: d.pdf_page_count for d in build.documents}
    for chunk in build.chunks:
        assert 1 <= chunk.page_start <= chunk.page_end <= page_counts[chunk.doc_id]


def test_page_references_point_at_pages_containing_the_chunk_text(build):
    pages = {d.doc_id: read_pdf_pages(ROOT / d.pdf_path) for d in build.documents}
    for chunk in build.chunks:
        span = tokens(" ".join(pages[chunk.doc_id][chunk.page_start - 1:chunk.page_end]))
        body = tokens(chunk.text[chunk.overlap_chars:])
        first = body[:8]
        assert any(span[i:i + len(first)] == first for i in range(len(span))), chunk.chunk_id


def test_lockout_six_step_sequence_is_one_cited_section(build):
    steps = [c for c in build.chunks if c.doc_id == "lockout-tagout" and c.section_number == "3"]
    assert steps and steps[0].section_heading == "3.0 THE SIX-STEP ENERGY ISOLATION SEQUENCE"
    assert steps[0].heading_path[0] == "3.0 THE SIX-STEP ENERGY ISOLATION SEQUENCE"
    assert all(c.title == "Lockout/Tagout and Energy Isolation Standard" for c in steps)


def test_inputs_are_not_modified_by_ingestion(index):
    files = [CORPUS / "index.json"] + [CORPUS.parent / e.markdown for e in index] + [CORPUS.parent / e.pdf for e in index]
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    build_corpus(CONFIG)
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def test_no_golden_set_text_enters_the_corpus_outputs(build):
    """Reads the golden set in this test only (never in system code) to prove it is not in the outputs.

    A short expected answer can legitimately be a fact printed in a manual (a part number, say); such text
    is allowed only when it is in the source documents themselves.
    """
    golden = json.loads((ROOT / "data/plantguard/eval/golden_set.json").read_text(encoding="utf-8"))
    outputs = b"".join(serialise(build, CONFIG).values()).decode("utf-8").lower()
    sources = " ".join((ROOT / d.source_path).read_text(encoding="utf-8").lower() for d in build.documents)
    for item in golden:
        assert item["question"].lower() not in outputs and item["id"].lower() not in outputs
        assert item["expected"].lower() not in outputs or item["expected"].lower() in sources
        for phrase in item.get("must_not_contain", []):
            assert phrase.lower() not in outputs or phrase.lower() in sources
    titles = {d.title for d in build.documents}
    assert {c for item in golden for c in item["must_cite"]} <= titles  # citation keys are preserved exactly


@pytest.mark.parametrize("slug", ["lockout-tagout", "manual-pump-cent", "permit-to-work", "manual-chiller"])
def test_pdf_chunker_on_real_pdfs(slug):
    pages = read_pdf_pages(CORPUS / "pdf" / f"{slug}.pdf")
    chunks = chunk_pages(pages, CONFIG.chunking)
    assert chunks == chunk_pages(pages, CONFIG.chunking)
    assert all(len(c.text) <= CONFIG.chunking.max_chars for c in chunks)
    assert chunks[0].page_start == 1 and chunks[-1].page_end == len(pages)
    assert [c.page_start for c in chunks] == sorted(c.page_start for c in chunks)
    rebuilt = [w for c in chunks for w in c.text[c.overlap_chars:].split()]
    assert rebuilt == " ".join(pages).split()


def test_check_mode_writes_nothing(tmp_path):
    config_file = tmp_path / "rag.yaml"
    config_file.write_text(
        (ROOT / "configs/rag.yaml").read_text(encoding="utf-8").replace(
            "output_dir: data/processed/plantguard", f"output_dir: {tmp_path.as_posix()}/out"), encoding="utf-8")
    result = subprocess.run([sys.executable, str(ROOT / "scripts/ingest_corpus.py"), "--check", "--config",
                             str(config_file)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert result.returncode == 1 and "outputs differ" in result.stdout
    assert not (tmp_path / "out").exists()
    written = subprocess.run([sys.executable, str(ROOT / "scripts/ingest_corpus.py"), "--config", str(config_file)],
                             cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert written.returncode == 0 and "documents 13/13, chunks" in written.stdout
    again = subprocess.run([sys.executable, str(ROOT / "scripts/ingest_corpus.py"), "--check", "--config",
                            str(config_file)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert again.returncode == 0 and "outputs up to date" in again.stdout
