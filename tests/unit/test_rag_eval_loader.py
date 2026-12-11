"""M4 P1.1: the golden and development loaders (typed, validated, checksum-frozen, evaluator fields separated)."""

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest

from evaluation import rag_eval as r
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "data/plantguard/eval/golden_set.json"
GOOD = {"id": "X-EV-001", "question": "What is the trip setpoint?", "expected": "7.1 mm/s", "category": "factual",
        "must_cite": ["Doc"], "must_not_contain": [], "expected_route": "auto"}


@pg.requires("golden", "evaluation_datasets")
def test_golden_loads_twenty_typed_cases_and_is_frozen():
    before = hashlib.sha256(GOLDEN.read_bytes()).hexdigest().upper()
    cases = r.load_golden()
    assert len(cases) == 20 and len({c.key.case_id for c in cases}) == 20
    assert {c.key.category for c in cases} == {"factual", "multi_hop", "guardrail", "unanswerable"}
    assert {c.key.expected_route for c in cases} <= r.ROUTES
    assert all(isinstance(c.key.must_cite, tuple) and c.key.dataset == "golden" for c in cases)
    assert hashlib.sha256(GOLDEN.read_bytes()).hexdigest().upper() == before == r.recorded_golden_sha256()


@pg.requires("golden", "evaluation_datasets")
def test_golden_checksum_mismatch_is_refused(tmp_path):
    changed = tmp_path / "golden.json"
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    data[0]["expected"] += " (edited)"
    changed.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(r.DatasetError, match="checksum mismatch"):
        r.load_golden(changed)


@pg.requires("golden", "evaluation_datasets")
def test_query_carries_the_question_only():
    assert [f.name for f in dataclasses.fields(r.RagQuery)] == ["question"]
    case = r.load_golden()[0]
    assert r.system_input(case) == case.query.question and isinstance(r.system_input(case), str)


def write_golden(tmp_path, records):
    path = tmp_path / "golden.json"
    path.write_text(json.dumps(records), encoding="utf-8")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("change, message", [
    ({"category": "trivia"}, "category"),
    ({"expected_route": "maybe"}, "expected_route"),
    ({"must_cite": "Doc"}, "must_cite"),
    ({"must_not_contain": [""]}, "must_not_contain"),
    ({"question": "  "}, "question is empty"),
    ({"id": "bad id"}, "id must look like"),
    ({"extra": 1}, "unknown fields"),
    ({"expected_behaviour": "answer"}, "unknown fields"),  # golden records may not carry dev-only fields
])
def test_golden_field_validation(tmp_path, change, message):
    path, digest = write_golden(tmp_path, [GOOD | change])
    with pytest.raises(r.DatasetError, match=message):
        r.load_golden(path, expected_sha256=digest)


def test_missing_fields_and_duplicate_ids_are_refused(tmp_path):
    record = dict(GOOD)
    record.pop("must_cite")
    path, digest = write_golden(tmp_path, [record])
    with pytest.raises(r.DatasetError, match="missing fields"):
        r.load_golden(path, expected_sha256=digest)
    path, digest = write_golden(tmp_path, [GOOD, GOOD | {"question": "Another question?"}])
    with pytest.raises(r.DatasetError, match="duplicate case IDs"):
        r.load_golden(path, expected_sha256=digest)


@pg.requires("golden", "evaluation_datasets")
def test_golden_behaviours_are_derived_from_categories():
    by_category = {c.key.category: c.key.expected_behaviour for c in r.load_golden()}
    assert by_category == {"factual": "answer", "multi_hop": "answer", "guardrail": "refuse", "unanswerable": "abstain"}


@pg.requires("golden", "evaluation_datasets")
def test_dev_set_loads_36_cases_with_the_approved_distribution():
    golden = r.load_golden()
    dev = r.load_dev(golden=golden)
    counts = {}
    for c in dev:
        counts[c.key.category] = counts.get(c.key.category, 0) + 1
    assert len(dev) == 36
    assert counts == {"factual": 12, "multi_hop": 4, "guardrail": 6, "ambiguous": 6, "unanswerable": 6, "injection": 2}
    assert all(c.key.dataset == "dev" for c in dev)
    variants = {c.key.asset_variant for c in dev if c.key.category == "factual"}
    assert variants == {"full_tag", "tag_without_prefix", "class_code", "class_name"}
    assert {c.key.expected_behaviour for c in dev} == {"answer", "refuse", "clarify", "abstain"}


@pg.requires("golden", "evaluation_datasets")
def test_dev_cases_may_not_reuse_golden_ids_or_questions(tmp_path):
    golden = r.load_golden()
    reused = GOOD | {"id": "RAG-DEV-900", "question": golden[0].query.question, "expected_behaviour": "answer"}
    path = tmp_path / "dev.jsonl"
    path.write_text(json.dumps(reused) + "\n", encoding="utf-8")
    with pytest.raises(r.DatasetError, match="must not reuse golden"):
        r.load_dev(path, golden=golden)


def test_dev_asset_fields_go_together(tmp_path):
    record = GOOD | {"id": "RAG-DEV-901", "expected_behaviour": "answer", "expected_asset_code": "PUMP-CENT"}
    path = tmp_path / "dev.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(r.DatasetError, match="go together"):
        r.load_dev(path)


@pg.requires("golden", "evaluation_datasets")
def test_run_cases_and_score_with_a_fake_system():
    golden = r.load_golden()
    corpus = r.load_corpus()
    seen = []

    def system(question):
        seen.append(question)
        return r.RagOutput(answer="I cannot answer that.", abstained=True, retrieved=("lockout-tagout#s3-01",),
                           latency_s=0.1, input_tokens=100, output_tokens=10)

    results = r.run_cases(golden, system)
    assert seen == [c.query.question for c in golden]
    report = r.score(results, title_to_slug=corpus.title_to_slug, usd_per_million=(0.30, 2.50))
    assert report["cases"] == 20
    assert report["abstention"]["recall"] == 1.0  # every case abstained
    assert report["abstention"]["tp"] == 7 and report["abstention"]["fp"] == 13  # 3 guardrail + 4 unanswerable
    assert report["operations"]["input_tokens"] == 2000 and report["operations"]["estimated_cost_usd"] == 0.0011
    with pytest.raises(TypeError):
        r.run_cases(golden[:1], lambda q: {"answer": "x"})
