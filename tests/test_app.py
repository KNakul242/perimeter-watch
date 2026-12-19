"""The dashboard renders, shows alerts with evidence, and never shows a dead screen (D23, D27).

Runs with no API key: suggested questions must still answer (cache), a free question must get
a clear notice instead of an error.
"""

import pytest
from streamlit.testing.v1 import AppTest

from conftest import REPO_ROOT


@pytest.fixture
def app(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    return AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)


def test_renders_without_exception(app):
    assert not app.exception
    assert app.title[0].value == "Perimeter Watch"
    assert [t.label for t in app.tabs] == ["Alerts", "Live patrol", "Ask", "Frames", "Log", "About"]


def test_every_alert_has_a_card_with_recommendation(app):
    from perimeter_watch import startup, store

    conn = store.connect_readonly(startup.paths.DB_PATH)
    n_alerts = conn.execute("SELECT count(*) FROM alerts").fetchone()[0]
    recs = [m.value for m in app.markdown if m.value.startswith("**Recommended:**")]
    assert n_alerts > 0 and len(recs) == n_alerts


def test_suggested_question_answers_from_cache_without_key(app):
    app.button(key="sq-1").click().run(timeout=60)
    assert not app.exception
    assert any("Source: saved answer" in c.value for c in app.caption)


def test_free_question_without_key_shows_notice(app):
    app.text_input[0].set_value("Was there anything unusual at the garage?")
    app.button[-1].click().run(timeout=60)  # form submit
    assert not app.exception
    texts = " ".join(m.value for m in app.markdown)
    assert "Live answers paused" in texts or "Too many" in texts


def test_frames_tab_filters_only_narrow(app):
    def count():
        cap = next(c.value for c in app.caption if "frames with activity" in c.value)
        return int(cap.split()[0])

    everything = count()
    app.selectbox(key="default::frames-zone").set_value("main_gate").run(timeout=60)
    gate = count()
    assert not app.exception and 0 < gate <= everything


def test_live_patrol_step_and_jump(app):
    app.button(key="patrol-step").click().run(timeout=60)
    assert not app.exception
    assert any("Frame 1 " in m.value for m in app.markdown)
    app.selectbox(key="default::patrol-preset").set_value(
        "12:20 · unknown van").run(timeout=60)  # fmt: skip
    app.button(key="patrol-go").click().run(timeout=60)
    app.button(key="patrol-step").click().run(timeout=60)
    assert not app.exception
    assert any("Frame 15 " in m.value for m in app.markdown)
    assert any("WARNING" in m.value for m in app.markdown)


def test_live_patrol_fog_frame_label(app):
    app.selectbox(key="default::patrol-preset").set_value(
        "23:55 · midnight: night person, loitering, fog, escalation").run(timeout=60)  # fmt: skip
    app.button(key="patrol-go").click().run(timeout=60)
    for _ in range(8):  # 118, 119, ..., 125
        app.button(key="patrol-step").click().run(timeout=60)
    assert not app.exception
    assert any("fog: zone not confirmed" in w.value for w in app.warning)


def test_live_patrol_play_advances_and_pause_stops(app):
    app.button(key="patrol-play").click().run(timeout=60)
    assert not app.exception
    assert app.button(key="patrol-play").label == "⏸ Pause"  # right on the same run
    seen = app.session_state["patrol"].frames_seen
    assert seen >= 1  # the fragment advanced on this run
    app.button(key="patrol-play").click().run(timeout=60)  # pause
    paused = app.session_state["patrol"].frames_seen
    app.run(timeout=60)
    assert app.session_state["patrol"].frames_seen == paused


def test_live_patrol_step_twice(app):
    # Closest local stand-in for the deployed rerun behaviour (I-020).
    app.button(key="patrol-step").click().run(timeout=60)
    app.button(key="patrol-step").click().run(timeout=60)
    assert not app.exception
    assert any("Frame 2 " in m.value for m in app.markdown)


def test_rate_limit_is_per_session(app):
    # Each AppTest is its own session; the limiter must not key on a shared IP.
    first = app.session_state["viewer"] if "viewer" in app.session_state else None
    from streamlit.testing.v1 import AppTest

    other = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)
    other.text_input[0].set_value("anything new?")
    other.button[-1].click().run(timeout=60)
    app.text_input[0].set_value("anything new?")
    app.button[-1].click().run(timeout=60)
    assert app.session_state["viewer"] != other.session_state["viewer"]
    assert first in (None, app.session_state["viewer"])


def test_live_answer_is_computed_once_not_on_every_rerun(app, monkeypatch):
    from perimeter_watch import agent

    calls = []

    def fake(conn, q, **kw):
        calls.append(q)
        return agent.Result("Answer [frame 15].", [15], source="live", provider="cerebras")

    monkeypatch.setattr(agent, "answer", fake)
    app.text_input[0].set_value("anything new at the garage?")
    app.button[-1].click().run(timeout=60)
    app.button(key="patrol-step").click().run(timeout=60)  # an unrelated rerun
    assert calls == ["anything new at the garage?"]


def test_new_code_replaces_stale_modules_in_a_long_lived_process(monkeypatch):
    # Streamlit Cloud reruns the new app script in the old process, where perimeter_watch
    # modules from an older deploy are still loaded (I-023). Simulate exactly that.
    import sys

    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    first = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)
    assert not first.exception
    stale_rules = sys.modules["perimeter_watch.rules"]
    del stale_rules.ALERT_NAMES  # an "old" module without a name the new app uses
    sys.modules["perimeter_watch"]._code_fingerprint = "an older deploy"
    second = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)
    assert not second.exception
    assert hasattr(sys.modules["perimeter_watch.rules"], "ALERT_NAMES")


def test_replay_panel_shows_a_diff(app):
    app.slider(key="default::replay-passes").set_value(3).run(timeout=60)
    assert not app.exception
    assert any("1 changed" in c.value for c in app.caption)
