"""Precomputed extraction output, keyed so a prompt or model change invalidates it (D59).

File format: JSONL, one record per frame: {"key", "frame_id", "output"}.
"""

import hashlib
import json
from pathlib import Path


def cache_key(frame_id: int, caption: str, model: str, prompt_version: str) -> str:
    caption_hash = hashlib.sha256(caption.encode()).hexdigest()
    return f"{frame_id}:{caption_hash}:{model}:{prompt_version}"


def load(path: Path) -> dict[str, dict]:
    """Key -> output. An absent file is an empty cache (the app still starts, D23)."""
    if not path.exists():
        return {}
    entries = {}
    with open(path) as f:
        for line in f:
            if line.strip():
                rec = json.loads(line)
                entries[rec["key"]] = rec["output"]
    return entries
