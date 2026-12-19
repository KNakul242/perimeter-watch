"""Real-video adapter (D1, D73): one vision call per sampled frame -> the existing frame format.

Each call returns {"caption", "zone"} as JSON (Ollama `format`, temperature 0). The zone is the
model's reading of the image, a stand-in for GPS + geofence; any other value is rejected and
the call retried once. Raw outputs are cached, so reruns don't call the model again.
Captioner: LLaVA-Llama3 8B (Meta Llama 3 family), distinct from the Qwen extractor (D7, D32);
Llama 3.2 Vision was asked for but Ollama 0.40.24 can't load its "mllama" architecture.

Writes input/frames.jsonl (frame_id, ts, caption "Frame N: ...", image) and
input/telemetry.jsonl (one SYNTHETIC reading 1 s before each frame: location = zone,
zone_source = "vlm_stand_in", altitude 40, battery falling from 80, no GPS).

Usage: python adapters/caption_images.py CLIP_DIR START_ISO
"""

import base64
import hashlib
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

MODEL = "llava-llama3:8b"
ZONES = ("main_gate", "back_perimeter", "garage")
PROMPT = (
    "This is an aerial security drone frame. Describe in 1–2 sentences, from above, only what "
    "is visible: vehicles (colour, type), people and what they are doing, gates/barriers, "
    "smoke, visibility. Then pick the zone: main_gate (entrance, barrier, booth), "
    "back_perimeter (fence, boundary, open land), garage (parked vehicles, depot, building). "
    'Return JSON: {"zone": "main_gate" | "back_perimeter" | "garage", "caption": "..."}.'
)
SCHEMA = {
    "type": "object",
    # zone first: a verbose model can't run out of tokens before naming it
    "properties": {"zone": {"type": "string", "enum": list(ZONES)},
                   "caption": {"type": "string", "maxLength": 400}},
    "required": ["zone", "caption"],
}  # fmt: skip
PROMPT_ID = hashlib.sha256((PROMPT + json.dumps(SCHEMA)).encode()).hexdigest()[:12]
SENTENCE = re.compile(r"(?<=[.!?])\s+")


def call(image: Path) -> str:
    body = {
        "model": MODEL, "format": SCHEMA, "stream": False,
        "options": {"temperature": 0, "seed": 0, "num_predict": 220},
        "messages": [{"role": "user", "content": PROMPT,
                      "images": [base64.b64encode(image.read_bytes()).decode()]}],
    }  # fmt: skip
    req = urllib.request.Request("http://localhost:11434/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})  # fmt: skip
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.load(r)["message"]["content"]


def parse(raw: str) -> dict:
    out = json.loads(raw)
    if out.get("zone") not in ZONES or not str(out.get("caption", "")).strip():
        raise ValueError(f"rejected: {raw[:200]}")
    # the prompt asks for 1–2 sentences; enforce it deterministically
    text = " ".join(str(out["caption"]).split())
    out["caption"] = " ".join(SENTENCE.split(text)[:2])
    return out


def main(clip_dir: str, start_iso: str) -> None:
    clip = Path(clip_dir)
    raw_cache = clip / "vlm_raw.jsonl"
    cache = {}
    if raw_cache.exists():
        cache = {(r["image"], r["model"], r["prompt_id"]): r
                 for r in map(json.loads, raw_cache.read_text().splitlines())
                 if r and "parsed" in r}  # failed records are never reused  # fmt: skip
    start = datetime.fromisoformat(start_iso)
    frames, telemetry = [], []
    for i, img in enumerate(sorted((clip / "frames").glob("*.jpg")), 1):
        key = (img.name, MODEL, PROMPT_ID)
        if key not in cache:
            rec = {"image": img.name, "model": MODEL, "prompt_id": PROMPT_ID, "raw": []}
            for _attempt in range(2):  # one retry on a rejected answer
                t = time.perf_counter()
                raw = call(img)
                rec["raw"].append(raw)
                try:
                    rec["parsed"] = parse(raw)
                    rec["seconds"] = round(time.perf_counter() - t, 1)
                    break
                except (ValueError, json.JSONDecodeError):
                    continue
            cache[key] = rec
            with open(raw_cache, "a") as f:
                f.write(json.dumps(rec) + "\n")
        rec = cache[key]
        if "parsed" not in rec:
            raise SystemExit(f"{img.name}: no valid caption/zone after a retry: {rec['raw']}")
        out = rec["parsed"]
        ts = start + timedelta(seconds=i - 1)
        caption = f"Frame {i}: {out['caption']}"
        frames.append({"frame_id": i, "ts": ts.isoformat(), "caption": caption,
                       "image": img.name})  # fmt: skip
        telemetry.append({
            "ts": (ts - timedelta(seconds=1)).isoformat(), "location": out["zone"],
            "zone_source": "vlm_stand_in", "altitude_m": 40.0, "battery_pct": 80 - (i - 1),
            "lat": None, "lon": None, "heading_deg": None, "synthetic": True,
        })  # fmt: skip
        print(f"{img.name} | {out['zone']:14} | {out['caption'][:120]}", flush=True)
    (clip / "input").mkdir(exist_ok=True)
    (clip / "input" / "frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in frames))
    (clip / "input" / "telemetry.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in telemetry))  # fmt: skip


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
