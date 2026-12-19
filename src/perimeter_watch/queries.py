"""Read-only queries over the database. The agent's tools (phase 5) build on these."""

import sqlite3


def frames_between(conn: sqlite3.Connection, start_ts: str, end_ts: str) -> list[sqlite3.Row]:
    """Frames with their telemetry context, start and end inclusive, in time order."""
    if end_ts < start_ts:
        raise ValueError(f"start {start_ts} must be before end {end_ts}")
    return conn.execute(
        "SELECT * FROM frame_context WHERE ts BETWEEN ? AND ? ORDER BY ts, frame_id",
        (start_ts, end_ts),
    ).fetchall()
