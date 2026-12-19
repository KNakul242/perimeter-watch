"""The temporal engine: one pass over frames in time order (D26, D59, D63).

For each frame it does identity (D5, D31, D33, D36) and then coverage (D9), using only what
came before. Phase 4's rules hook into the same loop. Because every decision is made inside
this forward pass, the result for a prefix of the video never depends on later frames.
"""

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from perimeter_watch import config

log = logging.getLogger(__name__)


@dataclass
class Entity:
    entity_id: int
    entity_type: str
    attrs: dict[str, str]  # normalized identity attributes
    last_ts: datetime
    sightings: int = 0
    entries: int = 0


@dataclass
class Presence:
    """An open presence event for one entity in one zone."""

    event_id: int
    entity_id: int
    zone: str
    state: str = "present"
    observation_ids: list[int] = field(default_factory=list)


def _identity_attrs(otype: str, attributes: dict) -> dict[str, str]:
    return {
        k: attributes[k]["value"] for k in config.IDENTITY_KEYS.get(otype, ()) if k in attributes
    }


def _compatible(entity: Entity, otype: str, attrs: dict, ts: datetime) -> bool:
    if entity.entity_type != otype or not attrs or not entity.attrs:
        return False
    window = config.IDENTITY_WINDOW_MIN.get(otype, config.DEFAULT_IDENTITY_WINDOW_MIN)
    if (ts - entity.last_ts).total_seconds() > window * 60:
        return False
    # Every identifying attribute the entity has must be present and equal (D31).
    return all(attrs.get(k) == v for k, v in entity.attrs.items())


class Engine:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.entities: dict[int, Entity] = {}
        self.open: dict[tuple[int, str], Presence] = {}  # (entity_id, zone) -> presence

    # -- identity -------------------------------------------------------------------------
    def _new_entity(self, otype: str, attrs: dict, frame_id: int, ts: datetime) -> Entity:
        eid = self.conn.execute(
            "INSERT INTO entities (entity_type, attributes, first_frame_id, last_frame_id) "
            "VALUES (?, ?, ?, ?)",
            (otype, json.dumps(attrs, sort_keys=True), frame_id, frame_id),
        ).lastrowid
        self.entities[eid] = Entity(eid, otype, attrs, ts)
        return self.entities[eid]

    def identify(self, frame_id: int, ts: datetime) -> list[tuple[int, int]]:
        """Assign each observation in the frame; returns (observation_id, entity_id) pairs."""
        rows = self.conn.execute(
            "SELECT observation_id, object_type, attributes FROM observations "
            "WHERE frame_id = ? ORDER BY observation_id",
            (frame_id,),
        ).fetchall()
        in_frame: set[int] = set()  # an entity appears at most once per frame
        seen = []
        for oid, otype, attributes in rows:
            attrs = _identity_attrs(otype, json.loads(attributes))
            cands = [
                e.entity_id
                for e in self.entities.values()
                if e.entity_id not in in_frame and _compatible(e, otype, attrs, ts)
            ]
            if len(cands) > 1:
                self.conn.execute(
                    "UPDATE observations SET identity = 'ambiguous', identity_candidates = ? "
                    "WHERE observation_id = ?",
                    (json.dumps(sorted(cands)), oid),
                )
                continue
            if cands:
                ent, state = self.entities[cands[0]], "matched"
            else:
                ent, state = self._new_entity(otype, attrs, frame_id, ts), "new"
            ent.last_ts, ent.sightings = ts, ent.sightings + 1
            in_frame.add(ent.entity_id)
            self.conn.execute(
                "UPDATE observations SET entity_id = ?, identity = ? WHERE observation_id = ?",
                (ent.entity_id, state, oid),
            )
            self.conn.execute(
                "UPDATE entities SET last_frame_id = ?, sighting_count = ? WHERE entity_id = ?",
                (frame_id, ent.sightings, ent.entity_id),
            )
            seen.append((oid, ent.entity_id))
        return seen

    # -- coverage (D9) --------------------------------------------------------------------
    def cover(self, frame_id: int, zone: str | None, visibility: str | None, seen) -> None:
        if zone is None:  # no telemetry: zone unknown, confirms nothing (D54)
            return
        seen_ids = {eid for _, eid in seen}
        for oid, eid in seen:
            p = self.open.get((eid, zone))
            if p is None:
                ev = self.conn.execute(
                    "INSERT INTO events (entity_id, event_type, zone, start_frame_id, "
                    "end_frame_id, presence_state) VALUES (?, 'presence', ?, ?, ?, 'present')",
                    (eid, zone, frame_id, frame_id),
                ).lastrowid
                p = self.open[(eid, zone)] = Presence(ev, eid, zone)
                ent = self.entities[eid]
                ent.entries += 1
                self.conn.execute(
                    "UPDATE entities SET entry_count = ? WHERE entity_id = ?", (ent.entries, eid)
                )
            p.state = "present"
            self.conn.execute(
                "UPDATE events SET end_frame_id = ?, presence_state = 'present' WHERE event_id = ?",
                (frame_id, p.event_id),
            )
            self.conn.execute(
                "INSERT OR IGNORE INTO event_observations VALUES (?, ?)", (p.event_id, oid)
            )
        for key, p in list(self.open.items()):
            if p.zone != zone or p.entity_id in seen_ids:
                continue
            if visibility == "clear":  # zone in clear view and the entity isn't there
                self.conn.execute(
                    "UPDATE events SET presence_state = 'confirmed_absent', absent_frame_id = ? "
                    "WHERE event_id = ?",
                    (frame_id, p.event_id),
                )
                del self.open[key]
            else:  # poor or unknown visibility: can't confirm either way
                p.state = "present_unconfirmed"
                self.conn.execute(
                    "UPDATE events SET presence_state = 'present_unconfirmed' WHERE event_id = ?",
                    (p.event_id,),
                )

    def step(self, frame) -> None:
        ts = datetime.fromisoformat(frame["ts"])
        seen = self.identify(frame["frame_id"], ts)
        self.cover(frame["frame_id"], frame["zone"], frame["visibility"], seen)


def frames_in_order(conn: sqlite3.Connection):
    return conn.execute(
        "SELECT c.frame_id, c.ts, c.zone, x.visibility FROM frame_context c "
        "LEFT JOIN frame_extractions x USING (frame_id) ORDER BY c.ts, c.frame_id"
    ).fetchall()


def process(conn: sqlite3.Connection) -> Engine:
    engine = Engine(conn)
    for frame in frames_in_order(conn):
        engine.step(frame)
    conn.commit()
    log.info("timeline: %d entities, %d open presences", len(engine.entities), len(engine.open))
    return engine
