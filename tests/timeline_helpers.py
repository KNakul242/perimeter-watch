"""Hand-built frames with extraction already applied, for identity/coverage/rules tests."""

import json

from perimeter_watch import store
from perimeter_watch.normalize import normalize


def car(color="blue", make="Ford", model="F150", conf=0.9, **extra):
    attrs = {"color": color, "make": make, "model": model, **extra}
    return ("vehicle", conf, {k: v for k, v in attrs.items() if v is not None})


def person(top="red hoodie", conf=0.9, **extra):
    return ("person", conf, {"top": top, **extra})


def hazard(kind="smoke", conf=0.9):
    return ("hazard", conf, {"kind": kind})


def _iso(ts: str) -> str:
    return ts if "T" in ts else f"2026-12-18T{ts}:00"


def build(frames: list[tuple], readings: list[tuple] = ()) -> "store.sqlite3.Connection":
    """frames: (frame_id, "HH:MM" or iso ts, zone|None, visibility, [objects]).
    readings: extra telemetry (ts, zone, altitude_m, battery_pct), merged by time."""
    conn = store.connect(":memory:")
    store.init_schema(conn)
    for ts, zone, alt, bat in readings:
        conn.execute(
            "INSERT INTO telemetry (ts, location, altitude_m, battery_pct) VALUES (?,?,?,?)",
            (_iso(ts), zone, alt, bat),
        )
    for fid, ts, zone, vis, objects in frames:
        add_frame(conn, fid, ts, zone, vis, objects)
    conn.commit()
    return conn


def add_frame(conn, fid, ts, zone, vis, objects, reading=True) -> dict:
    """Insert one frame (and its telemetry reading) as it would arrive; returns the engine row."""
    ts = _iso(ts)
    tid = None
    if zone is not None and reading:
        tid = conn.execute(
            "INSERT INTO telemetry (ts, location, altitude_m, battery_pct) VALUES (?,?,40,80)",
            (ts, zone),
        ).lastrowid
    conn.execute(
        "INSERT INTO frames (frame_id, ts, caption, telemetry_id) VALUES (?,?,?,?)",
        (fid, ts, f"frame {fid}", tid),
    )
    conn.execute("INSERT INTO frame_extractions VALUES (?, ?, '', 'm', 'p', 'k', 1.0)", (fid, vis))
    for otype, conf, attrs in objects:
        norm = {k: {"span": str(v), "raw": str(v), "value": normalize(k, str(v))}
                for k, v in attrs.items()}  # fmt: skip
        conn.execute(
            "INSERT INTO observations (frame_id, object_type, span, confidence, attributes) "
            "VALUES (?,?,?,?,?)",
            (fid, otype, otype, conf, json.dumps(norm)),
        )
    return {"frame_id": fid, "ts": ts, "zone": zone, "visibility": vis}
