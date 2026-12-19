"""Scale benchmark (D39): replicate the scenario's frames, readings and extracted observations
across N days, then time the temporal engine (identity, coverage, rules) and the database size.
No LLM: extraction output is reused, since extraction cost is per frame and measured separately.
Usage: python -m evals.scale_bench 1 10 100
"""

import json
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from perimeter_watch import config, ingest, paths, rebuild, store, timeline


def _base() -> sqlite3.Connection:
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    rebuild.rebuild(conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION)
    return conn


def replicate(base: sqlite3.Connection, days: int, db_path: Path) -> sqlite3.Connection:
    conn = store.connect(db_path)
    store.init_schema(conn)
    shift = lambda ts, d: (datetime.fromisoformat(ts) + timedelta(days=d)).isoformat()  # noqa: E731
    tel = base.execute("SELECT * FROM telemetry ORDER BY telemetry_id").fetchall()
    frames = base.execute("SELECT * FROM frames ORDER BY frame_id").fetchall()
    fx = {r["frame_id"]: r for r in base.execute("SELECT * FROM frame_extractions")}
    obs = base.execute("SELECT * FROM observations ORDER BY observation_id").fetchall()
    n_tel, n_fr = len(tel), max(r["frame_id"] for r in frames)
    for d in range(days):
        conn.executemany(
            "INSERT INTO telemetry (telemetry_id, ts, location, altitude_m, battery_pct) "
            "VALUES (?,?,?,?,?)",
            [(r["telemetry_id"] + d * n_tel, shift(r["ts"], d), r["location"], r["altitude_m"],
              r["battery_pct"]) for r in tel],
        )  # fmt: skip
        conn.executemany(
            "INSERT INTO frames VALUES (?,?,?,?)",
            [(r["frame_id"] + d * n_fr, shift(r["ts"], d), r["caption"],
              r["telemetry_id"] + d * n_tel if r["telemetry_id"] else None) for r in frames],
        )  # fmt: skip
        conn.executemany(
            "INSERT INTO frame_extractions VALUES (?,?,?,?,?,?,?)",
            [(f + d * n_fr, x["visibility"], x["visibility_span"], x["model"],
              x["prompt_version"], x["cache_key"], x["latency_s"]) for f, x in fx.items()],
        )  # fmt: skip
        conn.executemany(
            "INSERT INTO observations (frame_id, object_type, span, confidence, attributes) "
            "VALUES (?,?,?,?,?)",
            [(o["frame_id"] + d * n_fr, o["object_type"], o["span"], o["confidence"],
              o["attributes"]) for o in obs],
        )  # fmt: skip
    conn.commit()
    return conn


def main(sizes: list[int]) -> None:
    base = _base()
    allow = config.load_allowlist()
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for days in sizes:
            db = Path(tmp) / f"scale_{days}.db"
            conn = replicate(base, days, db)
            frames = conn.execute("SELECT count(*) FROM frames").fetchone()[0]
            readings = conn.execute("SELECT count(*) FROM telemetry").fetchone()[0]
            t = time.perf_counter()
            engine = timeline.process(conn, allowlist=allow)
            secs = time.perf_counter() - t
            steps = sorted(engine.step_ms)
            row = {
                "days": days, "frames": frames, "readings": readings,
                "observations": conn.execute("SELECT count(*) FROM observations").fetchone()[0],
                "entities": len(engine.entities),
                "alerts": conn.execute("SELECT count(*) FROM alerts").fetchone()[0],
                "engine_s": round(secs, 3),
                "items_per_s": round((frames + readings) / secs),
                "step_ms_p95": round(steps[int(0.95 * (len(steps) - 1))], 4),
                "step_ms_max": round(steps[-1], 3),
                "db_mb": round(db.stat().st_size / 1e6, 2),
            }  # fmt: skip
            conn.close()
            print(json.dumps(row), flush=True)
            results.append(row)
    out = paths.REPO_ROOT / "evals" / "results" / "scale.json"
    out.write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main([int(x) for x in sys.argv[1:]] or [1, 10, 100])
