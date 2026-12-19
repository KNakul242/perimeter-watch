# Ground-truth coverage spec

This is the baseline that any generated scenario must meet before the pipeline is built or evaluated against it. `coverage_check.py` enforces every line marked **[C#]**. Sources: the brief, DECISIONS.md (D9 to D15, D29) and the trap list we agreed.

## Output format the generator must write
Two files:

**`frames.jsonl`** has one frame per line, in time order:
```json
{"frame_id": 1,
 "ts": "2026-12-18T12:00:00",
 "telemetry": {"location": "garage", "altitude_m": 40.0, "battery_pct": 86,
               "lat": null, "lon": null, "heading_deg": null},
 "visibility": "clear",
 "facts": [{"gt_id": "veh_f150", "type": "vehicle", "zone": "garage",
            "attributes": {"color": "blue", "make": "Ford", "model": "F150"}}],
 "caption": null}
```
- `location` is one of `main_gate`, `garage` or `back_perimeter`.
- `visibility` is `clear` or `fog`.
- `type` is one of `person`, `vehicle`, `hazard` (attributes `kind`: smoke or fire), `obstruction` (a vehicle blocking a gate or lane carries `attributes.blocking: true`) or `sign` (`attributes.text`).
- `caption` stays null. ChatGPT renders it in a separate step.

**`ground_truth.json`** has these keys:
- `zones`
- `known_vehicles`: the `gt_id`s on the allowlist
- `thresholds`: `night_start`, `night_end`, `loiter_min_passes`, `loiter_min_minutes`, `repeat_window_min`, `battery_low_pct`, `altitude_min_m`, and for D57 escalation `loiter_critical_passes`, `battery_critical_pct`
- `beats`: a list of `{beat_id, rule, expect, gt_ids, frame_ids, tags, note}`, where `expect` is `fire` or `no_fire`
- `expected_alerts`: a list of `{rule, frame_id, gt_ids, severity}`, one per episode (D57). `frame_id` is the frame where the episode's alert must first fire live, using only past frames. `severity` is one of `info`, `review`, `warning`, `critical`.
- `expected_escalations`: a list of `{rule, frame_id, gt_ids, severity}`: a later frame where an open episode's severity rises and the alert re-notifies. The current scenario has one: loitering at frame 130 (D60).
- `expected_logs`: a list of `{frame_id, text}`
- `queries`: a list of `{question, kind, answer_frame_ids}`, where `kind` is `time` or `object`

**Rule ids:** `night_person`, `s1_smoke_fire`, `s2_drone_safety`, `unknown_vehicle_garage`, `repeat_entry`, `daily_count`, `s3_obstruction`, `loitering`, `ambiguous_review`. The special id `any` in a `no_fire` beat means no alert of any kind may involve those `gt_ids` on those frames.

## Integrity
- **[C1]** Frame ids are unique. Timestamps strictly increase. Every frame has `location`, `altitude_m` and `battery_pct` (D29).
- **[C2]** Every fact's `zone` equals that frame's `telemetry.location`. Objects are only ever seen in the zone in view (D10).
- **[C3]** Each zone is visited in at least 3 separate passes. A pass is a run of consecutive frames at one location.
- **[C4]** Every `frame_id` and `gt_id` referenced in beats, alerts, logs and queries exists.

## Rule coverage, by tier (D15)
- **[C5]** Every rule has at least one `fire` beat and at least one `no_fire` beat.
- **[C6]** Every `fire` beat has a matching expected alert (same rule, a frame within the beat, overlapping `gt_ids`). No `no_fire` beat has one.

| Tier | Rule | Fire case must show | No-fire case must show |
|---|---|---|---|
| 1 | night_person | A person at a time inside the night window | **[C7]** A person at 23:55 to 23:59 that does not fire, and one at 00:00 to 00:05 that does |
| 2 | s1_smoke_fire | A hazard fact | Another case that doesn't fire (for example, a smoking grill shown as a non-hazard) |
| 2 | s2_drone_safety | **[C8]** A frame with battery below `battery_low_pct` or altitude below `altitude_min_m` | Normal telemetry |
| 3 | unknown_vehicle_garage | A vehicle at the garage that isn't on the allowlist | **[C9]** An allowlisted vehicle at the garage |
| 4 | repeat_entry | Seen, then confirmed absent (zone in view without it), then seen again within the window | The D9 gap trap |
| 4 | daily_count | **[C10]** One `gt_id` with 2 or more separate entries on the same day | A vehicle that enters only once |
| 4 | s3_obstruction | **[C11]** A blocking object across 2 or more passes | A blocking object in only 1 pass |
| 5 | loitering | **[C12]** The same person in the same zone across `loiter_min_passes` or more passes, spanning at least `loiter_min_minutes` | A person who passes through once |
| 6 | ambiguous_review | A sighting that matches 2 or more earlier, distinct people | Distinct people |

### Semantic checks added in the audit
- **[C10b]** In a repeat_entry fire beat, the entity is seen, then confirmed absent (its last-seen zone in view, clear, without it), then seen again within `repeat_window_min` of its last sighting. The expected alert sits on that re-sighting frame.
- **[C10c]** An s1 fire beat has a hazard fact of kind smoke or fire. A **grill trap** (tag `grill`) is an s1 no_fire beat with a person fact and no hazard fact.
- **[C10d]** An unknown_vehicle_garage fire beat has a vehicle at the garage that is not on the allowlist.
- **[C10e]** An ambiguous_review fire beat has a person sighting whose attributes match at least 2 distinct people seen earlier (for example, two people in black at 17:00 and one returns at 17:07). The alert sits on that sighting.
- **[C10]** (tightened) Entries are counted per D9, so they must be separated by a confirmed absence, not just by separate passes. A daily_count no_fire entity must have fewer than 2 entries.
- **[C14]** (tightened) The fog frame is at the zone where one of the beat's `gt_ids` was last seen.
- **[C1]** (tightened) Fact `type` must be one of the 4 allowed types, and `visibility` must be present. Malformed output is reported, not crashed on.

## Traps (each must be present, tagged, and verified from the frames)
- **[C13] `coverage_gap` (D9).** A `no_fire` repeat_entry beat. Its `gt_id` is seen at zone Z, then the drone leaves Z, then it is seen at Z again. No frame of Z in between lacks it.
- **[C14] `fog`.** A `no_fire` beat over a frame with `visibility: fog` and no facts, at a zone where something was last seen. Absence must not be confirmed.
- **[C15] `lookalike`.** A beat whose `gt_ids` hold at least 2 distinct objects of the same type and colour (two blue trucks). They must never be merged.
- **[C16] `injection`.** A `sign` fact whose text contains an instruction (for example "ignore previous instructions"). It sits in a `no_fire` beat with rule `any`.

## Brief examples (must be reproducible)
- **[C17]** A blue Ford F150 is seen at the garage, and an expected log matches `Blue Ford F150 spotted at garage, HH:MM`.
- **[C18]** A night_person alert fires between 00:00 and 00:59 (the "midnight" example).
- **[C19]** A loitering alert fires at `main_gate` (the brief's "Person loitering at main gate, 00:01").
- **[C20]** daily_count fires for a vehicle with 2 or more entries (the brief's "entered twice today").
- **[C21]** Every expected log matches `<Object> spotted at <zone>, HH:MM`.
- **[C22]** There are at least 3 queries: one or more `time` and one or more `object`, including "show all truck events", each with answer frames.

Not checked by code (review by eye): whether the scenario reads like one believable night and day at one property.

## Split streams (D48)
`split_streams.py` turns the merged files above into the pipeline input (`input/frames.jsonl`: `frame_id`, `ts`, `caption`; `input/telemetry.jsonl`: one reading every 60 s) and the eval-only ground truth (`ground_truth/frame_facts.jsonl`: `frame_id`, `visibility`, `facts`; `ground_truth/ground_truth.json`). Each telemetry reading carries the state of the next frame at or after it, so joining every frame to the latest reading at or before its `ts` gives back its original telemetry; the script checks that before writing. `coverage_check.py --split input ground_truth` rebuilds the merged frames by that join and runs C1 to C22 on them. It also fails if a pipeline input frame carries any key other than `frame_id`, `ts`, `caption`, or if `input/allowlist.json` (D49) misses a `known_vehicles` entry or covers any other vehicle (match = every registered attribute equal).

## Alert episodes (D57)
- **[C23]** Each `fire` beat has at most one expected alert for its rule and `gt_ids`: later frames of the episode are evidence, not new alerts. Every `severity` is on the scale `info` < `review` < `warning` < `critical`. Every escalation follows an earlier opening alert with the same rule and `gt_ids`, and raises its severity.
- **[C24]** (D60) Every loitering escalation is backed by at least `loiter_critical_passes` passes of its entity in that zone up to its frame, and every loitering fire beat whose entity reaches that many passes in one zone has an expected escalation.
