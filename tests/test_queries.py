"""Frames are queryable by time (phase 1); by object comes in phase 3."""

import pytest

from conftest import frame, reading, write_jsonl
from perimeter_watch import ingest, queries, store


@pytest.fixture
def conn(tmp_path):
    c = store.connect(":memory:")
    store.init_schema(c)
    frames = [frame(i, f"2026-12-18T12:{m:02d}:00") for i, m in enumerate([0, 10, 20, 30, 40], 1)]
    f = write_jsonl(tmp_path / "f.jsonl", frames)
    t = write_jsonl(tmp_path / "t.jsonl", [reading("2026-12-18T11:59:00", "garage")])
    ingest.ingest(c, f, t)
    return c


def test_frames_between_is_inclusive_and_ordered(conn):
    rows = queries.frames_between(conn, "2026-12-18T12:10:00", "2026-12-18T12:30:00")
    assert [r["frame_id"] for r in rows] == [2, 3, 4]
    assert rows[0]["zone"] == "garage" and rows[0]["caption"]


def test_frames_between_rejects_inverted_range(conn):
    with pytest.raises(ValueError, match="before"):
        queries.frames_between(conn, "2026-12-18T12:30:00", "2026-12-18T12:00:00")
