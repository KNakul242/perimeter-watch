"""Alert eval matching (D8, D53, D57) on hand-built cases."""

from evals import alert_eval as A

FRAMES = {10: "2026-12-18T12:00:00", 39: "2026-12-18T15:00:00", 40: "2026-12-18T15:10:00"}


def alert(rule, frame=None, ts=None, sev="warning"):
    return {"rule": rule, "opened_frame_id": frame, "opened_ts": ts or FRAMES[frame],
            "opened_severity": sev}  # fmt: skip


def test_exact_frame_match_and_false_positive():
    exp = [{"rule": "night_person", "frame_id": 10}]
    got = [alert("night_person", 10), alert("night_person", 39)]
    tp, fn, fp = A.match(exp, got, FRAMES)
    assert (len(tp), len(fn), len(fp)) == (1, 0, 1)


def test_s2_counts_from_previous_frame_to_expected_frame():
    exp = [{"rule": "s2_drone_safety", "frame_id": 40}]
    early = alert("s2_drone_safety", ts="2026-12-18T15:07:30")  # between frames 39 and 40
    tp, fn, fp = A.match(exp, [early], FRAMES)
    assert len(tp) == 1 and not fp
    too_early = alert("s2_drone_safety", ts="2026-12-18T14:59:00")  # before frame 39
    tp, fn, fp = A.match(exp, [too_early], FRAMES)
    assert len(fn) == 1 and len(fp) == 1


def test_each_expected_alert_matches_once():
    exp = [{"rule": "night_person", "frame_id": 10}]
    tp, fn, fp = A.match(exp, [alert("night_person", 10), alert("night_person", 10)], FRAMES)
    assert len(tp) == 1 and len(fp) == 1
