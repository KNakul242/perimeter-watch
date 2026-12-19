"""Precomputed extraction output, keyed so a prompt or model change invalidates it (D59).

File: JSONL, one record per frame and key:
{"key", "frame_id", "latency_s", "attempts", "error", "output"}. Sorted by frame id, so diffs
between runs are readable.
"""

import hashlib
import json
from pathlib import Path


def cache_key(frame_id: int, caption: str, model: str, prompt_version: str) -> str:
    caption_hash = hashlib.sha256(caption.encode()).hexdigest()
    return f"{frame_id}:{caption_hash}:{model}:{prompt_version}"


def load_records(path: Path) -> dict[str, dict]:
    """Key -> full record. An absent file is an empty cache (the app still starts, D23)."""
    if not path.exists():
        return {}
    with open(path) as f:
        return {(r := json.loads(line))["key"]: r for line in f if line.strip()}


def load(path: Path) -> dict[str, dict]:
    """Key -> record, for successful extractions only."""
    return {k: r for k, r in load_records(path).items() if r.get("output") is not None}


def save_records(path: Path, records: dict[str, dict]) -> None:
    tmp = path.with_suffix(".tmp")
    rows = sorted(records.values(), key=lambda r: (r["frame_id"], r["key"]))
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    tmp.replace(path)


def append_record(path: Path, record: dict) -> None:
    """Live path: one new frame appends one line, instead of rewriting the file."""
    with open(path, "a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")
