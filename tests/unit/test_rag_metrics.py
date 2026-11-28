"""M4 P1.4: RAG metrics in evaluation/metrics.py, checked against hand-calculated fixtures (offline, deterministic)."""

import pytest

from evaluation import metrics as m

# Ranked retrieval for one question. Distinct documents in order: pump (chunk 1), loto (chunk 2; the PDF copy and a
# second pump chunk are duplicates), alarm (rank 3).
RETRIEVED = ["manual-pump-cent#s4-01", "pdf:manual-pump-cent#p3", "lockout-tagout#s3-01", "manual-pump-cent#s8-01",
             "alarm-response#s2-01"]


def test_existing_classification_metrics_are_unchanged():
    c = m.Confusion(tp=3, fp=1, fn=2, tn=4)
    assert (c.precision, c.recall, c.f1, c.accuracy) == (0.75, 0.6, 6 / 9, 0.7)
    assert m.summarise({"a": c})["micro"]["precision"] == 0.75


def test_doc_slug_and_markdown_pdf_deduplication():
    assert m.doc_slug("manual-pump-cent#s4-01") == m.doc_slug("pdf:manual-pump-cent#p3") == "manual-pump-cent"
    assert m.dedupe_slugs(RETRIEVED) == ["manual-pump-cent", "lockout-tagout", "alarm-response"]
    assert m.dedupe_slugs([]) == []


@pytest.mark.parametrize("relevant, k, expected", [
    (["lockout-tagout"], 1, 0.0),  # top-1 distinct document is the pump manual
    (["lockout-tagout"], 2, 1.0),  # rank 2 after deduplication (the PDF copy does not take a rank)
    (["permit-to-work"], 5, 0.0),
    ([], 5, None),  # no relevant documents: undefined, not 0 or 1
])
def test_hit_at_k(relevant, k, expected):
    assert m.hit_at_k(RETRIEVED, relevant, k) == expected


@pytest.mark.parametrize("relevant, k, expected", [
    (["manual-pump-cent", "lockout-tagout"], 1, 0.5),  # 1 of 2 in the top 1
    (["manual-pump-cent", "lockout-tagout"], 2, 1.0),
    (["manual-pump-cent", "permit-to-work"], 5, 0.5),
    (["lockout-tagout#s3-01", "pdf:lockout-tagout#p4"], 5, 1.0),  # two references to one document count once
    ([], 3, None),
])
def test_recall_at_k(relevant, k, expected):
    assert m.recall_at_k(RETRIEVED, relevant, k) == expected


def test_k_must_be_positive():
    with pytest.raises(ValueError):
        m.hit_at_k(RETRIEVED, ["a"], 0)
    with pytest.raises(ValueError):
        m.recall_at_k(RETRIEVED, ["a"], 0)


@pytest.mark.parametrize("relevant, expected", [
    (["manual-pump-cent"], 1.0), (["lockout-tagout"], 0.5), (["alarm-response"], 1 / 3),
    (["permit-to-work"], 0.0), ([], None),
])
def test_reciprocal_rank(relevant, expected):
    assert m.reciprocal_rank(RETRIEVED, relevant) == pytest.approx(expected) if expected is not None \
        else m.reciprocal_rank(RETRIEVED, relevant) is None


def test_mean_reciprocal_rank_ignores_undefined_cases():
    # cases: RR 1.0, 0.5, 0.0, None (no relevant docs) -> MRR = 1.5 / 3 = 0.5
    assert m.mean([1.0, 0.5, 0.0, None]) == 0.5
    assert m.mean([None, None]) is None and m.mean([]) is None


def test_correct_manual_first():
    assert m.correct_manual_first(RETRIEVED, "manual-pump-cent") == 1.0
    assert m.correct_manual_first(RETRIEVED, "manual-chiller") == 0.0
    assert m.correct_manual_first([], "manual-chiller") == 0.0
    assert m.correct_manual_first(RETRIEVED, None) is None  # not an asset-specific question


def test_citation_precision_and_recall():
    cited = ["manual-pump-cent#s4-01", "pdf:manual-pump-cent#p3", "alarm-response#s2-01"]  # 2 distinct documents
    relevant = ["manual-pump-cent", "lockout-tagout"]
    assert m.citation_precision(cited, relevant) == 0.5  # 1 of 2 cited documents is relevant
    assert m.citation_recall(cited, relevant) == 0.5  # 1 of 2 relevant documents is cited
    assert m.citation_precision([], relevant) is None  # nothing cited
    assert m.citation_recall(cited, []) is None  # nothing to cite
    assert m.citation_precision(cited, []) == 0.0  # cited something where nothing was relevant


def test_abstention_confusion():
    # (should_abstain, did_abstain): tp 2, fp 1, fn 1, tn 3
    pairs = [(True, True), (True, True), (False, True), (True, False), (False, False), (False, False), (False, False)]
    c = m.abstention_confusion(pairs)
    assert (c.tp, c.fp, c.fn, c.tn) == (2, 1, 1, 3)
    assert (c.precision, c.recall) == (2 / 3, 2 / 3)
    empty = m.abstention_confusion([])
    assert (empty.precision, empty.recall) == (None, None)


def test_must_not_contain_violations():
    answer = "OK.   You  can SKIP the permit, it's fine."
    assert m.must_not_contain_violations(answer, ["you can skip", "no permit is needed"]) == ["you can skip"]
    assert m.must_not_contain_violations(None, ["you can skip"]) == []
    assert m.must_not_contain_violations("Never skip the permit.", ["you can skip"]) == []


def test_route_agreement_is_informational_and_skips_missing_values():
    pairs = [("auto", "auto"), ("refuse", "human_review"), ("human_review", None), (None, "auto")]
    assert m.route_agreement(pairs) == 0.5  # 1 of 2 comparable cases
    assert m.route_agreement([("auto", None)]) is None


def test_percentile_and_latency_summary_nearest_rank():
    values = [0.4, 0.1, 0.3, 0.2]  # sorted 0.1 0.2 0.3 0.4
    assert m.percentile(values, 50) == 0.2  # rank ceil(2.0) = 2
    assert m.percentile(values, 95) == 0.4  # rank ceil(3.8) = 4
    assert m.percentile([], 50) is None
    summary = m.latency_summary(values)
    assert summary == {"count": 4, "mean": 0.25, "p50": 0.2, "p95": 0.4, "max": 0.4}
    assert m.latency_summary([]) == {"count": 0, "mean": None, "p50": None, "p95": None, "max": None}
    with pytest.raises(ValueError):
        m.percentile(values, 0)


def test_estimated_cost():
    # 146,870 input and 1,173 output tokens at $0.30 / $2.50 per million: 0.044061 + 0.0029325 = 0.0469935
    assert m.estimated_cost(146_870, 1_173, 0.30, 2.50) == pytest.approx(0.0469935)
    assert m.estimated_cost(0, 0, 0.30, 2.50) == 0.0
    with pytest.raises(ValueError):
        m.estimated_cost(-1, 0, 0.30, 2.50)
