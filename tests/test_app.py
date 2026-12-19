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
    return AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)


def test_renders_without_exception(app):
    assert not app.exception
    assert app.title[0].value == "Perimeter Watch"
    assert [t.label for t in app.tabs] == ["Alerts", "Ask", "Frames", "Log", "About"]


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
    assert "unavailable" in texts or "budget" in texts or "Too many" in texts


def test_frames_tab_filters_only_narrow(app):
    def count():
        cap = next(c.value for c in app.caption if "frames with activity" in c.value)
        return int(cap.split()[0])

    everything = count()
    app.selectbox[0].set_value("main_gate").run(timeout=60)  # the zone filter
    gate = count()
    assert not app.exception and 0 < gate <= everything
