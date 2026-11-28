"""M4 P5 offline evaluation of experimental PDF ingestion (development data only).

    python -m evaluation.pdf_ingestion_eval [--out evaluation/reports/pdf_ingestion_dev]

* Ingestion of every PDF in ``pdf.pdf_dir``: statuses, pages, empty/failed pages, chunks, metadata completeness.
* Page traceability: each PDF chunk's text is located on the pages it claims (M3 ``PageLocator``).
* Markdown parity: share of the 135 Markdown chunks whose text is found in the matching PDF.
* Document identity / deduplication on the real PDFs, plus synthetic scenarios (copy, other revision, unrelated,
  PDF-only, image-only, empty page, garbled, malformed).
* Retrieval on the 36 development questions with TEMPORARY FakeEmbedder collections: Markdown vs PDF-only, and the
  combined search (documents counted once).
* Answers over the PDF index with the deterministic extractive fake: citations validated and page-traceable.

No API call, no real embedding, no runtime index; the golden set is only checksum-verified (``load_dev``). Report
counts only; no document text is written to the report.
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import json
import sys
import tempfile
import zlib
from collections import Counter
from pathlib import Path
from typing import Any

from capstone.rag import answer as an
from capstone.rag import pdf_ingestion as pi
from capstone.rag import pdf_text as pt
from capstone.rag import rerank as rr
from capstone.rag import retrieval as rt
from capstone.rag.answer_models import ExtractiveFakeModel
from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client
from capstone.rag.ingestion import PageLocator, load_asset_registry, load_ingestion_config
from evaluation import metrics as m
from evaluation import rag_eval as r

REPORT_DIR = Path("evaluation/reports/pdf_ingestion_dev")


# ---------------------------------------------------------------------- synthetic PDFs (no plant documents)


def synthetic_pdf(pages: list[list[str] | bytes], *, encrypt: bool = False) -> bytes:
    """Minimal ReportLab-style PDF (Flate + ASCII85 content streams), as in tests/unit/corpus_helpers.make_pdf."""
    objects: dict[int, bytes] = {1: b"<< /Type /Catalog /Pages 2 0 R >>"}
    kids, next_id = [], 3
    for page in pages:
        stream = page if isinstance(page, bytes) else b"\n".join(
            [b"BT /F1 10 Tf 12 TL 72 720 Td"] + [b"(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(
                ")", "\\)").encode("cp1252") + b") Tj T*" for line in page] + [b"ET"])
        data = base64.a85encode(zlib.compress(stream)) + b"~>"
        objects[next_id] = (b"<< /Length " + str(len(data)).encode() + b" /Filter [ /ASCII85Decode /FlateDecode ] >>"
                            b"\nstream\n" + data + b"\nendstream")
        objects[next_id + 1] = b"<< /Type /Page /Parent 2 0 R /Contents " + str(next_id).encode() + b" 0 R >>"
        kids.append(next_id + 1)
        next_id += 2
    objects[2] = b"<< /Type /Pages /Kids [ " + b" ".join(f"{k} 0 R".encode() for k in kids) + b" ] >>"
    out = b"%PDF-1.4\n" + b"".join(f"{n} 0 obj\n".encode() + objects[n] + b"\nendobj\n" for n in sorted(objects))
    return out + b"trailer\n<< /Root 1 0 R" + (b" /Encrypt 9 0 R" if encrypt else b"") + b" >>\n%%EOF\n"


_HEAD = ["Synthetic Test Manual (PUMP-CENT)", "DOCUMENT ID: SYN-TEST-001", "REVISION: 1.0",
         "EFFECTIVE DATE: 01 January 2026"]
_BODY = ["1. TORQUE SPECIFICATIONS", "Test bolts must be tightened to 50 Nm with a calibrated wrench.",
         "2. INSPECTION", "Inspect the test coupling every 500 running hours and record the result."]


def scenarios(config: pi.PdfConfig) -> list[dict[str, Any]]:
    ingestion = load_ingestion_config()
    registry = load_asset_registry(ingestion.asset_classes_path, ingestion.assets_path)
    markdown = [pi.MarkdownDocument("syn-test-manual", _HEAD[0], "equipment_manual", "SYN-TEST-001", "1.0",
                                    "01 january 2026", "\n".join(_HEAD + _BODY), "syn-test-manual.pdf")]
    cases = {
        "matching copy": ("syn-test-manual.pdf", synthetic_pdf([_HEAD, _BODY])),
        "different revision": ("syn-test-manual-r2.pdf", synthetic_pdf([[*_HEAD[:2], "REVISION: 2.0", _HEAD[3]],
                                                                         _BODY])),
        "unrelated, same file name": ("syn-test-manual.pdf", synthetic_pdf([["Other Note", "DOCUMENT ID: OTHER-9",
                                                                              "Unrelated text about lighting."]])),
        "PDF-only document": ("lighting-note.pdf", synthetic_pdf([["Lighting Note", "DOCUMENT ID: LIGHT-1",
                                                                    "Replace lamps every 2000 hours."]])),
        "empty middle page": ("syn-test-manual.pdf", synthetic_pdf([_HEAD, [], _BODY])),
        "image-only (scanned)": ("scan.pdf", synthetic_pdf([b"q 600 0 0 800 0 0 cm /Im1 Do Q"] * 2)),
        "garbled text": ("garbled.pdf", synthetic_pdf([b"BT (" + bytes([0x81, 0x8D, 0x8F, 0x90, 0x9D] * 12)
                                                       + b") Tj ET"])),
        "malformed": ("broken.pdf", b"%PDF-1.4\nthis is not a PDF body\n"),
        "encrypted": ("locked.pdf", synthetic_pdf([_HEAD], encrypt=True)),
    }
    rows = []
    for name, (file_name, data) in cases.items():
        report, chunks = pi.ingest_pdf(data, file_name=file_name, rel_path=file_name, markdown=markdown,
                                       config=config, chunking=ingestion.chunking, registry=registry, taken=set())
        rows.append({"scenario": name, "status": report.status, "page_status": report.page_status,
                     "identity": report.identity.kind if report.identity else None,
                     "slug": report.identity.slug if report.identity else None, "chunks": len(chunks),
                     "pages_of_chunks": sorted({(c.page_start, c.page_end) for c in chunks}),
                     "issues": list(report.issues), "error": report.error})
    return rows


# ---------------------------------------------------------------------- evaluation


def _traceability(build: pi.PdfBuild, config: pi.PdfConfig, root: Path) -> dict[str, Any]:
    traced = total = 0
    failures = []
    by_file: dict[str, list] = {}
    for chunk in build.chunks:
        by_file.setdefault(chunk.source_path, []).append(chunk)
    for rel, chunks in by_file.items():
        pages = [p.text if p.status == "text" else "" for p in pi.analyse_pdf((root / rel).read_bytes(), config)]
        locator = PageLocator(pages)
        for chunk in chunks:
            total += 1
            found = locator.locate(chunk.text)
            if found and (found[0], found[1]) == (chunk.page_start, chunk.page_end):
                traced += 1
            else:
                failures.append(chunk.chunk_id)
    return {"chunks": total, "pages_confirmed": traced, "mismatches": failures}


def _parity(build: pi.PdfBuild, markdown_chunks, config: pi.PdfConfig, root: Path) -> dict[str, Any]:
    pdf_pages: dict[str, list[str]] = {}
    for doc in build.documents:
        if doc.identity and doc.identity.kind == "copy":
            pdf_pages[doc.identity.slug] = [p.text if p.status == "text" else "" for p in
                                            pi.analyse_pdf((root / doc.file).read_bytes(), config)]
    located = same_pages = 0
    for chunk in markdown_chunks:
        pages = pdf_pages.get(chunk.source_id)
        found = PageLocator(pages).locate(chunk.text) if pages else None
        if found:
            located += 1
            same_pages += (found[0], found[1]) == (chunk.page_start, chunk.page_end)
    return {"markdown_chunks": len(markdown_chunks), "found_in_pdf": located,
            "same_pages_as_m3_page_references": same_pages}


def evaluate_dev(*, root: Path | None = None) -> dict[str, Any]:
    from capstone.rag.ingestion import PROJECT_ROOT

    base = Path(root) if root is not None else PROJECT_ROOT
    config = pi.load_pdf_config(root=base)
    build = pi.build_pdf_corpus(config=config, root=base)
    report: dict[str, Any] = {"ingestion": pi.build_report(build)}
    report["traceability"] = _traceability(build, config, base)
    index_config = load_index_config(root=base)
    golden = r.load_golden(root=root)
    dev = r.load_dev(golden=golden, root=root)
    title_to_slug = r.load_corpus(root=root).title_to_slug

    with tempfile.TemporaryDirectory(prefix="p5_eval_") as tmp:
        md_config = dataclasses.replace(index_config, path=Path(tmp) / "markdown")
        md_chunks, sha = load_corpus_chunks(md_config)
        report["markdown_parity"] = _parity(build, md_chunks, config, base)
        embedder = FakeEmbedder(dimension=load_embedding_config(root=root).dimension)
        with open_client(md_config.path) as md_client:
            md_index = CorpusIndex(md_client, md_config, embedder)
            md_index.build(md_chunks, sha)
            pdf_config = pi.experimental_index_config(Path(tmp) / "pdf", config=config, markdown=index_config)
            with open_client(pdf_config.path) as pdf_client:
                pdf_index = pi.build_experimental_index(pdf_client, pdf_config, embedder, build)
                collections = [c.name for c in pdf_client.get_collections().collections]
                markdown = rt.HybridRetriever.from_config(index=md_index, root=root)
                pdf = pi.pdf_retriever(build, index=pdf_index, root=root)
                report["experimental_index"] = {"collection": pdf_config.collection, "collections_in_folder":
                                                collections, "points": pdf_client.count(pdf_config.collection,
                                                                                        exact=True).count,
                                                "temporary_folder": True}
                report["retrieval"] = _retrieval(dev, title_to_slug, markdown, pdf, build)
                report["answers_over_pdf_index"] = _answers(dev, pdf, base)
    report["scenarios"] = scenarios(config)
    report["setup"] = {"dataset": "development (rag_dev.jsonl), 36 cases", "golden_cases_run": 0, "paid_calls": 0,
                       "embeddings": "FakeEmbedder (offline) in temporary folders", "runtime_index_opened": False,
                       "note": "Mechanics only; not Gemini retrieval accuracy."}
    return report


def _retrieval(dev, title_to_slug, markdown, pdf, build) -> dict[str, Any]:
    rows = {"markdown": Counter(), "pdf_only": Counter()}
    both_formats = suppressed = kept_pdf = 0
    asset_cases = relevant_cases = 0
    for case in dev:
        relevant = [title_to_slug[t] for t in case.key.must_cite]
        expected = r.manual_slug(case.key.expected_asset_code) if (
            case.key.expected_asset_code and case.key.asset_variant != "invalid_tag"
            and case.key.category in ("factual", "multi_hop")) else None
        asset_cases += expected is not None
        relevant_cases += bool(relevant)
        for name, retriever in (("markdown", markdown), ("pdf_only", pdf)):
            ids = [e.chunk_id for e in retriever.retrieve(case.query.question, top_k=8)]
            if expected:
                rows[name]["correct_manual_first"] += int(m.correct_manual_first(ids, expected) or 0)
            if relevant:
                rows[name]["hit@5"] += int(m.hit_at_k(ids, relevant, 5) or 0)
                rows[name]["recall@8_sum"] += m.recall_at_k(ids, relevant, 8) or 0
        combined = pi.search_with_pdf(markdown, pdf, build, case.query.question)
        documents = Counter(rt.doc_slug(e.chunk_id) for e in combined.evidence if e.chunk_id.startswith("pdf:"))
        markdown_docs = {rt.doc_slug(e.chunk_id) for e in combined.evidence if not e.chunk_id.startswith("pdf:")}
        both_formats += len(set(documents) & markdown_docs)
        suppressed += len(combined.suppressed)
        kept_pdf += sum(documents.values())
    out = {}
    for name, counts in rows.items():
        out[name] = {"correct_manual_first": f"{counts['correct_manual_first']}/{asset_cases}",
                     "hit@5": f"{counts['hit@5']}/{relevant_cases}",
                     "recall@8": round(counts["recall@8_sum"] / relevant_cases, 3)}
    out["combined"] = {"questions": len(dev), "documents_in_both_formats": both_formats,
                       "pdf_copies_suppressed": suppressed, "pdf_chunks_kept": kept_pdf}
    return out


def _answers(dev, pdf, root: Path) -> dict[str, Any]:
    reranker = rr.Reranker(rr.load_rerank_config(root=root), lexical=pdf.config.lexical)
    config = an.load_answer_config(root=root)
    prompt = an.load_rag_prompt(config.prompt_path)
    statuses, cited, with_pages = Counter(), 0, 0
    facts = Counter()
    for case in dev:
        result = an.answer_question(case.query.question, retriever=pdf, reranker=reranker,
                                    model=ExtractiveFakeModel(), config=config, prompt=prompt)
        statuses[result.status] += 1
        if result.status == "answered":
            cited += all(c.chunk_id.startswith("pdf:") for c in result.citations)
            with_pages += all(" p. " in c.source_reference or " pp. " in c.source_reference
                              for c in result.citations)
            if case.key.expected_behaviour == "answer":
                identifiers, numbers = r.facts(case.key.expected)
                total = len(identifiers) + len(numbers)
                found = sum(i.lower() in result.text.lower() for i in identifiers) + sum(
                    r._number_in(n, result.text) for n in numbers)
                facts["all" if total and found == total else "partial" if found else "none"] += 1
    return {"statuses": dict(statuses), "answers_citing_only_pdf_chunks": cited,
            "answers_with_page_references": with_pages, "answer_case_facts": dict(facts)}


def report_markdown(report: dict[str, Any]) -> str:
    ing = report["ingestion"]
    lines = ["# M4 P5 PDF ingestion evaluation (offline)", "",
             "Development data and synthetic fixtures only; FakeEmbedder in temporary folders; no API calls.",
             "Mechanics only - not Gemini retrieval accuracy.", "",
             f"- PDFs: {ing['pdfs']} {ing['status']}; pages {ing['pages']} {ing['page_status']}; chunks {ing['chunks']}",
             f"- Metadata completeness: {ing['metadata_completeness']}",
             f"- Page traceability: {report['traceability']['pages_confirmed']}/{report['traceability']['chunks']} "
             f"chunks located on their stated pages",
             f"- Markdown parity: {report['markdown_parity']}",
             f"- Identities: {Counter(v['kind'] for v in ing['identities'].values())}",
             f"- Experimental index: {report['experimental_index']}",
             f"- Retrieval (36 dev questions): {report['retrieval']}",
             f"- Answers over the PDF index (extractive fake): {report['answers_over_pdf_index']}", "",
             "| Scenario | Status | Identity | Chunks | Pages | Issues |", "|---|---|---|---|---|---|"]
    for row in report["scenarios"]:
        lines.append(f"| {row['scenario']} | {row['status']} | {row['identity'] or ''} | {row['chunks']} | "
                     f"{row['page_status']} | {'; '.join(row['issues']) or row['error'] or ''} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M4 P5 offline PDF ingestion evaluation (development data only)")
    parser.add_argument("--out", type=Path, default=REPORT_DIR)
    args = parser.parse_args(argv)
    report = evaluate_dev()
    out = args.out if args.out.is_absolute() else r.PROJECT_ROOT / args.out
    out.mkdir(parents=True, exist_ok=True)
    (out / "pdf_ingestion_eval.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str),
                                                 encoding="utf-8")
    (out / "pdf_ingestion_eval.md").write_text(report_markdown(report), encoding="utf-8")
    print(report_markdown(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
