"""Review round 4: controlled (cooking) smoke upstream of identity; synonym-aware object search;
evidence chains that cite what their messages refer to."""

import pytest
from timeline_helpers import build, hazard, person

from perimeter_watch import queries, startup, store, timeline, tools


@pytest.fixture(scope="module")
def real():
    return store.connect_readonly(startup.run().db_path)


# -- 1. cooking smoke is controlled: no identity, no S1, never merges with a fire ----------
def test_grill_smoke_does_not_join_the_fire_entity(real):
    rows = {r["frame_id"]: r for r in real.execute(
        "SELECT * FROM observations WHERE object_type = 'hazard'")}  # fmt: skip
    assert rows[23]["controlled"] == 1 and rows[23]["entity_id"] is None
    assert rows[18]["controlled"] == 0 and rows[18]["entity_id"] is not None


def test_fire_alert_closes_at_1314(real):
    (a,) = real.execute("SELECT * FROM alerts WHERE rule = 's1_smoke_fire'").fetchall()
    assert a["closed_ts"].startswith("2026-12-18T13:14") and a["closed_frame_id"] == 23


def test_controlled_hazard_unit():
    conn = build([
        (1, "12:42", "back_perimeter", "clear", [hazard("smoke")]),
        (2, "13:14", "back_perimeter", "clear",
         [person("blue apron", activity="grilling"), hazard("smoke")]),
    ])  # fmt: skip
    timeline.process(conn, allowlist=[])
    obs = conn.execute("SELECT frame_id, entity_id, controlled FROM observations "
                       "WHERE object_type = 'hazard' ORDER BY frame_id").fetchall()  # fmt: skip
    assert [tuple(r) for r in obs][1][1:] == (None, 1)
    (a,) = conn.execute("SELECT closed_frame_id FROM alerts").fetchall()
    assert a[0] == 2  # frame 2 confirms the fire gone; the grill is not the fire


def test_tools_name_controlled_smoke(real):
    f = next(f for f in tools.frames_between(real, "13:10", "13:20")["frames"]
             if f["frame_id"] == 23)  # fmt: skip
    assert "Cooking smoke (controlled)" in [o["description"] for o in f["objects"]]
    hazards = tools.find_sightings(real, "hazard")["frames"]
    assert [x["frame_id"] for x in hazards] == [18]


# -- 3. object search normalizes the term ---------------------------------------------------
def test_red_hoodie_finds_every_loitering_frame(real):
    found = [f["frame_id"] for f in tools.find_sightings(real, "red hoodie")["frames"]]
    assert found == [119, 123, 130]


def test_f150_spellings_are_equal(real):
    a = [f["frame_id"] for f in tools.find_sightings(real, "F-150")["frames"]]
    b = [f["frame_id"] for f in tools.find_sightings(real, "F150")["frames"]]
    assert a == b == [10, 12, 17]


def test_white_van_still_specific(real):
    assert [f["frame_id"] for f in tools.find_sightings(real, "white van")["frames"]] == [15]


# -- 5. evidence chains cite what the message refers to ------------------------------------
def _chain(real, rule):
    a = real.execute("SELECT alert_id FROM alerts WHERE rule = ?", (rule,)).fetchone()[0]
    return queries.evidence_chain(real, a)


def test_repeat_entry_cites_prior_sighting_and_confirmed_absence(real):
    chain = _chain(real, "repeat_entry")
    events = [i for i in chain if i["source"] == "event"]
    assert any(e["absent_frame_id"] == 13 and e["frame_id"] == 12 for e in events)


def test_loitering_cites_every_pass(real):
    frames = {i["frame_id"] for i in _chain(real, "loitering") if i["source"] == "observation"}
    assert {119, 123, 130} <= frames


def test_ambiguous_review_cites_candidates(real):
    frames = {i["frame_id"] for i in _chain(real, "ambiguous_review")
              if i["source"] == "observation"}  # fmt: skip
    assert {56, 58} <= frames


def test_unknown_vehicle_has_derived_allowlist_item(real):
    notes = [
        i.get("note") for i in _chain(real, "unknown_vehicle_garage") if i["kind"] == "derived"
    ]
    assert any(n and "not on the allowlist" in n for n in notes)


def test_daily_count_cites_each_counted_entry(real):
    events = [i for i in _chain(real, "daily_count") if i["source"] == "event"]
    assert {e["frame_id"] for e in events} >= {10, 17}
