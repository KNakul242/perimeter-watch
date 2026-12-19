"""Site config: zones and rule thresholds; the vehicle allowlist is read from input (D49)."""

import json
from dataclasses import dataclass
from datetime import time
from pathlib import Path

from perimeter_watch import paths

ZONES: tuple[str, ...] = ("main_gate", "garage", "back_perimeter")  # D11


@dataclass(frozen=True)
class Thresholds:
    night_start: time = time(0, 0)  # night person window (D11)
    night_end: time = time(5, 0)
    loiter_min_passes: int = 2  # loitering opens at warning (D11, D57)
    loiter_min_minutes: int = 10
    loiter_critical_passes: int = 3  # escalates to critical (D57)
    repeat_window_min: int = 60  # repeat entry within 1 h (D11)
    battery_low_pct: int = 20  # S2 fires strictly below (D53, D57)
    battery_critical_pct: int = 10
    altitude_min_m: float = 15
    obstruction_min_passes: int = 2  # S3 (D13)


THRESHOLDS = Thresholds()

# Identity matching window per entity type (D5). Vehicles have strong attributes and the daily
# count needs a day; clothing is weak evidence over long gaps, so people get a short window.
IDENTITY_WINDOW_MIN: dict[str, int] = {"vehicle": 24 * 60, "person": 120}
DEFAULT_IDENTITY_WINDOW_MIN = 60
# Attributes that identify an entity of each type. Every key the entity has must be present
# and equal in a new sighting, so a make-less lookalike never merges (D31, D34).
IDENTITY_KEYS: dict[str, tuple[str, ...]] = {
    "vehicle": ("color", "make", "model"),
    "person": ("top", "color"),
    "hazard": ("kind",),
    "sign": ("text",),
}

ALLOWLIST_ATTRIBUTES = ("color", "make", "model")


def load_allowlist(path: Path = paths.ALLOWLIST) -> list[dict[str, str]]:
    """Known vehicles by description. Every entry must register every attribute (D34, D49)."""
    vehicles = json.loads(path.read_text())["vehicles"]
    for i, v in enumerate(vehicles):
        missing = [a for a in ALLOWLIST_ATTRIBUTES if not str(v.get(a, "")).strip()]
        if missing:
            raise ValueError(f"allowlist {path} entry {i} lacks {missing}: {v}")
    return vehicles


# Which extraction output the rebuild accepts from the cache (D59, D63). The digest pins the
# exact local weights; bumping either value invalidates every cached frame.
EXTRACTION_MODEL = "qwen3.5:9b@d63f830f28d5"
PROMPT_VERSION = "v3"

# Confidence an observation needs before a rule may act on it (D3). Recall-favouring (D20);
# the phase 7 sweep varies it.
RULE_MIN_CONFIDENCE: dict[str, float] = {"default": 0.5}
