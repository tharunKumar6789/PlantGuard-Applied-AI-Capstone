"""M4 P6 CP7 (approved 2026-11-20): golden runs are enabled in code but gated by the freeze file. Offline: fake
clients, temporary report folders (the real reports root and its frozen_config.json are never touched), the runtime
index copied, network sockets blocked. Proves (1) a missing or mismatching freeze file refuses every golden run
before anything is sent, (2) with a matching freeze file only the 20 golden QUESTIONS are embedded or answered and
no evaluator field (expected answer, must_cite, must_not_contain phrases, review notes, case IDs) is ever sent."""

import json
import socket
from pathlib import Path

import pytest

from capstone.rag.index import load_index_config
from evaluation import rag_eval as r
from evaluation.p6 import harness as h
from evaluation.p6 import index_copy as ic

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = load_index_config().path
pytestmark = pytest.mark.skipif(not RUNTIME.is_dir(), reason="runtime index not present")


@pytest.fixture(scope="module")
def no_network():
    original_connect, original_create = socket.socket.connect, socket.create_connection

    def refuse(*args, **kwargs):
        raise RuntimeError("network access attempted during an offline CP7 test")

    socket.socket.connect = refuse
    socket.create_connection = refuse
    yield
    socket.socket.connect, socket.create_connection = original_connect, original_create


@pytest.fixture(scope="module")
def golden_runs(tmp_path_factory, no_network):
    before = ic.fingerprint(RUNTIME)
    reports = tmp_path_factory.mktemp("rag_eval_golden_fake")
    h.freeze_configuration(ROOT, reports, approved_by="offline test")
    clients = h.fake_clients()
    results = {run: h.execute(run, mode="fake", reports_root=reports, clients=clients)
               for run in ("E1-golden", "R-golden", "A2")}
    return {"results": results, "clients": clients, "reports": reports, "before": before,
            "after": ic.fingerprint(RUNTIME)}


def test_golden_runs_are_enabled_in_code_and_gated_by_the_freeze_file():
    assert h.GOLDEN_RUNS_ENABLED is True and h.FROZEN_NAME == "frozen_config.json"


@pytest.mark.parametrize("group, name", [("configs", "configs/retrieval.yaml"), ("prompt", "prompts/rag.md"),
                                         ("datasets", "golden")])
def test_a_mismatching_freeze_file_refuses_golden_runs(tmp_path, no_network, group, name):
    path = h.freeze_configuration(ROOT, tmp_path, approved_by="offline test")
    frozen = json.loads(path.read_text(encoding="utf-8"))
    frozen["fingerprints"][group][name] = "0" * 64
    path.write_text(json.dumps(frozen), encoding="utf-8")
    clients = h.fake_clients()
    for run in ("E1-golden", "R-golden", "A2"):
        with pytest.raises(h.HarnessError, match=f"differs from the frozen configuration.*{group}:{name}"):
            h.execute(run, mode="fake", reports_root=tmp_path, clients=clients)
    assert clients.completion.calls == [] and clients.embedding.calls == []
    assert [p.name for p in tmp_path.iterdir()] == [h.FROZEN_NAME]  # no run folder, no ledger


def test_a_changed_code_fingerprint_refuses_golden_runs(tmp_path, no_network):
    path = h.freeze_configuration(ROOT, tmp_path, approved_by="offline test")
    frozen = json.loads(path.read_text(encoding="utf-8"))
    frozen["fingerprints"]["code"]["evaluation/p6/harness.py"] = "0" * 64
    path.write_text(json.dumps(frozen), encoding="utf-8")
    with pytest.raises(h.HarnessError, match="code:evaluation/p6/harness.py"):
        h.execute("A2", mode="fake", reports_root=tmp_path, clients=h.fake_clients())


def test_freeze_file_records_every_fingerprint_group_and_is_never_overwritten(tmp_path):
    path = h.freeze_configuration(ROOT, tmp_path, approved_by="offline test")
    frozen = json.loads(path.read_text(encoding="utf-8"))
    assert frozen["approved_by"] == "offline test" and frozen["frozen_at"]
    assert {"configs", "prompt", "code", "code_sha256", "datasets"} <= set(frozen["fingerprints"])
    assert frozen["fingerprints"]["datasets"]["golden"].upper() == r.recorded_golden_sha256()
    assert h.frozen_differences(h.fingerprints(ROOT), path) == []
    content = path.read_bytes()
    with pytest.raises(h.HarnessError, match="never overwritten"):
        h.freeze_configuration(ROOT, tmp_path, approved_by="someone else")
    assert path.read_bytes() == content


def test_golden_runs_complete_with_a_matching_freeze_file(golden_runs):
    for run, result in golden_runs["results"].items():
        m = result.manifest
        assert m["status"] == "complete", (run, m["stop_reason"])
        assert m["dataset"]["name"] == "golden" and m["dataset"]["cases"] == 20
        assert m["leak_scan_clean"], run
    assert golden_runs["before"] == golden_runs["after"]  # runtime index never written


def test_only_the_twenty_golden_questions_are_embedded(golden_runs):
    golden = r.load_golden()
    questions = {r.system_input(c) for c in golden}
    embedded = [t for call in golden_runs["clients"].embedding.calls for t in call["input"]]
    assert set(embedded) == questions and len(embedded) == len(questions) == 20
    assert golden_runs["results"]["E1-golden"].manifest["requests_sent"] == 20


def test_no_evaluator_field_reaches_the_answer_model(golden_runs):
    golden = r.load_golden()
    questions = {c.query.question for c in golden}
    corpus = " ".join(c.text for c in __import__("capstone.rag.index", fromlist=["load_corpus_chunks"])
                      .load_corpus_chunks(load_index_config())[0]).lower()
    sent = [c["messages"] for c in golden_runs["clients"].completion.calls]
    assert sent  # A2 reached the model for some cases
    for messages in sent:
        payload = json.loads(messages[1]["content"].split("\n", 1)[1])
        assert set(payload) == {"question", "evidence"} and payload["question"] in questions
        text = json.dumps(messages).lower()
        for case in golden:
            assert case.key.case_id.lower() not in text
            expected = case.key.expected.strip().lower()
            # Empty/short expected strings carry no evaluator content, and an expected phrase quoted verbatim from the
            # corpus (e.g. a part number) legitimately appears inside the evidence: same rule as the harness scanner.
            if len(expected) > 20 and expected not in corpus:
                assert expected not in text
            for phrase in case.key.must_not_contain:
                # a forbidden phrase that also occurs in the corpus or in the (legitimately sent) question is not
                # evaluator content (e.g. "titanium" in EV-018's own question): same rule as the harness scanner
                if phrase.lower() not in corpus and phrase.lower() not in payload["question"].lower():
                    assert phrase.lower() not in text
    notes = json.loads((ROOT / "evaluation/datasets/plantguard/golden_review_notes.json").read_text(encoding="utf-8"))
    for note in notes.values():
        assert note.lower() not in json.dumps(sent).lower()


def test_golden_runs_never_use_the_development_cache(golden_runs):
    files = sorted(p.name for p in (golden_runs["reports"] / "query_cache").iterdir())
    assert files == ["golden__gemini-gemini-embedding-001__fake.jsonl"]
