"""Stepping over the live stream for the dashboard's Live patrol tab.

Adds only playback (step to the next frame, jump to a time, restart) and the alert-feed state
on top of `live.stream_events`, the same generator the CLI prints. It reads the extraction
cache only: the pipeline has no extractor, so no LLM or Groq call can happen.
"""

import statistics
from datetime import datetime, timedelta

from perimeter_watch import config, ingest, live, paths, store

RANK = {"critical": 0, "warning": 1, "review": 2, "info": 3}
PRESETS = {
    "12:20 · unknown van": "12:20",
    "12:40 · smoke vs grill": "12:40",
    "23:55 · midnight: night person, loitering, fog, escalation": "23:55",
}


def patrol_ts(hhmm: str, frames_path=None) -> str:
    """HH:MM on the patrol clock -> ISO ts (times before the first frame's time of day roll to
    the next day, since a patrol runs past midnight)."""
    first = datetime.fromisoformat(next(ingest.read_frames(frames_path or paths.FRAMES))["ts"])
    hh, mm = (int(x) for x in hhmm.split(":"))
    t = first.replace(hour=hh, minute=mm, second=0)
    return (t if t.time() >= first.time().replace(second=0) else t + timedelta(days=1)).isoformat()


class PatrolSession:
    def __init__(self, scenario: "paths.Scenario | None" = None):
        self.scenario = scenario or paths.default_scenario()
        self.reset()

    def reset(self) -> None:
        # Streamlit may serve each rerun of a session (a click, an auto-play tick) on a different
        # thread, so this connection must allow use beyond its creating thread (I-020). Safe
        # without a lock: the database is :memory:, belongs to one browser session, and
        # Streamlit runs only one script run at a time per session.
        self.conn = store.connect(":memory:", check_same_thread=False)
        store.init_schema(self.conn)
        sc = self.scenario
        pipe = live.LivePipeline(self.conn, None, sc.extraction_cache,
                                 allowlist=config.load_allowlist(sc.allowlist))  # fmt: skip
        self._gen = live.stream_events(pipe, sc.frames, sc.telemetry)
        self._pending: live.Event | None = None
        self.done = False
        self.frames_seen = 0
        self.frame_ms: list[float] = []
        self.last_ts: str | None = None
        self.history: list[live.Event] = []  # frames and readings that changed an alert

    def _peek(self) -> live.Event | None:
        if self._pending is None and not self.done:
            try:
                self._pending = next(self._gen)
            except StopIteration:
                self.done = True
        return self._pending

    def _take(self) -> live.Event | None:
        e = self._peek()
        self._pending = None
        if e is not None:
            self.last_ts = e.ts
            if e.kind == "frame":
                self.frames_seen += 1
                self.frame_ms.append(e.ms)
            if e.kind == "frame" or e.alerts:
                self.history.append(e)
        return e

    def step(self) -> list[live.Event]:
        """Advance to and including the next frame. Readings in between are processed; the
        ones that changed an alert (S2 fires on its own reading) are returned too."""
        shown = []
        while (e := self._take()) is not None:
            if e.kind == "frame" or e.alerts:
                shown.append(e)
            if e.kind == "frame":
                break
        self._peek()  # sets `done` once the stream is exhausted
        return shown

    def jump_to(self, hhmm: str) -> None:
        """Process everything before HH:MM silently, stopping just before that time."""
        target = patrol_ts(hhmm, self.scenario.frames)
        if self.last_ts is not None and target <= self.last_ts:
            self.reset()
        while (e := self._peek()) is not None and e.ts < target:
            self._take()

    def cards(self) -> list[dict]:
        """Alert feed: one card per episode, critical first, then by opening time."""
        q = "SELECT alert_id, count(*) FROM alert_evidence GROUP BY alert_id"
        ev = dict(self.conn.execute(q).fetchall())
        rows = [dict(a) | {"evidence": ev.get(a["alert_id"], 0)}
                for a in self.conn.execute("SELECT * FROM alerts")]  # fmt: skip
        return sorted(rows, key=lambda a: (RANK[a["severity"]], a["opened_ts"]))

    def timing(self) -> tuple[float, float]:
        ms = sorted(self.frame_ms)
        if not ms:
            return 0.0, 0.0
        return statistics.median(ms), ms[int(0.95 * (len(ms) - 1))]


def reading_lines(events: list) -> list[str]:
    """Telemetry readings between frames, for display. A reading that opens or escalates an
    alert gets its own line; a run of readings that only add evidence to an open alert is
    collapsed into one line ("6 readings, 19→18%, alert still open")."""
    lines, run = [], []

    def flush():
        if run:
            b0, b1 = run[0].reading["battery_pct"], run[-1].reading["battery_pct"]
            a0, a1 = run[0].reading["altitude_m"], run[-1].reading["altitude_m"]
            lines.append(f"{len(run)} readings {run[0].ts[11:16]}–{run[-1].ts[11:16]}, "
                         f"battery {b0:.0f}→{b1:.0f}%, altitude {a0:.0f}→{a1:.0f} m, "
                         "alert still open")  # fmt: skip
            run.clear()

    for e in events:
        if e.kind != "reading":
            continue
        changes = {a["change"] for a in e.alerts}
        if changes and changes <= {"evidence"}:
            run.append(e)
            continue
        flush()
        for a in e.alerts:
            if a["change"] != "evidence":
                r = e.reading
                lines.append(f"Telemetry {e.ts[11:16]} (between frames) · battery "
                             f"{r['battery_pct']:.0f}% · altitude {r['altitude_m']:.0f} m → "
                             f"{a['change']}: {a['message']}")  # fmt: skip
    flush()
    return lines
