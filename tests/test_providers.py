"""Provider chain for the query agent: Cerebras -> Groq -> saved answer (D70)."""

import pytest
from timeline_helpers import build, car

from perimeter_watch import agent, timeline


@pytest.fixture
def conn():
    c = build([(15, "12:24", "garage", "clear", [car("white", "Ram", "ProMaster", body="van")])])
    timeline.process(c, allowlist=[])
    return c


class Provider:
    def __init__(self, name, replies):
        self.name, self.replies, self.calls = name, list(replies), 0

    def __call__(self, request):
        self.calls += 1
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def say(text):
    return {"role": "assistant", "content": text}


def test_chain_tries_cerebras_first_then_groq_on_429(conn):
    cerebras = Provider("cerebras", [agent.LLMUnavailable("HTTP 429")])
    groq = Provider("groq", [say("At 12:24 the van was at the garage [frame 15].")])
    chain = agent.ProviderChain([("cerebras", cerebras), ("groq", groq)])
    res = agent.answer(conn, "When was the van seen?", llm=chain, cache={})
    assert cerebras.calls == 1 and groq.calls == 1
    assert res.provider == "groq" and res.source == "live"


def test_chain_uses_cerebras_when_it_answers(conn):
    cerebras = Provider("cerebras", [say("At 12:24 [frame 15].")])
    groq = Provider("groq", [])
    chain = agent.ProviderChain([("cerebras", cerebras), ("groq", groq)])
    res = agent.answer(conn, "van?", llm=chain, cache={})
    assert res.provider == "cerebras" and groq.calls == 0


def test_all_providers_down_shows_saved_answer_with_note(conn):
    down = [("cerebras", Provider("c", [agent.LLMUnavailable("429")])),
            ("groq", Provider("g", [agent.LLMUnavailable("429")]))]  # fmt: skip
    cache = {agent.cache_key("Explain the van alert"): {"text": "Saved [frame 15].",
                                                       "cited_frames": [15]}}  # fmt: skip
    # a question with a saved answer normally never goes live; force the live path to test
    # what happens when it does and every provider fails
    res = agent.answer(conn, "Explain the van alert", llm=agent.ProviderChain(down), cache={},
                       saved=cache)  # fmt: skip
    assert res.source == "saved_fallback" and res.cited_frames == [15]
    assert res.text.startswith(agent.PAUSED_NOTE)


def test_all_providers_down_without_saved_answer_says_paused(conn):
    down = [("cerebras", Provider("c", [agent.LLMUnavailable("x")])),
            ("groq", Provider("g", [agent.LLMUnavailable("x")]))]  # fmt: skip
    res = agent.answer(conn, "anything new?", llm=agent.ProviderChain(down), cache={}, saved={})
    assert res.source == "unavailable" and agent.PAUSED_NOTE in res.text


def test_provider_call_counts_are_reported(conn):
    cerebras = Provider("cerebras", [agent.LLMUnavailable("429")])
    groq = Provider("groq", [say("[frame 15]")])
    chain = agent.ProviderChain([("cerebras", cerebras), ("groq", groq)])
    res = agent.answer(conn, "van?", llm=chain, cache={})
    assert res.provider_calls == {"cerebras": 1, "groq": 1}


def test_keys_come_only_from_env_or_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("CEREBRAS_API_KEY=from-file\n")  # files are never read
    assert agent.get_key("CEREBRAS_API_KEY") is None
    monkeypatch.setenv("CEREBRAS_API_KEY", "from-env")
    assert agent.get_key("CEREBRAS_API_KEY") == "from-env"
    assert agent.get_key("CEREBRAS_API_KEY", secrets={"CEREBRAS_API_KEY": "from-secrets"}) \
        == "from-secrets"  # fmt: skip


def test_default_chain_order_and_models():
    names = [n for n, _ in agent.default_chain(keys={"CEREBRAS_API_KEY": "a",
                                                     "GROQ_API_KEY": "b"}).providers]  # fmt: skip
    assert names == ["cerebras", "groq"]
    assert agent.PROVIDERS["cerebras"]["model"] == "qwen-3.8-27b"
    assert agent.PROVIDERS["cerebras"]["url"] == "https://api.cerebras.ai/v1/chat/completions"


def test_cerebras_left_out_when_its_daily_budget_is_spent():
    chain = agent.default_chain(keys={"CEREBRAS_API_KEY": "a", "GROQ_API_KEY": "b"},
                                cerebras_allowed=False)  # fmt: skip
    assert [n for n, _ in chain.providers] == ["groq"]
