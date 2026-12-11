"""M4 P5 on the real corpus PDFs: experimental PDF ingestion, deduplication and isolation. Offline.

PDF chunks are indexed only in TEMPORARY folders with FakeEmbedder; runtime/qdrant and the Markdown corpus files are
never written (checked by hashing them before and after). Values are regression guards for the offline evaluation,
not Gemini retrieval accuracy.
"""

import hashlib
from pathlib import Path

import pytest

from capstone.rag import pdf_ingestion as pi
from capstone.rag.index import load_corpus_chunks, load_index_config
from evaluation import pdf_ingestion_eval as ev
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
REAL = load_index_config()
pytestmark = [pytest.mark.skipif(not (ROOT / "data/plantguard/corpus/pdf").is_dir(), reason="corpus PDFs missing"), pg.requires("corpus", "asset_classes", "ingestion_report")]
PROTECTED = [ROOT / "runtime/qdrant", ROOT / "data/processed/plantguard", ROOT / "data/plantguard/corpus"]


def fingerprint() -> dict[str, str]:
    files = sorted(p for folder in PROTECTED if folder.exists() for p in folder.rglob("*") if p.is_file())
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


@pytest.fixture(scope="module")
def run(request):
    before = fingerprint()
    opened = []
    real_open = ev.open_client

    def spy(path):
        opened.append(Path(path).resolve())
        return real_open(path)

    ev.open_client = spy
    try:
        report = ev.evaluate_dev()
    finally:
        ev.open_client = real_open
    return report, before, fingerprint(), opened


def test_all_corpus_pdfs_are_extracted_with_pages_and_metadata(run):
    ingestion = run[0]["ingestion"]
    assert ingestion["pdfs"] == 13 and ingestion["status"] == {"ok": 13}
    assert ingestion["pages"] == 106 and ingestion["page_status"] == {"text": 106}
    chunks = ingestion["chunks"]
    assert chunks == 78
    completeness = ingestion["metadata_completeness"]
    for field in ("chunk_id", "doc_id", "source_path", "source_format_pdf", "page_start", "title", "doc_ref"):
        assert completeness[field] == f"{chunks}/{chunks}", field
    assert completeness["asset_code_on_manual_chunks"] == 48 and completeness["manual_chunks"] == "48/78"


def test_every_pdf_chunk_is_on_its_stated_pages_and_matches_markdown(run):
    report = run[0]
    assert report["traceability"]["pages_confirmed"] == report["traceability"]["chunks"] == 78
    assert report["markdown_parity"] == {"markdown_chunks": 135, "found_in_pdf": 135,
                                         "same_pages_as_m3_page_references": 135}


def test_every_corpus_pdf_is_identified_as_a_copy_of_its_markdown_document(run):
    identities = run[0]["ingestion"]["identities"]
    assert len(identities) == 13
    for file, identity in identities.items():
        assert identity["kind"] == "copy" and identity["agreement"] >= 0.95, file
        assert Path(file).stem == identity["slug"] == identity["markdown_slug"]


def test_combined_retrieval_never_counts_a_document_twice(run):
    combined = run[0]["retrieval"]["combined"]
    assert combined["documents_in_both_formats"] == 0 and combined["pdf_chunks_kept"] == 0
    assert combined["pdf_copies_suppressed"] > 0  # PDF copies found, recorded for audit, not used as evidence


def test_pdf_only_retrieval_and_answers_work_offline(run):
    retrieval, answers = run[0]["retrieval"], run[0]["answers_over_pdf_index"]
    assert retrieval["pdf_only"]["correct_manual_first"] == "16/16"
    assert retrieval["pdf_only"]["hit@5"] == "26/28" and retrieval["markdown"]["hit@5"] == "27/28"
    answered = answers["statuses"]["answered"]
    assert answered > 0 and answers["answers_citing_only_pdf_chunks"] == answered
    assert answers["answers_with_page_references"] == answered


def test_synthetic_scenarios(run):
    rows = {row["scenario"]: row for row in run[0]["scenarios"]}
    assert rows["matching copy"]["identity"] == "copy" and rows["matching copy"]["slug"] == "syn-test-manual"
    assert rows["different revision"]["identity"] == "revision"
    assert rows["unrelated, same file name"]["identity"] == "pdf_only"
    assert rows["unrelated, same file name"]["slug"] != "syn-test-manual"
    assert rows["PDF-only document"]["identity"] == "pdf_only" and rows["PDF-only document"]["chunks"] == 1
    assert rows["empty middle page"]["page_status"] == {"text": 2, "empty": 1}
    assert rows["empty middle page"]["pages_of_chunks"] == [(1, 3)]
    for name, status in (("image-only (scanned)", "image_only"), ("garbled text", "garbled"),
                         ("malformed", "failed"), ("encrypted", "failed")):
        assert rows[name]["status"] == status and rows[name]["chunks"] == 0, name


def test_experimental_index_is_isolated(run):
    report, before, after, opened = run
    index = report["experimental_index"]
    assert index["collection"] == "plantguard_corpus_pdf" and index["collections_in_folder"] == [
        "plantguard_corpus_pdf"] and index["points"] == 78
    assert opened and REAL.path.resolve() not in opened  # runtime/qdrant never opened
    assert after == before  # runtime index, Markdown corpus files and processed chunks byte-identical
    assert report["setup"]["paid_calls"] == 0 and report["setup"]["golden_cases_run"] == 0


def test_markdown_corpus_is_unchanged_and_still_primary():
    chunks, _ = load_corpus_chunks(REAL)  # SHA-256 still matches ingestion_report.json
    assert len(chunks) == 135 and {c.source_format for c in chunks} == {"markdown"}
    assert not any(c.chunk_id.startswith("pdf:") for c in chunks)
    build = pi.build_pdf_corpus()
    assert {c.source_id for c in build.chunks} <= {c.source_id for c in chunks}  # every PDF is a known document


def test_pdf_build_is_deterministic():
    first, second = pi.build_pdf_corpus(), pi.build_pdf_corpus()
    assert first.sha256 == second.sha256 and [c.chunk_id for c in first.chunks] == [c.chunk_id for c in second.chunks]
