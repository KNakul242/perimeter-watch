"""Derived tables rebuild from frames + extraction cache, with no LLM call (D4, D59)."""

import sys

import pytest

from conftest import frame, reading, write_jsonl
from perimeter_watch import extraction_cache, ingest, rebuild, store

MODEL, PROMPT = "test-model", "v1"
CAPTION = "A person in a red hoodie stands at the gate."
VIS = {"value": "clear", "span": ""}


def _cache_row(frame_id, caption, model=MODEL, prompt=PROMPT):
    return {
        "key": extraction_cache.cache_key(frame_id, caption, model, prompt),
        "frame_id": frame_id,
        "latency_s": 1.0,
        "error": None,
        "output": {
            "visibility": VIS,
            "observations": [
                {
                    "object_type": "person",
                    "span": "A person in a red hoodie",
                    "confidence": 0.9,
                    "attributes": [{"key": "top", "span": "red hoodie", "value": "red hoodie"}],
                }
            ],
        },
    }


@pytest.fixture
def db(tmp_path):
    conn = store.connect(":memory:")
    store.init_schema(conn)
    f = write_jsonl(tmp_path / "f.jsonl", [frame(1, "2026-12-18T11:00:00", CAPTION)])
    t = write_jsonl(tmp_path / "t.jsonl", [reading("2026-12-18T11:00:00")])
    ingest.ingest(conn, f, t)
    return conn


def _observations(conn):
    return [
        tuple(r)
        for r in conn.execute(
            "SELECT frame_id, object_type, span, confidence, attributes FROM observations "
            "ORDER BY observation_id"
        )
    ]


def test_cache_key_changes_with_each_component():
    base = extraction_cache.cache_key(1, CAPTION, MODEL, PROMPT)
    assert base != extraction_cache.cache_key(2, CAPTION, MODEL, PROMPT)
    assert base != extraction_cache.cache_key(1, CAPTION + " ", MODEL, PROMPT)
    assert base != extraction_cache.cache_key(1, CAPTION, "other", PROMPT)
    assert base != extraction_cache.cache_key(1, CAPTION, MODEL, "v2")


def test_rebuild_is_reproducible(db, tmp_path):
    cache = write_jsonl(tmp_path / "cache.jsonl", [_cache_row(1, CAPTION)])
    rebuild.rebuild(db, cache, MODEL, PROMPT)
    first = _observations(db)
    assert len(first) == 1
    store.drop_derived(db)
    rebuild.rebuild(db, cache, MODEL, PROMPT)
    assert _observations(db) == first


def test_stale_cache_entry_is_not_served(db, tmp_path):
    cache = write_jsonl(tmp_path / "cache.jsonl", [_cache_row(1, CAPTION, prompt="v0")])
    counts = rebuild.rebuild(db, cache, MODEL, PROMPT)
    assert _observations(db) == []
    assert counts["cache_misses"] == 1


def test_missing_cache_file_rebuilds_empty(db, tmp_path):
    counts = rebuild.rebuild(db, tmp_path / "absent.jsonl", MODEL, PROMPT)
    assert counts["frames"] == 1 and counts["observations"] == 0
    assert counts["cache_misses"] == 1


def test_rebuild_makes_no_network_call(db, tmp_path):
    cache = write_jsonl(tmp_path / "cache.jsonl", [_cache_row(1, CAPTION)])
    calls = []

    def hook(event, args):
        if event == "socket.connect":
            calls.append(args)

    sys.addaudithook(hook)
    rebuild.rebuild(db, cache, MODEL, PROMPT)
    assert calls == []
