"""Two scenarios (D73): the text patrol (default, unchanged) and a real video clip. They must
never mix caches or databases, and the real clip must load with no model call."""

import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from conftest import REPO_ROOT
from perimeter_watch import agent, extract, paths, startup, store

REAL = paths.real_clip()
pytestmark = pytest.mark.skipif(not REAL.frames.exists(), reason="real clip data not generated")


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no model may be called")

    monkeypatch.setattr(extract, "ollama_client", boom)
    monkeypatch.setattr(agent, "groq_client", boom)


def test_default_scenario_still_gives_the_shipped_alerts():
    conn = store.connect_readonly(startup.run().db_path)
    rules = [r[0] for r in conn.execute("SELECT rule FROM alerts")]
    assert len(rules) == 9 and "s3_obstruction" not in rules


def test_scenarios_never_share_paths_or_build_ids():
    d, r = paths.default_scenario(), REAL
    assert len({d.db_path, r.db_path}) == 2 and len({d.extraction_cache, r.extraction_cache}) == 2
    assert d.input_dir != r.input_dir
    assert startup.scenario_build_id(d) != startup.scenario_build_id(r)
    assert startup.scenario_build_id(d) == startup.build_id()  # default key unchanged


def test_real_clip_loads_from_its_own_data_with_no_model_call():
    rt = startup.run(REAL)
    conn = store.connect_readonly(rt.db_path)
    n = conn.execute("SELECT count(*) FROM frames").fetchone()[0]
    # 2 frames failed extraction (empty object span, rejected by the validator): no observations
    assert n == 19 and rt.counts["cache_misses"] == 2
    assert conn.execute("SELECT count(*) FROM frame_extractions").fetchone()[0] == 17
    default = store.connect_readonly(startup.run().db_path)
    assert default.execute("SELECT count(*) FROM frames").fetchone()[0] == 131  # untouched


def test_real_clip_startup_reads_only_its_own_inputs():
    opened = []

    def hook(event, args):
        if event == "open" and args and isinstance(args[0], (str, Path)):
            opened.append(Path(args[0]).resolve())

    sys.addaudithook(hook)
    startup.run(REAL)
    repo = [p for p in opened if p.is_relative_to(REPO_ROOT)]
    allowed = [REAL.input_dir, paths.ARTIFACTS_DIR, REPO_ROOT / "src", REPO_ROOT / ".venv"]
    assert repo and all(any(p.is_relative_to(a) for a in allowed) for p in repo)


def test_app_switches_scenarios_without_mixing(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    at = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)
    assert "Patrol 11:00–01:00" in at.info[0].value
    at.sidebar.selectbox(key="scenario").set_value("real_clip").run(timeout=60)
    assert not at.exception
    assert "Patrol 14:00" in at.info[0].value
    assert not any(b.key and b.key.startswith("sq-") for b in at.button)  # no default answers
    assert any("no ground truth, no scores" in m.value for m in at.markdown)
    at.sidebar.selectbox(key="scenario").set_value("default").run(timeout=60)
    recs = [m.value for m in at.markdown if m.value.startswith("**Recommended:**")]
    assert len(recs) == 9


def test_real_clip_never_falls_back_to_default_saved_answers(monkeypatch):
    # Audit finding A: when every provider fails, the fallback must use the CURRENT scenario's
    # saved answers (none for the real clip), never the default scenario's.
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    at = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)
    at.sidebar.selectbox(key="scenario").set_value("real_clip").run(timeout=60)
    at.text_input[0].set_value(agent.SUGGESTED_QUESTIONS[0])  # a default saved question
    at.button[-1].click().run(timeout=60)
    shown = " ".join(m.value for m in at.markdown)
    saved = agent.load_cache()[agent.cache_key(agent.SUGGESTED_QUESTIONS[0])]["text"]
    assert saved not in shown and "No saved answer exists" in shown


def test_thumbnails_follow_each_frames_image_field():
    # Audit finding B: map frame id -> image by the frame's own "image" field, not file order.
    import json

    rows = [json.loads(line) for line in REAL.frames.read_text().splitlines()]
    images = REAL.frame_images()
    assert images == {r["frame_id"]: REAL.images_dir / r["image"] for r in rows}
    assert all(p.exists() for p in images.values())
    assert paths.default_scenario().frame_images() == {}


def test_ask_on_text_then_switch_to_real_clip_does_not_crash(monkeypatch):
    # I-027: the reviewer's path that crashed the live app after the real-clip merge.
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("CEREBRAS_API_KEY", raising=False)
    at = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=60)
    at.button(key="sq-0").click().run(timeout=60)  # a saved answer citing text-scenario frames
    at.button(key="patrol-step").click().run(timeout=60)  # live patrol state on the text side
    at.sidebar.selectbox(key="scenario").set_value("real_clip").run(timeout=60)
    assert not at.exception
    assert not any("Source: saved answer" in c.value for c in at.caption)  # no carried answer
    at.sidebar.selectbox(key="scenario").set_value("default").run(timeout=60)
    assert not at.exception
    assert any("Source: saved answer" in c.value for c in at.caption)  # text answer kept


def test_clip_times_show_seconds():
    from perimeter_watch import queries

    assert queries.clock("2026-12-20T14:00:07") == "14:00:07"
    assert queries.clock("2026-12-18T12:00:00") == "12:00"  # whole minutes unchanged
    conn = store.connect_readonly(startup.run(REAL).db_path)
    banner = queries.alert_summary(conn)[0]
    assert "14:00–14:00:18" in banner or "14:00–14:00:1" in banner
