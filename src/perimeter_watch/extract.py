"""Caption -> structured observations with verbatim citations and confidence (D3, D63).

One frame per request, no neighbouring frames (the system is temporal). Runs offline; the
output goes to the extraction cache, which startup reads without any LLM call (D59).

CLI: python -m perimeter_watch.extract --subset dev|all
"""

import argparse
import json
import logging
import sys
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from perimeter_watch import config, extraction_cache, ingest, paths

log = logging.getLogger(__name__)

OBJECT_TYPES = ("person", "vehicle", "hazard", "sign", "animal", "object")
ATTRIBUTE_KEYS = (
    "top", "color", "make", "model", "body", "kind", "blocking", "text", "activity",
)  # fmt: skip
VISIBILITY = ("clear", "poor")

_ATTR = {
    "type": "object",
    "properties": {
        "key": {"type": "string", "enum": list(ATTRIBUTE_KEYS)},
        "span": {"type": "string"},
        "value": {"type": "string"},
    },
    "required": ["key", "span", "value"],
}
SCHEMA = {
    "type": "object",
    "properties": {
        "visibility": {
            "type": "object",
            "properties": {
                "value": {"type": "string", "enum": list(VISIBILITY)},
                "span": {"type": "string"},
            },
            "required": ["value", "span"],
        },
        "observations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "object_type": {"type": "string", "enum": list(OBJECT_TYPES)},
                    "span": {"type": "string"},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "attributes": {"type": "array", "items": _ATTR},
                },
                "required": ["object_type", "span", "confidence", "attributes"],
            },
        },
    },
    "required": ["visibility", "observations"],
}

PROMPT_PATH = Path(__file__).with_name("prompts") / f"extract_{config.PROMPT_VERSION}.txt"


class ExtractionError(ValueError):
    """Model output that doesn't fit the schema."""


def build_request(caption: str) -> dict:
    return {
        "model": config.EXTRACTION_MODEL.split("@")[0],
        "messages": [
            {"role": "system", "content": PROMPT_PATH.read_text()},
            {"role": "user", "content": f"Caption:\n{caption}"},
        ],
        "format": SCHEMA,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "seed": 0},
    }


def _need(cond: bool, msg: str) -> None:
    if not cond:
        raise ExtractionError(msg)


def parse_output(text: str) -> dict:
    """Validate the model's JSON against SCHEMA's structure and enums."""
    try:
        out = json.loads(text)
    except json.JSONDecodeError as e:
        raise ExtractionError(f"invalid JSON: {e}") from e
    _need(isinstance(out, dict), "output is not an object")
    vis = out.get("visibility")
    _need(isinstance(vis, dict) and vis.get("value") in VISIBILITY, f"bad visibility {vis!r}")
    _need(isinstance(vis.get("span"), str), "visibility span missing")
    obs = out.get("observations")
    _need(isinstance(obs, list), "observations missing")
    for o in obs:
        _need(isinstance(o, dict), "observation is not an object")
        _need(o.get("object_type") in OBJECT_TYPES, f"bad object_type {o.get('object_type')!r}")
        _need(isinstance(o.get("span"), str) and o["span"], "object span missing")
        c = o.get("confidence")
        _need(isinstance(c, (int, float)) and 0 <= c <= 1, f"bad confidence {c!r}")
        _need(isinstance(o.get("attributes"), list), "attributes missing")
        for a in o["attributes"]:
            _need(isinstance(a, dict) and a.get("key") in ATTRIBUTE_KEYS, f"bad attribute {a!r}")
            _need(all(isinstance(a.get(k), str) for k in ("span", "value")), f"bad attr {a!r}")
    return out


def ollama_client(url: str = "http://localhost:11434/api/chat", timeout: float = 300) -> Callable:
    def call(request: dict) -> str:
        req = urllib.request.Request(
            url, data=json.dumps(request).encode(), headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)["message"]["content"]

    return call


def extract_frame(
    frame_id: int,
    caption: str,
    client: Callable[[dict], str],
    model: str = config.EXTRACTION_MODEL,
    prompt_version: str = config.PROMPT_VERSION,
    retries: int = 2,
) -> dict:
    """One cache record. Transport and parse errors retry; after that an error record is kept,
    so the frame shows as unextracted instead of the run aborting (rules §4: degrade)."""
    request = build_request(caption)
    last_error = None
    start = time.perf_counter()
    for attempt in range(retries + 1):
        t = time.perf_counter()
        try:
            output = parse_output(client(request))
            return {
                "key": extraction_cache.cache_key(frame_id, caption, model, prompt_version),
                "frame_id": frame_id,
                "latency_s": round(time.perf_counter() - t, 3),
                "attempts": attempt + 1,
                "error": None,
                "output": output,
            }
        except (ExtractionError, urllib.error.URLError, TimeoutError, OSError) as e:
            last_error = f"{type(e).__name__}: {e}"
            log.warning("frame %s attempt %d failed: %s", frame_id, attempt + 1, last_error)
    return {
        "key": extraction_cache.cache_key(frame_id, caption, model, prompt_version),
        "frame_id": frame_id,
        "latency_s": round(time.perf_counter() - start, 3),
        "attempts": retries + 1,
        "error": last_error,
        "output": None,
    }


def run(frame_ids: set[int] | None, cache_path: Path = paths.EXTRACTION_CACHE,
        frames_path: Path | None = None) -> dict[str, int]:  # fmt: skip
    """Extract frames in time order, skipping ones already cached under the current key."""
    cached = extraction_cache.load_records(cache_path)
    client = ollama_client()
    counts = {"extracted": 0, "skipped": 0, "errors": 0}
    for f in ingest.read_frames(frames_path or paths.FRAMES):
        if frame_ids is not None and f["frame_id"] not in frame_ids:
            continue
        key = extraction_cache.cache_key(
            f["frame_id"], f["caption"], config.EXTRACTION_MODEL, config.PROMPT_VERSION
        )
        if key in cached and cached[key]["output"] is not None:
            counts["skipped"] += 1
            continue
        rec = extract_frame(f["frame_id"], f["caption"], client)
        cached[key] = rec
        counts["errors" if rec["error"] else "extracted"] += 1
        extraction_cache.save_records(cache_path, cached)  # resumable after a crash
        log.info("frame %s %.1fs %s", f["frame_id"], rec["latency_s"], rec["error"] or "ok")
    return counts


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--subset", choices=["dev", "all"], required=True)
    p.add_argument("--scenario", choices=["default", "real_clip"], default="default")
    args = p.parse_args(argv)
    sc = paths.scenarios()[args.scenario]
    ids = None
    if args.subset == "dev":
        with open(paths.REPO_ROOT / "evals" / "thresholds.toml", "rb") as f:
            ids = set(tomllib.load(f)["subset"]["dev"])
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    sc.extraction_cache.parent.mkdir(parents=True, exist_ok=True)
    print(json.dumps(run(ids, sc.extraction_cache, sc.frames)))


if __name__ == "__main__":
    main()
