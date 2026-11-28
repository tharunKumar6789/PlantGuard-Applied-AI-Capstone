"""M3 Phase 3 on the real PlantGuard corpus: offline (fake embeddings, temporary Qdrant folders).

These tests never touch runtime/qdrant and make no API calls. They prove the indexing pipeline, payloads,
filters and source references on the real 135 chunks, and that no evaluation data reaches the index.
"""

import dataclasses
import json
import subprocess
import sys
from pathlib import Path

import pytest

from capstone.rag.embeddings import FakeEmbedder, load_embedding_config
from capstone.rag.index import INDEX_FIELDS, CorpusIndex, load_corpus_chunks, load_index_config, open_client, point_id
from capstone.schemas.corpus import CorpusChunk

ROOT = Path(__file__).resolve().parents[2]
REAL = load_index_config()
pytestmark = pytest.mark.skipif(not REAL.chunks_path.is_file(), reason="run scripts/ingest_corpus.py first")
LABEL_KEYS = {"question", "expected", "expected_route", "must_cite", "must_not_contain"}


@pytest.fixture(scope="module")
def index(tmp_path_factory):
    config = dataclasses.replace(REAL, path=tmp_path_factory.mktemp("qdrant"))
    chunks, sha = load_corpus_chunks(config)
    embedder = FakeEmbedder(dimension=load_embedding_config().dimension)
    with open_client(config.path) as client:
        corpus_index = CorpusIndex(client, config, embedder)
        result = corpus_index.build(chunks, sha)
        points, _ = client.scroll(config.collection, limit=1000, with_payload=True, with_vectors=True)
        yield corpus_index, chunks, result, [p.payload for p in points], {p.payload["chunk_id"]: p.vector for p in points}


def test_every_chunk_becomes_one_768_dimension_point(index):
    corpus_index, chunks, result, payloads, vectors = index
    assert result.points == len(chunks) == len(payloads) == 135
    assert {p["chunk_id"] for p in payloads} == {c.chunk_id for c in chunks}
    assert all(len(v) == 768 for v in vectors.values())
    info = corpus_index.client.get_collection(REAL.collection)
    assert info.config.params.vectors.size == 768 and info.config.params.vectors.distance.value == "Cosine"


def test_payloads_carry_all_chunk_metadata(index):
    _, chunks, _, payloads, _ = index
    by_id = {p["chunk_id"]: p for p in payloads}
    for chunk in chunks:
        payload = by_id[chunk.chunk_id]
        assert set(payload) == set(CorpusChunk.model_fields) | set(INDEX_FIELDS)
        assert {k: payload[k] for k in CorpusChunk.model_fields} == chunk.model_dump(mode="json")
    assert sum(p["asset_code"] is not None for p in payloads) == 85
    assert sum(p["applies_to"] == "general" for p in payloads) == 50
    assert all(p["page_start"] is not None and p["source_id"] and p["title"] for p in payloads)


def test_point_ids_are_unique_and_derived_from_chunk_ids(index):
    corpus_index, chunks, *_ = index
    points, _ = corpus_index.client.scroll(REAL.collection, limit=1000)
    assert sorted(str(p.id) for p in points) == sorted(point_id(c.chunk_id) for c in chunks)
    assert len({str(p.id) for p in points}) == 135


@pytest.mark.parametrize("code", ["PUMP-CENT", "HYD-PRESS", "CHILLER", "ROBOT-WELD"])
def test_asset_filter_returns_only_that_class_and_general_sops(index, code):
    corpus_index = index[0]
    hits = corpus_index.search("maintenance procedure and alarm thresholds", asset_code=code, top_k=20)
    assert hits and all(h.asset_code == code or (h.asset_code is None and h.applies_to == "general") for h in hits)
    own = corpus_index.search("maintenance procedure", asset_code=code, include_general=False, top_k=20)
    assert own and {h.asset_code for h in own} == {code}
    assert {h.source_id for h in own} == {f"manual-{code.lower()}"}


def test_hits_carry_source_references(index):
    hit = index[0].search("permit validity period and shift extensions", top_k=1)[0]
    assert hit.source_id == "permit-to-work" and hit.doc_ref == "VPW-SOP-ENG-PTW-004"
    assert hit.title == "Permit to Work and Safety-Critical Task Standard"
    assert hit.page_start is not None and hit.citation.startswith(hit.title)


def test_source_filter_restricts_documents(index):
    hits = index[0].search("isolation", source_ids=["lockout-tagout"], top_k=20)
    assert hits and {h.source_id for h in hits} == {"lockout-tagout"}


# ---------------------------------------------------------------- golden-set and memory isolation

def test_no_golden_set_question_answer_or_id_is_indexed(index):
    """Reads the golden set in this test only; system code never opens it."""
    _, _, _, payloads, _ = index
    golden = json.loads((ROOT / "data/plantguard/eval/golden_set.json").read_text(encoding="utf-8"))
    sources = " ".join((ROOT / path).read_text(encoding="utf-8").lower()
                       for path in sorted({p["source_path"] for p in payloads}))
    stored = json.dumps(payloads, ensure_ascii=False).lower()
    for item in golden:
        assert item["question"].lower() not in stored, item["id"]
        assert item["id"].lower() not in stored
        # a short expected answer may be a fact printed in a manual; then it must come from the manual itself
        assert item["expected"].lower() not in stored or item["expected"].lower() in sources
        for phrase in item.get("must_not_contain", []):
            assert phrase.lower() not in stored or phrase.lower() in sources


def test_payloads_hold_no_label_fields_and_only_corpus_sources(index):
    _, _, _, payloads, _ = index
    golden = json.loads((ROOT / "data/plantguard/eval/golden_set.json").read_text(encoding="utf-8"))
    routes = {str(item["expected_route"]) for item in golden if item.get("expected_route")}
    for payload in payloads:
        assert not LABEL_KEYS & set(payload)
        assert payload["source_path"].startswith("data/plantguard/corpus/markdown/")
        assert not [k for k, v in payload.items() if k != "text" and isinstance(v, str) and v in routes]


def test_index_build_never_reads_evaluation_or_memory_files(tmp_path, monkeypatch):
    import pathlib

    opened = []
    original = pathlib.Path.open

    def recording_open(self, *args, **kwargs):
        opened.append(str(self.resolve()).replace("\\", "/"))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", recording_open)
    config = dataclasses.replace(REAL, path=tmp_path / "q")
    chunks, sha = load_corpus_chunks(config)
    with open_client(config.path) as client:
        CorpusIndex(client, config, FakeEmbedder(dimension=64)).build(chunks[:5], sha)
    assert not [n for n in opened if "/eval/" in n or "golden" in n or "runtime/memory" in n]
    assert any(n.endswith("data/processed/plantguard/chunks.jsonl") for n in opened)


# ---------------------------------------------------------------- scripts (no API calls)

def run(script, *args):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=300)


def test_build_script_plans_without_calling_the_api(tmp_path):
    missing = tmp_path / "no_index_yet"
    result = run("build_index.py", "--path", str(missing))
    assert result.returncode == 0, result.stderr
    assert "plan: embed 135, keep 0, remove 0; 7 request(s)" in result.stdout
    assert "20 texts / 8,000 estimated tokens per request, 21s apart" in result.stdout
    assert "worst case 21 attempt(s)" in result.stdout
    assert "estimated cost: $0.00" in result.stdout and "no API call made" in result.stdout
    assert not missing.exists()


def test_fake_build_requires_a_separate_folder():
    result = run("build_index.py", "--fake-embeddings")
    assert result.returncode == 2 and "--fake-embeddings needs --path" in result.stderr


def test_build_inspect_and_reset_scripts_on_a_fake_index(tmp_path):
    path = str(tmp_path / "fake_index")
    built = run("build_index.py", "--fake-embeddings", "--path", path)
    assert built.returncode == 0 and "built 'plantguard_corpus': 135 points (created)" in built.stdout
    again = run("build_index.py", "--fake-embeddings", "--path", path)
    assert "embed 0, keep 135" in again.stdout and "0 request(s)" in again.stdout
    inspected = run("inspect_index.py", "--path", path, "--fake-embeddings", "--query", "pump seal leak",
                    "--asset-code", "PUMP-CENT", "--top-k", "3")
    assert inspected.returncode == 0 and '"points": 135' in inspected.stdout and "1. [" in inspected.stdout
    real_query = run("inspect_index.py", "--path", path, "--query", "pump")
    assert "no query run" in real_query.stdout
    kept = run("reset_index.py", "--path", path)
    assert "would delete collection 'plantguard_corpus' (135 points)" in kept.stdout
    deleted = run("reset_index.py", "--path", path, "--yes")
    assert deleted.returncode == 0 and "deleted collection 'plantguard_corpus' (135 points)" in deleted.stdout
    assert "does not exist" in run("reset_index.py", "--path", path, "--yes").stdout



def test_build_script_reports_an_interrupted_build_and_resumes(tmp_path, monkeypatch, capsys):
    import importlib

    from capstone.rag.embeddings import EmbeddingError, FakeEmbedder

    script = importlib.import_module("scripts.build_index")
    original = FakeEmbedder.embed_documents
    calls = []

    def flaky(self, texts):
        calls.append(len(texts))
        if len(calls) == 2:
            raise EmbeddingError("429 per-day quota", kind="quota_exhausted")
        return original(self, texts)

    monkeypatch.setattr(FakeEmbedder, "embed_documents", flaky)
    path = str(tmp_path / "idx")
    assert script.main(["--fake-embeddings", "--path", path]) == 1
    err = capsys.readouterr().err
    assert "build interrupted after storing 100 of 135" in err and "remaining 35" in err
    assert "failure kind: quota_exhausted (permanent: retrying will not help)" in err
    monkeypatch.setattr(FakeEmbedder, "embed_documents", original)
    assert script.main(["--fake-embeddings", "--path", path]) == 0
    out = capsys.readouterr().out
    assert "plan: embed 35, keep 100" in out and "135 points (updated)" in out
