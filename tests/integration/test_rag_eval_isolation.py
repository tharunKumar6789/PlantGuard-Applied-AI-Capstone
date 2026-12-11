"""M4 P1.5: golden and development data never reach the system under test, never enter prompts and never become
retrieval evidence. Extends the M3 isolation tests (test_corpus_ingestion.py, test_index_on_corpus.py), which stay
unchanged. Offline and read-only."""

import dataclasses
import json
import re
from pathlib import Path

import pytest

from capstone.rag.ingestion import load_ingestion_config
from evaluation import rag_eval as r
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("corpus", "golden", "chunks")

ROOT = Path(__file__).resolve().parents[2]
CHUNKS = ROOT / "data/processed/plantguard/chunks.jsonl"
DOCUMENTS = ROOT / "data/processed/plantguard/documents.jsonl"


@pytest.fixture(scope="module")
def cases():
    golden = r.load_golden()
    return golden, r.load_dev(golden=golden)


def evaluator_strings(case):
    """Every evaluator-side value that must never reach the system or an index."""
    k = case.key
    values = [k.case_id, k.expected, k.expected_route, k.notes or "", *k.must_cite, *k.must_not_contain]
    return [v for v in values if v and len(v) >= 6]


def test_only_the_question_reaches_the_system(cases):
    received = []

    def system(*args, **kwargs):
        received.append((args, kwargs))
        return r.RagOutput(answer=None, abstained=True)

    every = cases[0] + cases[1]
    r.run_cases(every, system)
    assert [kwargs for _, kwargs in received] == [{}] * len(every)  # no keyword channel
    assert [args for args, _ in received] == [(c.query.question,) for c in every]
    for (args, _), case in zip(received, every):
        sent = args[0]
        assert isinstance(sent, str)
        for secret in evaluator_strings(case):
            if secret.lower() not in case.query.question.lower():  # unless the user literally wrote it
                assert secret.lower() not in sent.lower(), (case.key.case_id, secret)


def test_scoring_metadata_lives_only_in_the_answer_key(cases):
    query_fields = {f.name for f in dataclasses.fields(r.RagQuery)}
    key_fields = {f.name for f in dataclasses.fields(r.AnswerKey)}
    assert query_fields == {"question"}
    assert {"case_id", "expected", "must_cite", "must_not_contain", "expected_route", "notes"} <= key_fields
    for case in cases[0] + cases[1]:
        assert {f.name for f in dataclasses.fields(case.query)} == {"question"}
        assert not hasattr(case.query, "__dict__")  # slotted: no attribute can be attached later
        with pytest.raises((AttributeError, dataclasses.FrozenInstanceError, TypeError)):
            case.query.expected = "leak"


def test_no_golden_or_development_text_is_indexed(cases):
    """chunks.jsonl is the only input to the vector index (its SHA-256 is enforced at build time, M3)."""
    chunks = CHUNKS.read_text(encoding="utf-8").lower()
    documents = DOCUMENTS.read_text(encoding="utf-8").lower()
    sources = " ".join(p.read_text(encoding="utf-8").lower()
                       for p in (ROOT / "data/plantguard/corpus/markdown").glob("*.md"))
    for case in cases[0] + cases[1]:
        q = case.query.question.lower()
        assert q not in chunks and q not in documents, case.key.case_id
        assert case.key.case_id.lower() not in chunks and case.key.case_id.lower() not in documents
        expected = case.key.expected.lower()
        if len(expected) > 25:  # a short fact may legitimately be printed in a manual
            assert expected not in chunks or expected in sources, case.key.case_id
        if case.key.notes:
            assert case.key.notes.lower() not in chunks


def test_evaluation_data_cannot_become_retrieval_evidence():
    config = load_ingestion_config()
    corpus_dir = config.corpus_dir.resolve()
    evaluation_dir = (ROOT / "evaluation").resolve()
    eval_dir = (ROOT / "data/plantguard/eval").resolve()
    assert evaluation_dir not in corpus_dir.parents and corpus_dir != evaluation_dir
    assert eval_dir not in corpus_dir.parents and eval_dir != corpus_dir
    index = json.loads((corpus_dir / "index.json").read_text(encoding="utf-8"))
    for entry in index:  # every indexed document is a corpus Markdown/PDF file
        assert re.fullmatch(r"corpus/markdown/[a-z0-9-]+\.md", entry["markdown"])
        assert re.fullmatch(r"corpus/pdf/[a-z0-9-]+\.pdf", entry["pdf"])
    stray = [p.name for p in corpus_dir.rglob("*") if p.is_file()
             and p.suffix.lower() not in {".md", ".pdf"} and p.name not in {"index.json", ".gitkeep"}]
    assert stray == []  # no dataset file can sit in the corpus folder
    for line in CHUNKS.read_text(encoding="utf-8").splitlines():
        chunk = json.loads(line)
        assert chunk["source_path"].replace("\\", "/").startswith("data/plantguard/corpus/markdown/")


def test_system_code_never_reads_evaluation_data():
    """No module under src/ refers to the golden set, the development set or evaluation datasets."""
    pattern = re.compile(r"golden_set|rag_dev|golden_review_notes|evaluation/datasets|evaluation\\\\datasets")
    offenders = [str(p.relative_to(ROOT)) for p in (ROOT / "src").rglob("*.py")
                 if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []
