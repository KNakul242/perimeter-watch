"""The temporal engine: one pass over frames in time order (D26, D59, D63).

For each frame it does identity (D5, D31, D33, D36) and then coverage (D9), using only what
came before. Phase 4's rules hook into the same loop. Because every decision is made inside
this forward pass, the result for a prefix of the video never depends on later frames.
"""

import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime

from perimeter_watch import config, rules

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
    first_ts: datetime
    state: str = "present"
    passes: set[int] = field(default_factory=set)  # patrol passes with a sighting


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
    def __init__(self, conn: sqlite3.Connection, allowlist: list[dict] | None = None,
                 thresholds=None):  # fmt: skip
        self.conn = conn
        self.entities: dict[int, Entity] = {}
        # Entities that can still match, per type. An entity whose last sighting is older than
        # its type's identity window can never match again, so it leaves the scan set; this
        # bounds identity cost by the window instead of by history (D39).
        self.active: dict[str, dict[int, Entity]] = {}
        self.open: dict[tuple[int, str], Presence] = {}  # (entity_id, zone) -> presence
        # (entity_id, zone) -> ts of last sighting of a presence closed by confirmed absence
        self.closed: dict[tuple[int, str], tuple[datetime, int]] = {}  # (last seen, event id)
        self.rules = rules.Rules(
            conn, config.load_allowlist() if allowlist is None else allowlist, thresholds
        )
        self.pass_id = 0
        self.last_zone: object = object()  # sentinel: first frame starts pass 1
        self.step_ms: list[float] = []

    # -- identity -------------------------------------------------------------------------
    def _new_entity(self, otype: str, attrs: dict, frame_id: int, ts: datetime) -> Entity:
        eid = self.conn.execute(
            "INSERT INTO entities (entity_type, attributes, first_frame_id, last_frame_id) "
            "VALUES (?, ?, ?, ?)",
            (otype, json.dumps(attrs, sort_keys=True), frame_id, frame_id),
        ).lastrowid
        self.entities[eid] = Entity(eid, otype, attrs, ts)
        self.active.setdefault(otype, {})[eid] = self.entities[eid]
        return self.entities[eid]

    def _prune(self, ts: datetime) -> None:
        for otype, ents in self.active.items():
            window = config.IDENTITY_WINDOW_MIN.get(otype, config.DEFAULT_IDENTITY_WINDOW_MIN)
            for eid in [e for e, ent in ents.items()
                        if (ts - ent.last_ts).total_seconds() > window * 60]:  # fmt: skip
                del ents[eid]

    def _mark_controlled(self, rows):
        """Cooking smoke is a controlled hazard (D13): a hazard whose span or attributes, or a
        same-frame person's activity, has a cooking word. It gets no identity, so it can't
        merge with a fire entity, and no rule acts on it. Decided here, before identity."""

        def words(text: str) -> set[str]:
            return set(text.lower().replace(",", " ").split())

        cooking_frame = any(
            otype == "person"
            and words(json.loads(attrs).get("activity", {}).get("value", "")) & rules.COOKING_WORDS
            for _, otype, attrs, _ in rows
        )
        kept = []
        for oid, otype, attrs, span in rows:
            values = " ".join(v.get("raw", v["value"]) for v in json.loads(attrs).values())
            cooking = words(f"{span} {values}") & rules.COOKING_WORDS
            if otype == "hazard" and (cooking_frame or cooking):
                self.conn.execute(
                    "UPDATE observations SET controlled = 1 WHERE observation_id = ?", (oid,)
                )
                continue
            kept.append((oid, otype, attrs, span))
        return kept

    def identify(self, frame_id: int, ts: datetime) -> list[tuple[int, int]]:
        """Assign each observation in the frame; returns (observation_id, entity_id) pairs."""
        rows = self.conn.execute(
            "SELECT observation_id, object_type, attributes, span FROM observations "
            "WHERE frame_id = ? ORDER BY observation_id",
            (frame_id,),
        ).fetchall()
        rows = self._mark_controlled(rows)
        self._prune(ts)
        in_frame: set[int] = set()  # an entity appears at most once per frame
        seen = []
        for oid, otype, attributes, _span in rows:
            attrs = _identity_attrs(otype, json.loads(attributes))
            cands = [
                e.entity_id
                for e in self.active.get(otype, {}).values()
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
            prev = None if state == "new" else ent.last_ts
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
            seen.append((oid, ent.entity_id, prev))
        return seen

    # -- coverage (D9) --------------------------------------------------------------------
    def cover(self, frame_id: int, ts: datetime, zone: str | None, visibility: str | None,
              seen) -> tuple[list[dict], list[dict]]:  # fmt: skip
        """Update presences; return (new presences, confirmed absences) for the rules."""
        new, gone = [], []
        if zone is None:  # no telemetry: zone unknown, confirms nothing (D54)
            return new, gone
        seen_ids = {eid for _, eid, _ in seen}
        for oid, eid, prev_ts in seen:
            p = self.open.get((eid, zone))
            if p is None:
                ev = self.conn.execute(
                    "INSERT INTO events (entity_id, event_type, zone, start_frame_id, "
                    "end_frame_id, presence_state) VALUES (?, 'presence', ?, ?, ?, 'present')",
                    (eid, zone, frame_id, frame_id),
                ).lastrowid
                p = self.open[(eid, zone)] = Presence(ev, eid, zone, ts)
                # An entry: first sighting today, or back in this zone after confirmed absence.
                # Moving between zones is not an entry (D65 notes).
                back_from, prev_event = self.closed.get((eid, zone), (None, None))
                first_today = prev_ts is None or prev_ts.date() != ts.date()
                is_entry = first_today or back_from is not None
                gap = (ts - back_from).total_seconds() / 60 if back_from is not None else None
                new.append({"entity_id": eid, "zone": zone, "event_id": ev,
                            "is_entry": is_entry, "repeat_gap_min": gap,
                            "previous_event_id": prev_event})  # fmt: skip
                if is_entry:
                    ent = self.entities[eid]
                    ent.entries += 1
                    self.conn.execute(
                        "UPDATE entities SET entry_count = ? WHERE entity_id = ?",
                        (ent.entries, eid),
                    )
            p.state = "present"
            p.passes.add(self.pass_id)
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
                self.closed[key] = (self.entities[p.entity_id].last_ts, p.event_id)
                del self.open[key]
                gone.append({"entity_id": p.entity_id, "zone": zone, "event_id": p.event_id})
            else:  # poor or unknown visibility: can't confirm either way
                p.state = "present_unconfirmed"
                self.conn.execute(
                    "UPDATE events SET presence_state = 'present_unconfirmed' WHERE event_id = ?",
                    (p.event_id,),
                )
        return new, gone

    def step(self, frame) -> None:
        t0 = time.perf_counter()
        ts = datetime.fromisoformat(frame["ts"])
        if frame["zone"] != self.last_zone:  # a pass is a run of frames on one zone
            self.pass_id += 1
            self.last_zone = frame["zone"]
        seen = self.identify(frame["frame_id"], ts)
        new, gone = self.cover(frame["frame_id"], ts, frame["zone"], frame["visibility"], seen)
        self.rules.on_frame(
            rules.FrameCtx(
                frame_id=frame["frame_id"], ts=ts, zone=frame["zone"],
                visibility=frame["visibility"], pass_id=self.pass_id,
                observations=rules.load_obs(self.conn, frame["frame_id"]),
                new_presences=new, absences=gone,
                open_entities={eid for eid, _ in self.open}, presence=self.open,
            )
        )  # fmt: skip
        self.step_ms.append((time.perf_counter() - t0) * 1000)

    def step_reading(self, reading) -> None:
        t0 = time.perf_counter()
        self.rules.on_reading(reading)
        self.step_ms.append((time.perf_counter() - t0) * 1000)


def frames_in_order(conn: sqlite3.Connection):
    return conn.execute(
        "SELECT c.frame_id, c.ts, c.zone, x.visibility FROM frame_context c "
        "LEFT JOIN frame_extractions x USING (frame_id) ORDER BY c.ts, c.frame_id"
    ).fetchall()


def process(conn: sqlite3.Connection, allowlist: list[dict] | None = None,
            thresholds=None) -> Engine:  # fmt: skip
    """Frames and telemetry readings in time order; a reading comes first on a tie (D48)."""
    engine = Engine(conn, allowlist, thresholds)
    frames = [(f["ts"], 1, f) for f in frames_in_order(conn)]
    readings = [(r["ts"], 0, r) for r in conn.execute("SELECT * FROM telemetry ORDER BY ts")]
    for _, kind, row in sorted(frames + readings, key=lambda x: (x[0], x[1])):
        engine.step_reading(row) if kind == 0 else engine.step(row)
    conn.commit()
    log.info("timeline: %d entities, %d alerts", len(engine.entities),
             conn.execute("SELECT count(*) FROM alerts").fetchone()[0])  # fmt: skip
    return engine
