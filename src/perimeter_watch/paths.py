"""Every data path the pipeline may open. Scenario data comes only from a scenario's input
dir (D52); the default scenario is the signed-off text patrol, the real clip is D73."""

from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

INPUT_DIR = REPO_ROOT / "data" / "scenario" / "input"
FRAMES = INPUT_DIR / "frames.jsonl"
TELEMETRY = INPUT_DIR / "telemetry.jsonl"
ALLOWLIST = INPUT_DIR / "allowlist.json"

ARTIFACTS_DIR = REPO_ROOT / "artifacts"
DB_PATH = ARTIFACTS_DIR / "perimeter.db"
EXTRACTION_CACHE = ARTIFACTS_DIR / "extraction_cache.jsonl"


@dataclass(frozen=True)
class Scenario:
    name: str
    label: str
    input_dir: Path
    extraction_cache: Path
    db_path: Path
    images_dir: Path | None = None  # frame images (real clip only)
    synthetic_telemetry: bool = False

    @property
    def frames(self) -> Path:
        return self.input_dir / "frames.jsonl"

    @property
    def telemetry(self) -> Path:
        return self.input_dir / "telemetry.jsonl"

    @property
    def allowlist(self) -> Path:
        return self.input_dir / "allowlist.json"

    def frame_images(self) -> dict[int, Path]:
        """frame id -> image file, from each frame's own "image" field (real clip only)."""
        import json

        if self.images_dir is None or not self.frames.exists():
            return {}
        rows = [json.loads(line) for line in self.frames.read_text().splitlines() if line]
        return {r["frame_id"]: self.images_dir / r["image"] for r in rows if r.get("image")}


def default_scenario() -> Scenario:
    """Built at call time from the module constants, so the default path is unchanged."""
    return Scenario("default", "Patrol day (text)", INPUT_DIR, EXTRACTION_CACHE, DB_PATH)


REAL_CLIP_DIR = REPO_ROOT / "data" / "real_clip"


def real_clip() -> Scenario:
    return Scenario(
        "real_clip", "Real clip (video)", REAL_CLIP_DIR / "input",
        ARTIFACTS_DIR / "real_clip" / "extraction_cache.jsonl",
        ARTIFACTS_DIR / "real_clip" / "perimeter.db",
        images_dir=REAL_CLIP_DIR / "frames", synthetic_telemetry=True,
    )  # fmt: skip


def scenarios() -> dict[str, Scenario]:
    return {"default": default_scenario(), "real_clip": real_clip()}
