"""E2: replay the rules from the extraction cache with other thresholds; diff vs shipped."""

import dataclasses

from perimeter_watch import config, replay, startup, store


def _shipped():
    conn = store.connect_readonly(startup.run().db_path)
    return [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY alert_id")]


def test_default_thresholds_reproduce_shipped_alerts_exactly():
    got = replay.run(config.THRESHOLDS)
    keys = ("rule", "episode_key", "severity", "opened_ts", "escalated_ts", "closed_ts")
    assert [tuple(a[k] for k in keys) for a in got] == [
        tuple(a[k] for k in keys) for a in _shipped()
    ]
    assert replay.diff(_shipped(), got) == {"added": [], "removed": [], "changed": []}


def test_three_passes_moves_loitering_to_frame_130():
    t = dataclasses.replace(config.THRESHOLDS, loiter_min_passes=3)
    d = replay.diff(_shipped(), replay.run(t))
    (c,) = [c for c in d["changed"] if c["rule"] == "loitering"]
    assert c["before"]["opened_ts"].endswith("00:15:00") and c["after"]["opened_ts"].endswith(
        "00:53:00"
    )
    assert not d["added"] and not d["removed"]


def test_battery_threshold_change_opens_s2_earlier():
    t = dataclasses.replace(config.THRESHOLDS, battery_low_pct=22)
    d = replay.diff(_shipped(), replay.run(t))
    assert any(c["rule"] == "s2_drone_safety" for c in d["changed"] + d["added"])


def test_replay_never_touches_global_config():
    before = config.THRESHOLDS
    replay.run(dataclasses.replace(before, loiter_min_passes=4))
    assert config.THRESHOLDS is before
