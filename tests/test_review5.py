"""Review round 5: replay diff formatting, presence never implied between passes, no silent
drops, readable evidence wording."""

import pytest
from timeline_helpers import build, person

from perimeter_watch import agent, queries, replay, startup, store, timeline, tools

LOITER_CHANGE = {
    "rule": "loitering",
    "before": {"severity": "critical", "opened_severity": "warning",
               "opened_ts": "2026-12-19T00:15:00", "escalated_ts": "2026-12-19T00:53:00",
               "closed_ts": None, "message": "x"},
    "after": {"severity": "critical", "opened_severity": "critical",
              "opened_ts": "2026-12-19T00:53:00", "escalated_ts": None,
              "closed_ts": None, "message": "y"},
}  # fmt: skip


def test_replay_change_is_formatted_by_field_type():
    text = replay.describe_change(LOITER_CHANGE)
    assert text.startswith("Loitering: ")
    assert "opened at 12-19 00:15 → 12-19 00:53" in text
    assert "opened severity warning → critical" in text
    assert "escalated at 12-19 00:53 → —" in text
    assert "ng" not in text.split(": ", 1)[1].split()  # no sliced words


@pytest.fixture
def passes():
    c = build([
        (119, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
        (121, "2026-12-19T00:08:00", "garage", "clear", []),
        (123, "2026-12-19T00:15:00", "main_gate", "clear", [person()]),
    ])  # fmt: skip
    timeline.process(c, allowlist=[])
    return c


def test_presence_is_described_as_sightings_never_a_span(passes):
    (e,) = tools.entity_history(passes, "red hoodie")["entities"]
    (p,) = e["presences"]
    assert p["seen_at_frames"] == [119, 123]
    assert p["between_sightings"] == "not observed between passes (unconfirmed)"
    assert not {"first_seen_frame", "last_seen_frame", "state"} & set(p)


def test_prompt_says_two_sightings_prove_nothing_in_between():
    assert "Two sightings never prove someone stayed in between." in agent.SYSTEM_PROMPT


@pytest.mark.parametrize("phrase", [
    "No, they did not leave.", "They didn't leave the gate.", "They never left.",
    "They stayed there.", "It was still there at 00:53.", "They remained at the gate.",
    "They were at the gate the whole time.", "They were present continuously.",
])  # fmt: skip
def test_continuous_presence_claims_are_flagged(phrase):
    assert agent.answer_violations(phrase)


def test_dropped_sentences_are_announced_and_other_parts_kept():
    text = ("Seen at 00:01 [frame 119] and 00:15 [frame 123]. They never left. "
            "The night alert fired at 00:01.")  # fmt: skip
    out = agent._drop_absence_sentences(text)
    assert "[frame 119]" in out and "night alert fired" in out and "never left" not in out
    assert out.endswith(agent.DROP_NOTE)


def test_evidence_wording_is_readable():
    conn = store.connect_readonly(startup.run().db_path)
    amb = conn.execute("SELECT alert_id FROM alerts WHERE rule = 'ambiguous_review'").fetchone()[0]
    notes = [i["note"] for i in queries.evidence_chain(conn, amb) if i.get("note")]
    assert notes and all("entity" not in n for n in notes)
    assert any(n.startswith("earlier sighting (frame 56, person A)") for n in notes)
    msg = conn.execute("SELECT message FROM alerts WHERE rule = 'repeat_entry'").fetchone()[0]
    assert "confirmed gone" not in msg and "last seen" in msg


def test_daily_count_cites_the_same_entries_as_repeat_entry():
    conn = store.connect_readonly(startup.run().db_path)

    def events(rule):
        a = conn.execute("SELECT alert_id FROM alerts WHERE rule = ?", (rule,)).fetchone()[0]
        return {i["frame_id"] for i in queries.evidence_chain(conn, a) if i["source"] == "event"}

    assert events("repeat_entry") <= events("daily_count")
