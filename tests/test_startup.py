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
