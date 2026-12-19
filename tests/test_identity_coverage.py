"""Identity across frames (D5, D31, D33, D36) and coverage (D9), via the temporal engine."""

import json

from timeline_helpers import build, car, person

from perimeter_watch import queries, timeline


def _obs(conn):
    return conn.execute(
        "SELECT frame_id, entity_id, identity, identity_candidates FROM observations "
        "ORDER BY frame_id, observation_id"
    ).fetchall()


def _events(conn, entity_id):
    return conn.execute(
        "SELECT * FROM events WHERE entity_id = ? ORDER BY event_id", (entity_id,)
    ).fetchall()


def test_d9_required_gate_garage_gate_is_one_presence():
    # Seen at gate, then a garage frame (gate out of view), then gate again:
    # neither "left" nor "re-entered" may happen.
    conn = build([
        (1, "12:00", "main_gate", "clear", [car()]),
        (2, "12:05", "garage", "clear", []),
        (3, "12:10", "main_gate", "clear", [car()]),
    ])  # fmt: skip
    timeline.process(conn)
    (ev,) = _events(conn, 1)
    assert ev["presence_state"] == "present" and ev["absent_frame_id"] is None
    assert ev["start_frame_id"] == 1 and ev["end_frame_id"] == 3
    ent = conn.execute("SELECT * FROM entities WHERE entity_id = 1").fetchone()
    assert ent["entry_count"] == 1 and ent["sighting_count"] == 2


def test_clear_view_without_entity_confirms_absence_then_reentry():
    conn = build([
        (1, "12:00", "main_gate", "clear", [car()]),
        (2, "12:05", "main_gate", "clear", []),
        (3, "12:30", "main_gate", "clear", [car()]),
    ])  # fmt: skip
    timeline.process(conn)
    first, second = _events(conn, 1)
    assert first["presence_state"] == "confirmed_absent" and first["absent_frame_id"] == 2
    assert second["start_frame_id"] == 3 and second["presence_state"] == "present"
    assert conn.execute("SELECT entry_count FROM entities").fetchone()[0] == 2


def test_fog_frame_confirms_nothing():
    conn = build([
        (1, "00:01", "main_gate", "clear", [person()]),
        (2, "00:10", "main_gate", "poor", []),
        (3, "00:20", "main_gate", "clear", [person()]),
    ])  # fmt: skip
    timeline.process(conn)
    (ev,) = _events(conn, 1)
    assert ev["presence_state"] == "present" and ev["end_frame_id"] == 3


def test_fog_after_sighting_leaves_presence_unconfirmed():
    conn = build([
        (1, "00:01", "main_gate", "clear", [person()]),
        (2, "00:10", "main_gate", "poor", []),
    ])  # fmt: skip
    timeline.process(conn)
    assert _events(conn, 1)[0]["presence_state"] == "present_unconfirmed"


def test_lookalike_without_make_is_never_merged():
    # D31: a blue pickup with no make/model shares only colour and type with the F150.
    conn = build([
        (1, "12:00", "garage", "clear", [car()]),
        (2, "12:30", "main_gate", "clear", [car(make=None, model=None, body="pickup")]),
    ])  # fmt: skip
    timeline.process(conn)
    ids = {r["entity_id"] for r in _obs(conn)}
    assert len(ids) == 2


def test_spelling_variants_are_one_vehicle():
    conn = build([
        (1, "12:00", "garage", "clear", [car(model="F150")]),
        (2, "12:06", "main_gate", "clear", [car(model="F-150")]),
    ])  # fmt: skip
    timeline.process(conn)
    assert [r["identity"] for r in _obs(conn)] == ["new", "matched"]
    assert len({r["entity_id"] for r in _obs(conn)}) == 1


def test_two_people_in_one_frame_then_ambiguous_return():
    # D33: two people in black at 17:00; one returns at 17:07 -> ambiguous, not merged.
    conn = build([
        (1, "17:00", "garage", "clear", [person("black top"), person("black top")]),
        (2, "17:07", "garage", "clear", [person("black top")]),
    ])  # fmt: skip
    timeline.process(conn)
    rows = _obs(conn)
    assert rows[0]["entity_id"] != rows[1]["entity_id"]
    assert rows[2]["identity"] == "ambiguous" and rows[2]["entity_id"] is None
    cands = sorted(json.loads(rows[2]["identity_candidates"]))
    assert cands == [rows[0]["entity_id"], rows[1]["entity_id"]]


def test_person_identity_window():
    conn = build([
        (1, "12:00", "main_gate", "clear", [person("green top")]),
        (2, "15:30", "main_gate", "clear", [person("green top")]),
    ])  # fmt: skip
    timeline.process(conn)
    assert len({r["entity_id"] for r in _obs(conn)}) == 2


def test_frame_without_telemetry_skips_coverage():
    conn = build([
        (1, "12:00", "main_gate", "clear", [car()]),
        (2, "12:05", None, "clear", []),  # zone unknown (D54): confirms nothing
    ])  # fmt: skip
    timeline.process(conn)
    assert _events(conn, 1)[0]["presence_state"] == "present"


def test_engine_is_temporal_prefix_invariant():
    frames = [
        (1, "12:00", "garage", "clear", [car()]),
        (2, "12:05", "garage", "clear", [person("black top")]),
        (3, "12:10", "garage", "clear", [car(), person("black top")]),
        (4, "12:15", "garage", "clear", [car(make=None, model=None)]),
    ]
    full = build(frames)
    timeline.process(full)
    prefix = build(frames[:2])
    timeline.process(prefix)
    assert [tuple(r) for r in _obs(prefix)] == [tuple(r) for r in _obs(full)][:2]


def test_frames_by_object_finds_trucks():
    conn = build([
        (1, "12:00", "garage", "clear", [car(body="pickup")]),
        (2, "12:05", "garage", "clear", [car(color="grey", make="Honda", model="Civic")]),
        (3, "12:10", "garage", "clear", [car(make="Nissan", model="Frontier", body="truck")]),
        (4, "12:15", "garage", "clear", [person()]),
    ])  # fmt: skip
    timeline.process(conn)
    assert [r["frame_id"] for r in queries.frames_by_object(conn, "truck")] == [1, 3]
    assert [r["frame_id"] for r in queries.frames_by_object(conn, "person")] == [4]


def test_entity_without_identity_attributes_never_matches():
    # An empty attribute set must not act as a wildcard (all() over nothing is True).
    conn = build([
        (1, "12:00", "main_gate", "clear", [("vehicle", 0.9, {})]),
        (2, "12:05", "main_gate", "clear", [car()]),
        (3, "12:10", "main_gate", "clear", [("vehicle", 0.9, {})]),
    ])  # fmt: skip
    timeline.process(conn)
    assert len({r["entity_id"] for r in _obs(conn)}) == 3


def test_entities_outside_identity_window_leave_the_active_set():
    # Scale (D39): identity scans only entities that could still match, so cost per
    # observation is bounded by the window, not by history.
    conn = build([
        (1, "08:00", "main_gate", "clear", [person("green top")]),
        (2, "12:00", "main_gate", "clear", [person("blue top")]),
    ])  # fmt: skip
    engine = timeline.process(conn)
    active_people = engine.active["person"]
    assert len(active_people) == 1  # the 08:00 person is beyond the 2 h window
    assert len(engine.entities) == 2  # history is kept, only the scan set shrinks
