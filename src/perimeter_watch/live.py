"""The live path (D26, D39): frames and telemetry readings arrive one at a time.

Each reading steps the engine (S2 on every reading, D53). Each frame joins the latest reading,
is extracted only if its cache key is new (frame id + caption hash + model + prompt version, so
retries are idempotent), is validated and loaded by the same code as rebuild, and steps the
same engine. Batch rebuild is then only for rule changes, backfills and restarts: `resume`
restores engine state from the database and cache without any LLM call.
"""

import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from perimeter_watch import config, extract, extraction_cache, ingest, rebuild, timeline

log = logging.getLogger(__name__)


class LivePipeline:
    def __init__(self, conn: sqlite3.Connection, client: Callable | None, cache_path: Path,
                 allowlist: list[dict] | None = None, model: str = config.EXTRACTION_MODEL,
                 prompt_version: str = config.PROMPT_VERSION, engine=None):  # fmt: skip
        self.conn, self.client, self.cache_path = conn, client, cache_path
        self.model, self.prompt_version = model, prompt_version
        self.cache = extraction_cache.load(cache_path)
        self.engine = engine or timeline.Engine(conn, allowlist)
        row = conn.execute("SELECT max(telemetry_id) FROM telemetry").fetchone()
        self.latest_telemetry_id = row[0] if row else None
        self.frame_seconds: list[float] = []

    @classmethod
    def resume(cls, conn: sqlite3.Connection, cache_path: Path, allowlist: list[dict] | None,
               model: str = config.EXTRACTION_MODEL,
               prompt_version: str = config.PROMPT_VERSION) -> "LivePipeline":  # fmt: skip
        """After a restart: rebuild derived tables and engine state from the stored frames and
        the cache (no LLM), then continue live from where the stream left off."""
        _, engine = rebuild.rebuild_with_engine(conn, cache_path, model, prompt_version, allowlist)
        return cls(conn, None, cache_path, allowlist, model, prompt_version, engine=engine)

    def _touched(self, ts: str) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM alerts WHERE opened_ts = ? OR escalated_ts = ? ORDER BY alert_id",
            (ts, ts))]  # fmt: skip

    def on_reading(self, row: dict) -> list[dict]:
        tid = ingest.insert_reading(self.conn, row)
        self.latest_telemetry_id = tid
        reading = self.conn.execute("SELECT * FROM telemetry WHERE telemetry_id = ?", (tid,))
        self.engine.step_reading(reading.fetchone())
        self.conn.commit()
        return self._touched(row["ts"])

    def on_frame(self, row: dict) -> list[dict]:
        t0 = time.perf_counter()
        ingest.insert_frame(self.conn, row, self.latest_telemetry_id)
        key = extraction_cache.cache_key(row["frame_id"], row["caption"], self.model,
                                         self.prompt_version)  # fmt: skip
        rec = self.cache.get(key)
        if rec is None and self.client is not None:
            rec = extract.extract_frame(row["frame_id"], row["caption"], self.client,
                                        self.model, self.prompt_version)  # fmt: skip
            extraction_cache.append_record(self.cache_path, rec)
            if rec["output"] is not None:
                self.cache[key] = rec
        if rec is not None and rec["output"] is not None:
            rebuild.load_extraction(self.conn, row["frame_id"], row["caption"], rec,
                                    self.model, self.prompt_version)  # fmt: skip
        else:  # unextracted: no observations, visibility unknown (confirms nothing, D9)
            log.warning("frame %s has no extraction", row["frame_id"])
        ctx = self.conn.execute(
            "SELECT c.frame_id, c.ts, c.zone, x.visibility FROM frame_context c "
            "LEFT JOIN frame_extractions x USING (frame_id) WHERE c.frame_id = ?",
            (row["frame_id"],),
        ).fetchone()
        self.engine.step(ctx)
        self.conn.commit()
        self.frame_seconds.append(time.perf_counter() - t0)
        return self._touched(row["ts"])


OBSTRUCTIONS = ("fog", "haze", "mist", "smoke", "darkness", "dark", "glare", "rain", "snow")


@dataclass
class Event:
    """One item of the stream after the pipeline processed it (frame or telemetry reading)."""

    kind: str  # "frame" | "reading"
    ts: str
    ms: float  # pipeline processing time for this item
    alerts: list[dict] = field(default_factory=list)  # opened | escalated | evidence
    frame: dict | None = None
    reading: dict | None = None


def _frame_view(conn: sqlite3.Connection, frame_id: int) -> dict:
    from perimeter_watch.rules import describe

    c = conn.execute(
        "SELECT c.*, x.visibility, x.visibility_span FROM frame_context c "
        "LEFT JOIN frame_extractions x USING (frame_id) WHERE c.frame_id = ?", (frame_id,)
    ).fetchone()  # fmt: skip
    objects, signs = [], []
    for o in conn.execute("SELECT * FROM observations WHERE frame_id = ?", (frame_id,)):
        attrs = json.loads(o["attributes"])
        if o["object_type"] == "sign":
            signs.append(attrs.get("text", {}).get("raw") or o["span"])
        else:
            objects.append(describe(o["object_type"], attrs, bool(o["controlled"])))
    if c["visibility"] is None:
        status = "not extracted: zone not confirmed"
    elif c["visibility"] == "poor":
        text = f"{c['caption']} {c['visibility_span']}".lower()
        reason = next((w for w in OBSTRUCTIONS if w in text.split() or f" {w}" in text),
                      "poor visibility")  # fmt: skip
        status = f"{reason}: zone not confirmed"  # never "empty" (D9)
    else:
        status = "clear" if objects or signs else "clear: nothing seen"
    return {
        "frame_id": frame_id, "ts": c["ts"], "caption": c["caption"], "zone": c["zone"],
        "battery_pct": c["battery_pct"], "altitude_m": c["altitude_m"],
        "telemetry_missing": bool(c["telemetry_missing"]), "visibility": c["visibility"],
        "status": status, "objects": objects, "signs": signs,
    }  # fmt: skip


def stream_events(pipe: "LivePipeline", frames_path: Path | None = None,
                  telemetry_path: Path | None = None) -> Iterator[Event]:  # fmt: skip
    """The one streaming code path: the CLI and the dashboard's Live patrol tab both consume
    it, so they cannot disagree. Items arrive in time order; each sees only the past."""
    from perimeter_watch import paths

    frames_path = frames_path or paths.FRAMES
    telemetry_path = telemetry_path or paths.TELEMETRY
    evidence: dict[int, int] = {}
    for kind, row in ingest.merged_stream(frames_path, telemetry_path):
        t0 = time.perf_counter()
        pipe.on_reading(row) if kind == "telemetry" else pipe.on_frame(row)
        ms = (time.perf_counter() - t0) * 1000
        q = "SELECT alert_id, count(*) FROM alert_evidence GROUP BY alert_id"
        counts = dict(pipe.conn.execute(q).fetchall())
        changes = []
        for a in pipe.conn.execute("SELECT * FROM alerts ORDER BY alert_id"):
            n, before = counts.get(a["alert_id"], 0), evidence.get(a["alert_id"])
            change = ("opened" if before is None else
                      "escalated" if a["escalated_ts"] == row["ts"] else
                      "evidence" if n > before else None)  # fmt: skip
            if change:
                changes.append({"alert_id": a["alert_id"], "rule": a["rule"],
                                "severity": a["severity"], "from": a["opened_severity"],
                                "change": change, "message": a["message"]})  # fmt: skip
        evidence = counts
        if kind == "telemetry":
            yield Event("reading", row["ts"], ms, changes, reading={
                "zone": row["location"], "battery_pct": row["battery_pct"],
                "altitude_m": row["altitude_m"]})  # fmt: skip
        else:
            yield Event(
                "frame", row["ts"], ms, changes, frame=_frame_view(pipe.conn, row["frame_id"])
            )


def main(argv: list[str] | None = None) -> None:
    """Stream the scenario as if live: python -m perimeter_watch.live [--delay 0.2]"""
    import argparse

    from perimeter_watch import paths, store

    p = argparse.ArgumentParser(description=main.__doc__)
    p.add_argument("--delay", type=float, default=0.0, help="seconds to wait per frame")
    args = p.parse_args(argv)
    conn = store.connect(":memory:")
    store.init_schema(conn)
    # The extractor is created only on a cache miss, so a fully cached run never needs it.
    pipe = LivePipeline(conn, lambda req: extract.ollama_client()(req), paths.EXTRACTION_CACHE,
                        allowlist=config.load_allowlist())  # fmt: skip
    ms = []
    for e in stream_events(pipe):
        if e.kind == "frame":
            ms.append(e.ms)
        for a in e.alerts:
            if a["change"] == "evidence":
                continue
            verb = "ESCALATED" if a["change"] == "escalated" else "ALERT"
            print(f"{e.ts[5:16]} {verb:9} [{a['severity']:8}] {a['message']}", flush=True)
        if e.kind == "frame" and args.delay:
            time.sleep(args.delay)
    s = sorted(ms)
    print(f"{len(s)} frames, per-frame pipeline p95 {s[int(0.95 * (len(s) - 1))]:.2f} ms "
          "(cache hits; a miss adds one extraction call)")  # fmt: skip


if __name__ == "__main__":
    main()
