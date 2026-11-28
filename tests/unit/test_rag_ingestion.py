"""M3 Phase 2: corpus discovery, IDs, metadata, duplicates, empty and malformed inputs (offline)."""

import json
import pathlib

import pytest
from pydantic import ValidationError

from capstone.rag import ingestion
from capstone.rag.ingestion import (
    IngestionError,
    PageLocator,
    build_corpus,
    derive_asset_code,
    load_asset_registry,
    load_chunks,
    load_documents,
    load_ingestion_config,
    serialise,
    write_outputs,
)
from capstone.schemas.corpus import CorpusChunk
from corpus_helpers import LOTO_SOP, PUMP_MANUAL, entry, make_corpus, make_pdf

ROOT = pathlib.Path(__file__).resolve().parents[2]
PUMP_TITLE = "Centrifugal Process Pump (PUMP-CENT) Equipment Manual and SOP"


def codes(build, severity=None):
    return [i.code for i in build.issues if severity is None or i.severity == severity]


def chunk(build, chunk_id):
    return next(c for c in build.chunks if c.chunk_id == chunk_id)


# ---------------------------------------------------------------- configuration

def test_repository_config_loads_with_the_approved_values():
    config = load_ingestion_config()
    assert config.chunking.max_chars == 1500 and config.chunking.overlap_chars == 200
    assert config.corpus_dir == ROOT / "data/plantguard/corpus"
    assert config.output_dir == ROOT / "data/processed/plantguard"
    assert config.pdf_page_references is True


@pytest.mark.parametrize("text, message", [
    ("- a list", "must be a mapping"),
    ("chunking: {max_chars: 1500, overlap_chars: 200}", "section 'ingestion' is missing"),
    ("ingestion: {corpus_dir: c, assets_path: a, asset_classes_path: b, output_dir: o, extra: 1}\n"
     "chunking: {max_chars: 1500, overlap_chars: 200}", "unknown keys in 'ingestion'"),
    ("ingestion: {corpus_dir: c}\nchunking: {max_chars: 1500, overlap_chars: 200}", "missing keys"),
    ("ingestion: {corpus_dir: c, assets_path: a, asset_classes_path: b, output_dir: o}\n"
     "chunking: {max_chars: 50, overlap_chars: 0}", "invalid chunking"),
    ("ingestion: {corpus_dir: c, assets_path: a, asset_classes_path: b, output_dir: o, pdf_page_references: yes2}\n"
     "chunking: {max_chars: 1500, overlap_chars: 200}", "true or false"),
])
def test_invalid_configuration_is_rejected(tmp_path, text, message):
    path = tmp_path / "rag.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(IngestionError, match=message):
        load_ingestion_config(path, root=tmp_path)


def test_missing_configuration_file_is_reported(tmp_path):
    with pytest.raises(IngestionError, match="cannot read configuration"):
        load_ingestion_config("absent.yaml", root=tmp_path)


# ---------------------------------------------------------------- happy path

def test_documents_and_chunks_are_built_from_a_small_corpus(tmp_path):
    build = build_corpus(make_corpus(tmp_path))
    assert build.issues == []
    assert [d.doc_id for d in build.documents] == ["manual-pump-cent", "lockout"]
    assert [c.chunk_id for c in build.chunks] == [
        "manual-pump-cent#s0-01", "manual-pump-cent#s1-01", "manual-pump-cent#s2-01", "manual-pump-cent#s3-01",
        "lockout#s0-01", "lockout#s1-01", "lockout#s2-01"]
    assert [c.chunk_index for c in build.chunks if c.doc_id == "lockout"] == [0, 1, 2]
    assert all(d.chunk_count == sum(c.doc_id == d.doc_id for c in build.chunks) for d in build.documents)


def test_document_and_chunk_ids_are_stable_across_rebuilds(tmp_path):
    config = make_corpus(tmp_path)
    assert serialise(build_corpus(config), config) == serialise(build_corpus(config), config)


def test_editing_one_section_changes_only_that_chunk(tmp_path):
    before = {c.chunk_id: c.content_sha256 for c in build_corpus(make_corpus(tmp_path / "a")).chunks}
    edited = PUMP_MANUAL.replace("for leaks.", "for leaks and wear.")
    after = {c.chunk_id: c.content_sha256 for c in build_corpus(make_corpus(
        tmp_path / "b", {"manual-pump-cent": edited, "lockout": LOTO_SOP})).chunks}
    assert before.keys() == after.keys()
    assert [k for k in before if before[k] != after[k]] == ["manual-pump-cent#s3-01"]


def test_adding_a_document_does_not_change_existing_ids(tmp_path):
    before = build_corpus(make_corpus(tmp_path / "a")).chunks
    extra = "# Extra Policy\n\n### 1.0 SCOPE\nA new policy.\n"
    after = build_corpus(make_corpus(tmp_path / "b", {"extra-policy": extra, "manual-pump-cent": PUMP_MANUAL,
                                                     "lockout": LOTO_SOP}))
    existing = [c for c in after.chunks if c.doc_id != "extra-policy"]
    assert [(c.chunk_id, c.content_sha256) for c in existing] == [(c.chunk_id, c.content_sha256) for c in before]


# ---------------------------------------------------------------- metadata

def test_metadata_is_preserved_on_documents_and_chunks(tmp_path):
    build = build_corpus(make_corpus(tmp_path))
    pump = build.documents[0]
    assert (pump.source_id, pump.slug, pump.title, pump.title_in_file) == (
        "manual-pump-cent", "manual-pump-cent", PUMP_TITLE, PUMP_TITLE)
    assert pump.category == "safety" and pump.doc_ref == "SOP-TEST-PUMP-001"
    assert pump.asset_code == "PUMP-CENT" and pump.asset_code_evidence == ["header", "slug", "title"]
    assert pump.asset_tags == ["VPW-PUMP-CENT-01", "VPW-PUMP-CENT-02"] and pump.applies_to == "asset_class"
    assert pump.source_path == "data/demo/corpus/markdown/manual-pump-cent.md"
    assert pump.pdf_path == "data/demo/corpus/pdf/manual-pump-cent.pdf"
    table = chunk(build, "manual-pump-cent#s2-01")
    assert table.heading_path == ["2. ALARM SETPOINTS", "Table 2.1: Thresholds"]
    assert table.section_heading == "2. ALARM SETPOINTS"
    assert (table.title, table.doc_ref, table.asset_code, table.category) == (
        PUMP_TITLE, "SOP-TEST-PUMP-001", "PUMP-CENT", "safety")
    assert table.asset_tags == pump.asset_tags
    sub = chunk(build, "manual-pump-cent#s3-01")
    assert sub.heading_path == ["3. MAINTENANCE", "3.1 Routine Inspection"]
    preamble = chunk(build, "manual-pump-cent#s0-01")
    assert preamble.section_heading is None and preamble.heading_path == []


def test_content_hash_matches_the_chunk_text(tmp_path):
    import hashlib
    for item in build_corpus(make_corpus(tmp_path)).chunks:
        assert item.content_sha256 == hashlib.sha256(item.text.encode("utf-8")).hexdigest()
        assert item.char_count == len(item.text)


def test_general_documents_have_no_asset_class_and_record_mentions(tmp_path):
    build = build_corpus(make_corpus(tmp_path))
    loto = build.documents[1]
    assert loto.asset_code is None and loto.asset_tags == [] and loto.applies_to == "general"
    assert loto.doc_ref == "VPW-SOP-TEST-014"  # "Document Ref" form
    assert loto.asset_codes_mentioned == ["AIR-COMP"]
    assert chunk(build, "lockout#s1-01").asset_codes_mentioned == ["AIR-COMP"]
    assert chunk(build, "manual-pump-cent#s1-01").asset_tags_mentioned == ["VPW-PUMP-CENT-02"]
    assert chunk(build, "manual-pump-cent#s3-01").asset_tags_mentioned == []


@pytest.fixture(scope="module")
def registry(tmp_path_factory):
    from corpus_helpers import ASSET_CLASSES, ASSETS
    folder = tmp_path_factory.mktemp("registry")
    (folder / "c.csv").write_text(ASSET_CLASSES, encoding="utf-8")
    (folder / "a.csv").write_text(ASSETS, encoding="utf-8")
    return load_asset_registry(folder / "c.csv", folder / "a.csv")


def test_asset_code_mentions_do_not_match_inside_tags_or_lowercase_slugs(registry):
    assert registry.mentions("VPW-PUMP-CENT-01 and manual-pump-cent") == ([], ["VPW-PUMP-CENT-01"])
    assert registry.mentions("PUMP-CENT-X or PUMP-CENT.") == (["PUMP-CENT"], [])


@pytest.mark.parametrize("slug, title, header, expected", [
    ("manual-pump-cent", "Pump (PUMP-CENT)", "ASSET CLASS: PUMP-CENT", ("PUMP-CENT", ["header", "slug", "title"], None)),
    ("manual-pump-cent", "Pump", "", ("PUMP-CENT", ["slug"], None)),
    ("policy", "Policy", "Asset Class: AIR-COMP", ("AIR-COMP", ["header"], None)),
    ("policy", "General policy", "", (None, [], None)),
])
def test_asset_code_derivation(registry, slug, title, header, expected):
    assert derive_asset_code(slug, title, header, registry) == expected


@pytest.mark.parametrize("slug, title, header", [
    ("manual-pump-cent", "Pump (PUMP-CENT)", "ASSET CLASS: AIR-COMP"),  # header disagrees
    ("manual-chiller", "Chiller", ""),  # class not in the registry
])
def test_conflicting_or_unknown_asset_class_is_not_guessed(registry, slug, title, header):
    code, evidence, conflict = derive_asset_code(slug, title, header, registry)
    assert code is None and evidence == [] and conflict


def test_asset_conflict_in_a_document_is_reported_and_left_null(tmp_path):
    text = PUMP_MANUAL.replace("**ASSET CLASS:** PUMP-CENT", "**ASSET CLASS:** AIR-COMP")
    build = build_corpus(make_corpus(tmp_path, {"manual-pump-cent": text}))
    assert build.documents[0].asset_code is None and build.documents[0].applies_to == "general"
    assert codes(build) == ["asset_code_conflict"]


# ---------------------------------------------------------------- page references

def test_page_references_come_from_the_pdf(tmp_path):
    build = build_corpus(make_corpus(tmp_path))
    pages = {c.chunk_id: (c.page_start, c.page_end) for c in build.chunks}
    assert pages["manual-pump-cent#s1-01"] == (1, 1)
    assert pages["manual-pump-cent#s2-01"] == (2, 2)
    assert pages["manual-pump-cent#s3-01"] == (3, 3)
    assert build.documents[0].pdf_page_count == 3 and build.documents[0].chunks_with_pages == 4
    assert build.documents[0].pdf_token_agreement == 1.0


def test_chunk_spanning_pages_gets_a_page_range():
    locator = PageLocator(["alpha beta gamma delta", "epsilon zeta eta theta"])
    assert locator.locate("gamma delta epsilon zeta") == (1, 2, 2)
    assert locator.locate("not present anywhere") is None
    assert locator.locate("***") is None


def test_missing_or_unreadable_pdf_keeps_the_document_without_pages(tmp_path):
    config = make_corpus(tmp_path, pdfs={"manual-pump-cent": b"not a pdf"})
    build = build_corpus(config)
    assert codes(build) == ["pdf_unreadable", "missing_pdf"]
    assert len(build.documents) == 2 and all(c.page_start is None for c in build.chunks)


def test_pdf_with_different_text_reports_unmatched_chunks(tmp_path):
    config = make_corpus(tmp_path, {"lockout": LOTO_SOP}, pdfs={"lockout": make_pdf([["unrelated words"]])})
    build = build_corpus(config)
    assert codes(build) == ["pages_not_found"]
    assert build.documents[0].chunks_with_pages == 0


def test_page_references_can_be_switched_off(tmp_path, monkeypatch):
    config = make_corpus(tmp_path, pdf_page_references=False)
    monkeypatch.setattr(ingestion, "read_pdf_pages", lambda path: pytest.fail("PDF must not be read"))
    build = build_corpus(config)
    assert build.issues == [] and all(c.page_start is None for c in build.chunks)
    assert build.documents[0].pdf_path is not None and build.documents[0].pdf_page_count is None


# ---------------------------------------------------------------- empty, duplicate and malformed documents

@pytest.mark.parametrize("content, code", [
    ("", "empty_document"), ("  \n\n\t\n", "empty_document"), ("# Only A Title\n\n---\n", "empty_document"),
    (b"\xff\xfe bad bytes", "not_utf8"), ("# T\n## 1. A\nx\n## 1. B\ny\n", "malformed_structure"),
])
def test_bad_documents_are_skipped_and_the_rest_are_kept(tmp_path, content, code):
    build = build_corpus(make_corpus(tmp_path, {"lockout": LOTO_SOP, "bad-doc": content}, pdfs={}))
    assert [d.doc_id for d in build.documents] == ["lockout"]
    assert [(i.severity, i.code, i.subject) for i in build.errors] == [("error", code, "bad-doc")]
    assert all(c.doc_id == "lockout" for c in build.chunks)


def test_missing_markdown_file_is_skipped(tmp_path):
    index = [entry("lockout", "Lockout Standard"), entry("absent", "Absent")]
    build = build_corpus(make_corpus(tmp_path, {"lockout": LOTO_SOP}, index=index))
    assert codes(build, "error") == ["missing_file"] and len(build.documents) == 1


def test_duplicate_document_content_is_ingested_once(tmp_path):
    index = [entry("lockout", "Lockout Standard"), entry("lockout-copy", "Lockout Standard")]
    build = build_corpus(make_corpus(tmp_path, {"lockout": LOTO_SOP, "lockout-copy": LOTO_SOP}, index=index))
    assert [d.doc_id for d in build.documents] == ["lockout"]
    assert [(i.code, i.subject) for i in build.errors] == [("duplicate_document", "lockout-copy")]


def test_duplicate_chunk_text_across_documents_is_dropped_and_recorded(tmp_path):
    shared = "### 1.0 COMMON CLAUSE\nThe same clause appears in two documents.\n"
    docs = {"policy-a": f"# Policy A\n\n{shared}\n### 2.0 A ONLY\nOnly in A.\n",
            "policy-b": f"# Policy B\n\n{shared}\n### 2.0 B ONLY\nOnly in B.\n"}
    build = build_corpus(make_corpus(tmp_path, docs))
    assert build.duplicates == [{"chunk_id": "policy-b#s1-01", "duplicate_of": "policy-a#s1-01"}]
    assert [c.chunk_id for c in build.chunks if c.doc_id == "policy-b"] == ["policy-b#s2-01"]
    assert [c.chunk_index for c in build.chunks if c.doc_id == "policy-b"] == [0]
    assert codes(build) == ["duplicate_chunk"]
    assert build.documents[1].chunk_count == 1


def test_unindexed_markdown_file_is_reported_not_ingested(tmp_path):
    config = make_corpus(tmp_path)
    (config.corpus_dir / "markdown" / "stray.md").write_text("# Stray\n### 1.0 X\ny\n", encoding="utf-8")
    build = build_corpus(config)
    assert codes(build) == ["unindexed_file"] and "stray" not in {d.doc_id for d in build.documents}


def test_title_and_character_count_mismatches_are_warnings(tmp_path):
    index = [entry("lockout", "Another Title", chars=5)]
    build = build_corpus(make_corpus(tmp_path, {"lockout": LOTO_SOP}, index=index))
    assert codes(build, "warning") == ["title_mismatch", "chars_mismatch"]
    assert build.documents[0].title == "Another Title" and build.documents[0].title_in_file == "Lockout Standard"


def test_index_character_count_uses_the_text_after_the_title():
    body = LOTO_SOP.split("\n", 1)[1].strip()
    assert body.startswith("**Document Ref:**")


def test_matching_index_character_count_gives_no_warning(tmp_path):
    chars = len(LOTO_SOP.split("\n", 1)[1].strip())
    build = build_corpus(make_corpus(tmp_path, {"lockout": LOTO_SOP},
                                     index=[entry("lockout", "Lockout Standard", chars=chars)]))
    assert build.issues == []


def test_document_without_title_heading_is_kept_with_a_warning(tmp_path):
    text = "### 1.0 SCOPE\nNo title heading here.\n"
    build = build_corpus(make_corpus(tmp_path, {"untitled": text}, index=[entry("untitled", "Untitled")]))
    assert codes(build) == ["no_title_heading"] and build.documents[0].title_in_file is None


@pytest.mark.parametrize("index, message", [
    ("{not json", "not valid UTF-8 JSON"),
    ('{"slug": "x"}', "must be a JSON list"),
    ([{"slug": "x", "title": "X", "section": "s"}], "entry 0 is malformed"),
    ([{"slug": "Bad Slug", "title": "X", "section": "s", "markdown": "corpus/markdown/x.md"}], "malformed"),
    ([{"slug": "x", "title": "", "section": "s", "markdown": "corpus/markdown/x.md"}], "malformed"),
    ([{"slug": "x", "title": "X", "section": "s", "markdown": "corpus/markdown/x.md", "label": "y"}], "malformed"),
    ([{"slug": "x", "title": "X", "section": "s", "markdown": "corpus/markdown/x.md", "chars": "9"}], "malformed"),
    ([entry("lockout", "A"), entry("lockout", "B")], "duplicate slugs"),
    ([entry("lockout", "A"), {**entry("other", "B"), "markdown": "corpus/markdown/lockout.md"}], "same file"),
    ([{**entry("lockout", "A"), "markdown": "eval/golden_set.json"}], "outside the corpus"),
    ([{**entry("lockout", "A"), "markdown": "../../secrets.md"}], "outside the corpus"),
    ([{**entry("lockout", "A"), "markdown": "corpus/markdown/lockout.txt"}], "must end with .md"),
    ([{**entry("lockout", "A"), "pdf": "corpus/pdf/lockout.md"}], "must end with .pdf"),
])
def test_malformed_index_stops_the_whole_build(tmp_path, index, message):
    with pytest.raises(IngestionError, match=message):
        build_corpus(make_corpus(tmp_path, {"lockout": LOTO_SOP}, index=index))


def test_missing_index_or_registry_is_reported(tmp_path):
    config = make_corpus(tmp_path)
    (config.corpus_dir / "index.json").unlink()
    with pytest.raises(IngestionError, match="cannot read index.json"):
        build_corpus(config)
    config = make_corpus(tmp_path / "b")
    config.assets_path.write_text("tag,code\n", encoding="utf-8")
    with pytest.raises(IngestionError, match="must have columns"):
        build_corpus(config)


# ---------------------------------------------------------------- isolation

def test_only_corpus_and_asset_registry_files_are_read(tmp_path, monkeypatch):
    config = make_corpus(tmp_path)
    eval_dir = tmp_path / "data" / "demo" / "eval"
    eval_dir.mkdir()
    (eval_dir / "golden_set.json").write_text('[{"question": "secret label"}]', encoding="utf-8")
    opened: list[pathlib.Path] = []
    original = pathlib.Path.open

    def recording_open(self, *args, **kwargs):
        opened.append(self.resolve())
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", recording_open)
    build = build_corpus(config)
    allowed = {config.assets_path.resolve(), config.asset_classes_path.resolve()}
    assert opened and all(p in allowed or p.is_relative_to(config.corpus_dir.resolve()) for p in opened)
    assert "secret label" not in json.dumps([c.text for c in build.chunks])


def _code_strings_and_imports(path):
    """String literals (docstrings excluded) and imported module names of a source file."""
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                  if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and n.body
                  and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    strings = [n.value.lower() for n in ast.walk(tree)
               if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]
    imports = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    imports += [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
    return strings, imports


def test_ingestion_code_never_refers_to_evaluation_memory_or_model_code():
    for name in ("ingestion.py", "chunking.py", "pdf_text.py"):
        strings, imports = _code_strings_and_imports(ROOT / "src/capstone/rag" / name)
        for forbidden in ("golden", "eval", "must_cite", "expected", "memory", "runtime"):
            assert not [s for s in strings if forbidden in s], f"{name} has a string mentioning {forbidden!r}"
        assert not [m for m in imports if m.startswith(("litellm", "qdrant", "capstone.llm", "capstone.memory",
                                                         "capstone.agents", "evaluation"))], name


# ---------------------------------------------------------------- outputs and schemas

def test_outputs_are_written_atomically_and_load_back_as_typed_records(tmp_path):
    config = make_corpus(tmp_path)
    build = build_corpus(config)
    files = serialise(build, config)
    write_outputs(files, config.output_dir)
    assert sorted(p.name for p in config.output_dir.iterdir()) == sorted(ingestion.OUTPUT_FILES)
    assert load_chunks(config.output_dir / "chunks.jsonl") == build.chunks
    assert load_documents(config.output_dir / "documents.jsonl") == build.documents
    report = json.loads(files["ingestion_report.json"])
    assert report["counts"]["documents"] == 2 and report["counts"]["chunks"] == len(build.chunks)
    assert report["metadata_coverage"]["asset_code"] == sum(c.asset_code is not None for c in build.chunks)
    assert set(report["inputs"]) >= {"data/demo/corpus/index.json", "data/demo/corpus/markdown/lockout.md"}
    assert "generated" not in files["ingestion_report.json"].decode() and "time" not in report


def test_report_lists_issues_and_duplicates(tmp_path):
    index = [entry("lockout", "Lockout Standard"), entry("empty", "Empty")]
    config = make_corpus(tmp_path, {"lockout": LOTO_SOP, "empty": ""}, index=index)
    report = json.loads(serialise(build_corpus(config), config)["ingestion_report.json"])
    assert report["counts"]["errors"] == 1 and report["counts"]["warnings"] == 0
    assert report["issues"] == [{"severity": "error", "code": "empty_document", "subject": "empty",
                                   "message": "Markdown file has no text; skipped"}]


@pytest.mark.parametrize("change, message", [
    ({"char_count": 3}, "char_count"), ({"page_start": 2, "page_end": 1}, "precede"),
    ({"page_start": 1, "page_end": None}, "both"), ({"chunk_id": "other#s1-01"}, "chunk_id"),
    ({"overlap_chars": 10_000}, "overlap"), ({"content_sha256": "abc"}, "content_sha256"),
])
def test_chunk_schema_rejects_inconsistent_records(tmp_path, change, message):
    good = build_corpus(make_corpus(tmp_path)).chunks[1].model_dump()
    with pytest.raises(ValidationError, match=message):
        CorpusChunk.model_validate({**good, **change})


# ---------------------------------------------------------------- command-line script

def _run_script(tmp_path, config, *flags):
    import subprocess
    import sys
    text = (f"ingestion:\n  corpus_dir: {config.corpus_dir.relative_to(tmp_path).as_posix()}\n"
            f"  assets_path: {config.assets_path.relative_to(tmp_path).as_posix()}\n"
            f"  asset_classes_path: {config.asset_classes_path.relative_to(tmp_path).as_posix()}\n"
            f"  output_dir: {config.output_dir.relative_to(tmp_path).as_posix()}\n"
            "chunking:\n  max_chars: 1500\n  overlap_chars: 200\n")
    (tmp_path / "rag.yaml").write_text(text, encoding="utf-8")
    code = ("import sys, runpy; from pathlib import Path; import capstone.rag.ingestion as ing; "
            f"ing.PROJECT_ROOT = Path({str(tmp_path)!r}); "
            f"sys.argv = ['ingest_corpus.py', '--config', 'rag.yaml', *{list(flags)!r}]; "
            f"runpy.run_path({str(ROOT / 'scripts/ingest_corpus.py')!r}, run_name='__main__')")
    return subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=120)


def test_script_refuses_to_write_a_partial_corpus_unless_allowed(tmp_path):
    index = [entry("lockout", "Lockout Standard", pdf=False), entry("empty", "Empty", pdf=False)]
    config = make_corpus(tmp_path, {"lockout": LOTO_SOP, "empty": ""}, index=index)
    refused = _run_script(tmp_path, config)
    assert refused.returncode == 1 and "nothing written" in refused.stderr
    assert "ERROR empty_document [empty]" in refused.stdout and not config.output_dir.exists()
    allowed = _run_script(tmp_path, config, "--allow-skips")
    assert allowed.returncode == 0 and (config.output_dir / "chunks.jsonl").is_file()
    assert "wrote documents.jsonl, chunks.jsonl, ingestion_report.json to data/processed/demo" in allowed.stdout


def test_script_reports_a_malformed_corpus_without_a_traceback(tmp_path):
    config = make_corpus(tmp_path, {"lockout": LOTO_SOP}, index="{broken")
    result = _run_script(tmp_path, config)
    assert result.returncode == 2 and result.stderr.startswith("ERROR: index.json is not valid UTF-8 JSON")
    assert "Traceback" not in result.stderr
