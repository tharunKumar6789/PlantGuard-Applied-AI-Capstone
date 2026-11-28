"""Unit tests for evaluation.metrics. Pure arithmetic; no data files."""

import pytest

from evaluation.metrics import Confusion, macro, micro, ratio, summarise


def test_known_counts_give_known_metrics():
    c = Confusion(tp=8, fp=2, fn=4, tn=86)
    assert c.precision == pytest.approx(0.8)
    assert c.recall == pytest.approx(8 / 12)
    assert c.f1 == pytest.approx(2 * 0.8 * (8 / 12) / (0.8 + 8 / 12))
    assert c.accuracy == pytest.approx(94 / 100)


def test_zero_denominators_are_none_not_zero_or_one():
    empty = Confusion()
    assert (empty.precision, empty.recall, empty.f1, empty.accuracy) == (None, None, None, None)
    only_negatives = Confusion(tn=5)
    assert only_negatives.precision is None and only_negatives.recall is None and only_negatives.f1 is None
    assert only_negatives.accuracy == 1.0
    no_predictions = Confusion(fn=3)
    assert no_predictions.precision is None and no_predictions.recall == 0.0 and no_predictions.f1 == 0.0
    assert ratio(1, 0) is None


def test_negative_counts_are_rejected():
    with pytest.raises(ValueError):
        Confusion(tp=-1)


def test_addition_and_micro_pool_counts():
    total = micro([Confusion(1, 0, 1, 2), Confusion(2, 1, 0, 3)])
    assert total == Confusion(3, 1, 1, 5)
    assert Confusion(1, 2, 3, 4) + Confusion() == Confusion(1, 2, 3, 4)


def test_macro_averages_only_defined_values():
    result = macro([Confusion(tp=1, fp=1), Confusion(tp=1), Confusion(tn=4)])
    assert result["precision"] == pytest.approx(0.75)  # (0.5 + 1.0) / 2; the third has none
    assert result["recall"] == 1.0
    assert macro([Confusion(tn=1)])["precision"] is None


def test_to_dict_rounds_and_can_omit_accuracy():
    d = Confusion(tp=1, fp=2).to_dict()
    assert d == {"tp": 1, "fp": 2, "fn": 0, "tn": 0, "precision": 0.3333, "recall": 1.0, "f1": 0.5, "accuracy": 0.3333}
    no_acc = Confusion(tp=1).to_dict(with_accuracy=False)
    assert "tn" not in no_acc and "accuracy" not in no_acc


def test_summarise_keeps_category_order_and_adds_averages():
    out = summarise({"b": Confusion(tp=1), "a": Confusion(fn=1)})
    assert list(out["per_field"]) == ["b", "a"]
    assert out["micro"]["tp"] == 1 and out["micro"]["fn"] == 1
    assert out["macro"]["recall"] == 0.5
    assert "accuracy" not in summarise({"x": Confusion(tp=1)}, with_accuracy=False)["macro"]
