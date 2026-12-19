"""Every data path the pipeline may open. Scenario data comes only from INPUT_DIR (D52)."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

INPUT_DIR = REPO_ROOT / "data" / "scenario" / "input"
FRAMES = INPUT_DIR / "frames.jsonl"
TELEMETRY = INPUT_DIR / "telemetry.jsonl"
ALLOWLIST = INPUT_DIR / "allowlist.json"

ARTIFACTS_DIR = REPO_ROOT / "artifacts"
DB_PATH = ARTIFACTS_DIR / "perimeter.db"
EXTRACTION_CACHE = ARTIFACTS_DIR / "extraction_cache.jsonl"
