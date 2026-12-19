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


# Everyday words -> what the extractor records. General vocabulary, not scenario wording.
OBJECT_TERMS: dict[str, set[str]] = {
    "truck": {"truck", "pickup"},
    "pickup": {"truck", "pickup"},
    "car": {"car", "sedan", "hatchback", "coupe"},
    "van": {"van"},
}


def frames_by_object(conn: sqlite3.Connection, term: str) -> list[sqlite3.Row]:
    """Frames whose observations match an object type, or a word in a span or attribute."""
    import json

    term = term.lower().strip()
    words = OBJECT_TERMS.get(term, {term})
    hits = []
    for r in conn.execute(
        "SELECT o.frame_id, o.object_type, o.span, o.attributes FROM observations o "
        "JOIN frames f USING (frame_id) ORDER BY f.ts, o.frame_id"
    ):
        text = " ".join(
            [r["span"]] + [a["value"] for a in json.loads(r["attributes"]).values()]
        ).lower()
        if r["object_type"] == term or any(w in text.split() for w in words):
            if not hits or hits[-1] != r["frame_id"]:
                hits.append(r["frame_id"])
    if not hits:
        return []
    marks = ",".join("?" * len(hits))
    return conn.execute(
        f"SELECT * FROM frame_context WHERE frame_id IN ({marks}) ORDER BY ts, frame_id", hits
    ).fetchall()
