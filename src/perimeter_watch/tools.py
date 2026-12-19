"""The agent's narrow tools over the database (D6). Each returns compact JSON-able dicts with
frame ids, so every answer can cite frames (D19). Read-only."""

import json
import re
import sqlite3
from datetime import datetime, time, timedelta

from perimeter_watch.normalize import normalize
from perimeter_watch.rules import ALERT_NAMES, describe


def _clock(ts: str) -> str:
    return ts[11:16] if ts[17:19] in ("", "00") else ts[11:19]


TERMS: dict[str, set[str]] = {
    "truck": {"truck", "pickup"},
    "trucks": {"truck", "pickup"},
    "pickup": {"truck", "pickup"},
    "car": {"car", "sedan", "hatchback", "coupe"},
    "cars": {"car", "sedan", "hatchback", "coupe"},
    "van": {"van"},
    "vans": {"van"},
}
TYPE_WORDS = {
    "person": "person", "people": "person", "persons": "person", "someone": "person",
    "vehicle": "vehicle", "vehicles": "vehicle", "hazard": "hazard", "hazards": "hazard",
    "sign": "sign", "signs": "sign",
}  # fmt: skip


def _parse(conn: sqlite3.Connection, value: str, end: bool) -> datetime:
    """'HH:MM' is read on the patrol's clock: a time earlier than the first frame's time of
    day belongs to the next calendar day (patrols run past midnight). ISO passes through."""
    if "T" in value or len(value) > 5:
        return datetime.fromisoformat(value)
    first = datetime.fromisoformat(conn.execute("SELECT min(ts) FROM frames").fetchone()[0])
    hh, mm = (int(x) for x in value.strip().split(":"))
    t = time(hh, mm, 59 if end else 0)
    day = first.date() if t >= first.time().replace(second=0) else first.date() + timedelta(1)
    return datetime.combine(day, t)


def resolve_window(conn: sqlite3.Connection, start: str, end: str) -> tuple[str, str]:
    s, e = _parse(conn, start, False), _parse(conn, end, True)
    if e < s:
        raise ValueError(f"end {end} is before start {start}")
    return s.isoformat(), e.isoformat()


def _objects(conn, frame_id: int) -> list[dict]:
    return [
        {"type": r["object_type"], "identity": r["identity"],
         "description": describe(r["object_type"], json.loads(r["attributes"]),
                                 bool(r["controlled"]))}
        for r in conn.execute("SELECT * FROM observations WHERE frame_id = ?", (frame_id,))
    ]  # fmt: skip


POOR_NOTE = "poor visibility: zone not confirmed"


def _frame(conn, row) -> dict:
    vis = conn.execute(
        "SELECT visibility FROM frame_extractions WHERE frame_id = ?", (row["frame_id"],)
    ).fetchone()
    alerts = conn.execute(
        "SELECT rule, severity FROM alerts WHERE opened_frame_id = ? OR escalated_frame_id = ?",
        (row["frame_id"], row["frame_id"]),
    ).fetchall()
    return {
        "frame_id": row["frame_id"], "time": _clock(row["ts"]), "date": row["ts"][:10],
        "zone": row["zone"],
        "objects": _objects(conn, row["frame_id"]),
        "alerts": [f"{ALERT_NAMES.get(a['rule'], a['rule'])} ({a['severity']})" for a in alerts],
        "visibility": vis["visibility"] if vis else None,
        "note": POOR_NOTE if vis and vis["visibility"] == "poor" else None,
    }  # fmt: skip


def frames_between(conn: sqlite3.Connection, start: str, end: str) -> dict:
    s, e = resolve_window(conn, start, end)
    rows = conn.execute(
        "SELECT * FROM frame_context WHERE ts BETWEEN ? AND ? ORDER BY ts, frame_id", (s, e)
    ).fetchall()
    frames = [_frame(conn, r) for r in rows]
    # A poor-visibility frame is not "nothing happened": the zone simply wasn't confirmed (D9).
    active = [f for f in frames if f["objects"] or f["alerts"] or f["visibility"] == "poor"]
    return {"window": [s, e], "frames": active,
            "frames_without_activity": len(frames) - len(active)}  # fmt: skip


def _term_variants(words: list[str]) -> list[list[str]]:
    """The words as typed, plus their normalized forms (D55), so "red hoodie" also matches
    "red sweatshirt" (both "red top") and "F-150" matches "F150"."""
    from perimeter_watch.normalize import GARMENTS, _singular

    variants = [words]
    if any(_singular(w) in GARMENTS for w in words):  # a clothing description: "red hoodie"
        variants.append(normalize("top", " ".join(words)).lower().split())
    model = [normalize("model", w) for w in words]  # "F-150" -> "f150"
    if model != words:
        variants.append(model)
    return [v for v in variants if v]


def _obs_tokens(span: str, attrs: dict) -> set[str]:
    text = " ".join([span] + [str(v.get("raw", "")) for v in attrs.values()]
                    + [v["value"] for v in attrs.values()]).lower()  # fmt: skip
    tokens = set(re.findall(r"[a-z0-9\-]+", text))
    return tokens | {normalize("model", t) for t in tokens} | {
        p for t in tokens for p in t.split("-")}  # fmt: skip


def find_sightings(conn: sqlite3.Connection, term: str = "", zone: str | None = None) -> dict:
    words = [w for w in term.lower().split() if w]
    want_type = next((TYPE_WORDS[w] for w in words if w in TYPE_WORDS), None)
    rest = [w for w in words if w not in TYPE_WORDS]
    variants = _term_variants(rest) if rest else [[]]
    hits = []
    for r in conn.execute(
        "SELECT o.*, c.zone, c.ts FROM observations o JOIN frame_context c USING (frame_id) "
        "ORDER BY c.ts, o.frame_id"
    ):
        if zone and r["zone"] != zone:
            continue
        if want_type and r["object_type"] != want_type:
            continue
        if want_type == "hazard" and r["controlled"]:
            continue  # cooking smoke is not a hazard event (D13)
        tokens = _obs_tokens(r["span"], json.loads(r["attributes"]))
        if r["controlled"]:
            tokens |= {"cooking", "controlled", "smoke"}
        if any(all(tokens & TERMS.get(w, {w, normalize("model", w)}) for w in v)
               for v in variants):  # fmt: skip
            if r["frame_id"] not in hits:
                hits.append(r["frame_id"])
    rows = [conn.execute("SELECT * FROM frame_context WHERE frame_id = ?", (f,)).fetchone()
            for f in hits]  # fmt: skip
    return {"term": term, "zone": zone, "frames": [_frame(conn, r) for r in rows]}


def patrol_window(conn: sqlite3.Connection) -> tuple[str, str]:
    """First and last frame time (HH:MM, patrol clock)."""
    lo, hi = conn.execute("SELECT min(ts), max(ts) FROM frames").fetchone()
    return lo[11:16], hi[11:16]


def search_frames(conn: sqlite3.Connection, start: str | None = None, end: str | None = None,
                  term: str = "", zone: str | None = None) -> dict:  # fmt: skip
    """Frames with activity matching ALL given filters: time window (default: whole patrol),
    zone, object term. A filter only ever narrows the result, never switches its meaning."""
    if start or end:
        lo, hi = patrol_window(conn)
        s, e = resolve_window(conn, start or lo, end or hi)
    else:
        s, e = conn.execute("SELECT min(ts), max(ts) FROM frames").fetchone()
    frames = frames_between(conn, s, e)["frames"]
    if zone:
        frames = [f for f in frames if f["zone"] == zone]
    if term.strip():
        ids = {f["frame_id"] for f in find_sightings(conn, term, zone)["frames"]}
        frames = [f for f in frames if f["frame_id"] in ids]
    return {"window": [s, e], "zone": zone, "term": term, "frames": frames}


def list_alerts(conn: sqlite3.Connection, rule: str | None = None, start: str | None = None,
                end: str | None = None) -> dict:  # fmt: skip
    q, args = "SELECT * FROM alerts WHERE 1=1", []
    if rule:
        q, args = q + " AND rule = ?", [*args, rule]
    if start and end:
        s, e = resolve_window(conn, start, end)
        q, args = q + " AND opened_ts BETWEEN ? AND ?", [*args, s, e]
    last = conn.execute("SELECT max(ts) FROM frames").fetchone()[0]
    out = []
    for a in conn.execute(q + " ORDER BY opened_ts", args):
        frames = {r[0] for r in conn.execute(
            "SELECT o.frame_id FROM alert_evidence ev JOIN observations o USING (observation_id) "
            "WHERE ev.alert_id = ?", (a["alert_id"],))}  # fmt: skip
        if a["opened_frame_id"] is None:  # telemetry episode: frames flown during it
            frames |= {r[0] for r in conn.execute(
                "SELECT frame_id FROM frames WHERE ts BETWEEN ? AND ?",
                (a["opened_ts"], a["closed_ts"] or last))}  # fmt: skip
        out.append({
            "alert": ALERT_NAMES.get(a["rule"], a["rule"]), "severity": a["severity"],
            "opened": a["opened_ts"][11:16],
            "date": a["opened_ts"][:10], "escalated": (a["escalated_ts"] or "")[11:16] or None,
            "closed": (a["closed_ts"] or "")[11:16] or None, "zone": a["zone"],
            "message": a["message"], "recommendation": a["recommendation"],
            "frames": sorted(frames),
        })  # fmt: skip
    return {"alerts": out}


def entity_history(conn: sqlite3.Connection, term: str) -> dict:
    words = [normalize("model", w) for w in term.lower().split()]
    out = []
    for e in conn.execute("SELECT * FROM entities ORDER BY entity_id"):
        obs = conn.execute(
            "SELECT o.*, f.ts FROM observations o JOIN frames f USING (frame_id) "
            "WHERE o.entity_id = ? ORDER BY f.ts", (e["entity_id"],)
        ).fetchall()  # fmt: skip
        if not obs:
            continue
        attrs = json.loads(obs[0]["attributes"])
        desc = describe(e["entity_type"], attrs)
        values = " ".join(v["value"] for v in attrs.values())  # e.g. body "van", top "red top"
        hay = {normalize("model", t)
               for t in f"{desc} {e['entity_type']} {values}".lower().split()}  # fmt: skip
        if not all(w in hay for w in words):
            continue
        # Coverage facts from the engine (D9): what is known about each stay in a zone. Absence
        # is stated only where a clear view of the zone confirmed it.
        presences = []
        for ev in conn.execute(
            "SELECT * FROM events WHERE entity_id = ? AND event_type = 'presence' "
            "ORDER BY start_frame_id", (e["entity_id"],)
        ):  # fmt: skip
            seen = [r[0] for r in conn.execute(
                "SELECT o.frame_id FROM event_observations eo JOIN observations o "
                "USING (observation_id) WHERE eo.event_id = ? ORDER BY o.frame_id",
                (ev["event_id"],))]  # fmt: skip
            # Sightings only: two sightings never prove presence in between (D9, D19).
            presences.append({
                "zone": ev["zone"], "seen_at_frames": seen,
                "between_sightings": "not observed between passes (unconfirmed)",
                "confirmed_absent_at_frame": ev["absent_frame_id"],
            })  # fmt: skip
        out.append({
            "description": desc, "type": e["entity_type"], "sightings": e["sighting_count"],
            "entries": e["entry_count"], "frames": [o["frame_id"] for o in obs],
            "first_seen": obs[0]["ts"][11:16], "last_seen": obs[-1]["ts"][11:16],
            "presences": presences,
        })  # fmt: skip
    return {"term": term, "entities": out}


TOOLS = {
    "frames_between": frames_between,
    "find_sightings": find_sightings,
    "list_alerts": list_alerts,
    "entity_history": entity_history,
}
