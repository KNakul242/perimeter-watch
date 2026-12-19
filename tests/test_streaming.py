"""Streaming equals batch (D26, D39): frames inserted one at a time, the engine stepping after
each, give exactly the alerts of a full replay. The engine cannot see the future here because
the future is not in the database yet; this is the incremental path production would use."""

from timeline_helpers import add_frame, build, car, hazard, person

from perimeter_watch import store, timeline

FRAMES = [
    (1, "2026-12-18T12:00:00", "garage", "clear", [car(), car("white", "Ram", "ProMaster")]),
    (2, "2026-12-18T12:05:00", "garage", "clear", []),
    (3, "2026-12-18T12:20:00", "garage", "clear", [car()]),
    (4, "2026-12-18T12:42:00", "back_perimeter", "clear", [hazard()]),
    (5, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
    (6, "2026-12-19T00:08:00", "garage", "clear", []),
    (7, "2026-12-19T00:15:00", "main_gate", "clear", [person()]),
    (8, "2026-12-19T00:25:00", "main_gate", "poor", []),
    (9, "2026-12-19T00:53:00", "main_gate", "clear", [person()]),
]
ALLOW = [{"color": "blue", "make": "Ford", "model": "F150"}]
COLS = "rule, episode_key, severity, opened_severity, opened_ts, escalated_ts, closed_ts, message"


def _alerts(conn):
    return [tuple(r) for r in conn.execute(f"SELECT {COLS} FROM alerts ORDER BY alert_id")]


def test_streaming_frames_one_at_a_time_equals_batch_replay():
    batch = build(FRAMES)
    timeline.process(batch, allowlist=ALLOW)

    live = store.connect(":memory:")
    store.init_schema(live)
    engine = timeline.Engine(live, allowlist=ALLOW)
    for f in FRAMES:
        row = add_frame(live, *f)
        reading = live.execute("SELECT * FROM telemetry ORDER BY telemetry_id DESC").fetchone()
        engine.step_reading(reading)
        engine.step(row)
    live.commit()

    assert _alerts(live) == _alerts(batch)
    assert len(_alerts(live)) >= 5
