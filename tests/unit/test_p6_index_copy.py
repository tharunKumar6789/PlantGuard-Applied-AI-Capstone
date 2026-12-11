"""M4 P6.0 unit tests: copying a local Qdrant index and querying only the copy. A synthetic "runtime" index is built
in a temporary folder with FakeEmbedder; the real runtime index is covered by the integration test."""

import dataclasses
import json

import pytest

from capstone.rag.embeddings import FakeEmbedder
from capstone.rag.index import CorpusIndex, load_corpus_chunks, load_index_config, open_client
from evaluation.p6 import index_copy as ic
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("chunks", "ingestion_report")

REAL = load_index_config()
EMBEDDER = FakeEmbedder(dimension=32)


@pytest.fixture()
def runtime(tmp_path):
    config = dataclasses.replace(REAL, path=tmp_path / "runtime_qdrant", collection="test_corpus")
    chunks, sha = load_corpus_chunks(config)
    with open_client(config.path) as client:
        CorpusIndex(client, config, EMBEDDER).build(chunks[:12], sha)
    return config


def test_copy_is_verified_and_the_source_unchanged(runtime, tmp_path):
    before = ic.fingerprint(runtime.path)
    copy = ic.copy_runtime_index(runtime.path, tmp_path / "run", collection="test_corpus", expected_points=12)
    assert copy.points == 12 and copy.collection == "test_corpus" and copy.path == tmp_path / "run" / "index_copy"
    assert copy.source_fingerprint == before and copy.verify_source_unchanged()
    assert {k: v for k, v in ic.fingerprint(copy.path).items() if k != ic.MARKER} == before
    summary = copy.as_dict()
    assert summary["points"] == 12 and "path" not in json.dumps(summary).lower()


def test_queries_use_only_the_copy(runtime, tmp_path):
    before = ic.fingerprint(runtime.path)
    copy = ic.copy_runtime_index(runtime.path, tmp_path / "run", collection="test_corpus", expected_points=12)
    config = copy.index_config(runtime)
    assert config.path == copy.path
    with open_client(config.path) as client:
        hits = CorpusIndex(client, config, EMBEDDER).search("pump vibration", top_k=3)
    assert len(hits) == 3
    assert ic.fingerprint(runtime.path) == before  # the source was never opened or written


def test_the_runtime_folder_is_rejected_as_a_target(runtime, tmp_path):
    for target in (runtime.path, runtime.path / "collection"):
        with pytest.raises(ic.IndexCopyError, match="runtime index folder"):
            ic.assert_not_runtime(target, runtime.path)
    with pytest.raises(ic.IndexCopyError, match="outside the runtime"):
        ic.copy_runtime_index(runtime.path, runtime.path / "run", collection="test_corpus")
    copy = ic.copy_runtime_index(runtime.path, tmp_path / "run", collection="test_corpus", expected_points=12)
    with pytest.raises(ic.IndexCopyError):
        dataclasses.replace(copy, path=runtime.path).index_config(runtime)


def test_copy_refuses_overwrite_wrong_collection_and_wrong_count(runtime, tmp_path):
    ic.copy_runtime_index(runtime.path, tmp_path / "run", collection="test_corpus", expected_points=12)
    with pytest.raises(ic.IndexCopyError, match="already exists"):
        ic.copy_runtime_index(runtime.path, tmp_path / "run", collection="test_corpus")
    with pytest.raises(ic.IndexCopyError, match="not in the runtime index"):
        ic.copy_runtime_index(runtime.path, tmp_path / "run2", collection="other")
    with pytest.raises(ic.IndexCopyError, match="expected 135"):
        ic.copy_runtime_index(runtime.path, tmp_path / "run3", collection="test_corpus", expected_points=135)
    with pytest.raises(ic.IndexCopyError, match="not found"):
        ic.fingerprint(tmp_path / "missing")


def test_only_the_marked_copy_can_be_removed(runtime, tmp_path):
    run = tmp_path / "run"
    copy = ic.copy_runtime_index(runtime.path, run, collection="test_corpus", expected_points=12)
    for bad in (dataclasses.replace(copy, path=runtime.path), dataclasses.replace(copy, path=run)):
        with pytest.raises(ic.IndexCopyError):
            ic.remove_copy(bad, run)
    unmarked = run / "index_copy_other"
    unmarked.mkdir()
    with pytest.raises(ic.IndexCopyError):
        ic.remove_copy(dataclasses.replace(copy, path=unmarked), run)
    ic.remove_copy(copy, run)
    assert not copy.path.exists() and runtime.path.exists() and unmarked.exists()
    assert ic.fingerprint(runtime.path) == copy.source_fingerprint
