"""Hand-built frames with extraction already applied, for identity/coverage/rules tests."""

import json

from perimeter_watch import store
from perimeter_watch.normalize import normalize


def car(color="blue", make="Ford", model="F150", conf=0.9, **extra):
    attrs = {"color": color, "make": make, "model": model, **extra}
    return ("vehicle", conf, {k: v for k, v in attrs.items() if v is not None})


def person(top="red hoodie", conf=0.9, **extra):
    return ("person", conf, {"top": top, **extra})


def build(frames: list[tuple]) -> "store.sqlite3.Connection":
    """frames: (frame_id, "HH:MM" or iso ts, zone|None, visibility, [objects])."""
    conn = store.connect(":memory:")
    store.init_schema(conn)
    for fid, ts, zone, vis, objects in frames:
        ts = ts if "T" in ts else f"2026-12-18T{ts}:00"
        tid = None
        if zone is not None:
            tid = conn.execute(
                "INSERT INTO telemetry (ts, location, altitude_m, battery_pct) VALUES (?,?,40,80)",
                (ts, zone),
            ).lastrowid
        conn.execute(
            "INSERT INTO frames (frame_id, ts, caption, telemetry_id) VALUES (?,?,?,?)",
            (fid, ts, f"frame {fid}", tid),
        )
        conn.execute(
            "INSERT INTO frame_extractions VALUES (?, ?, '', 'm', 'p', 'k', 1.0)", (fid, vis)
        )
        for otype, conf, attrs in objects:
            norm = {k: {"span": str(v), "raw": str(v), "value": normalize(k, str(v))}
                    for k, v in attrs.items()}  # fmt: skip
            conn.execute(
                "INSERT INTO observations (frame_id, object_type, span, confidence, attributes) "
                "VALUES (?,?,?,?,?)",
                (fid, otype, otype, conf, json.dumps(norm)),
            )
    conn.commit()
    return conn
