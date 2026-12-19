"""Deterministic alert rules (D3, D11, D13, D14, D35, D53, D57, D60, D65).

Called by the temporal engine at each frame and telemetry reading, after identity and
coverage, with only past context. A persisting condition is one episode: it alerts once, takes
later frames as evidence, re-notifies only when severity rises, and closes on confirmed absence
(D9) or when telemetry returns to normal. Wording comes from templates filled only from the
evidence, so nothing here can hallucinate (LLM wording is deferred).
"""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from perimeter_watch import config
from perimeter_watch.normalize import normalize

SEVERITY_RANK = {"info": 0, "review": 1, "warning": 2, "critical": 3}
# Human names for alert rules: the only place ids map to names (UI, tools, agent output).
ALERT_NAMES = {
    "night_person": "Person at night", "loitering": "Loitering",
    "repeat_entry": "Repeat entry", "daily_count": "Daily entry count",
    "unknown_vehicle_garage": "Unknown vehicle at garage", "s1_smoke_fire": "Smoke / fire",
    "s2_drone_safety": "Drone safety", "s3_obstruction": "Obstruction",
    "ambiguous_review": "Identity needs review",
}  # fmt: skip
FIRE_WORDS = {"smoke", "fire", "flame", "flames", "blaze", "burning"}
# Controlled smoke: cooking context means S1 does not fire (D13, "not the grill").
COOKING_WORDS = {"grill", "grilling", "cooking", "cook", "barbecue", "barbecuing", "bbq"}


def _zone(z: str | None) -> str:
    return z.replace("_", " ") if z else "unknown zone"


def _hhmm(ts: datetime) -> str:
    return ts.strftime("%H:%M")  # message text; seconds are display-only (clip)


def _display(word: str) -> str:
    """Display form of a normalized value: model codes with digits upper-case (F150, CX5),
    words title-case (Ford, Civic)."""
    return word.upper() if any(c.isdigit() for c in word) else word.title()


def describe(otype: str, attrs: dict, controlled: bool = False) -> str:
    """Human description, e.g. 'Blue Ford F150', 'Person in red top'. Vehicles use normalized
    values, so one vehicle has one name however the caption spelled it (D55)."""
    raw = {k: v.get("raw", v.get("value")) for k, v in attrs.items()}
    norm = {k: v.get("value", v.get("raw")) for k, v in attrs.items()}
    if otype == "vehicle":
        words = [norm.get("color"), norm.get("make"), norm.get("model")]
        if not norm.get("make") and not norm.get("model"):
            words.append(norm.get("body") or "vehicle")
        text = " ".join(_display(w) for w in words if w)
    elif otype == "person":
        text = f"person in {raw['top']}" if raw.get("top") else "person"
    elif otype == "hazard":
        text = "cooking smoke (controlled)" if controlled else (raw.get("kind") or "hazard")
    else:
        text = otype
    return text[:1].upper() + text[1:]


@dataclass
class Obs:
    observation_id: int
    object_type: str
    confidence: float
    attrs: dict
    entity_id: int | None
    identity: str | None
    candidates: list[int]
    controlled: bool = False


@dataclass
class FrameCtx:
    frame_id: int
    ts: datetime
    zone: str | None
    visibility: str | None
    pass_id: int
    observations: list[Obs]
    new_presences: list[dict]  # {entity_id, zone, event_id, is_entry, repeat_gap_min}
    absences: list[dict]  # {entity_id, zone, event_id}
    open_entities: set[int] = field(default_factory=set)  # entities with any open presence
    presence: dict = field(default_factory=dict)  # (entity_id, zone) -> Presence


class Rules:
    def __init__(self, conn: sqlite3.Connection, allowlist: list[dict], thresholds=None):
        self.conn = conn
        self.t = thresholds or config.THRESHOLDS  # passed in for replays; never mutated
        self.allow = [
            {k: normalize(k, v[k]) for k in ("color", "make", "model")} for v in allowlist
        ]
        self.open: dict[str, dict] = {}  # episode key -> {alert_id, severity, zones, ...}
        self.s3_passes: dict[str, set[int]] = {}
        self.s3_obs: dict[str, list[int]] = {}  # blocking observations per zone, all passes
        self.entries_by_day: dict[tuple[int, str], int] = {}
        self.entry_events: dict[tuple[int, str], list[int]] = {}

    # -- helpers ----------------------------------------------------------------------------
    def _min_conf(self, rule: str) -> float:
        return config.RULE_MIN_CONFIDENCE.get(rule, config.RULE_MIN_CONFIDENCE["default"])

    def known(self, attrs: dict) -> bool:
        vals = {k: attrs[k]["value"] for k in ("color", "make", "model") if k in attrs}
        return any(all(vals.get(k) == a[k] for k in a) for a in self.allow)

    def _evidence(self, alert_id: int, items: list[tuple]) -> None:
        """items: (target, id, kind) or (target, id, kind, note)."""
        col = {"observation": "observation_id", "event": "event_id", "telemetry": "telemetry_id"}
        for target, ident, kind, *rest in items:
            exists = self.conn.execute(
                f"SELECT 1 FROM alert_evidence WHERE alert_id = ? AND {col[target]} = ? "
                "AND kind = ?",
                (alert_id, ident, kind),
            ).fetchone()
            if not exists:
                self.conn.execute(
                    f"INSERT INTO alert_evidence (alert_id, {col[target]}, kind, note) "
                    "VALUES (?, ?, ?, ?)",
                    (alert_id, ident, kind, rest[0] if rest else None),
                )

    def _raise(self, rule, key, severity, ts, message, recommendation, evidence, *,
               frame_id=None, telemetry_id=None, entity_id=None, zone=None, event_id=None,
               passes=None) -> None:  # fmt: skip
        """Open the episode, or attach evidence and escalate if severity rose (D57)."""
        ep = self.open.get(key)
        if ep is None:
            alert_id = self.conn.execute(
                "INSERT INTO alerts (rule, episode_key, event_id, entity_id, zone, severity, "
                "opened_severity, opened_ts, opened_frame_id, opened_telemetry_id, last_ts, "
                "passes, message, recommendation) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (rule, key, event_id, entity_id, zone, severity, severity, ts.isoformat(),
                 frame_id, telemetry_id, ts.isoformat(), passes, message, recommendation),
            ).lastrowid  # fmt: skip
            self.open[key] = {"alert_id": alert_id, "severity": severity, "zones": {zone}}
            self._evidence(alert_id, evidence)
            return
        alert_id = ep["alert_id"]
        self._evidence(alert_id, evidence)
        self.conn.execute(
            "UPDATE alerts SET last_ts = ?, passes = coalesce(?, passes) WHERE alert_id = ?",
            (ts.isoformat(), passes, alert_id),
        )
        if SEVERITY_RANK[severity] > SEVERITY_RANK[ep["severity"]]:
            ep["severity"] = severity
            self.conn.execute(
                "UPDATE alerts SET severity = ?, escalated_ts = ?, escalated_frame_id = ?, "
                "message = ?, recommendation = ? WHERE alert_id = ?",
                (severity, ts.isoformat(), frame_id, message, recommendation, alert_id),
            )

    def _close(self, key: str, ts: datetime, frame_id: int | None = None) -> None:
        ep = self.open.pop(key, None)
        if ep:
            self.conn.execute(
                "UPDATE alerts SET closed_ts = ?, closed_frame_id = ? WHERE alert_id = ?",
                (ts.isoformat(), frame_id, ep["alert_id"]),
            )

    # -- telemetry (S2, every reading, D53) -----------------------------------------------------
    def on_reading(self, r: sqlite3.Row) -> None:
        ts, tid = datetime.fromisoformat(r["ts"]), r["telemetry_id"]
        ev = [("telemetry", tid, "observed")]
        bat, alt = r["battery_pct"], r["altitude_m"]
        key = "s2_drone_safety:drone:battery"
        if bat is not None and bat < self.t.battery_low_pct:
            crit = bat < self.t.battery_critical_pct
            self._raise(
                "s2_drone_safety", key, "critical" if crit else "warning", ts,
                f"Drone battery {bat:.0f}% at {_hhmm(ts)} (below {self.t.battery_low_pct}%).",
                "Return the drone to its dock now; patrol coverage pauses until it recharges."
                if crit else "Plan a return to dock; coverage gaps follow if the battery runs out.",
                ev, telemetry_id=tid, zone=r["location"],
            )  # fmt: skip
        elif bat is not None:
            self._close(key, ts)
        key = "s2_drone_safety:drone:altitude"
        if alt is not None and alt < self.t.altitude_min_m:
            self._raise(
                "s2_drone_safety", key, "warning", ts,
                f"Drone altitude {alt:.0f} m at {_hhmm(ts)} over {_zone(r['location'])} "
                f"(below the {self.t.altitude_min_m:.0f} m safe minimum).",
                "Climb to safe altitude and check for obstacles or a navigation fault.",
                ev, telemetry_id=tid, zone=r["location"],
            )  # fmt: skip
        elif alt is not None:
            self._close(key, ts)

    # -- frames ----------------------------------------------------------------------------------
    def on_frame(self, f: FrameCtx) -> None:
        obs = [o for o in f.observations if o.confidence >= self._min_conf("default")]
        night = self.t.night_start <= f.ts.time() < self.t.night_end
        for o in obs:
            ek = o.entity_id if o.entity_id is not None else f"obs{o.observation_id}"
            ev = [("observation", o.observation_id, "observed")]
            desc = describe(o.object_type, o.attrs)
            if o.identity == "ambiguous":
                key = "ambiguous_review:" + ",".join(map(str, o.candidates))
                amb_ev = list(ev)
                for cand in o.candidates:  # the earlier sightings it could be
                    last = self.conn.execute(
                        "SELECT max(observation_id) FROM observations WHERE entity_id = ?",
                        (cand,),
                    ).fetchone()[0]
                    if last is not None:
                        f_id = self.conn.execute(
                            "SELECT frame_id FROM observations WHERE observation_id = ?",
                            (last,),
                        ).fetchone()[0]
                        letter = "ABCDEFGH"[o.candidates.index(cand) % 8]
                        note = f"earlier sighting (frame {f_id}, person {letter})"
                        amb_ev.append(("observation", last, "derived", note))
                self._raise(
                    "ambiguous_review", key, "review", f.ts,
                    f"{desc} at {_zone(f.zone)}, {_hhmm(f.ts)} matches {len(o.candidates)} "
                    f"{'people' if o.object_type == 'person' else 'objects'} seen earlier; "
                    "identity is ambiguous.",
                    "Review the cited frames to decide who this is before relying on counts.",
                    amb_ev, frame_id=f.frame_id, zone=f.zone,
                )  # fmt: skip
            if o.object_type == "person" and night:
                key = f"night_person:{ek}"
                ep = self.open.get(key)
                second_zone = ep is not None and f.zone is not None and f.zone not in ep["zones"]
                sev = "critical" if second_zone else "warning"
                self._raise(
                    "night_person", key, sev, f.ts,
                    f"{desc} at {_zone(f.zone)} at {_hhmm(f.ts)}, during night hours."
                    + (" Now seen in a second zone." if second_zone else ""),
                    "Check the live view and dispatch security to the zone."
                    if second_zone else "Verify on the live view; contact security if unexpected.",
                    ev, frame_id=f.frame_id, entity_id=o.entity_id, zone=f.zone,
                )  # fmt: skip
                if f.zone is not None:
                    self.open[key]["zones"].add(f.zone)
            if o.object_type == "hazard" and not o.controlled:  # cooking smoke: D13
                kind = o.attrs.get("kind", {}).get("value", "")
                if set(kind.split()) & FIRE_WORDS:
                    self._raise(
                        "s1_smoke_fire", f"s1_smoke_fire:{ek}", "critical", f.ts,
                        f"{desc} at {_zone(f.zone)}, {_hhmm(f.ts)}.",
                        "Call the fire service and send someone to the zone now; "
                        "keep the drone on station to watch spread.",
                        ev, frame_id=f.frame_id, entity_id=o.entity_id, zone=f.zone,
                    )  # fmt: skip
            if o.object_type == "vehicle" and f.zone == "garage" and not self.known(o.attrs):
                uv_ev = ev + [("observation", o.observation_id, "derived",
                               "not on the allowlist: colour, make and model don't all match a "
                               "registered vehicle")]  # fmt: skip
                self._raise(
                    "unknown_vehicle_garage", f"unknown_vehicle_garage:{ek}", "warning", f.ts,
                    f"Unknown vehicle at the garage: {desc}, {_hhmm(f.ts)}.",
                    "Check whether a visitor or delivery is expected; if not, send security "
                    "to the garage.",
                    uv_ev, frame_id=f.frame_id, entity_id=o.entity_id, zone=f.zone,
                )  # fmt: skip
        if f.zone is not None:
            self._entries(f, obs)
            self._obstruction(f, obs)
            self._loitering(f, obs)
        self._closings(f)

    def _entries(self, f: FrameCtx, obs: list[Obs]) -> None:
        by_entity = {o.entity_id: o for o in obs if o.entity_id is not None}
        for p in f.new_presences:
            o = by_entity.get(p["entity_id"])
            if o is None or o.object_type != "vehicle" or not p["is_entry"]:
                continue
            known = self.known(o.attrs)
            sev = "info" if known else "warning"  # D35
            desc = describe(o.object_type, o.attrs)
            who = "known vehicle" if known else "unknown vehicle"
            ev = [
                ("observation", o.observation_id, "observed"),
                ("event", p["event_id"], "derived"),
            ]
            day = f.ts.date().isoformat()
            self.entry_events.setdefault((o.entity_id, day), []).append(p["event_id"])
            prior = [("event", p["previous_event_id"], "derived")] if p.get(
                "previous_event_id") else []  # prior stay + its confirmed absence  # fmt: skip
            gap = p["repeat_gap_min"]
            if gap is not None and gap <= self.t.repeat_window_min:
                self._raise(
                    "repeat_entry", f"repeat_entry:{o.entity_id}:{p['event_id']}", sev, f.ts,
                    f"{desc} ({who}) re-entered {_zone(f.zone)} at {_hhmm(f.ts)}, "
                    f"{gap:.0f} min after it was last seen there.",
                    "Note the movement; no action needed for a registered vehicle."
                    if known else "Find out why an unregistered vehicle keeps returning.",
                    ev + prior, frame_id=f.frame_id, entity_id=o.entity_id, zone=f.zone,
                    event_id=p["event_id"],
                )  # fmt: skip
            n = self.entries_by_day[(o.entity_id, day)] = (
                self.entries_by_day.get((o.entity_id, day), 0) + 1
            )
            if n >= 2:
                self._raise(
                    "daily_count", f"daily_count:{o.entity_id}:{day}", sev, f.ts,
                    f"{desc} entered {n} times today (latest {_zone(f.zone)}, {_hhmm(f.ts)}).",
                    "Logged for the daily record." if known
                    else "Repeated visits by an unregistered vehicle: verify its purpose.",
                    ev + prior
                    + [("event", e, "derived") for e in self.entry_events[(o.entity_id, day)]],
                    frame_id=f.frame_id, entity_id=o.entity_id, zone=f.zone,
                )  # fmt: skip

    def _obstruction(self, f: FrameCtx, obs: list[Obs]) -> None:
        if f.visibility != "clear":
            return  # a poor view proves nothing either way (D9)
        key = f"s3_obstruction:{f.zone}"
        blockers = [
            o for o in obs
            if o.object_type == "vehicle" and o.attrs.get("blocking", {}).get("value") == "true"
        ]  # fmt: skip
        if not blockers:
            self.s3_passes.pop(f.zone, None)
            self.s3_obs.pop(f.zone, None)
            self._close(key, f.ts, f.frame_id)
            return
        passes = self.s3_passes.setdefault(f.zone, set())
        passes.add(f.pass_id)
        self.s3_obs.setdefault(f.zone, []).extend(o.observation_id for o in blockers)
        if len(passes) >= self.t.obstruction_min_passes:
            desc = describe("vehicle", blockers[0].attrs)
            self._raise(
                "s3_obstruction", key, "warning", f.ts,
                f"{_zone(f.zone).capitalize()} obstructed on {len(passes)} passes "
                f"(latest {_hhmm(f.ts)}: {desc}).",
                "Clear the obstruction; the gate or fire lane must stay passable.",
                [("observation", oid, "observed") for oid in self.s3_obs[f.zone]],
                frame_id=f.frame_id, zone=f.zone, passes=len(passes),
            )  # fmt: skip

    def _loitering(self, f: FrameCtx, obs: list[Obs]) -> None:
        for o in obs:
            if o.object_type != "person" or o.entity_id is None:
                continue
            p = f.presence.get((o.entity_id, f.zone))
            if p is None:
                continue
            span = (f.ts - p.first_ts).total_seconds() / 60
            n = len(p.passes)
            if n < self.t.loiter_min_passes or span < self.t.loiter_min_minutes:
                continue
            sev = "critical" if n >= self.t.loiter_critical_passes else "warning"
            desc = describe("person", o.attrs)
            self._raise(
                "loitering", f"loitering:{o.entity_id}:{p.event_id}", sev, f.ts,
                f"{desc} loitering at {_zone(f.zone)}: {n} patrol passes over {span:.0f} min "
                f"(since {_hhmm(p.first_ts)}).",
                "Dispatch security to challenge and identify the person."
                if sev == "critical" else "Watch the next pass; prepare to dispatch security.",
                [("observation", oid, "observed") for (oid,) in self.conn.execute(
                    "SELECT observation_id FROM event_observations WHERE event_id = ?",
                    (p.event_id,))] + [("event", p.event_id, "derived")],  # every pass  # fmt: skip
                frame_id=f.frame_id, entity_id=o.entity_id, zone=f.zone, event_id=p.event_id,
                passes=n,
            )  # fmt: skip

    def _closings(self, f: FrameCtx) -> None:
        """Episodes about an entity close when its absence is confirmed (D9, D57)."""
        for a in f.absences:
            eid = a["entity_id"]
            self._close(f"loitering:{eid}:{a['event_id']}", f.ts, f.frame_id)
            self._close(f"repeat_entry:{eid}:{a['event_id']}", f.ts, f.frame_id)
            if eid not in f.open_entities:
                for rule in ("night_person", "s1_smoke_fire", "unknown_vehicle_garage"):
                    self._close(f"{rule}:{eid}", f.ts, f.frame_id)


def load_obs(conn: sqlite3.Connection, frame_id: int) -> list[Obs]:
    return [
        Obs(r["observation_id"], r["object_type"], r["confidence"], json.loads(r["attributes"]),
            r["entity_id"], r["identity"], json.loads(r["identity_candidates"] or "[]"),
            bool(r["controlled"]))
        for r in conn.execute(
            "SELECT * FROM observations WHERE frame_id = ? ORDER BY observation_id", (frame_id,)
        )
    ]  # fmt: skip
