from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


def write_jsonl(path: Path, rows: list[dict]) -> Path:
    import json

    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def reading(ts: str, location: str | None = "main_gate", **extra) -> dict:
    row = {"ts": ts, "location": location, "altitude_m": 40.0, "battery_pct": 80}
    row.update({"lat": None, "lon": None, "heading_deg": None})
    row.update(extra)
    return row


def frame(frame_id: int, ts: str, caption: str = "An empty scene.") -> dict:
    return {"frame_id": frame_id, "ts": ts, "caption": caption}
