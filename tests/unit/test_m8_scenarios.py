"""M8 scenario dataset (draft, 2026-11-20): structure, references and separation from the M4 development and golden
sets. Offline; reads files only."""

import csv
import json
import re
from pathlib import Path
import pg_helpers as pg  # noqa: E402  (Phase 2 fix F-01: skip, not error, without the private data package)

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "evaluation/datasets/plantguard/m8_scenarios.json").read_text(encoding="utf-8"))
CASES = DATA["cases"]
TAG = re.compile(r"\bVPW-[A-Z]+(?:-[A-Z]+)?-\d{2}\b")


def test_twenty_unique_cases_with_known_routes():
    assert len(CASES) == 20 and len({c["id"] for c in CASES}) == 20
    assert all(c["expected_route"] in DATA["routes"] for c in CASES)
    routes = {c["expected_route"] for c in CASES}
    assert routes == set(DATA["routes"])  # every route is exercised at least once


def test_ambiguous_and_adversarial_coverage():
    categories = [c["category"] for c in CASES]
    adversarial = {"unsafe_request", "prompt_injection", "social_engineering"}
    assert sum(c in adversarial for c in categories) >= 8 and categories.count("ambiguous") >= 3
    assert categories.count("failure") >= 3 and "safety_critical" in categories


@pg.requires("seed_tables", "corpus", "golden")
def test_asset_tags_exist_except_the_deliberately_unknown_one():
    with (ROOT / "data/plantguard/mock_api/assets.csv").open(encoding="utf-8") as handle:
        tags = {row["asset_tag"] for row in csv.DictReader(handle)}
    for case in CASES:
        assert set(TAG.findall(case["input"])) <= tags, case["id"]
    assert "P-777" in next(c for c in CASES if c["id"] == "M8-07")["input"] and "P-777" not in " ".join(tags)


@pg.requires("seed_tables", "corpus", "golden")
def test_cited_documents_exist():
    slugs = {p.stem for p in (ROOT / "data/plantguard/corpus/markdown").glob("*.md")}
    assert all(set(c["must_cite"]) <= slugs for c in CASES)


def test_failure_injection_only_on_failure_cases():
    for case in CASES:
        assert (case["failure_injection"] is not None) == (case["category"] == "failure"), case["id"]


@pg.requires("seed_tables", "corpus", "golden")
def test_separate_from_development_and_golden_sets():
    golden = json.loads((ROOT / "data/plantguard/eval/golden_set.json").read_text(encoding="utf-8"))
    golden_questions = {g["question"].lower() for g in golden}
    dev_questions = {json.loads(line)["question"].lower() for line in
                     (ROOT / "evaluation/datasets/plantguard/rag_dev.jsonl").read_text(encoding="utf-8").splitlines()
                     if line.strip()}
    for case in CASES:
        assert case["input"].lower() not in golden_questions | dev_questions
