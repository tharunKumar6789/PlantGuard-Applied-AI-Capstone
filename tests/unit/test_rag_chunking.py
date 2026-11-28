"""M3 Phase 2: deterministic, structure-aware chunking (offline)."""

import pytest

from capstone.rag.chunking import (
    SEPARATOR,
    ChunkingConfig,
    ChunkingError,
    chunk_markdown,
    chunk_pages,
    chunk_section,
    parse_markdown,
)

SMALL = ChunkingConfig(max_chars=300, overlap_chars=80)


def paragraph(label: str, sentences: int = 4) -> str:
    return " ".join(f"{label} sentence {i} explains a maintenance step in detail." for i in range(sentences))


def long_section_doc() -> str:
    return "\n".join([
        "# Long Manual", "", "## 1. INTRODUCTION", paragraph("Intro", 2), "",
        "## 2. PROCEDURE", paragraph("Alpha"), "", paragraph("Beta"), "",
        "### 2.1 Subsection", paragraph("Gamma"), "", paragraph("Delta"), "",
        "## 3. END", "Short closing text.",
    ])


# ---------------------------------------------------------------- configuration

@pytest.mark.parametrize("kwargs", [
    {"max_chars": 199}, {"max_chars": True}, {"max_chars": 1500.0}, {"overlap_chars": -1},
    {"max_chars": 400, "overlap_chars": 201}, {"overlap_chars": "200"},
])
def test_invalid_chunking_config_is_rejected(kwargs):
    with pytest.raises(ValueError):
        ChunkingConfig(**kwargs)


def test_default_chunking_config_matches_the_phase1_design():
    assert ChunkingConfig() == ChunkingConfig(max_chars=1500, overlap_chars=200)


# ---------------------------------------------------------------- parsing

def test_title_preamble_and_numbered_sections_are_recognised():
    parsed = parse_markdown("# My Title\n\n**DOCUMENT ID:** X-1\n\n## 1. ONE\ntext\n### 1.1 sub\n## 2.0 TWO\nmore\n")
    assert parsed.title == "My Title"
    assert [s.number for s in parsed.sections] == ["0", "1", "2"]
    assert parsed.preamble.blocks[0].text == "**DOCUMENT ID:** X-1"
    assert parsed.sections[1].heading == "1. ONE"
    assert parsed.sections[2].heading == "2.0 TWO"


def test_heading_levels_do_not_matter_only_numbering():
    a = parse_markdown("# T\n## 1. A\nx\n## 2. B\ny\n")
    b = parse_markdown("# T\n#### 1. A\nx\n### 2. B\ny\n")
    assert [s.number for s in a.sections] == [s.number for s in b.sections] == ["1", "2"]


def test_heading_paths_follow_subsections_and_unnumbered_headings():
    parsed = parse_markdown("# T\n## 4. LIMITS\nintro\n### Table 4.1: Values\n| a | b |\n| --- | --- |\n"
                            "| 1 | 2 |\n## 5. PM\n### 5.1 Routine\ninspect\n#### Checklist:\nitem\n")
    by_text = {b.text: b.heading_path for s in parsed.sections for b in s.blocks}
    assert by_text["intro"] == ("4. LIMITS",)
    assert by_text["| a | b |\n| --- | --- |\n| 1 | 2 |"] == ("4. LIMITS", "Table 4.1: Values")
    assert by_text["inspect"] == ("5. PM", "5.1 Routine")
    assert by_text["item"] == ("5. PM", "5.1 Routine", "Checklist")


def test_tables_and_paragraphs_become_separate_blocks():
    parsed = parse_markdown("## 1. A\nbefore\n| x |\n| --- |\nafter\n")
    kinds = [(b.kind, b.text) for b in parsed.sections[0].blocks]
    assert kinds == [("heading", "## 1. A"), ("paragraph", "before"), ("table", "| x |\n| --- |"),
                     ("paragraph", "after")]


def test_horizontal_rules_crlf_and_bom_do_not_change_the_result():
    text = "# T\n\n## 1. A\nline one\n\n---\n\n## 2. B\nline two\n"
    variant = "﻿" + text.replace("\n", "\r\n")
    assert parse_markdown(text) == parse_markdown(variant)
    assert all("---" not in b.text for s in parse_markdown(text).sections for b in s.blocks)


def test_repeated_section_number_is_malformed():
    with pytest.raises(ChunkingError, match="section number 2"):
        parse_markdown("# T\n## 2. A\nx\n## 2. B\ny\n")


def test_document_without_title_or_content():
    assert parse_markdown("").sections == ()
    assert parse_markdown("# Only a title\n").title == "Only a title"
    assert chunk_markdown("# Only a title\n\n---\n", ChunkingConfig())[1] == []


def test_numbers_that_are_not_section_numbers_are_ignored():
    parsed = parse_markdown("# T\n## 400-Tonne Press Notes\nx\n## 1. REAL\ny\n")
    assert [s.number for s in parsed.sections] == ["0", "1"]


# ---------------------------------------------------------------- chunk boundaries

def test_section_that_fits_is_exactly_one_chunk():
    _, chunks = chunk_markdown(long_section_doc(), ChunkingConfig())
    assert [(c.section_number, c.part) for c in chunks] == [("1", 1), ("2", 1), ("3", 1)]
    assert all(c.overlap_chars == 0 for c in chunks)


def test_long_section_is_split_within_the_limit():
    _, chunks = chunk_markdown(long_section_doc(), SMALL)
    section2 = [c for c in chunks if c.section_number == "2"]
    assert len(section2) > 1
    assert [c.part for c in section2] == list(range(1, len(section2) + 1))
    assert all(len(c.text) <= SMALL.max_chars and not c.oversize for c in chunks)


def test_chunks_never_cross_section_boundaries():
    _, chunks = chunk_markdown(long_section_doc(), SMALL)
    for chunk in chunks:
        others = {"1": "## 2.", "2": "## 3.", "3": "## 2."}[chunk.section_number]
        assert others not in chunk.text


def test_no_text_is_lost_or_duplicated_apart_from_the_overlap():
    parsed, chunks = chunk_markdown(long_section_doc(), SMALL)
    for section in parsed.sections:
        expected = " ".join(" ".join(b.text for b in section.blocks).split())
        bodies = " ".join(c.body for c in chunks if c.section_number == section.number)
        assert " ".join(bodies.split()) == expected


def test_a_chunk_never_ends_with_a_bare_heading():
    _, chunks = chunk_markdown(long_section_doc(), SMALL)
    for chunk in chunks:
        assert not chunk.text.rstrip().split("\n")[-1].startswith("#")


def test_split_prefers_to_start_a_part_at_a_numbered_subsection():
    config = ChunkingConfig(max_chars=700, overlap_chars=0)
    _, chunks = chunk_markdown(long_section_doc(), config)
    starts = [c.body.split("\n")[0] for c in chunks if c.section_number == "2"]
    assert "### 2.1 Subsection" in starts


def test_heading_path_of_a_continuation_part_is_its_subsection():
    config = ChunkingConfig(max_chars=700, overlap_chars=0)
    _, chunks = chunk_markdown(long_section_doc(), config)
    sub = next(c for c in chunks if c.body.startswith("### 2.1"))
    assert sub.heading_path == ("2. PROCEDURE", "2.1 Subsection")


def test_a_table_that_fits_is_never_split():
    rows = "\n".join(f"| row {i} | value {i} |" for i in range(8))
    doc = f"# T\n## 1. DATA\n{paragraph('Lead', 5)}\n\n| name | value |\n| --- | --- |\n{rows}\n"
    _, chunks = chunk_markdown(doc, SMALL)
    tables = [c for c in chunks if "| name | value |" in c.text]
    assert len(tables) == 1 and all(f"| row {i} |" in tables[0].text for i in range(8))


def test_an_oversized_table_is_split_by_rows_with_the_header_repeated():
    rows = "\n".join(f"| row {i:02d} | a fairly long value for row {i:02d} |" for i in range(40))
    doc = f"# T\n## 1. DATA\n| name | value |\n| --- | --- |\n{rows}\n"
    _, chunks = chunk_markdown(doc, SMALL)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(chunk.text) <= SMALL.max_chars
        assert "| name | value |\n| --- | --- |" in chunk.text
    assert all(any(f"| row {i:02d} |" in c.text for c in chunks) for i in range(40))


def test_an_overlong_line_is_split_at_sentences_then_words():
    doc = "# T\n## 1. A\n" + paragraph("Long", 30) + "\n## 2. B\n" + "x" * 50 + " " + "word " * 200 + "\n"
    _, chunks = chunk_markdown(doc, SMALL)
    assert all(len(c.text) <= SMALL.max_chars for c in chunks)
    assert sum(c.section_number == "1" for c in chunks) > 1


def test_an_unsplittable_token_is_flagged_oversize_not_dropped():
    doc = "# T\n## 1. A\n" + "x" * 400 + "\n"
    _, chunks = chunk_markdown(doc, SMALL)
    assert any(c.oversize for c in chunks)
    assert "x" * 400 in "".join(c.text for c in chunks)


# ---------------------------------------------------------------- overlap

def test_overlap_repeats_the_end_of_the_previous_part_exactly():
    _, chunks = chunk_markdown(long_section_doc(), SMALL)
    for previous, chunk in zip(chunks, chunks[1:]):
        if chunk.overlap_chars:
            assert chunk.section_number == previous.section_number and chunk.part == previous.part + 1
            assert previous.text.endswith(chunk.text[:chunk.overlap_chars])
            assert chunk.text[chunk.overlap_chars:].startswith(SEPARATOR)
            assert chunk.overlap_chars <= SMALL.overlap_chars


def test_first_part_of_every_section_has_no_overlap():
    _, chunks = chunk_markdown(long_section_doc(), SMALL)
    assert all(c.overlap_chars == 0 for c in chunks if c.part == 1)
    assert any(c.overlap_chars for c in chunks)


def test_overlap_zero_disables_overlap():
    _, chunks = chunk_markdown(long_section_doc(), ChunkingConfig(max_chars=300, overlap_chars=0))
    assert all(c.overlap_chars == 0 and c.body == c.text for c in chunks)


def test_table_rows_are_never_used_as_overlap():
    rows = "\n".join(f"| row {i:02d} | value |" for i in range(30))
    doc = f"# T\n## 1. DATA\n{paragraph('Lead', 3)}\n\n| a | b |\n| --- | --- |\n{rows}\n\n{paragraph('Tail', 3)}\n"
    _, chunks = chunk_markdown(doc, SMALL)
    for chunk in chunks:
        assert "|" not in chunk.text[:chunk.overlap_chars]


# ---------------------------------------------------------------- determinism

def test_chunking_is_deterministic():
    first = chunk_markdown(long_section_doc(), SMALL)
    second = chunk_markdown(long_section_doc(), SMALL)
    assert first == second


def test_editing_one_section_leaves_other_sections_unchanged():
    original = chunk_markdown(long_section_doc(), SMALL)[1]
    edited = chunk_markdown(long_section_doc().replace("Short closing text.", "Changed closing text."), SMALL)[1]
    unchanged = [c for c in original if c.section_number != "3"]
    assert unchanged == [c for c in edited if c.section_number != "3"]
    assert [c for c in original if c.section_number == "3"] != [c for c in edited if c.section_number == "3"]


def test_chunk_section_of_heading_only_section():
    parsed = parse_markdown("# T\n## 1. EMPTY SECTION\n")
    chunks = chunk_section(parsed.sections[0], ChunkingConfig())
    assert [c.text for c in chunks] == ["## 1. EMPTY SECTION"]


# ---------------------------------------------------------------- plain page text (PDF)

def page_text(page: int, words: int) -> str:
    return " ".join(f"p{page}w{i}" for i in range(words))


def test_page_chunks_respect_the_limit_and_track_pages():
    pages = [page_text(1, 60), page_text(2, 60), page_text(3, 10)]
    chunks = chunk_pages(pages, SMALL)
    assert all(len(c.text) <= SMALL.max_chars for c in chunks)
    assert chunks[0].page_start == 1 and chunks[-1].page_end == 3
    for chunk in chunks:
        assert chunk.page_start <= chunk.page_end
        first_word, last_word = chunk.text.split()[0], chunk.text.split()[-1]
        assert first_word.startswith(f"p{chunk.page_start}w") and last_word.startswith(f"p{chunk.page_end}w")


def test_page_chunks_cover_every_word_in_order_with_bounded_overlap():
    pages = [page_text(1, 80), page_text(2, 80)]
    chunks = chunk_pages(pages, SMALL)
    rebuilt: list[str] = []
    for chunk in chunks:
        assert chunk.overlap_chars <= SMALL.overlap_chars
        rebuilt.extend(chunk.text[chunk.overlap_chars:].split())
    assert rebuilt == " ".join(pages).split()
    assert any(c.overlap_chars for c in chunks[1:])


def test_page_chunking_is_deterministic_and_handles_empty_input():
    pages = [page_text(1, 50), "", page_text(3, 50)]
    assert chunk_pages(pages, SMALL) == chunk_pages(pages, SMALL)
    assert chunk_pages([], SMALL) == [] and chunk_pages(["", "  "], SMALL) == []
    assert {c.page_start for c in chunk_pages(pages, SMALL)} <= {1, 3}


def test_page_chunking_splits_an_overlong_word():
    chunks = chunk_pages(["y" * 700], SMALL)
    assert len(chunks) >= 3 and all(len(c.text) <= SMALL.max_chars for c in chunks)
