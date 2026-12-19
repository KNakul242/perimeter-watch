"""Two input streams, merged in time order; each frame joins the latest reading at or before it.

Validation happens here, at the boundary (DEVELOPMENT_RULES §4). Downstream code trusts rows.
"""

import heapq
import json
import logging
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

log = logging.getLogger(__name__)

TELEMETRY_OPTIONAL = ("location", "altitude_m", "battery_pct", "lat", "lon", "heading_deg")


def _read_jsonl(path: Path, required: tuple[str, ...]) -> Iterator[dict]:
    """Yield rows in file order. ASSUMPTION: each stream arrives in time order; a violation
    is a fault in the source, so it fails loudly instead of being silently reordered."""
    last_ts = None
    with open(path) as f:
        for lineno, line in enumerate(f, 1):
            if not line.strip():
                continue
            where = f"{path.name}:{lineno}"
            try:
                row = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"{where}: invalid JSON ({e})") from e
            missing = [k for k in required if row.get(k) in (None, "")]
            if missing:
                raise ValueError(f"{where}: missing required field(s) {missing}")
            try:
                datetime.fromisoformat(row["ts"])
            except (TypeError, ValueError) as e:
                raise ValueError(f"{where}: bad ts {row['ts']!r}") from e
            if last_ts is not None and row["ts"] < last_ts:
                raise ValueError(f"{where}: ts {row['ts']} out of order (after {last_ts})")
            last_ts = row["ts"]
            yield row


def read_frames(path: Path) -> Iterator[dict]:
    for row in _read_jsonl(path, ("frame_id", "ts", "caption")):
        yield {"frame_id": int(row["frame_id"]), "ts": row["ts"], "caption": row["caption"]}


def read_telemetry(path: Path) -> Iterator[dict]:
    """Optional fields default to None: a missing field degrades, it doesn't reject (§4)."""
    for row in _read_jsonl(path, ("ts",)):
        yield {"ts": row["ts"], **{k: row.get(k) for k in TELEMETRY_OPTIONAL}}


def merged_stream(frames_path: Path, telemetry_path: Path) -> Iterator[tuple[str, dict]]:
    """Both streams in time order. On equal ts the reading comes first ("at or before")."""
    tagged_t = ((r["ts"], 0, "telemetry", r) for r in read_telemetry(telemetry_path))
    tagged_f = ((r["ts"], 1, "frame", r) for r in read_frames(frames_path))
    for _, _, kind, row in heapq.merge(tagged_t, tagged_f, key=lambda x: (x[0], x[1])):
        yield kind, row


def insert_reading(conn: sqlite3.Connection, row: dict) -> int:
    return conn.execute(
        "INSERT INTO telemetry (ts, location, altitude_m, battery_pct, lat, lon, heading_deg) "
        "VALUES (:ts, :location, :altitude_m, :battery_pct, :lat, :lon, :heading_deg)",
        row,
    ).lastrowid


def insert_frame(conn: sqlite3.Connection, row: dict, telemetry_id: int | None) -> None:
    """Store the frame with a reference to its joined reading (D48, D62); None means no reading
    came before it, which is flagged, not rejected (D54)."""
    conn.execute(
        "INSERT INTO frames (frame_id, ts, caption, telemetry_id) VALUES (?, ?, ?, ?)",
        (row["frame_id"], row["ts"], row["caption"], telemetry_id),
    )
    if telemetry_id is None:
        log.warning("frame %s at %s has no earlier telemetry (D54)", row["frame_id"], row["ts"])


def ingest(conn: sqlite3.Connection, frames_path: Path, telemetry_path: Path) -> dict[str, int]:
    """Append both streams in time order; each frame joins the latest reading (D48)."""
    counts = {"frames": 0, "telemetry": 0, "telemetry_missing": 0}
    latest_id = None
    for kind, row in merged_stream(frames_path, telemetry_path):
        if kind == "telemetry":
            latest_id = insert_reading(conn, row)
            counts["telemetry"] += 1
        else:
            insert_frame(conn, row, latest_id)
            counts["frames"] += 1
            counts["telemetry_missing"] += latest_id is None
    conn.commit()
    log.info("ingest: %s", counts)
    return counts
