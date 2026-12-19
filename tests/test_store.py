"""Schema: layered tables (D4 as amended by D62), source tables append-only, evidence links."""

import sqlite3

import pytest

from perimeter_watch import store

EXPECTED = {
    "telemetry", "frames", "observations", "entities", "events",
    "event_observations", "alerts", "alert_evidence", "frame_extractions",
}  # fmt: skip


@pytest.fixture
def conn():
    c = store.connect(":memory:")
    store.init_schema(c)
    c.execute("INSERT INTO telemetry (ts, location) VALUES ('2026-12-18T11:00:00', 'garage')")
    c.execute("INSERT INTO frames (frame_id, ts, caption, telemetry_id) VALUES (1, 't', 'c', 1)")
    return c


def _fks(conn, table) -> set[tuple[str, str]]:
    return {(r[3], r[2]) for r in conn.execute(f"PRAGMA foreign_key_list({table})")}


def test_all_tables_exist(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert EXPECTED <= names


def test_evidence_chain_links(conn):
    # alert -> event -> observations -> frames -> telemetry (D2a, D62)
    assert ("event_id", "events") in _fks(conn, "alerts")
    assert {("event_id", "events"), ("observation_id", "observations")} <= _fks(
        conn, "event_observations"
    )
    assert ("frame_id", "frames") in _fks(conn, "observations")
    assert ("telemetry_id", "telemetry") in _fks(conn, "frames")
    assert {
        ("alert_id", "alerts"),
        ("observation_id", "observations"),
        ("telemetry_id", "telemetry"),
        ("event_id", "events"),
    } <= _fks(conn, "alert_evidence")


@pytest.mark.parametrize("table", ["frames", "telemetry"])
def test_source_tables_are_append_only(conn, table):
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"UPDATE {table} SET ts = 'x'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute(f"DELETE FROM {table}")


def test_foreign_keys_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO observations (frame_id, object_type, span, confidence) "
            "VALUES (999, 'person', 'a person', 0.9)"
        )


def _alert(conn) -> int:
    conn.execute(
        "INSERT INTO alerts (rule, episode_key, severity, opened_severity, opened_ts, last_ts, "
        "message, recommendation) VALUES ('s2_drone_safety', 'k', 'warning', 'warning', 't', "
        "'t', 'm', 'r')"
    )
    return conn.execute("SELECT max(alert_id) FROM alerts").fetchone()[0]


def test_alert_evidence_points_at_exactly_one_target(conn):
    a = _alert(conn)
    conn.execute(
        "INSERT INTO alert_evidence (alert_id, telemetry_id, kind) VALUES (?, 1, 'observed')", (a,)
    )
    with pytest.raises(sqlite3.IntegrityError):  # none set
        conn.execute("INSERT INTO alert_evidence (alert_id, kind) VALUES (?, 'derived')", (a,))
    conn.execute(
        "INSERT INTO observations (frame_id, object_type, span, confidence) "
        "VALUES (1, 'person', 'a person', 0.9)"
    )
    with pytest.raises(sqlite3.IntegrityError):  # two set
        conn.execute(
            "INSERT INTO alert_evidence (alert_id, telemetry_id, observation_id, kind) "
            "VALUES (?, 1, 1, 'observed')",
            (a,),
        )


def test_alert_evidence_kind_is_checked(conn):
    a = _alert(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO alert_evidence (alert_id, telemetry_id, kind) VALUES (?, 1, 'guessed')",
            (a,),
        )


def test_severity_scale_is_checked(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO alerts (rule, episode_key, severity, opened_severity, opened_ts, "
            "last_ts, message, recommendation) VALUES ('r', 'k', 'urgent', 'info', 't', 't', "
            "'m', 'r')"
        )


def test_presence_state_is_checked(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO events (event_type, presence_state) VALUES ('seen', 'gone')")


def test_drop_derived_keeps_sources(conn):
    store.drop_derived(conn)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert names == {"telemetry", "frames"}
    assert conn.execute("SELECT count(*) FROM frames").fetchone()[0] == 1


def test_readonly_connection_rejects_writes(tmp_path):
    path = tmp_path / "db.sqlite"
    c = store.connect(path)
    store.init_schema(c)
    c.close()
    ro = store.connect_readonly(path)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.execute("INSERT INTO telemetry (ts, location) VALUES ('t', 'garage')")
