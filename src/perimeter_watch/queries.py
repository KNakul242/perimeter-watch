"""Read-only queries over the database. The agent's tools (phase 5) build on these."""

import sqlite3


def clock(ts: str, seconds: bool = False) -> str:
    """HH:MM; HH:MM:SS only where asked (the real clip, whose frames are a second apart)."""
    return ts[11:19] if seconds else ts[11:16]


def stamp(ts: str, seconds: bool = False) -> str:
    """MM-DD plus clock()."""
    return f"{ts[5:10]} {clock(ts, seconds)}"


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


def log_lines(conn: sqlite3.Connection, seconds: bool = False) -> list[dict]:
    """The brief's log form (D14): one line each time an entity arrives in a zone,
    e.g. "Blue Ford F150 spotted at garage, 12:00"."""
    import json

    from perimeter_watch.rules import describe

    out = []
    for r in conn.execute(
        "SELECT e.event_id, e.zone, f.frame_id, f.ts, o.object_type, o.attributes "
        "FROM events e JOIN frames f ON f.frame_id = e.start_frame_id "
        "JOIN event_observations eo ON eo.event_id = e.event_id "
        "JOIN observations o ON o.observation_id = eo.observation_id AND o.frame_id = f.frame_id "
        "WHERE e.event_type = 'presence' GROUP BY e.event_id ORDER BY f.ts, e.event_id"
    ):
        desc = describe(r["object_type"], json.loads(r["attributes"]))
        zone = r["zone"].replace("_", " ")
        out.append({"frame_id": r["frame_id"], "ts": r["ts"],
                    "text": f"{desc} spotted at {zone}, {clock(r['ts'], seconds)}"})  # fmt: skip
    return out


def evidence_chain(conn: sqlite3.Connection, alert_id: int) -> list[dict]:
    """Why an alert fired (D2a): each evidence item resolved to its frame or reading."""
    import json

    out = []
    for ev in conn.execute(
        "SELECT * FROM alert_evidence WHERE alert_id = ? ORDER BY evidence_id", (alert_id,)
    ):
        item = {"kind": ev["kind"], "frame_id": None, "telemetry": None, "note": ev["note"]}
        if ev["observation_id"] is not None:
            o = conn.execute(
                "SELECT o.*, c.ts, c.zone, c.caption FROM observations o "
                "JOIN frame_context c USING (frame_id) WHERE observation_id = ?",
                (ev["observation_id"],),
            ).fetchone()
            item |= {"source": "observation", "frame_id": o["frame_id"], "ts": o["ts"],
                     "zone": o["zone"], "object_type": o["object_type"], "span": o["span"],
                     "confidence": o["confidence"], "caption": o["caption"],
                     "attributes": {k: v["value"]
                                    for k, v in json.loads(o["attributes"]).items()}}  # fmt: skip
        elif ev["event_id"] is not None:
            e = conn.execute(
                "SELECT e.*, f.ts FROM events e JOIN frames f ON f.frame_id = e.start_frame_id "
                "WHERE event_id = ?", (ev["event_id"],)
            ).fetchone()  # fmt: skip
            item |= {"source": "event", "frame_id": e["start_frame_id"], "ts": e["ts"],
                     "zone": e["zone"], "event_type": e["event_type"],
                     "presence_state": e["presence_state"], "end_frame_id": e["end_frame_id"],
                     "absent_frame_id": e["absent_frame_id"]}  # fmt: skip
        else:
            t = conn.execute(
                "SELECT * FROM telemetry WHERE telemetry_id = ?", (ev["telemetry_id"],)
            ).fetchone()
            item |= {"source": "telemetry", "ts": t["ts"], "zone": t["location"],
                     "telemetry": {"battery_pct": t["battery_pct"],
                                   "altitude_m": t["altitude_m"]}}  # fmt: skip
        out.append(item)
    return out


def alert_counts_summary(conn: sqlite3.Connection, seconds: bool = False) -> str:
    """A short banner for feeds with many alerts: counts by rule, not a clause per card."""
    from perimeter_watch.rules import ALERT_NAMES

    short = {"unknown_vehicle_garage": "unknown vehicle at garage",
             "ambiguous_review": "identity review"}  # fmt: skip
    lo, hi = conn.execute("SELECT min(ts), max(ts) FROM frames").fetchone()
    rows = conn.execute(
        "SELECT rule, count(*) FROM alerts GROUP BY rule ORDER BY count(*) DESC, rule"
    ).fetchall()
    total = sum(n for _, n in rows)
    parts = ", ".join(f"{n} {short.get(r, ALERT_NAMES.get(r, r).lower())}" for r, n in rows)
    return (f"Clip {clock(lo, seconds)}–{clock(hi, seconds)}: {total} alert(s)"
            + (f": {parts}." if parts else "."))  # fmt: skip


def alert_summary(conn: sqlite3.Connection, seconds: bool = False) -> tuple[str, list[str]]:
    """The patrol summary: one clause per alert card, in time order, citing only the frames the
    rules tied to that alert. Built from the alerts table, so it can't link alerts the rules
    didn't link or drop one (an LLM-written summary did both)."""
    from perimeter_watch.rules import ALERT_NAMES

    lo, hi = conn.execute("SELECT min(ts), max(ts) FROM frames").fetchone()
    clauses = []
    for a in conn.execute("SELECT * FROM alerts ORDER BY opened_ts, alert_id"):
        name = ALERT_NAMES.get(a["rule"], a["rule"]).lower()
        if a["rule"] == "s2_drone_safety":
            name = "low drone battery" if a["episode_key"].endswith("battery") else "low altitude"
        zone = (a["zone"] or "").replace("_", " ")
        where = f" at {zone}" if zone and zone not in name else ""
        cite = f" [frame {a['opened_frame_id']}]" if a["opened_frame_id"] else " (telemetry)"
        clause = f"{name}{where} {clock(a['opened_ts'], seconds)}{cite}, {a['opened_severity']}"
        if a["escalated_ts"]:
            esc = f" [frame {a['escalated_frame_id']}]" if a["escalated_frame_id"] else ""
            clause += f", escalated to {a['severity']} {clock(a['escalated_ts'], seconds)}{esc}"
        clauses.append(clause)
    head = f"Patrol {clock(lo, seconds)}–{clock(hi, seconds)}: {len(clauses)} alert(s)"
    text = head + (": " + "; ".join(clauses) + "." if clauses else ".")
    return text, clauses
