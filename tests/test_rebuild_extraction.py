"""Rebuild turns cached extraction output into frame_extractions and observations (D3, D55, D64).

Unfaithful items degrade: an object whose span is not verbatim is dropped, an attribute whose
span is not verbatim or doesn't contain its raw value is dropped. The cache keeps the raw output
so the faithfulness eval still sees them.
"""

import json

import pytest

from conftest import frame, reading, write_jsonl
from perimeter_watch import extraction_cache, ingest, rebuild, store

CAPTION = "Frame 1: Heavy fog; visibility is poor. A blue Ford F-150 pickup is at the gate."
OUTPUT = {
    "visibility": {"value": "poor", "span": "visibility is poor"},
    "observations": [
        {
            "object_type": "vehicle",
            "span": "A blue Ford F-150 pickup",
            "confidence": 0.8,
            "attributes": [
                {"key": "color", "span": "blue", "value": "blue"},
                {"key": "model", "span": "F-150", "value": "F-150"},
                {"key": "body", "span": "F-150", "value": "truck"},  # value not in span
                {"key": "make", "span": "Chevy", "value": "Chevy"},  # span not in caption
            ],
        },
        {"object_type": "person", "span": "a man", "confidence": 0.3, "attributes": []},
        {  # same span: kept, a plural phrase ("two people ...") is legitimately shared
            "object_type": "vehicle",
            "span": "A blue Ford F-150 pickup",
            "confidence": 0.8,
            "attributes": [],
        },
    ],
}


@pytest.fixture
def db(tmp_path):
    conn = store.connect(":memory:")
    store.init_schema(conn)
    f = write_jsonl(tmp_path / "f.jsonl", [frame(1, "2026-12-18T11:00:00", CAPTION)])
    t = write_jsonl(tmp_path / "t.jsonl", [reading("2026-12-18T11:00:00")])
    ingest.ingest(conn, f, t)
    key = extraction_cache.cache_key(1, CAPTION, "m", "p")
    cache = write_jsonl(
        tmp_path / "cache.jsonl",
        [{"key": key, "frame_id": 1, "latency_s": 2.5, "error": None, "output": OUTPUT}],
    )
    counts = rebuild.rebuild(conn, cache, "m", "p")
    return conn, key, counts


def test_frame_extraction_row_traces_to_cache(db):
    conn, key, _ = db
    row = conn.execute("SELECT * FROM frame_extractions WHERE frame_id = 1").fetchone()
    assert row["visibility"] == "poor" and row["visibility_span"] == "visibility is poor"
    assert row["cache_key"] == key and row["latency_s"] == 2.5
    assert row["model"] == "m" and row["prompt_version"] == "p"


def test_unfaithful_items_are_dropped_and_counted(db):
    conn, _, counts = db
    rows = conn.execute("SELECT span, attributes FROM observations").fetchall()
    spans = [r["span"] for r in rows]
    assert spans == ["A blue Ford F-150 pickup"] * 2  # "a man" not verbatim: dropped
    attrs = json.loads(rows[0]["attributes"])
    assert set(attrs) == {"color", "model"}
    assert attrs["model"] == {"span": "F-150", "raw": "F-150", "value": "f150"}
    assert counts["dropped_objects"] == 1 and counts["dropped_attributes"] == 2


def test_missing_cache_means_no_extraction_row(tmp_path):
    conn = store.connect(":memory:")
    store.init_schema(conn)
    f = write_jsonl(tmp_path / "f.jsonl", [frame(1, "2026-12-18T11:00:00", CAPTION)])
    t = write_jsonl(tmp_path / "t.jsonl", [reading("2026-12-18T11:00:00")])
    ingest.ingest(conn, f, t)
    rebuild.rebuild(conn, tmp_path / "none.jsonl", "m", "p")
    assert conn.execute("SELECT count(*) FROM frame_extractions").fetchone()[0] == 0
