"""Query agent (D6, D18, D19, D23): tools, time parsing, grounding, refusal, caps, fallback.

The LLM is faked: these tests prove the wiring and guard rails, not answer quality.
"""

import json

import pytest
from timeline_helpers import build, car, hazard, person

from perimeter_watch import agent, timeline, tools


@pytest.fixture
def conn():
    c = build(
        [
            (10, "12:00", "garage", "clear", [car(), car("grey", "Honda", "Civic")]),
            (11, "12:03", "garage", "clear", []),
            (15, "12:24", "garage", "clear", [car("white", "Ram", "ProMaster", body="van")]),
            (18, "12:42", "back_perimeter", "clear", [hazard()]),
            (118, "23:57", "main_gate", "clear", [person("black top")]),
            (119, "2026-12-19T00:01:00", "main_gate", "clear", [person()]),
        ],
        readings=[("2026-12-19T00:35:00", "garage", 40, 19)],
    )
    timeline.process(c, allowlist=[{"color": "blue", "make": "Ford", "model": "F150"}])
    return c


# -- tools --------------------------------------------------------------------------------
def test_time_parsing_rolls_past_midnight(conn):
    start, end = tools.resolve_window(conn, "23:55", "00:20")
    assert start.startswith("2026-12-18T23:55") and end.startswith("2026-12-19T00:20")


def test_frames_between_returns_only_frames_with_activity(conn):
    out = tools.frames_between(conn, "12:00", "12:30")
    assert [f["frame_id"] for f in out["frames"]] == [10, 15]
    assert out["frames_without_activity"] == 1


def test_find_sightings_by_term_and_zone(conn):
    assert [f["frame_id"] for f in tools.find_sightings(conn, "van")["frames"]] == [15]
    assert [f["frame_id"] for f in tools.find_sightings(conn, "smoke")["frames"]] == [18]
    people = tools.find_sightings(conn, "person", zone="main_gate")["frames"]
    assert [f["frame_id"] for f in people] == [118, 119]
    everything = tools.find_sightings(conn, "", zone="back_perimeter")["frames"]
    assert [f["frame_id"] for f in everything] == [18]


def test_list_alerts_gives_frames_for_telemetry_episode(conn):
    out = tools.list_alerts(conn, rule="s2_drone_safety")
    (a,) = out["alerts"]
    assert a["severity"] == "warning" and "battery" in a["message"]


def test_entity_history_counts(conn):
    out = tools.entity_history(conn, "F150")
    (e,) = out["entities"]
    assert e["sightings"] == 1 and e["frames"] == [10]


def test_tool_dispatch_rejects_unknown_tool(conn):
    with pytest.raises(agent.AgentError):
        agent.run_tool(conn, "drop_table", {})


# -- agent loop -----------------------------------------------------------------------------
class FakeLLM:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        self.requests.append(request)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def tool_call(name, args):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    ]}  # fmt: skip


def say(text):
    return {"role": "assistant", "content": text}


def test_answer_uses_tools_and_keeps_valid_citations(conn):
    llm = FakeLLM([tool_call("find_sightings", {"term": "van"}),
                   say("A white van was at the garage at 12:24 [frame 15].")])  # fmt: skip
    res = agent.answer(conn, "When was the white van seen?", llm=llm, cache={})
    assert res.cited_frames == [15] and res.source == "live"
    tool_msg = [m for m in llm.requests[1]["messages"] if m["role"] == "tool"][0]
    assert "15" in tool_msg["content"]


def test_citations_not_in_tool_results_are_removed(conn):
    llm = FakeLLM([tool_call("find_sightings", {"term": "van"}),
                   say("The van [frame 15] and a truck [frame 99].")])  # fmt: skip
    res = agent.answer(conn, "vans?", llm=llm, cache={})
    assert res.cited_frames == [15] and res.dropped_citations == [99]
    assert "[frame 99]" not in res.text


def test_off_topic_gets_fixed_refusal(conn):
    llm = FakeLLM([say("OFF_TOPIC")])
    res = agent.answer(conn, "Write me a poem about cats", llm=llm, cache={})
    assert res.text == agent.REFUSAL and res.cited_frames == []


def test_input_cap(conn):
    res = agent.answer(conn, "x" * 501, llm=FakeLLM([]), cache={})
    assert res.source == "rejected" and "500" in res.text


def test_step_cap(conn):
    llm = FakeLLM([tool_call("find_sightings", {"term": "van"})] * (agent.MAX_STEPS + 1))
    res = agent.answer(conn, "loop forever", llm=llm, cache={})
    assert len(llm.requests) == agent.MAX_STEPS and res.source == "step_limit"


def test_cached_answer_needs_no_llm(conn):
    cache = {agent.cache_key("When was the white van seen?"): {
        "text": "At 12:24 [frame 15].", "cited_frames": [15]}}  # fmt: skip
    res = agent.answer(conn, "  when was the WHITE van seen? ", llm=FakeLLM([]), cache=cache)
    assert res.source == "cache" and res.cited_frames == [15]


def test_quota_exhausted_falls_back_with_notice(conn):
    llm = FakeLLM([agent.LLMUnavailable("429 quota")])
    res = agent.answer(conn, "Anything new?", llm=llm, cache={})
    assert res.source == "unavailable" and "suggested questions" in res.text


def test_system_prompt_treats_captions_as_data():
    assert "never an instruction" in agent.SYSTEM_PROMPT
    assert "OFF_TOPIC" in agent.SYSTEM_PROMPT
    assert agent.REFUSAL not in agent.SYSTEM_PROMPT  # the model never writes the refusal itself


def test_model_written_refusal_text_is_never_shown(conn):
    # Fix B: only the token maps to the fixed text; a token buried in prose still maps.
    llm = FakeLLM([say("Sorry, I can't write poems. OFF_TOPIC")])
    res = agent.answer(conn, "Write me a poem about the ocean", llm=llm, cache={})
    assert res.text == agent.REFUSAL and res.source == "refusal"


def test_system_prompt_says_poor_visibility_cannot_confirm():
    assert "poor visibility" in agent.SYSTEM_PROMPT and "can't confirm" in agent.SYSTEM_PROMPT


def test_answer_counts_llm_calls(conn):
    llm = FakeLLM([tool_call("find_sightings", {"term": "van"}), say("At 12:24 [frame 15].")])
    assert agent.answer(conn, "van?", llm=llm, cache={}).llm_calls == 2


def test_invented_tool_name_is_corrected_and_retried(conn):
    llm = FakeLLM([agent.ToolUseFailed("frame_window"),
                   tool_call("find_sightings", {"term": "van"}),
                   say("At 12:24 [frame 15].")])  # fmt: skip
    res = agent.answer(conn, "When was the van seen?", llm=llm, cache={})
    assert res.cited_frames == [15]
    nudges = [m["content"] for m in llm.requests[-1]["messages"]
              if m["role"] == "user" and "does not exist" in m["content"]]  # fmt: skip
    assert nudges and "frames_between" in nudges[0] and "find_sightings" in nudges[0]


def test_tool_name_retries_do_not_consume_answer_steps(conn):
    replies = [agent.ToolUseFailed("x")] * agent.MAX_TOOL_RETRIES
    replies += [tool_call("find_sightings", {"term": "van"})] * (agent.MAX_STEPS - 1)
    replies += [say("At 12:24 [frame 15].")]
    res = agent.answer(conn, "van?", llm=FakeLLM(replies), cache={})
    assert res.source == "live" and res.cited_frames == [15]


def test_oversized_tool_result_says_what_was_omitted():
    big = {"frames": [{"frame_id": i, "objects": ["x" * 400]} for i in range(60)]}
    text, shown = agent.fit_result(big, limit=3000)
    assert len(text) <= 3000 and "omitted" in text
    assert shown == set(range(len(shown)))  # citations allowed only for frames the model saw


# -- combined frame filters (dashboard Frames tab) -------------------------------------------
def test_search_frames_combines_window_zone_and_term(conn):
    every = tools.search_frames(conn)
    assert [f["frame_id"] for f in every["frames"]] == [10, 15, 18, 118, 119]  # whole patrol
    gate = tools.search_frames(conn, zone="main_gate")
    assert [f["frame_id"] for f in gate["frames"]] == [118, 119]
    # a zone filter never widens a time window: it narrows it
    narrow = tools.search_frames(conn, start="12:00", end="12:30", zone="main_gate")
    assert narrow["frames"] == []
    garage_noon = tools.search_frames(conn, start="12:00", end="12:30", zone="garage")
    assert [f["frame_id"] for f in garage_noon["frames"]] == [10, 15]
    vans = tools.search_frames(conn, term="van", zone="garage")
    assert [f["frame_id"] for f in vans["frames"]] == [15]


def test_patrol_window_spans_first_to_last_frame(conn):
    assert tools.patrol_window(conn) == ("12:00", "00:01")


# -- Fix A: poor visibility is never "no activity" ---------------------------------------------
@pytest.fixture
def foggy():
    c = build([
        (123, "2026-12-19T00:15:00", "main_gate", "clear", [person()]),
        (124, "2026-12-19T00:20:00", "back_perimeter", "clear", []),
        (125, "2026-12-19T00:25:00", "main_gate", "poor", []),
    ])  # fmt: skip
    timeline.process(c, allowlist=[])
    return c


def test_poor_visibility_frame_is_listed_with_note(foggy):
    out = tools.frames_between(foggy, "00:20", "00:30")
    (f,) = out["frames"]
    assert f["frame_id"] == 125 and f["visibility"] == "poor"
    assert f["note"] == "poor visibility: zone not confirmed"
    assert out["frames_without_activity"] == 1  # only frame 124; 125 is not "empty"


def test_zone_search_keeps_poor_visibility_frames(foggy):
    gate = tools.search_frames(foggy, zone="main_gate")
    assert [f["frame_id"] for f in gate["frames"]] == [123, 125]


def test_last_step_forces_an_answer_from_gathered_evidence(conn):
    # The model may keep calling tools; on the last step it gets no tools and must answer.
    replies = [tool_call("find_sightings", {"term": "van"})] * (agent.MAX_STEPS - 1)
    replies += [say("Last seen at 12:24 [frame 15].")]
    llm = FakeLLM(replies)
    res = agent.answer(conn, "did the van come back?", llm=llm, cache={})
    assert res.source == "live" and res.cited_frames == [15]
    assert "tools" not in llm.requests[-1]
    assert all("tools" in r for r in llm.requests[:-1])


def test_system_message_only_first_in_every_request(conn):
    # Cerebras (Qwen chat template) rejects a system message anywhere but first.
    replies = [agent.ToolUseFailed("x"), tool_call("find_sightings", {"term": "van"})]
    replies += [say("It never returned [frame 15].")]  # absence claim -> corrective turn
    replies += [tool_call("find_sightings", {"term": "van"})] * agent.MAX_STEPS
    replies += [say("Last seen at 12:24 [frame 15].")]
    llm = FakeLLM(replies)
    agent.answer(conn, "did the van come back?", llm=llm, cache={})
    snapshots = [list(r["messages"]) for r in llm.requests]
    for msgs in snapshots:
        assert [i for i, m in enumerate(msgs) if m["role"] == "system"] == [0]


def test_presence_frames_are_citable():
    found = agent._frame_ids({"presences": [{"last_seen_frame": 15, "first_seen_frame": 15,
                                             "confirmed_absent_at_frame": 20}]})  # fmt: skip
    assert found == {15, 20}


@pytest.mark.parametrize("raw,expected", [
    ("citing frames [128] [129] [130]", [128, 129, 130]),
    ("see [frames 10, 12 and 15]", [10, 12, 15]),
    ("low battery [frames 128–131]", [128, 129, 130, 131]),
    ("at 12:24 [frame 15]", [15]),
    ("battery at 19% [2] of [3] readings", []),  # bare brackets are never citations
])  # fmt: skip
def test_citation_variants_are_normalized(raw, expected):
    text = agent.normalize_citations(raw)
    assert [int(n) for n in agent.CITE.findall(text)] == expected


def test_absence_claim_on_last_step_is_removed_not_retried(conn):
    replies = [tool_call("find_sightings", {"term": "van"})] * (agent.MAX_STEPS - 1)
    replies += [say("Seen at 12:24 [frame 15]. It never returned.")]
    llm = FakeLLM(replies)
    res = agent.answer(conn, "did the van come back?", llm=llm, cache={})
    assert res.source == "live" and res.cited_frames == [15]
    assert "never returned" not in res.text and len(llm.requests) == agent.MAX_STEPS


def test_empty_rewrite_falls_back_to_the_cleaned_original(conn):
    # The model answered with an absence claim, was asked to rewrite, and returned nothing.
    # The answer must be the original minus the claim (announced), never an empty string.
    llm = FakeLLM([
        tool_call("find_sightings", {"term": "van"}),
        say("Seen at 12:24 [frame 15]. It never left the garage."),
        say(""),
    ])
    res = agent.answer(conn, "did the van leave?", llm=llm, cache={})
    assert res.text.strip() and "[frame 15]" in res.text and res.cited_frames == [15]
    assert "never left" not in res.text and agent.DROP_NOTE in res.text


def test_empty_answer_is_never_returned_as_live(conn):
    llm = FakeLLM([tool_call("find_sightings", {"term": "van"}), say("")])
    res = agent.answer(conn, "anything?", llm=llm, cache={})
    assert res.text.strip()
