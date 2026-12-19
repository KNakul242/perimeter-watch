"""Rebuild every derived table from the source tables plus the extraction cache.

No LLM call: a frame missing from the cache has no extraction row and no observations (D4,
D59). Citations are checked here, at the boundary (D3, D8): an object whose span isn't verbatim
in the caption is dropped; an attribute whose span isn't verbatim, or whose raw value isn't
inside its span, is dropped. The cache keeps the raw output, so the faithfulness eval still
sees what the model claimed. Then the temporal engine derives entities, events and alerts.
"""

import json
import logging
import sqlite3
from pathlib import Path

from perimeter_watch import extraction_cache, store, timeline
from perimeter_watch.normalize import normalize

log = logging.getLogger(__name__)


def _clean_attributes(attrs: list[dict], caption: str) -> tuple[dict, int]:
    kept, dropped = {}, 0
    for a in attrs:
        span, raw = a["span"], a["value"]
        if not span or span not in caption or raw.lower() not in span.lower() or a["key"] in kept:
            dropped += 1
            continue
        kept[a["key"]] = {"span": span, "raw": raw, "value": normalize(a["key"], raw)}
    return kept, dropped


def load_extraction(conn, frame_id, caption, rec, model, prompt_version, counts=None) -> None:
    """Validate one cached extraction and write it (shared by rebuild and the live path)."""
    counts = counts if counts is not None else _new_counts()
    out = rec["output"]
    conn.execute(
        "INSERT INTO frame_extractions (frame_id, visibility, visibility_span, model, "
        "prompt_version, cache_key, latency_s) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            frame_id,
            out["visibility"]["value"],
            out["visibility"]["span"],
            model,
            prompt_version,
            rec["key"],
            rec.get("latency_s"),
        ),
    )
    for obs in out["observations"]:
        if obs["span"] not in caption:
            counts["dropped_objects"] += 1
            continue
        attrs, dropped = _clean_attributes(obs["attributes"], caption)
        counts["dropped_attributes"] += dropped
        conn.execute(
            "INSERT INTO observations (frame_id, object_type, span, confidence, attributes) "
            "VALUES (?, ?, ?, ?, ?)",
            (frame_id, obs["object_type"], obs["span"], obs["confidence"],
             json.dumps(attrs, sort_keys=True)),
        )  # fmt: skip
        counts["observations"] += 1


def _new_counts() -> dict[str, int]:
    return dict.fromkeys(
        ("frames", "observations", "cache_misses", "dropped_objects", "dropped_attributes"), 0
    )


def load_all(conn: sqlite3.Connection, cache_path: Path, model: str,
             prompt_version: str) -> dict[str, int]:  # fmt: skip
    """Drop and recreate derived tables, then load every cached extraction (no LLM)."""
    store.drop_derived(conn)
    store.init_schema(conn)
    cache = extraction_cache.load(cache_path)
    counts = _new_counts()
    for frame_id, caption in conn.execute("SELECT frame_id, caption FROM frames ORDER BY ts"):
        counts["frames"] += 1
        rec = cache.get(extraction_cache.cache_key(frame_id, caption, model, prompt_version))
        if rec is None:
            counts["cache_misses"] += 1
            continue
        load_extraction(conn, frame_id, caption, rec, model, prompt_version, counts)
    conn.commit()
    return counts


def rebuild_with_engine(conn: sqlite3.Connection, cache_path: Path, model: str,
                        prompt_version: str, allowlist: list[dict] | None = None,
                        thresholds=None):  # fmt: skip
    """Full rebuild; returns (counts, engine) so a live pipeline can continue from it."""
    counts = load_all(conn, cache_path, model, prompt_version)
    engine = timeline.process(conn, allowlist=allowlist, thresholds=thresholds)
    counts["entities"] = len(engine.entities)
    steps = sorted(engine.step_ms)
    counts["rule_step_ms_p50"] = round(steps[len(steps) // 2], 3) if steps else 0
    counts["rule_step_ms_p95"] = round(steps[int(0.95 * (len(steps) - 1))], 3) if steps else 0
    log.info("rebuild: %s", counts)
    return counts, engine


def rebuild(conn: sqlite3.Connection, cache_path: Path, model: str, prompt_version: str,
            allowlist: list[dict] | None = None) -> dict[str, int]:  # fmt: skip
    return rebuild_with_engine(conn, cache_path, model, prompt_version, allowlist)[0]
