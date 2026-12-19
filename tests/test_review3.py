"""Review round 3: absence wording (D19), alert names, deterministic banner, reading collapse."""

import pytest
from timeline_helpers import build, car

from evals import query_eval
from perimeter_watch import agent, patrol, queries, rules, timeline, tools


@pytest.fixture
def van():
    # seen at the garage, then the garage in clear view without it (confirmed absent)
    c = build([
        (15, "12:24", "garage", "clear", [car("white", "Ram", "ProMaster", body="van")]),
        (16, "12:30", "main_gate", "clear", []),
        (19, "12:52", "garage", "clear", []),
    ])  # fmt: skip
    timeline.process(c, allowlist=[])
    return c


def test_prompt_forbids_absence_claims_and_rule_ids():
    p = agent.SYSTEM_PROMPT
    assert "Zones are only in view on patrol passes" in p
    assert "Never state a duration, a departure" in p
    assert "Use readable alert and zone names, never ids" in p


def test_entity_history_exposes_confirmed_absence(van):
    (e,) = tools.entity_history(van, "van")["entities"]
    (p,) = e["presences"]
    assert p["zone"] == "garage" and p["seen_at_frames"] == [15]
    assert p["confirmed_absent_at_frame"] == 19


def test_tool_results_use_alert_names_not_rule_ids(van):
    out = tools.list_alerts(van)
    assert out["alerts"] and all("rule" not in a for a in out["alerts"])
    assert out["alerts"][0]["alert"] == "Unknown vehicle at garage"
    frame = tools.frames_between(van, "12:24", "12:30")["frames"][0]
    assert frame["alerts"] == ["Unknown vehicle at garage (warning)"]


@pytest.mark.parametrize("answer,ok", [
    ("It was last seen at 12:24 [frame 15]; not seen again in the patrol footage.", True),
    ("It was there for about 28 minutes and did not come back.", False),
    ("The van never returned.", False),
    ("This raised unknown_vehicle_garage.", False),
])  # fmt: skip
def test_trap_check(answer, ok):
    assert (query_eval.trap_violations(answer) == []) is ok


def test_banner_is_one_clause_per_alert_and_cites_only_alert_frames():
    from perimeter_watch import startup, store

    conn = store.connect_readonly(startup.run().db_path)
    alerts = conn.execute("SELECT * FROM alerts").fetchall()
    text, clauses = queries.alert_summary(conn)
    assert len(clauses) == len(alerts) == 9
    cited = set(agent.CITE.findall(text))
    allowed = {str(a[k]) for a in alerts for k in ("opened_frame_id", "escalated_frame_id") if a[k]}
    assert cited and cited <= allowed  # no frame the rules didn't tie to an alert
    assert "23" not in cited  # the grill frame is not part of the smoke alert
    assert "altitude" in text.lower()  # the low-altitude warning is not dropped


def test_repeated_readings_collapse_to_one_line():
    s = patrol.PatrolSession()
    s.jump_to("00:36")
    events = s.step()  # 00:36 -> frame 128 at 00:40: several battery readings in between
    lines = patrol.reading_lines(events)
    assert len(lines) == 1
    assert "readings" in lines[0] and "alert still open" in lines[0] and "→" in lines[0]


def test_alert_names_live_in_one_place():
    assert set(rules.ALERT_NAMES) >= {"s3_obstruction", "loitering", "unknown_vehicle_garage"}


def test_answer_cleanup_uses_readable_zone_names():
    assert agent._names_for_ids("seen at main_gate and back_perimeter") == (
        "seen at main gate and back perimeter"
    )
