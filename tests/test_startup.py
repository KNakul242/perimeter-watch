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


def test_build_id_changes_when_code_or_data_changes(tmp_path, monkeypatch):
    # Streamlit keeps cache_resource across redeploys in the same process, keyed on the
    # decorated function's source. Keying on a build id forces a rebuild when anything changes.
    src = tmp_path / "pkg"
    src.mkdir()
    (src / "a.py").write_text("x = 1\n")
    data = tmp_path / "data.jsonl"
    data.write_text("{}\n")
    first = startup.build_id([src, data])
    assert first == startup.build_id([src, data])
    (src / "a.py").write_text("x = 2\n")
    second = startup.build_id([src, data])
    assert second != first
    data.write_text("{}\n{}\n")
    assert startup.build_id([src, data]) != second


def test_build_id_default_covers_package_and_inputs():
    covered = [str(p) for p in startup.BUILD_INPUTS]
    assert any(p.endswith("perimeter_watch") for p in covered)
    assert any("extraction_cache" in p for p in covered)
    assert any(p.endswith("input") for p in covered)


def test_concurrent_startups_neither_crash_nor_duplicate(tmp_path, monkeypatch):
    # Streamlit Cloud can run several first page loads at once after a redeploy (I-015).
    import threading

    monkeypatch.setattr(startup.paths, "DB_PATH", tmp_path / "perimeter.db")
    errors = []

    def go():
        try:
            startup.run()
        except Exception as e:  # noqa: BLE001 - the test records any failure
            errors.append(repr(e))

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    conn = store.connect_readonly(tmp_path / "perimeter.db")
    ids = [r[0] for r in conn.execute("SELECT alert_id FROM alerts")]
    assert ids and len(ids) == len(set(ids))
    assert not list(tmp_path.glob("*.building*"))  # no temp files left behind
