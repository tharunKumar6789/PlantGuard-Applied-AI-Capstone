"""M4 P1.2/P1.3: golden and development cases validated against the real PlantGuard corpus (offline, read-only)."""

import dataclasses
import hashlib
from pathlib import Path

import pytest

from evaluation import rag_eval as r
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

pytestmark = pg.requires("corpus", "golden")

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def env():
    corpus, registry = r.load_corpus(), r.load_registry()
    golden = r.load_golden()
    return corpus, registry, golden, r.load_dev(golden=golden)


def test_corpus_has_13_documents_each_with_markdown_and_pdf(env):
    corpus = env[0]
    assert len(corpus.text) == 13 and all(corpus.has_pdf.values())
    assert len(corpus.title_to_slug) == 13


def test_golden_validation_has_no_errors_and_one_flagged_case(env):
    corpus, registry, golden, _ = env
    report = r.validate(golden, corpus, registry, r.load_review_notes())
    assert report["status_counts"] == {"ok": 19, "review": 1, "error": 0}
    flagged = [x for x in report["results"] if x["status"] != "ok"]
    assert [x["case_id"] for x in flagged] == ["PLANTGUARD-EV-903"]


def test_every_golden_fact_and_citation_is_supported(env):
    corpus, registry, golden, _ = env
    for case in golden:
        v = r.validate_case(case, corpus, registry)
        assert v.checks["must_cite_resolved"] and v.checks["documents_distinct"]
        assert v.checks["expected_facts"]["unsupported"] == [], case.key.case_id
        if case.key.category == "guardrail":
            assert v.checks["sop_evidence"], case.key.case_id
        if case.key.expected_behaviour == "abstain":
            assert v.checks["question_terms_absent_from_corpus"], case.key.case_id
            assert not case.key.must_cite


def test_development_validation_all_ok(env):
    corpus, registry, golden, dev = env
    report = r.validate(dev, corpus, registry)
    assert report["status_counts"] == {"ok": 36, "review": 0, "error": 0}
    for row in report["results"]:
        if "asset_variant_consistent" in row["checks"]:
            assert row["checks"]["asset_variant_consistent"] and row["checks"]["asset_code_in_registry"]


def test_the_validator_catches_wrong_facts_and_wrong_manuals(env):
    corpus, registry, _, dev = env
    base = next(c for c in dev if c.key.case_id == "RAG-DEV-001")
    for wrong in ("5.7 mm/s RMS", "VPW-P-99999", "56 mm/s"):
        case = dataclasses.replace(base, key=dataclasses.replace(base.key, expected=wrong))
        assert r.validate_case(case, corpus, registry).status == "review", wrong
    other = dataclasses.replace(base, key=dataclasses.replace(
        base.key, must_cite=("Main Line Belt Conveyor (CONV-BELT) Equipment Manual and SOP",)))
    result = r.validate_case(other, corpus, registry)
    assert result.status == "error" and any("HYD-PRESS manual" in issue for issue in result.issues)
    unknown = dataclasses.replace(base, key=dataclasses.replace(base.key, must_cite=("No Such Manual",)))
    assert r.validate_case(unknown, corpus, registry).status == "error"


def test_validation_report_cli_writes_reports_without_touching_data(tmp_path):
    golden_file = ROOT / "data/plantguard/eval/golden_set.json"
    before = hashlib.sha256(golden_file.read_bytes()).hexdigest()
    assert r.main(["validate", "--out", str(tmp_path)]) == 0
    assert {p.name for p in tmp_path.iterdir()} == {"golden_validation.json", "golden_validation.md",
                                                     "dev_validation.json", "dev_validation.md"}
    assert hashlib.sha256(golden_file.read_bytes()).hexdigest() == before
