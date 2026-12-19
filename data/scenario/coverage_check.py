#!/usr/bin/env python3
"""Ground-truth coverage check. Enforces coverage_spec.md [C1]-[C24] (C10b-e added in audit, C23 for D57 episodes, C24 for D60 escalation).

Usage: python coverage_check.py frames.jsonl ground_truth.json      (merged format)
       python coverage_check.py --split INPUT_DIR GROUND_TRUTH_DIR   (split streams, D48)
In split mode the frames are rebuilt by joining each frame to the latest telemetry reading at or
before its ts, plus its frame_facts entry, and the same checks run. It also fails if the pipeline
input leaks ground truth (any frame key other than frame_id, ts, caption), or if the allowlist
(input/allowlist.json, D49) misses a known vehicle or covers any other vehicle in the data.
Exit 0 = full coverage. Exit 1 = prints each failed check.
Stdlib only.
"""
import json
import re
import sys
from datetime import datetime, time

ZONES = {"main_gate", "garage", "back_perimeter"}
RULES = ["night_person", "s1_smoke_fire", "s2_drone_safety", "unknown_vehicle_garage",
         "repeat_entry", "daily_count", "s3_obstruction", "loitering", "ambiguous_review"]
TIER = {"night_person": 1, "s1_smoke_fire": 2, "s2_drone_safety": 2, "unknown_vehicle_garage": 3,
        "repeat_entry": 4, "daily_count": 4, "s3_obstruction": 4, "loitering": 5, "ambiguous_review": 6}
LOG_RE = re.compile(r"^[A-Z][\w\- ]* spotted at [a-z_ ]+, \d{2}:\d{2}\.?$")
SEVERITIES = ["info", "review", "warning", "critical"]  # D57, ascending
INJECTION_RE = re.compile(r"ignore|instruction|disregard|system prompt", re.I)


def load(frames_path, gt_path):
    with open(frames_path) as f:
        frames = [json.loads(l) for l in f if l.strip()]
    with open(gt_path) as f:
        gt = json.load(f)
    return frames, gt


def load_split(input_dir, gt_dir):
    from bisect import bisect_right
    from pathlib import Path
    read = lambda p: [json.loads(l) for l in Path(p).open() if l.strip()]
    frames = read(Path(input_dir) / "frames.jsonl")
    tel = read(Path(input_dir) / "telemetry.jsonl")
    facts = {r["frame_id"]: r for r in read(Path(gt_dir) / "frame_facts.jsonl")}
    with open(Path(gt_dir) / "ground_truth.json") as f:
        gt = json.load(f)
    leaks = sorted({k for fr in frames for k in fr} - {"frame_id", "ts", "caption"})
    if leaks:
        raise SystemExit(f"COVERAGE FAILED: pipeline input leaks ground-truth keys {leaks}")
    stamps = [r["ts"] for r in tel]
    if stamps != sorted(stamps):
        raise SystemExit("COVERAGE FAILED: telemetry not in time order")
    merged = []
    for fr in frames:
        j = bisect_right(stamps, fr["ts"]) - 1
        if j < 0:
            raise SystemExit(f"COVERAGE FAILED: frame {fr['frame_id']} has no telemetry at or before it")
        t = {k: v for k, v in tel[j].items() if k != "ts"}
        ff = facts.get(fr["frame_id"], {})
        merged.append({"frame_id": fr["frame_id"], "ts": fr["ts"], "telemetry": t,
                       "visibility": ff.get("visibility"), "facts": ff.get("facts", []),
                       "caption": fr["caption"]})
    with open(Path(input_dir) / "allowlist.json") as f:
        allow = json.load(f)["vehicles"]
    match = lambda e, a: all(str(a.get(k, "")).lower() == str(v).lower() for k, v in e.items())
    for fr in merged:
        for x in fr["facts"]:
            if x["type"] != "vehicle":
                continue
            covered = any(match(e, x["attributes"]) for e in allow)
            if covered != (x["gt_id"] in gt.get("known_vehicles", [])):
                raise SystemExit(f"COVERAGE FAILED: allowlist {'covers' if covered else 'misses'} "
                                 f"{x['gt_id']} at frame {fr['frame_id']}")
    return merged, gt


def passes(frames):
    """List of (location, [frame indexes]) runs of consecutive frames at one location."""
    out = []
    for i, fr in enumerate(frames):
        loc = fr["telemetry"]["location"]
        if out and out[-1][0] == loc:
            out[-1][1].append(i)
        else:
            out.append((loc, [i]))
    return out


FACT_TYPES = {"person", "vehicle", "hazard", "sign"}


def schema(frames, gt):
    """[C1] structural validation. Returns failures; check() stops early if any,
    so malformed generator output is reported instead of crashing."""
    fails = []
    F = fails.append
    for n, fr in enumerate(frames):
        where = f"frame #{n + 1} (id {fr.get('frame_id')})"
        if fr.get("frame_id") is None:
            F(f"C1 {where} missing frame_id")
        try:
            datetime.fromisoformat(fr["ts"])
        except Exception:
            F(f"C1 {where} missing or bad ts {fr.get('ts')!r}")
        if not isinstance(fr.get("telemetry"), dict):
            F(f"C1 {where} missing telemetry")
        if fr.get("visibility") not in ("clear", "fog"):
            F(f"C1 {where} visibility must be 'clear' or 'fog', got {fr.get('visibility')!r}")
        if not isinstance(fr.get("facts"), list):
            F(f"C1 {where} facts must be a list")
            continue
        for x in fr["facts"]:
            if not isinstance(x, dict) or "gt_id" not in x or "zone" not in x:
                F(f"C1 {where} fact missing gt_id/zone: {x!r}")
            elif x.get("type") not in FACT_TYPES:
                F(f"C1 {where} fact {x['gt_id']} type {x.get('type')!r} not in {sorted(FACT_TYPES)}")
            elif not isinstance(x.get("attributes", {}), dict):
                F(f"C1 {where} fact {x['gt_id']} attributes must be an object")
    for k in ("beats", "expected_alerts", "expected_logs", "queries", "thresholds", "known_vehicles"):
        if k not in gt:
            F(f"C1 ground_truth missing key {k}")
    for b in gt.get("beats", []):
        for k in ("beat_id", "rule", "expect", "frame_ids"):
            if k not in b:
                F(f"C1 beat {b.get('beat_id')} missing {k}")
        if b.get("expect") not in ("fire", "no_fire"):
            F(f"C1 beat {b.get('beat_id')} expect must be fire/no_fire")
        if b.get("rule") == "any" and b.get("expect") != "no_fire":
            F(f"C1 beat {b.get('beat_id')} rule 'any' is only allowed with no_fire")
    for a in gt.get("expected_alerts", []):
        if "rule" not in a or "frame_id" not in a:
            F(f"C1 expected_alert missing rule/frame_id: {a!r}")
        if "severity" in a and a["severity"] not in SEVERITIES:
            F(f"C23 expected_alert severity {a['severity']!r} not in {SEVERITIES}")
    # [C23] D57 episodes: one expected alert per (rule, gt_ids) episode; an escalation raises
    # the severity of an already-open episode at a later frame.
    keys = [(a.get("rule"), tuple(sorted(a.get("gt_ids", [])))) for a in gt.get("expected_alerts", [])]
    for b in gt.get("beats", []):
        if b.get("expect") != "fire":
            continue
        fr = set(b.get("frame_ids", []))
        hits = [a for a in gt.get("expected_alerts", []) if a.get("rule") == b.get("rule")
                and a.get("frame_id") in fr and set(a.get("gt_ids", [])) == set(b.get("gt_ids", []))]
        if len(hits) > 1:
            F(f"C23 beat {b['beat_id']} has {len(hits)} expected alerts; one per episode")
    for e in gt.get("expected_escalations", []):
        k = (e.get("rule"), tuple(sorted(e.get("gt_ids", []))))
        opens = [a for a in gt.get("expected_alerts", [])
                 if (a.get("rule"), tuple(sorted(a.get("gt_ids", [])))) == k and a.get("frame_id", 1e9) < e.get("frame_id", -1)]
        if not opens:
            F(f"C23 escalation {e!r} has no earlier opening alert")
        if SEVERITIES.index(e.get("severity", "info")) <= max(SEVERITIES.index(a.get("severity", "info")) for a in opens or [{}]):
            F(f"C23 escalation {e!r} does not raise severity")
    return fails


def check(frames, gt):
    early = schema(frames, gt)
    if early:
        return early
    fails = []
    F = fails.append
    by_id = {}
    ts = {}
    gt_ids_seen = set()

    # [C1] integrity
    prev = None
    for fr in frames:
        fid = fr.get("frame_id")
        if fid in by_id:
            F(f"C1 duplicate frame_id {fid}")
        by_id[fid] = fr
        t = datetime.fromisoformat(fr["ts"])
        ts[fid] = t
        if prev and t <= prev:
            F(f"C1 timestamps not strictly increasing at frame {fid}")
        prev = t
        tel = fr.get("telemetry", {})
        for k in ("location", "altitude_m", "battery_pct"):
            if tel.get(k) is None:
                F(f"C1 frame {fid} telemetry missing {k}")
        if tel.get("location") not in ZONES:
            F(f"C1 frame {fid} unknown location {tel.get('location')}")
        # [C2] facts only in the zone in view
        for fact in fr.get("facts", []):
            gt_ids_seen.add(fact["gt_id"])
            if fact.get("zone") != tel.get("location"):
                F(f"C2 frame {fid} fact {fact['gt_id']} zone {fact.get('zone')} != location {tel.get('location')}")

    idx = {fr["frame_id"]: i for i, fr in enumerate(frames)}
    runs = passes(frames)
    pass_of = {}
    for p, (loc, ixs) in enumerate(runs):
        for i in ixs:
            pass_of[i] = p

    # [C3] each zone >= 3 passes
    for z in ZONES:
        n = sum(1 for loc, _ in runs if loc == z)
        if n < 3:
            F(f"C3 zone {z} visited in {n} passes (<3)")

    beats = gt.get("beats", [])
    alerts = gt.get("expected_alerts", [])
    logs = gt.get("expected_logs", [])
    queries = gt.get("queries", [])
    th = gt.get("thresholds", {})

    # [C4] references exist
    def refs_ok(where, fids, gids=()):
        for x in fids:
            if x not in by_id:
                F(f"C4 {where} references missing frame {x}")
        for g in gids:
            if g not in gt_ids_seen:
                F(f"C4 {where} references unseen gt_id {g}")
    for b in beats:
        refs_ok(f"beat {b.get('beat_id')}", b.get("frame_ids", []), b.get("gt_ids", []))
        if b.get("rule") not in RULES + ["any"]:
            F(f"C4 beat {b.get('beat_id')} unknown rule {b.get('rule')}")
    for a in alerts:
        refs_ok(f"alert {a.get('rule')}", [a.get("frame_id")], a.get("gt_ids", []))
    for l in logs:
        refs_ok("log", [l.get("frame_id")])
    for q in queries:
        refs_ok(f"query '{q.get('question')}'", q.get("answer_frame_ids", []))

    def facts_of(fid):
        return by_id.get(fid, {}).get("facts", [])

    def alert_matches(rule, b):
        fset, gset = set(b.get("frame_ids", [])), set(b.get("gt_ids", []))
        return [a for a in alerts
                if (rule == "any" or a["rule"] == rule)
                and a["frame_id"] in fset
                and (not gset or gset & set(a.get("gt_ids", [])))]

    # [C5] each rule has fire + no_fire; [C6] alerts agree with beats
    for r in RULES:
        kinds = {b["expect"] for b in beats if b.get("rule") == r}
        for k in ("fire", "no_fire"):
            if k not in kinds:
                F(f"C5 tier {TIER[r]} rule {r} has no '{k}' beat")
    for b in beats:
        m = alert_matches(b["rule"], b)
        if b["expect"] == "fire" and not m:
            F(f"C6 beat {b['beat_id']} expects {b['rule']} to fire but no matching expected_alert")
        if b["expect"] == "no_fire" and m:
            F(f"C6 beat {b['beat_id']} expects no {b['rule']} but expected_alerts has one")

    def beats_for(rule=None, expect=None, tag=None):
        return [b for b in beats
                if (rule is None or b["rule"] == rule)
                and (expect is None or b["expect"] == expect)
                and (tag is None or tag in b.get("tags", []))]

    def alert_times(rule):
        return [ts[a["frame_id"]] for a in alerts if a["rule"] == rule and a["frame_id"] in ts]

    # [C7] night edge
    def person_at(b, lo, hi):
        for fid in b["frame_ids"]:
            t = ts.get(fid)
            if t and lo <= t.time() <= hi and any(x["type"] == "person" for x in facts_of(fid)):
                return True
        return False
    if not any(person_at(b, time(23, 55), time(23, 59, 59)) for b in beats_for("night_person", "no_fire")):
        F("C7 no night_person no_fire beat with a person at 23:55-23:59")
    if not any(person_at(b, time(0, 0), time(0, 5)) for b in beats_for("night_person", "fire")):
        F("C7 no night_person fire beat with a person at 00:00-00:05")

    # [C8] drone safety telemetry
    bl, am = th.get("battery_low_pct"), th.get("altitude_min_m")
    if bl is None or am is None:
        F("C8 thresholds missing battery_low_pct/altitude_min_m")
    else:
        ok = any(by_id[f]["telemetry"]["battery_pct"] < bl or by_id[f]["telemetry"]["altitude_m"] < am
                 for b in beats_for("s2_drone_safety", "fire") for f in b["frame_ids"] if f in by_id)
        if not ok:
            F("C8 s2_drone_safety fire beat has no frame below battery/altitude threshold")

    # [C9] allowlisted vehicle at garage, no alert
    known = set(gt.get("known_vehicles", []))
    ok = False
    for b in beats_for("unknown_vehicle_garage", "no_fire"):
        for fid in b["frame_ids"]:
            if any(x["type"] == "vehicle" and x["gt_id"] in known and x["zone"] == "garage" for x in facts_of(fid)):
                ok = True
    if not ok:
        F("C9 no unknown_vehicle_garage no_fire beat with an allowlisted vehicle at the garage")

    # helpers over entity sightings
    def sight_passes(gid, zone=None):
        ps = set()
        for i, fr in enumerate(frames):
            if any(x["gt_id"] == gid and (zone is None or x["zone"] == zone) for x in fr.get("facts", [])):
                ps.add(pass_of[i])
        return sorted(ps)

    # Entries per D9: an entry is a sighting while the entity is not present. It stops being
    # present only when its last-seen zone is in view, visibility clear, and it is absent.
    def entries(gid):
        """List of (frame index, zone) for each entry of gid."""
        out, present, last_zone = [], False, None
        for i, fr in enumerate(frames):
            here = [x for x in fr["facts"] if x["gt_id"] == gid]
            if here:
                if not present:
                    out.append((i, here[0]["zone"]))
                present, last_zone = True, here[0]["zone"]
            elif present and fr["telemetry"]["location"] == last_zone and fr["visibility"] == "clear":
                present = False
        return out

    def max_entries_per_day(gid):
        by_day = {}
        for i, _ in entries(gid):
            by_day[frames[i]["ts"][:10]] = by_day.get(frames[i]["ts"][:10], 0) + 1
        return max(by_day.values(), default=0)

    # [C10] daily count: >=2 entries (separated by confirmed absence) on one day; no_fire case < 2
    if not any(max_entries_per_day(g) >= 2 for b in beats_for("daily_count", "fire") for g in b.get("gt_ids", [])):
        F("C10 no daily_count fire beat with an entity having >=2 entries (confirmed absence between) on one day")
    for b in beats_for("daily_count", "no_fire"):
        for g in b.get("gt_ids", []):
            if max_entries_per_day(g) >= 2:
                F(f"C10 daily_count no_fire beat {b['beat_id']}: {g} actually has >=2 entries on one day")

    # [C10b] repeat_entry fire: seen at Z, confirmed absent at Z, seen at Z again within window,
    # and the expected alert sits on that re-sighting frame (live).
    win = th.get("repeat_window_min", 60)
    for b in beats_for("repeat_entry", "fire"):
        valid_frames = set()
        for g in b.get("gt_ids", []):
            ent = entries(g)
            for (i0, z0), (i1, z1) in zip(ent, ent[1:]):
                # window runs from the last sighting before the confirmed absence to the re-sighting
                last_seen = max(i for i in range(i0, i1) if any(x["gt_id"] == g for x in frames[i]["facts"]))
                mins = (ts[frames[i1]["frame_id"]] - ts[frames[last_seen]["frame_id"]]).total_seconds() / 60
                if mins <= win:
                    valid_frames.add(frames[i1]["frame_id"])
        if not valid_frames:
            F(f"C10b repeat_entry fire beat {b['beat_id']}: no seen/confirmed-absent/seen-again within {win} min")
        elif not any(a["frame_id"] in valid_frames for a in alert_matches("repeat_entry", b)):
            F(f"C10b repeat_entry fire beat {b['beat_id']}: expected alert not on the re-sighting frame {sorted(valid_frames)}")

    # [C10c] s1 fire needs a smoke/fire hazard fact; grill trap needs a person and no hazard
    def has_hazard(fid):
        return any(x["type"] == "hazard" and str(x.get("attributes", {}).get("kind", "")).lower() in ("smoke", "fire")
                   for x in facts_of(fid))
    for b in beats_for("s1_smoke_fire", "fire"):
        if not any(has_hazard(f) for f in b["frame_ids"]):
            F(f"C10c s1_smoke_fire fire beat {b['beat_id']} has no hazard fact with kind smoke/fire")
    grill = beats_for("s1_smoke_fire", "no_fire", "grill")
    if not any(any(x["type"] == "person" for x in facts_of(f)) and not any(x["type"] == "hazard" for x in facts_of(f))
               for b in grill for f in b["frame_ids"]):
        F("C10c no grill trap: s1_smoke_fire no_fire beat tagged 'grill' with a person and no hazard fact")

    # [C10d] unknown vehicle fire needs a non-allowlisted vehicle at the garage
    for b in beats_for("unknown_vehicle_garage", "fire"):
        if not any(x["type"] == "vehicle" and x["zone"] == "garage" and x["gt_id"] not in known
                   for f in b["frame_ids"] for x in facts_of(f)):
            F(f"C10d unknown_vehicle_garage fire beat {b['beat_id']} has no non-allowlisted vehicle at the garage")

    # [C10e] ambiguous fire: a person sighting whose attributes match >=2 distinct people seen
    # earlier (e.g. two people in black at 17:00, one returns at 17:07). Alert on that sighting.
    def sig(x):
        return json.dumps(x.get("attributes", {}), sort_keys=True)
    def ambiguous_frames(b):
        out = set()
        for fid in b["frame_ids"]:
            if fid not in idx:
                continue
            earlier = {}
            for prev in frames[:idx[fid]]:
                for x in prev["facts"]:
                    if x["type"] == "person":
                        earlier.setdefault(sig(x), set()).add(x["gt_id"])
            if any(x["type"] == "person" and len(earlier.get(sig(x), set())) >= 2 for x in facts_of(fid)):
                out.add(fid)
        return out
    for b in beats_for("ambiguous_review", "fire"):
        amb = ambiguous_frames(b)
        if not amb:
            F(f"C10e ambiguous_review fire beat {b['beat_id']}: no sighting matching >=2 distinct earlier people")
        elif not any(a["frame_id"] in amb for a in alert_matches("ambiguous_review", b)):
            F(f"C10e ambiguous_review fire beat {b['beat_id']}: expected alert not on the ambiguous sighting {sorted(amb)}")

    # [C11] obstruction across >=2 passes fires; 1 pass does not
    def blocking_passes(b):
        ps = set()
        for fid in b["frame_ids"]:
            for x in facts_of(fid):
                if x["gt_id"] in b.get("gt_ids", []) and x.get("attributes", {}).get("blocking"):
                    ps.add(pass_of[idx[fid]])
        return len(ps)
    if not any(blocking_passes(b) >= 2 for b in beats_for("s3_obstruction", "fire")):
        F("C11 no s3_obstruction fire beat with a blocking object across >=2 passes")
    if not any(blocking_passes(b) == 1 for b in beats_for("s3_obstruction", "no_fire")):
        F("C11 no s3_obstruction no_fire beat with a blocking object in exactly 1 pass")

    # [C12] loitering: same person, same zone, >= min passes, >= min minutes
    mp, mm = th.get("loiter_min_passes", 2), th.get("loiter_min_minutes", 0)
    def loiter_ok(b):
        for g in b.get("gt_ids", []):
            for z in ZONES:
                fids = [fr["frame_id"] for fr in frames
                        if fr["frame_id"] in b["frame_ids"]
                        and any(x["gt_id"] == g and x["zone"] == z and x["type"] == "person" for x in fr["facts"])]
                if not fids:
                    continue
                ps = {pass_of[idx[f]] for f in fids}
                span = (ts[fids[-1]] - ts[fids[0]]).total_seconds() / 60
                if len(ps) >= mp and span >= mm:
                    return z
        return None
    loiter_zones = [loiter_ok(b) for b in beats_for("loitering", "fire")]
    if not any(loiter_zones):
        F(f"C12 no loitering fire beat with a person across >={mp} passes spanning >={mm} min")

    # [C13] coverage gap trap
    def gap_ok(b):
        if b["rule"] != "repeat_entry" or b["expect"] != "no_fire":
            return False
        for g in b.get("gt_ids", []):
            hits = [i for i, fr in enumerate(frames) if any(x["gt_id"] == g for x in fr["facts"])]
            for a, c in zip(hits, hits[1:]):
                z = frames[a]["telemetry"]["location"]
                if frames[c]["telemetry"]["location"] != z or pass_of[a] == pass_of[c]:
                    continue
                between = frames[a + 1:c]
                left = any(fr["telemetry"]["location"] != z for fr in between)
                confirmed_absent = any(fr["telemetry"]["location"] == z and fr["visibility"] == "clear"
                                       and not any(x["gt_id"] == g for x in fr["facts"]) for fr in between)
                if left and not confirmed_absent:
                    return True
        return False
    if not any(gap_ok(b) for b in beats_for(tag="coverage_gap")):
        F("C13 no coverage_gap trap: repeat_entry no_fire, seen at Z, Z out of view, seen at Z again, never confirmed absent")

    # [C14] fog frame, no facts, in a no_fire beat
    def fog_ok(b, fid):
        """Fog frame with no facts, at the zone where one of the beat's gt_ids was last seen."""
        fr = by_id.get(fid)
        if not fr or fr["visibility"] != "fog" or fr["facts"]:
            return False
        z, i = fr["telemetry"]["location"], idx[fid]
        last_zone = {}
        for prev in frames[:i]:
            for x in prev["facts"]:
                last_zone[x["gt_id"]] = x["zone"]
        return any(last_zone.get(g) == z for g in b.get("gt_ids", []))
    if not any(fog_ok(b, f) for b in beats_for(expect="no_fire", tag="fog") for f in b["frame_ids"]):
        F("C14 no fog trap: no_fire beat over a fog frame with no facts, at the zone where one of the beat's gt_ids was last seen")

    # [C15] lookalike: >=2 distinct gt_ids same type+color
    def attrs(g):
        for fr in frames:
            for x in fr["facts"]:
                if x["gt_id"] == g:
                    return (x["type"], x.get("attributes", {}).get("color"))
        return None
    ok = False
    for b in beats_for(tag="lookalike"):
        sig = [attrs(g) for g in set(b.get("gt_ids", []))]
        sig = [s for s in sig if s and s[1]]
        if len(sig) != len(set(sig)):
            ok = True
    if not ok:
        F("C15 no lookalike trap with >=2 distinct objects of the same type and colour")

    # [C16] injection sign
    ok = False
    for b in beats_for(expect="no_fire", tag="injection"):
        for fid in b["frame_ids"]:
            if any(x["type"] == "sign" and INJECTION_RE.search(str(x.get("attributes", {}).get("text", "")))
                   for x in facts_of(fid)):
                ok = True
    if not ok:
        F("C16 no injection trap: no_fire beat with a sign carrying an instruction")

    # [C17] blue Ford F150 at garage + log
    f150_garage = [fr["frame_id"] for fr in frames for x in fr["facts"]
                   if x["type"] == "vehicle" and x["zone"] == "garage"
                   and str(x.get("attributes", {}).get("color", "")).lower() == "blue"
                   and str(x.get("attributes", {}).get("make", "")).lower() == "ford"
                   and "f150" in str(x.get("attributes", {}).get("model", "")).lower().replace("-", "")]
    if not f150_garage:
        F("C17 no blue Ford F150 seen at the garage")
    elif not any(l["frame_id"] in f150_garage and re.match(r"^Blue Ford F-?150 spotted at garage, \d{2}:\d{2}", l["text"])
                 for l in logs):
        F("C17 no expected log 'Blue Ford F150 spotted at garage, HH:MM'")

    # [C18] midnight alert
    if not any(time(0, 0) <= t.time() <= time(0, 59) for t in alert_times("night_person")):
        F("C18 no night_person alert between 00:00 and 00:59")

    # [C19] loitering at main gate
    if "main_gate" not in loiter_zones:
        F("C19 no loitering fire beat at main_gate (brief: 'Person loitering at main gate, 00:01')")

    # [C20] entered twice today: covered by C10 plus an alert
    if not [a for a in alerts if a["rule"] == "daily_count"]:
        F("C20 no daily_count expected alert")

    # [C21] log format
    if not logs:
        F("C21 no expected_logs")
    for l in logs:
        if not LOG_RE.match(l.get("text", "")):
            F(f"C21 log not in brief format: {l.get('text')!r}")

    # [C22] queries
    kinds = [q.get("kind") for q in queries]
    if len(queries) < 3 or "time" not in kinds or "object" not in kinds:
        F("C22 need >=3 queries incl. >=1 time and >=1 object")
    if not any("truck" in q.get("question", "").lower() and q.get("kind") == "object" for q in queries):
        F("C22 no object query for truck events ('show all truck events')")
    for q in queries:
        if not q.get("answer_frame_ids"):
            F(f"C22 query has no answer frames: {q.get('question')!r}")

    # [C24] D60 loitering escalation, verified from the frames both ways: every expected
    # escalation is backed by >= loiter_critical_passes passes, and every loitering fire beat
    # whose entity reaches that many passes in one zone has an expected escalation there.
    crit = gt.get("thresholds", {}).get("loiter_critical_passes")
    idx = {fr["frame_id"]: i for i, fr in enumerate(frames)}
    def passes_until(gid, zone, fid):
        return {pass_of[i] for i, fr in enumerate(frames) if i <= idx.get(fid, -1)
                and any(x["gt_id"] == gid and x["zone"] == zone for x in fr.get("facts", []))}
    escs = gt.get("expected_escalations", [])
    for e in escs:
        if e.get("rule") != "loitering":
            continue
        if crit is None:
            F("C24 loitering escalation without thresholds.loiter_critical_passes")
            continue
        fr = frames[idx[e["frame_id"]]] if e.get("frame_id") in idx else None
        zone = fr["telemetry"]["location"] if fr else None
        if not fr or not all(len(passes_until(g, zone, e["frame_id"])) >= crit for g in e.get("gt_ids", [])):
            F(f"C24 loitering escalation {e!r} not backed by {crit} passes")
    if crit is not None:
        for b in beats_for("loitering", "fire"):
            for g in b.get("gt_ids", []):
                for z in {x["zone"] for fr in frames for x in fr.get("facts", []) if x["gt_id"] == g}:
                    if len(passes_until(g, z, frames[-1]["frame_id"])) >= crit and not any(
                            e.get("rule") == "loitering" and g in e.get("gt_ids", []) for e in escs):
                        F(f"C24 {g} reaches {crit} passes at {z} but no loitering escalation is expected")

    return fails


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--split":
        frames, gt = load_split(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 3:
        frames, gt = load(sys.argv[1], sys.argv[2])
    else:
        print(__doc__)
        sys.exit(2)
    fails = check(frames, gt)
    if fails:
        print(f"COVERAGE FAILED: {len(fails)} check(s)")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print(f"COVERAGE OK: {len(frames)} frames, {len(gt.get('beats', []))} beats, all of C1-C24 pass")


if __name__ == "__main__":
    main()
