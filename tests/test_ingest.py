"""Ingest: two streams in time order; each frame joins the latest reading at or before it (D48)."""

import pytest

from conftest import frame, reading, write_jsonl
from perimeter_watch import config, ingest, paths, store


@pytest.fixture
def conn():
    c = store.connect(":memory:")
    store.init_schema(c)
    return c


def _ingest(conn, tmp_path, frames, readings):
    f = write_jsonl(tmp_path / "frames.jsonl", frames)
    t = write_jsonl(tmp_path / "telemetry.jsonl", readings)
    return ingest.ingest(conn, f, t)


def _ctx(conn, frame_id):
    return conn.execute("SELECT * FROM frame_context WHERE frame_id = ?", (frame_id,)).fetchone()


def test_frame_joins_latest_reading_at_or_before(conn, tmp_path):
    _ingest(
        conn,
        tmp_path,
        [frame(1, "2026-12-18T11:00:00"), frame(2, "2026-12-18T11:01:30")],
        [
            reading("2026-12-18T10:59:00", "garage"),
            reading("2026-12-18T11:00:00", "main_gate"),  # same ts as frame 1: counts
            reading("2026-12-18T11:01:00", "back_perimeter"),
            reading("2026-12-18T11:02:00", "garage"),  # after frame 2: never used
        ],
    )
    assert _ctx(conn, 1)["zone"] == "main_gate"
    assert _ctx(conn, 2)["zone"] == "back_perimeter"


def test_frame_stores_reference_not_copy(conn, tmp_path):
    # D62: one source of truth; frames hold telemetry_id only.
    _ingest(conn, tmp_path, [frame(1, "2026-12-18T11:00:00")], [reading("2026-12-18T11:00:00")])
    cols = {r[1] for r in conn.execute("PRAGMA table_info(frames)")}
    assert cols == {"frame_id", "ts", "caption", "telemetry_id"}
    tid = conn.execute("SELECT telemetry_id FROM frames").fetchone()[0]
    assert conn.execute("SELECT ts FROM telemetry WHERE telemetry_id = ?", (tid,)).fetchone()


def test_frame_without_earlier_reading_is_flagged_not_rejected(conn, tmp_path):
    # D54: stored with zone unknown and a missing-telemetry flag.
    _ingest(
        conn,
        tmp_path,
        [frame(1, "2026-12-18T10:00:00"), frame(2, "2026-12-18T11:00:00")],
        [reading("2026-12-18T10:30:00")],
    )
    first = _ctx(conn, 1)
    assert first is not None
    assert first["zone"] is None and first["telemetry_missing"] == 1
    assert _ctx(conn, 2)["telemetry_missing"] == 0


def test_every_reading_is_stored(conn, tmp_path):
    readings = [reading(f"2026-12-18T11:0{i}:00") for i in range(5)]
    _ingest(conn, tmp_path, [frame(1, "2026-12-18T11:02:30")], readings)
    assert conn.execute("SELECT count(*) FROM telemetry").fetchone()[0] == 5


def test_merge_yields_reading_before_frame_on_equal_ts(tmp_path):
    f = write_jsonl(tmp_path / "f.jsonl", [frame(1, "2026-12-18T11:00:00")])
    t = write_jsonl(tmp_path / "t.jsonl", [reading("2026-12-18T11:00:00")])
    kinds = [k for k, _ in ingest.merged_stream(f, t)]
    assert kinds == ["telemetry", "frame"]


def test_missing_required_field_names_the_line(tmp_path):
    p = write_jsonl(tmp_path / "frames.jsonl", [frame(1, "2026-12-18T11:00:00"), {"frame_id": 2}])
    with pytest.raises(ValueError, match=r"frames.jsonl:2.*caption"):
        list(ingest.read_frames(p))


def test_missing_optional_telemetry_field_degrades(tmp_path):
    row = {"ts": "2026-12-18T11:00:00", "location": "garage"}  # no altitude/battery/gps
    p = write_jsonl(tmp_path / "t.jsonl", [row])
    (r,) = ingest.read_telemetry(p)
    assert r["altitude_m"] is None and r["battery_pct"] is None


def test_out_of_order_stream_is_rejected(tmp_path):
    # ASSUMPTION: each stream arrives in time order; a violation is a fault, not data to reorder.
    p = write_jsonl(
        tmp_path / "frames.jsonl",
        [frame(1, "2026-12-18T11:05:00"), frame(2, "2026-12-18T11:00:00")],
    )
    with pytest.raises(ValueError, match="out of order"):
        list(ingest.read_frames(p))


def test_scenario_input_ingests_fully():
    conn = store.connect(":memory:")
    store.init_schema(conn)
    counts = ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    assert counts["frames"] == 131
    assert counts["telemetry"] == conn.execute("SELECT count(*) FROM telemetry").fetchone()[0]
    zones = {r[0] for r in conn.execute("SELECT DISTINCT zone FROM frame_context")}
    assert zones <= set(config.ZONES)
