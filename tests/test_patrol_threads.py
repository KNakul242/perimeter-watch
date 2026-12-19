"""Streamlit can serve each rerun of one session on a different thread (I-020). The patrol
session's connection must survive being created on one thread and used on another."""

import threading

from perimeter_watch import patrol


def test_session_created_in_one_thread_works_from_another():
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("s", patrol.PatrolSession()))
    t.start()
    t.join()
    s = box["s"]
    s.step()  # main thread: would raise sqlite3.ProgrammingError before the fix
    s.jump_to(patrol.PRESETS["23:55 · midnight: night person, loitering, fog, escalation"])
    while not s.done and s.last_ts < "2026-12-19T00:53:00":
        s.step()
    loiter = [c for c in s.cards() if c["rule"] == "loitering"]
    assert loiter and loiter[0]["severity"] == "critical"
    assert loiter[0]["escalated_ts"].startswith("2026-12-19T00:53")
    s.reset()  # main thread again
    assert s.frames_seen == 0 and s.step()


def test_other_connections_stay_strict():
    import sqlite3

    import pytest

    from perimeter_watch import store

    conn = store.connect(":memory:")
    box = {}

    def use():
        try:
            conn.execute("SELECT 1")
        except sqlite3.ProgrammingError as e:
            box["err"] = e

    t = threading.Thread(target=use)
    t.start()
    t.join()
    if "err" not in box:
        pytest.fail("store.connect must keep sqlite's same-thread check by default")
