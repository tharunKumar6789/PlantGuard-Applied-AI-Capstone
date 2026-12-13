# M4 P5 PDF ingestion evaluation (offline)

Development data and synthetic fixtures only; FakeEmbedder in temporary folders; no API calls.
Mechanics only - not Gemini retrieval accuracy.

- PDFs: 13 {'ok': 13}; pages 106 {'text': 106}; chunks 78
- Metadata completeness: {'chunk_id': '78/78', 'doc_id': '78/78', 'source_path': '78/78', 'source_format_pdf': '78/78', 'page_start': '78/78', 'title': '78/78', 'doc_ref': '78/78', 'heading_path': '67/78', 'asset_code_on_manual_chunks': 48, 'manual_chunks': '48/78'}
- Page traceability: 78/78 chunks located on their stated pages
- Markdown parity: {'markdown_chunks': 135, 'found_in_pdf': 135, 'same_pages_as_m3_page_references': 135}
- Identities: Counter({'copy': 13})
- Experimental index: {'collection': 'plantguard_corpus_pdf', 'collections_in_folder': ['plantguard_corpus_pdf'], 'points': 78, 'temporary_folder': True}
- Retrieval (36 dev questions): {'markdown': {'correct_manual_first': '16/16', 'hit@5': '27/28', 'recall@8': 0.917}, 'pdf_only': {'correct_manual_first': '16/16', 'hit@5': '26/28', 'recall@8': 0.887}, 'combined': {'questions': 36, 'documents_in_both_formats': 0, 'pdf_copies_suppressed': 720, 'pdf_chunks_kept': 0}}
- Answers over the PDF index (extractive fake): {'statuses': {'answered': 15, 'abstained': 12, 'refused': 9}, 'answers_citing_only_pdf_chunks': 15, 'answers_with_page_references': 15, 'answer_case_facts': {'all': 8, 'none': 3, 'partial': 3}}

| Scenario | Status | Identity | Chunks | Pages | Issues |
|---|---|---|---|---|---|
| matching copy | ok | copy | 1 | {'text': 2} |  |
| different revision | ok | revision | 1 | {'text': 2} |  |
| unrelated, same file name | ok | pdf_only | 1 | {'text': 1} |  |
| PDF-only document | ok | pdf_only | 1 | {'text': 1} |  |
| empty middle page | ok | copy | 1 | {'text': 2, 'empty': 1} | 1 empty page(s) |
| image-only (scanned) | image_only |  | 0 | {'image_only': 2} | 2 image-only page(s); no extractable text (no OCR): not ingested |
| garbled text | garbled |  | 0 | {'garbled': 1} | 1 garbled page(s); no extractable text (no OCR): not ingested |
| malformed | failed |  | 0 | {} | no PDF objects found |
| encrypted | failed |  | 0 | {} | encrypted PDFs are not supported |
