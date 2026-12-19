"""The deployable live path (D26, D39): frames and readings arrive one at a time; each frame is
extracted only on a cache miss, loaded with the same validation as rebuild, and stepped through
the same engine. Live arrival must equal a batch rebuild over the same data and cache.
The LLM is faked: this proves the wiring, not extraction quality."""

import json

from conftest import frame, reading, write_jsonl
from perimeter_watch import extraction_cache, ingest, live, rebuild, store

FRAMES = [
    frame(1, "2026-12-19T00:01:00", "Frame 1: A person in a red hoodie is at the gate."),
    frame(2, "2026-12-19T00:08:00", "Frame 2: The garage is empty."),
    frame(3, "2026-12-19T00:15:00", "Frame 3: A person in a red hoodie stands at the gate."),
]
READINGS = [
    reading("2026-12-19T00:00:30", "main_gate"),
    reading("2026-12-19T00:07:30", "garage", battery_pct=19),
    reading("2026-12-19T00:14:30", "main_gate"),
]


def fake_extractor(request):
    caption = request["messages"][-1]["content"]
    obs = []
    if "red hoodie" in caption:
        span = "A person in a red hoodie"
        top = {"key": "top", "span": "red hoodie", "value": "red hoodie"}
        obs = [{"object_type": "person", "span": span, "confidence": 0.95, "attributes": [top]}]
    return json.dumps({"visibility": {"value": "clear", "span": ""}, "observations": obs})


class Counting:
    def __init__(self):
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        return fake_extractor(request)


def _files(tmp_path):
    return (write_jsonl(tmp_path / "frames.jsonl", FRAMES),
            write_jsonl(tmp_path / "telemetry.jsonl", READINGS))  # fmt: skip


def _stream(tmp_path, client, cache_path):
    conn = store.connect(":memory:")
    store.init_schema(conn)
    pipe = live.LivePipeline(conn, client, cache_path, allowlist=[], model="m", prompt_version="p")
    raised = []
    f, t = _files(tmp_path)
    for kind, row in ingest.merged_stream(f, t):
        raised += pipe.on_reading(row) if kind == "telemetry" else pipe.on_frame(row)
    return conn, raised


def _alerts(conn):
    cols = "rule, episode_key, severity, opened_ts, escalated_ts"
    return [tuple(r) for r in conn.execute(f"SELECT {cols} FROM alerts ORDER BY alert_id")]


def test_live_arrival_equals_batch_rebuild(tmp_path):
    cache = tmp_path / "cache.jsonl"
    live_conn, raised = _stream(tmp_path, Counting(), cache)
    batch = store.connect(":memory:")
    store.init_schema(batch)
    ingest.ingest(batch, *_files(tmp_path))
    rebuild.rebuild(batch, cache, "m", "p", allowlist=[])
    assert _alerts(live_conn) == _alerts(batch)
    assert {a["rule"] for a in raised} == {"night_person", "s2_drone_safety", "loitering"}


def test_cache_hit_makes_no_llm_call_and_miss_appends(tmp_path):
    cache = tmp_path / "cache.jsonl"
    first = Counting()
    _stream(tmp_path, first, cache)
    assert first.calls == 3 and len(extraction_cache.load(cache)) == 3
    second = Counting()
    _stream(tmp_path, second, cache)  # same frames again: all hits
    assert second.calls == 0


def test_resume_rebuilds_engine_state_without_llm(tmp_path):
    cache = tmp_path / "cache.jsonl"
    conn, _ = _stream(tmp_path, Counting(), cache)
    before = _alerts(conn)
    pipe = live.LivePipeline.resume(conn, cache, allowlist=[], model="m", prompt_version="p")
    assert _alerts(conn) == before
    assert pipe.engine.entities  # state restored: the person is known
