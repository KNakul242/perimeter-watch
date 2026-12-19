from evals import query_eval as Q


def test_f1_and_accuracy_rule():
    assert Q.f1([10, 12], [10, 12, 15]) == 0.8
    assert Q.f1([], [15]) == 0.0
    assert Q.accurate([15], [15]) and not Q.accurate([16], [15])
    assert not Q.accurate([10, 11, 13, 14], [10, 12, 15])  # F1 0.29 < 0.5
