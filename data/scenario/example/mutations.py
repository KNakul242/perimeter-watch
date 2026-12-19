import json, sys
src, name, out = sys.argv[1], sys.argv[2], sys.argv[3]
fr = [json.loads(l) for l in open(src+"/frames.jsonl")]
gt = json.load(open(src+"/ground_truth.json"))
I = {f["frame_id"]: f for f in fr}
B = {b["beat_id"]: b for b in gt["beats"]}
if name == "c10_gap_counts_twice":   # daily_count fire on the coverage-gap truck only
    B["B2d"]["gt_ids"] = ["truck2"]; B["B2d"]["frame_ids"] = [9, 11]
    gt["expected_alerts"].append({"rule": "daily_count", "frame_id": 11, "gt_ids": ["truck2"]})
if name == "c10b_no_absence":        # remove the confirmed-absence frame 6 (gate empty)
    I[6]["telemetry"]["location"] = "garage"
if name == "c10b_alert_wrong_frame":
    for a in gt["expected_alerts"]:
        if a["rule"] == "repeat_entry": a["frame_id"] = 4
    B["B2"]["frame_ids"] = [4, 6, 8]
if name == "c10c_no_hazard":
    I[7]["facts"] = [{"gt_id": "smoke1", "type": "person", "zone": "back_perimeter", "attributes": {}}]
if name == "c10c_no_grill":
    B["B8n"]["tags"] = []
if name == "c10d_known_van":
    gt["known_vehicles"].append("van")
if name == "c10e_not_twins":
    I[24]["facts"][1]["attributes"]["top"] = "white"
if name == "c1_bad_type":
    I[7]["facts"][0]["type"] = "smoke"
if name == "c1_no_visibility":
    del I[3]["visibility"]
if name == "c14_fog_wrong_zone":
    I[23]["telemetry"]["location"] = "back_perimeter"; I[23]["ts"] = "2026-12-19T00:21:00"
with open(out+"/frames.jsonl","w") as f:
    for x in fr: f.write(json.dumps(x)+"\n")
json.dump(gt, open(out+"/ground_truth.json","w"))
