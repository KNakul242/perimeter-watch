#!/usr/bin/env python3
"""Split the signed-off merged scenario into separate streams (D48). Deterministic, stdlib only.

Usage: python split_streams.py generated/frames_captioned.jsonl generated/ground_truth.json OUT_DIR

Writes:
  OUT_DIR/input/frames.jsonl           {frame_id, ts, caption}               pipeline input
  OUT_DIR/input/telemetry.jsonl        {ts, location, altitude_m, battery_pct,
                                        lat, lon, heading_deg}               pipeline input
  OUT_DIR/input/allowlist.json         {vehicles: [{color, make, model}]}   pipeline input (D49)
  OUT_DIR/ground_truth/frame_facts.jsonl  {frame_id, visibility, facts}      evals only
  OUT_DIR/ground_truth/ground_truth.json  copied unchanged                  evals only

Telemetry is sampled every TELEMETRY_PERIOD_S, denser than the frames, on a grid that starts
TELEMETRY_LEAD_S before the first frame. Each reading carries the state of the next frame at or
after it: the drone heads to a zone, arrives and then captures. So the join rule
"each frame takes the latest telemetry reading at or before its ts" reproduces every frame's
original telemetry exactly. The script verifies that round trip before writing anything.

The allowlist is site config taken from the data (D49): the description of each vehicle listed in
ground_truth.json `known_vehicles`, as its facts state it. No ground-truth ids are written to it.
The script refuses to write an allowlist that a vehicle outside `known_vehicles` would match
(every registered attribute equal), so the unknown-vehicle and lookalike cases stay unknown.

The `location` stream says where the camera is pointed. A zone counts as *in view* only at frame
times, not on every telemetry reading (D9, D10).
"""
import json
import shutil
import sys
from bisect import bisect_right
from datetime import datetime, timedelta
from pathlib import Path

TELEMETRY_PERIOD_S = 60
TELEMETRY_LEAD_S = 30
TELEMETRY_KEYS = ("location", "altitude_m", "battery_pct", "lat", "lon", "heading_deg")


def make_telemetry(frames):
    times = [datetime.fromisoformat(f["ts"]) for f in frames]
    t, end, out, i = times[0] - timedelta(seconds=TELEMETRY_LEAD_S), times[-1], [], 0
    while t <= end:
        while times[i] < t:  # next frame at or after t
            i += 1
        out.append({"ts": t.isoformat(), **{k: frames[i]["telemetry"][k] for k in TELEMETRY_KEYS}})
        t += timedelta(seconds=TELEMETRY_PERIOD_S)
    return out


def join(frame_ts, telemetry):
    """Latest telemetry reading at or before frame_ts. Raises if none exists."""
    stamps = [r["ts"] for r in telemetry]
    j = bisect_right(stamps, frame_ts) - 1
    if j < 0:
        raise ValueError(f"no telemetry at or before {frame_ts}")
    return {k: telemetry[j][k] for k in TELEMETRY_KEYS}


def matches(entry, attrs):
    """A vehicle matches an allowlist entry when every registered attribute is present and equal."""
    return all(str(attrs.get(k, "")).lower() == str(v).lower() for k, v in entry.items())


def make_allowlist(frames, gt):
    desc, others = {}, []
    for f in frames:
        for x in f["facts"]:
            if x["type"] != "vehicle":
                continue
            attrs = {k: v for k, v in x["attributes"].items() if k != "blocking"}
            (desc.setdefault(x["gt_id"], attrs) if x["gt_id"] in gt["known_vehicles"] else others.append((x["gt_id"], attrs)))
    missing = set(gt["known_vehicles"]) - set(desc)
    if missing:
        sys.exit(f"known vehicles never seen in the frames: {sorted(missing)}")
    entries = [desc[g] for g in gt["known_vehicles"]]
    for gid, attrs in others:
        if any(matches(e, attrs) for e in entries):
            sys.exit(f"allowlist would wrongly cover non-allowlisted vehicle {gid}")
    return {"vehicles": entries}


def main():
    if len(sys.argv) != 4:
        print(__doc__)
        sys.exit(2)
    src, gt_path, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    frames = [json.loads(l) for l in src.open() if l.strip()]
    telemetry = make_telemetry(frames)
    for f in frames:  # round trip: the join must give back the original telemetry
        if join(f["ts"], telemetry) != {k: f["telemetry"][k] for k in TELEMETRY_KEYS}:
            sys.exit(f"join mismatch at frame {f['frame_id']}")
    allowlist = make_allowlist(frames, json.loads(gt_path.read_text()))
    (out / "input").mkdir(parents=True, exist_ok=True)
    (out / "ground_truth").mkdir(parents=True, exist_ok=True)
    with (out / "input" / "frames.jsonl").open("w") as fh:
        for f in frames:
            fh.write(json.dumps({"frame_id": f["frame_id"], "ts": f["ts"], "caption": f["caption"]}) + "\n")
    with (out / "input" / "telemetry.jsonl").open("w") as fh:
        for r in telemetry:
            fh.write(json.dumps(r) + "\n")
    (out / "input" / "allowlist.json").write_text(json.dumps(allowlist, indent=2) + "\n")
    with (out / "ground_truth" / "frame_facts.jsonl").open("w") as fh:
        for f in frames:
            fh.write(json.dumps({"frame_id": f["frame_id"], "visibility": f["visibility"], "facts": f["facts"]}) + "\n")
    shutil.copyfile(gt_path, out / "ground_truth" / "ground_truth.json")
    print(f"Wrote {len(frames)} frames, {len(telemetry)} telemetry readings to {out}")


if __name__ == "__main__":
    main()
