#!/usr/bin/env bash
# Self-test for coverage_check.py: the example must pass; each mutation must fail.
set -u
D=$(cd "$(dirname "$0")" && pwd); C="$D/../coverage_check.py"; T=$(mktemp -d)
python3 "$C" "$D/frames.jsonl" "$D/ground_truth.json" || { echo "SELFTEST FAIL: example should pass"; exit 1; }
cp "$D/frames.jsonl" "$D/ground_truth.json" "$T/"
for m in c10_gap_counts_twice c10b_no_absence c10b_alert_wrong_frame c10c_no_hazard c10c_no_grill c10d_known_van c10e_not_twins c1_bad_type c1_no_visibility c14_fog_wrong_zone; do
  mkdir -p "$T/$m"; python3 "$D/mutations.py" "$T" "$m" "$T/$m"
  if python3 "$C" "$T/$m/frames.jsonl" "$T/$m/ground_truth.json" >/dev/null; then echo "SELFTEST FAIL: $m not caught"; exit 1; fi
  echo "caught: $m"
done
# Split mode (D48): a clean split must pass; a frame that leaks ground truth must fail.
S="$T/split"; python3 "$D/../split_streams.py" "$D/frames.jsonl" "$D/ground_truth.json" "$S" >/dev/null
python3 "$C" --split "$S/input" "$S/ground_truth" >/dev/null || { echo "SELFTEST FAIL: split should pass"; exit 1; }
sed -i '1s/"caption"/"visibility": "clear", "caption"/' "$S/input/frames.jsonl"
if python3 "$C" --split "$S/input" "$S/ground_truth" >/dev/null 2>&1; then echo "SELFTEST FAIL: leak not caught"; exit 1; fi
echo "caught: split_leak"
python3 "$D/../split_streams.py" "$D/frames.jsonl" "$D/ground_truth.json" "$S" >/dev/null
python3 -c "import json,sys; p=sys.argv[1]; a=json.load(open(p)); a['vehicles'][0]={}; json.dump(a,open(p,'w'))" "$S/input/allowlist.json"
if python3 "$C" --split "$S/input" "$S/ground_truth" >/dev/null 2>&1; then echo "SELFTEST FAIL: loose allowlist not caught"; exit 1; fi
echo "caught: loose_allowlist"
# D57: a second expected alert inside one episode must fail [C23].
mkdir -p "$T/dup"; cp "$D/frames.jsonl" "$T/dup/"
python3 -c "
import json,sys; g=json.load(open(sys.argv[1]))
a=g['expected_alerts'][0]; b=next(b for b in g['beats'] if b['expect']=='fire' and b['rule']==a['rule'] and a['frame_id'] in b['frame_ids'])
g['expected_alerts'].append(dict(a, frame_id=b['frame_ids'][-1])); json.dump(g, open(sys.argv[2],'w'))" "$D/ground_truth.json" "$T/dup/ground_truth.json"
if python3 "$C" "$T/dup/frames.jsonl" "$T/dup/ground_truth.json" >/dev/null; then echo "SELFTEST FAIL: duplicate episode alert not caught"; exit 1; fi
echo "caught: duplicate_episode_alert"
# D60: the generated scenario must pass, and fail once its loitering escalation is removed [C24].
G="$D/../generated"; python3 "$C" "$G/frames_captioned.jsonl" "$G/ground_truth.json" >/dev/null || { echo "SELFTEST FAIL: generated should pass"; exit 1; }
python3 -c "
import json,sys; g=json.load(open(sys.argv[1])); g['expected_escalations']=[]; json.dump(g, open(sys.argv[2],'w'))" "$G/ground_truth.json" "$T/noesc.json"
if python3 "$C" "$G/frames_captioned.jsonl" "$T/noesc.json" >/dev/null; then echo "SELFTEST FAIL: missing escalation not caught"; exit 1; fi
echo "caught: missing_escalation"
echo "SELFTEST OK"
