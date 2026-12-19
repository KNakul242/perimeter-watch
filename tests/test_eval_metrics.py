"""Eval metric functions on tiny hand-built cases, before they score anything (rules §2)."""

import pytest

from evals import metrics

GT_CAR = {"type": "vehicle", "attributes": {"color": "blue", "make": "Ford", "model": "F150"}}
GT_PERSON = {"type": "person", "attributes": {"top": "red hoodie"}}


def obs(t, conf=0.9, **attrs):
    return {
        "object_type": t,
        "confidence": conf,
        "attributes": {k: {"value": v} for k, v in attrs.items()},
    }  # noqa: E501


def test_attribute_match_rules():
    assert metrics.attr_matches("top", "red hoodie", "red top")  # both sides normalized
    assert metrics.attr_matches("model", "F150", "f150")
    assert metrics.attr_matches("top", "black", "black top")
    assert not metrics.attr_matches("color", "blue", "black")
    assert metrics.attr_matches("activity", "grilling, light cooking smoke", "grilling")
    assert metrics.attr_matches("blocking", True, "true")
    assert not metrics.attr_matches("blocking", True, "false")


def test_pairing_is_one_to_one_and_type_bound():
    pairs = metrics.pair_objects(
        [GT_CAR, GT_PERSON], [obs("vehicle", color="blue", make="ford"), obs("person")]
    )
    assert pairs == {0: 0, 1: 1}
    assert metrics.pair_objects([GT_CAR], [obs("person", top="blue")]) == {}


def test_completeness_counts_matched_attributes():
    frames = {1: ([GT_CAR], [obs("vehicle", color="blue", make="ford")])}
    assert metrics.completeness(frames) == (2, 3)


def test_object_precision():
    frames = {1: ([GT_CAR], [obs("vehicle"), obs("person")]), 2: ([], [obs("animal")])}
    assert metrics.object_precision(frames) == (1, 3)


def test_faithfulness_on_raw_output():
    caption = "A blue Ford F-150 pickup."
    out = {
        "observations": [
            {"span": "A blue Ford F-150 pickup", "attributes": [
                {"span": "blue", "value": "blue"},
                {"span": "F-150", "value": "truck"},     # value not in span
                {"span": "Chevy", "value": "Chevy"},     # span not in caption
            ]},
            {"span": "a red car", "attributes": []},     # object span not in caption
        ]
    }  # fmt: skip
    assert metrics.faithfulness(caption, out) == (2, 5)


def test_recall_at_fpr_picks_max_recall_under_target():
    # Two positive objects (conf 0.9, 0.5); negatives: 4 empty frames, one with a 0.6 object.
    pos = [0.9, 0.5]
    neg = [0.6, None, None, None]
    assert metrics.operating_point(pos, neg, fpr_max=0.0) == pytest.approx((0.9, 0.5, 0.0))
    assert metrics.operating_point(pos, neg, fpr_max=0.25) == pytest.approx((0.5, 1.0, 0.25))


def test_score_at_cutoff():
    assert metrics.rates_at([0.9, 0.5], [0.6, None], cutoff=0.7) == (0.5, 0.0)


def test_wilson_interval():
    lo, hi = metrics.wilson(8, 10)
    assert 0.49 < lo < 0.5 and 0.94 < hi < 0.95
    assert metrics.wilson(0, 0) == (0.0, 1.0)
