"""Alert rules (D11, D13, D14, D35, D53, D57, D60, D65), run by the temporal engine.

Each rule has fire and no-fire tests; episode tests cover one alert per episode, escalation,
closing and reopening. Uses hand-built frames, since the scenario has only one escalation.
"""

from timeline_helpers import build, car, hazard, person

from perimeter_watch import queries, timeline

KNOWN = [{"color": "blue", "make": "Ford", "model": "F150"}]


def run(frames, readings=(), allowlist=KNOWN):
    conn = build(frames, readings)
    timeline.process(conn, allowlist=allowlist)
    return conn


def alerts(conn, rule=None):
    q = "SELECT * FROM alerts" + (" WHERE rule = ?" if rule else "") + " ORDER BY alert_id"
    return conn.execute(q, (rule,) if rule else ()).fetchall()


# -- the brief's two examples, as named tests --------------------------------------------
def test_truck_logged_correctly():
    conn = run([(10, "12:00", "garage", "clear", [car()])])
    assert "Blue Ford F150 spotted at garage, 12:00" in [r["text"] for r in queries.log_lines(conn)]


def test_alert_raised_at_midnight():
    conn = run([(1, "2026-12-19T00:01:00", "main_gate", "clear", [person()])])
    (a,) = alerts(conn, "night_person")
    assert a["severity"] == "warning" and a["opened_frame_id"] == 1


# -- night person ------------------------------------------------------------------------
def test_night_person_no_fire_in_daytime_or_before_midnight():
    conn = run([
        (1, "2026-12-18T23:57:00", "main_gate", "clear", [person("black top")]),
        (2, "2026-12-19T05:00:00", "main_gate", "clear", [person("green top")]),
    ])  # fmt: skip
    assert alerts(conn, "night_person") == []


def test_night_person_one_alert_per_episode_then_escalates_on_second_zone():
    conn = run([
        (1, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
        (2, "2026-12-19T00:05:00", "main_gate", "clear", [person()]),
        (3, "2026-12-19T00:09:00", "garage", "clear", [person()]),
    ])  # fmt: skip
    (a,) = alerts(conn, "night_person")
    assert a["opened_severity"] == "warning" and a["severity"] == "critical"
    assert a["escalated_frame_id"] == 3


# -- S1 smoke/fire -------------------------------------------------------------------------
def test_smoke_is_critical():
    conn = run([(1, "12:42", "back_perimeter", "clear", [hazard("smoke")])])
    (a,) = alerts(conn, "s1_smoke_fire")
    assert a["severity"] == "critical"


def test_grill_smoke_does_not_fire():
    conn = run([(1, "13:14", "back_perimeter", "clear",
                 [person("blue apron", activity="grilling"), hazard("smoke")])])  # fmt: skip
    assert alerts(conn, "s1_smoke_fire") == []


# -- S2 drone safety (every reading, strictly below, separate episodes) ----------------------
def test_s2_fires_strictly_below_and_escalates_and_closes():
    conn = run(
        [(1, "00:00", "garage", "clear", [])],
        readings=[
            ("00:01", "garage", 40, 20),  # == threshold: no fire
            ("00:02", "garage", 40, 19),  # warning
            ("00:03", "garage", 40, 15),  # still the same episode
            ("00:04", "garage", 40, 9),  # critical
            ("00:05", "garage", 40, 80),  # back to normal: closes
            ("00:06", "garage", 40, 18),  # new episode
        ],
    )
    a, b = alerts(conn, "s2_drone_safety")
    assert a["opened_severity"] == "warning" and a["severity"] == "critical"
    assert a["closed_ts"] is not None and b["closed_ts"] is None
    assert a["opened_telemetry_id"] is not None


def test_s2_battery_and_altitude_are_separate_episodes():
    conn = run([(1, "00:00", "garage", "clear", [])],
               readings=[("00:01", "garage", 12, 19)])  # fmt: skip
    keys = sorted(r["episode_key"] for r in alerts(conn, "s2_drone_safety"))
    assert len(keys) == 2 and all("drone" in k for k in keys)


def test_s2_no_fire_when_normal():
    conn = run([(1, "00:00", "garage", "clear", [])], readings=[("00:01", "garage", 40, 88)])
    assert alerts(conn, "s2_drone_safety") == []


# -- unknown vehicle at garage --------------------------------------------------------------
def test_unknown_vehicle_at_garage_fires_known_does_not():
    conn = run([
        (1, "12:00", "garage", "clear", [car(), car("white", "Ram", "ProMaster")]),
        (2, "12:05", "main_gate", "clear", [car("red", "Toyota", "Corolla")]),
    ])  # fmt: skip
    (a,) = alerts(conn, "unknown_vehicle_garage")
    assert a["severity"] == "warning" and a["opened_frame_id"] == 1


def test_lookalike_is_not_allowlisted():
    conn = run([(1, "12:00", "garage", "clear", [car(make=None, model=None, body="pickup")])])
    assert len(alerts(conn, "unknown_vehicle_garage")) == 1


# -- repeat entry and daily count ------------------------------------------------------------
def _f150_return(gap_frames):
    return run([
        (1, "12:00", "main_gate", "clear", [car()]),
        *gap_frames,
        (9, "12:36", "main_gate", "clear", [car()]),
    ])  # fmt: skip


def test_repeat_entry_after_confirmed_absence_is_info_for_known():
    conn = _f150_return([(2, "12:10", "main_gate", "clear", [])])
    (a,) = alerts(conn, "repeat_entry")
    assert a["severity"] == "info" and a["opened_frame_id"] == 9
    (d,) = alerts(conn, "daily_count")
    assert d["severity"] == "info" and d["opened_frame_id"] == 9


def test_no_repeat_entry_without_confirmed_absence():
    conn = _f150_return([(2, "12:10", "garage", "clear", [])])  # gate never seen empty
    assert alerts(conn, "repeat_entry") == [] and alerts(conn, "daily_count") == []


def test_moving_between_zones_is_not_an_entry():
    conn = run([
        (1, "12:00", "garage", "clear", [car()]),
        (2, "12:03", "garage", "clear", []),
        (3, "12:06", "main_gate", "clear", [car()]),
    ])  # fmt: skip
    assert alerts(conn, "repeat_entry") == [] and alerts(conn, "daily_count") == []


def test_repeat_entry_outside_window_does_not_fire():
    conn = run([
        (1, "12:00", "main_gate", "clear", [car()]),
        (2, "12:10", "main_gate", "clear", []),
        (3, "13:30", "main_gate", "clear", [car()]),
    ])  # fmt: skip
    assert alerts(conn, "repeat_entry") == []
    assert len(alerts(conn, "daily_count")) == 1  # still a second entry today


def test_unknown_vehicle_repeat_entry_is_warning():
    van = car("white", "Ram", "ProMaster")
    conn = run([
        (1, "12:00", "main_gate", "clear", [van]),
        (2, "12:10", "main_gate", "clear", []),
        (3, "12:20", "main_gate", "clear", [van]),
    ])  # fmt: skip
    assert alerts(conn, "repeat_entry")[0]["severity"] == "warning"


# -- S3 obstruction (per zone, D65) ------------------------------------------------------------
def test_obstruction_fires_on_second_pass_of_zone():
    blocker = car("red", "Toyota", "Corolla", blocking="blocking the gate")
    conn = run([
        (1, "14:00", "main_gate", "clear", [blocker]),
        (2, "14:05", "garage", "clear", []),
        (3, "14:10", "main_gate", "clear", [("vehicle", 0.9, {"blocking": "blocking"})]),
    ])  # fmt: skip
    (a,) = alerts(conn, "s3_obstruction")
    assert a["opened_frame_id"] == 3 and a["episode_key"] == "s3_obstruction:main_gate"


def test_obstruction_single_pass_no_fire():
    conn = run(
        [
            (
                1,
                "14:28",
                "back_perimeter",
                "clear",
                [car("yellow", "Ford", "Transit", blocking="b")],
            ),
            (
                2,
                "14:30",
                "back_perimeter",
                "clear",
                [car("yellow", "Ford", "Transit", blocking="b")],
            ),
        ]
    )  # fmt: skip  (consecutive frames of one zone are one pass)
    assert alerts(conn, "s3_obstruction") == []


# -- loitering ----------------------------------------------------------------------------------
def test_loitering_warning_on_pass_two_critical_on_pass_three():
    conn = run([
        (1, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
        (2, "2026-12-19T00:08:00", "garage", "clear", []),
        (3, "2026-12-19T00:15:00", "main_gate", "clear", [person("red sweatshirt")]),
        (4, "2026-12-19T00:20:00", "back_perimeter", "clear", []),
        (5, "2026-12-19T00:25:00", "main_gate", "poor", []),  # fog keeps the episode open
        (6, "2026-12-19T00:40:00", "garage", "clear", []),
        (7, "2026-12-19T00:53:00", "main_gate", "clear", [person("red hooded top")]),
    ])  # fmt: skip
    (a,) = alerts(conn, "loitering")
    assert a["opened_frame_id"] == 3 and a["opened_severity"] == "warning"
    assert a["severity"] == "critical" and a["escalated_frame_id"] == 7
    assert a["passes"] == 3


def test_loitering_needs_minimum_span():
    conn = run([
        (1, "13:28", "back_perimeter", "clear", [person("white top")]),
        (2, "13:30", "garage", "clear", []),
        (3, "13:33", "back_perimeter", "clear", [person("white top")]),  # 5 min < 10
    ])  # fmt: skip
    assert alerts(conn, "loitering") == []


def test_loitering_closes_on_confirmed_absence_and_reopens():
    conn = run([
        (1, "13:00", "main_gate", "clear", [person("green top")]),
        (2, "13:05", "garage", "clear", []),
        (3, "13:15", "main_gate", "clear", [person("green top")]),  # warning
        (4, "13:20", "main_gate", "clear", []),  # confirmed absent: closes
        (5, "13:25", "garage", "clear", []),
        (6, "13:30", "main_gate", "clear", [person("green top")]),
        (7, "13:35", "garage", "clear", []),
        (8, "13:45", "main_gate", "clear", [person("green top")]),  # new episode
    ])  # fmt: skip
    a, b = alerts(conn, "loitering")
    assert a["closed_frame_id"] == 4 and b["opened_frame_id"] == 8


# -- ambiguous identity review -------------------------------------------------------------------
def test_ambiguous_identity_raises_review():
    conn = run([
        (1, "17:00", "garage", "clear", [person("black top"), person("black top")]),
        (2, "17:07", "garage", "clear", [person("black top")]),
    ])  # fmt: skip
    (a,) = alerts(conn, "ambiguous_review")
    assert a["severity"] == "review" and a["opened_frame_id"] == 2


# -- evidence chain and wording --------------------------------------------------------------------
def test_every_alert_has_evidence_and_text():
    conn = run(
        [
            (1, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
            (2, "2026-12-19T00:08:00", "garage", "clear", []),
            (3, "2026-12-19T00:15:00", "main_gate", "clear", [person()]),
        ],
        readings=[("2026-12-19T00:02:00", "garage", 40, 19)],
    )
    for a in alerts(conn):
        ev = conn.execute("SELECT * FROM alert_evidence WHERE alert_id = ?", (a["alert_id"],))
        kinds = {r["kind"] for r in ev}
        assert "observed" in kinds, a["rule"]
        assert a["message"] and a["recommendation"], a["rule"]
    loiter = alerts(conn, "loitering")[0]
    ev = conn.execute(
        "SELECT * FROM alert_evidence WHERE alert_id = ? AND kind = 'derived'",
        (loiter["alert_id"],),
    ).fetchall()
    assert ev and ev[0]["event_id"] is not None


def test_low_confidence_observation_does_not_fire():
    conn = run([(1, "2026-12-19T00:01:00", "main_gate", "clear", [person(conf=0.2)])])
    assert alerts(conn, "night_person") == []


def test_rules_are_temporal_prefix_invariant():
    frames = [
        (1, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
        (2, "2026-12-19T00:08:00", "garage", "clear", []),
        (3, "2026-12-19T00:15:00", "main_gate", "clear", [person()]),
        (4, "2026-12-19T00:30:00", "main_gate", "clear", [person()]),
    ]
    full = run(frames)
    prefix = run(frames[:3])
    cols = "rule, episode_key, opened_frame_id, opened_severity"
    first = lambda c: [tuple(r) for r in c.execute(f"SELECT {cols} FROM alerts ORDER BY alert_id")]  # noqa: E731
    assert first(prefix) == first(full)[: len(first(prefix))]


def test_obstruction_alert_cites_every_counted_pass():
    conn = run([
        (1, "14:00", "main_gate", "clear", [("vehicle", 0.9, {"blocking": "blocking"})]),
        (2, "14:05", "garage", "clear", []),
        (3, "14:14", "main_gate", "clear", [car("red", "Toyota", "Corolla", blocking="b")]),
    ])  # fmt: skip
    (a,) = alerts(conn, "s3_obstruction")
    frames = {r[0] for r in conn.execute(
        "SELECT o.frame_id FROM alert_evidence e JOIN observations o USING (observation_id) "
        "WHERE e.alert_id = ?", (a["alert_id"],))}  # fmt: skip
    assert frames == {1, 3}


def test_evidence_chain_query_resolves_every_link():
    conn = run(
        [
            (1, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
            (2, "2026-12-19T00:08:00", "garage", "clear", []),
            (3, "2026-12-19T00:15:00", "main_gate", "clear", [person()]),
        ],
        readings=[("2026-12-19T00:02:00", "garage", 40, 19)],
    )
    for a in alerts(conn):
        chain = queries.evidence_chain(conn, a["alert_id"])
        assert chain and all(item["kind"] in ("observed", "derived", "inferred") for item in chain)
        assert all(item["frame_id"] or item["telemetry"] for item in chain)
    loiter = queries.evidence_chain(conn, alerts(conn, "loitering")[0]["alert_id"])
    obs = [i for i in loiter if i["source"] == "observation"]
    assert obs[0]["span"] == "person" and obs[0]["caption"].startswith("frame")
    assert any(i["source"] == "event" and i["presence_state"] for i in loiter)


def test_vehicle_descriptions_use_normalized_values():
    # UI: one spelling per vehicle ("F-150" and "F150" both show as "F150").
    a = {"color": {"raw": "Blue", "value": "blue"}, "make": {"raw": "FORD", "value": "ford"},
         "model": {"raw": "F-150", "value": "f150"}}  # fmt: skip
    from perimeter_watch.rules import describe

    assert describe("vehicle", a) == "Blue Ford F150"
    b = {"color": {"value": "white"}, "make": {"value": "ram"}, "model": {"value": "promaster"}}
    assert describe("vehicle", b) == "White Ram Promaster"
