"""Startup rebuilds the database from input/ + cache, once, with no LLM call (D58, D59)."""

from perimeter_watch import startup, store


def test_startup_builds_database(tmp_path, monkeypatch):
    monkeypatch.setattr(startup.paths, "DB_PATH", tmp_path / "perimeter.db")
    rt = startup.run()
    conn = store.connect_readonly(rt.db_path)
    assert conn.execute("SELECT count(*) FROM frames").fetchone()[0] == 131


def test_startup_replaces_previous_database(tmp_path, monkeypatch):
    monkeypatch.setattr(startup.paths, "DB_PATH", tmp_path / "perimeter.db")
    startup.run()
    rt = startup.run()  # a second process start must not hit append-only conflicts
    conn = store.connect_readonly(rt.db_path)
    assert conn.execute("SELECT count(*) FROM frames").fetchone()[0] == 131


def test_rebuild_reproduces_the_same_alerts(tmp_path, monkeypatch):
    # D4/D21: replaying from frames + cache gives identical alerts.
    monkeypatch.setattr(startup.paths, "DB_PATH", tmp_path / "perimeter.db")
    cols = "rule, episode_key, severity, opened_ts, escalated_ts, closed_ts, message"

    def snapshot():
        conn = store.connect_readonly(startup.run().db_path)
        return [tuple(r) for r in conn.execute(f"SELECT {cols} FROM alerts ORDER BY alert_id")]

    first = snapshot()
    assert first and snapshot() == first
