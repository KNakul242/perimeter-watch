"""Rebuild every derived table from the source tables plus the extraction cache.

No LLM call: a frame missing from the cache simply has no observations (D4, D59).
Phases 3 and 4 extend this with identity, events and alerts.
"""

import json
import logging
import sqlite3
from pathlib import Path

from perimeter_watch import extraction_cache, store

log = logging.getLogger(__name__)


def rebuild(
    conn: sqlite3.Connection, cache_path: Path, model: str, prompt_version: str
) -> dict[str, int]:
    store.drop_derived(conn)
    store.init_schema(conn)
    cache = extraction_cache.load(cache_path)
    counts = {"frames": 0, "observations": 0, "cache_misses": 0}
    for frame_id, caption in conn.execute("SELECT frame_id, caption FROM frames ORDER BY ts"):
        counts["frames"] += 1
        output = cache.get(extraction_cache.cache_key(frame_id, caption, model, prompt_version))
        if output is None:
            counts["cache_misses"] += 1
            continue
        for obs in output.get("observations", []):
            conn.execute(
                "INSERT INTO observations (frame_id, object_type, span, confidence, attributes) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    frame_id,
                    obs["object_type"],
                    obs["span"],
                    obs["confidence"],
                    json.dumps(obs.get("attributes", {}), sort_keys=True),
                ),
            )
            counts["observations"] += 1
    conn.commit()
    log.info("rebuild: %s", counts)
    return counts
