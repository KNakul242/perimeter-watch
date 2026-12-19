"""The dashboard renders without exceptions (the reviewer must never see a dead screen, D23)."""

from streamlit.testing.v1 import AppTest

from conftest import REPO_ROOT


def test_app_renders_without_exception():
    at = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=30)
    assert not at.exception
    assert at.title[0].value == "Perimeter Watch"


def test_app_reports_ingest_counts():
    at = AppTest.from_file(str(REPO_ROOT / "streamlit_app.py")).run(timeout=30)
    assert "Ingested 131 frames" in at.info[0].value
