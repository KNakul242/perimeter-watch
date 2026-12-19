"""One SQLite file, layered tables (D4 as amended by D62).

Sources (append-only): telemetry, frames. Derived (dropped and rebuilt from the
sources plus the extraction cache): observations, entities, events, alerts and
their link tables.
"""

import sqlite3
from pathlib import Path

SEVERITIES = ("info", "review", "warning", "critical")  # ascending (D57)
EVIDENCE_KINDS = ("observed", "derived", "inferred")  # D2a
PRESENCE_STATES = ("present", "present_unconfirmed", "confirmed_absent")  # D9


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


SOURCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS telemetry (
    telemetry_id INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    location     TEXT,            -- zone in view (D10); NULL if the reading lacks it
    altitude_m   REAL,
    battery_pct  REAL,
    lat          REAL,
    lon          REAL,
    heading_deg  REAL
);
CREATE TABLE IF NOT EXISTS frames (
    frame_id     INTEGER PRIMARY KEY,
    ts           TEXT NOT NULL,
    caption      TEXT NOT NULL,
    telemetry_id INTEGER REFERENCES telemetry(telemetry_id)  -- NULL: none earlier (D54)
);
CREATE INDEX IF NOT EXISTS frames_ts ON frames(ts);
CREATE INDEX IF NOT EXISTS telemetry_ts ON telemetry(ts);
"""

_APPEND_ONLY = """
CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t}
BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t}
BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END;
"""

FRAME_CONTEXT_VIEW = """
CREATE VIEW IF NOT EXISTS frame_context AS
SELECT f.frame_id, f.ts, f.caption, f.telemetry_id,
       t.location AS zone, t.altitude_m, t.battery_pct, t.ts AS telemetry_ts,
       f.telemetry_id IS NULL AS telemetry_missing
FROM frames f LEFT JOIN telemetry t USING (telemetry_id);
"""

DERIVED_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS entities (
    entity_id      INTEGER PRIMARY KEY,
    entity_type    TEXT NOT NULL,
    attributes     TEXT NOT NULL DEFAULT '{{}}',  -- JSON: normalized values (D55)
    first_frame_id INTEGER REFERENCES frames(frame_id),
    last_frame_id  INTEGER REFERENCES frames(frame_id),
    sighting_count INTEGER NOT NULL DEFAULT 0,    -- D36
    entry_count    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS frame_extractions (
    frame_id        INTEGER PRIMARY KEY REFERENCES frames(frame_id),
    visibility      TEXT NOT NULL CHECK (visibility IN ('clear', 'poor')),
    visibility_span TEXT NOT NULL,
    model           TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    cache_key       TEXT NOT NULL,                -- traces to the cached response (D64)
    latency_s       REAL
);
CREATE TABLE IF NOT EXISTS observations (
    observation_id INTEGER PRIMARY KEY,
    frame_id       INTEGER NOT NULL REFERENCES frames(frame_id),
    entity_id      INTEGER REFERENCES entities(entity_id),  -- NULL while ambiguous (D33)
    identity       TEXT CHECK (identity IN ('new', 'matched', 'ambiguous')),
    identity_candidates TEXT,                     -- JSON entity ids when ambiguous
    object_type    TEXT NOT NULL,
    span           TEXT NOT NULL,                 -- verbatim from the caption (D3, D8)
    controlled     INTEGER NOT NULL DEFAULT 0,    -- cooking smoke: no identity, no S1 (D13)
    confidence     REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    attributes     TEXT NOT NULL DEFAULT '{{}}'   -- JSON: key -> {{span, value, ...}} (D55)
);
CREATE INDEX IF NOT EXISTS observations_frame ON observations(frame_id);
CREATE TABLE IF NOT EXISTS events (
    event_id       INTEGER PRIMARY KEY,
    entity_id      INTEGER REFERENCES entities(entity_id),
    event_type     TEXT NOT NULL,
    zone           TEXT,
    start_frame_id INTEGER REFERENCES frames(frame_id),
    end_frame_id   INTEGER REFERENCES frames(frame_id),  -- last sighting
    absent_frame_id INTEGER REFERENCES frames(frame_id), -- clear view that confirmed absence
    presence_state TEXT CHECK (presence_state IN {_in(PRESENCE_STATES)})
);
CREATE TABLE IF NOT EXISTS event_observations (
    event_id       INTEGER NOT NULL REFERENCES events(event_id),
    observation_id INTEGER NOT NULL REFERENCES observations(observation_id),
    PRIMARY KEY (event_id, observation_id)
);
CREATE TABLE IF NOT EXISTS alerts (
    alert_id       INTEGER PRIMARY KEY,
    rule           TEXT NOT NULL,
    episode_key    TEXT NOT NULL,                 -- one alert per episode (D57)
    event_id       INTEGER REFERENCES events(event_id),
    entity_id      INTEGER REFERENCES entities(entity_id),
    zone           TEXT,
    severity       TEXT NOT NULL CHECK (severity IN {_in(SEVERITIES)}),  -- current
    opened_severity TEXT NOT NULL CHECK (opened_severity IN {_in(SEVERITIES)}),
    opened_ts      TEXT NOT NULL,
    opened_frame_id INTEGER REFERENCES frames(frame_id),
    opened_telemetry_id INTEGER REFERENCES telemetry(telemetry_id),
    escalated_ts   TEXT,                          -- re-notified when severity rose
    escalated_frame_id INTEGER REFERENCES frames(frame_id),
    last_ts        TEXT NOT NULL,
    closed_ts      TEXT,
    closed_frame_id INTEGER REFERENCES frames(frame_id),
    passes         INTEGER,
    message        TEXT NOT NULL,
    recommendation TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alert_evidence (
    evidence_id    INTEGER PRIMARY KEY,
    alert_id       INTEGER NOT NULL REFERENCES alerts(alert_id),
    observation_id INTEGER REFERENCES observations(observation_id),
    telemetry_id   INTEGER REFERENCES telemetry(telemetry_id),
    event_id       INTEGER REFERENCES events(event_id),
    kind           TEXT NOT NULL CHECK (kind IN {_in(EVIDENCE_KINDS)}),
    confidence     REAL,
    note           TEXT,
    CHECK ((observation_id IS NOT NULL) + (telemetry_id IS NOT NULL)
           + (event_id IS NOT NULL) = 1)       -- exactly one target (D62)
);
CREATE INDEX IF NOT EXISTS alert_evidence_alert ON alert_evidence(alert_id);
CREATE INDEX IF NOT EXISTS observations_entity ON observations(entity_id);
"""

# Children before parents, so drops never violate a foreign key.
DERIVED_TABLES = (
    "alert_evidence", "alerts", "event_observations", "events", "observations", "entities",
    "frame_extractions",
)  # fmt: skip


def connect(path: str | Path, check_same_thread: bool = True) -> sqlite3.Connection:
    """check_same_thread stays True for every caller except one: see PatrolSession.reset."""
    conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def connect_readonly(path: str | Path) -> sqlite3.Connection:
    """For the dashboard and Q&A: the database is read-only after startup (D59)."""
    conn = sqlite3.connect(f"file:{Path(path)}?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SOURCE_SCHEMA)
    for table in ("telemetry", "frames"):
        conn.executescript(_APPEND_ONLY.format(t=table))
    conn.executescript(FRAME_CONTEXT_VIEW)
    conn.executescript(DERIVED_SCHEMA)


def drop_derived(conn: sqlite3.Connection) -> None:
    for table in DERIVED_TABLES:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.commit()
