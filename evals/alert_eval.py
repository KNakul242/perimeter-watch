"""Alert eval (D8): pooled precision/recall, life-safety recall, false alerts per day,
escalations, rule time p95. Scored against evals/thresholds.toml. Dev-set scores (D56).

Matching: an alert opening matches an expected alert with the same rule at the same frame;
for S2 any opening from the previous frame's time up to the expected frame's time counts (D53).
A second alert in an open episode is a separate opening, so it counts as a false positive (D57).
Usage: python -m evals.alert_eval
"""

import json
import tomllib
from datetime import datetime

from perimeter_watch import config, ingest, paths, rebuild, store

GT = paths.REPO_ROOT / "data" / "scenario" / "ground_truth" / "ground_truth.json"


def _window(exp: dict, frame_ts: dict[int, str]) -> tuple[str, str]:
    end = frame_ts[exp["frame_id"]]
    if exp["rule"] != "s2_drone_safety":
        return end, end
    earlier = [ts for fid, ts in frame_ts.items() if ts < end]
    return (max(earlier) if earlier else end), end


def match(expected: list[dict], got: list[dict], frame_ts: dict[int, str]):
    tp, fn, used = [], [], set()
    for exp in expected:
        lo, hi = _window(exp, frame_ts)
        hit = next(
            (i for i, a in enumerate(got) if i not in used and a["rule"] == exp["rule"]
             and lo <= a["opened_ts"] <= hi
             and (exp["rule"] == "s2_drone_safety" or a["opened_frame_id"] == exp["frame_id"])),
            None,
        )  # fmt: skip
        if hit is None:
            fn.append(exp)
        else:
            used.add(hit)
            tp.append((exp, got[hit]))
    fp = [a for i, a in enumerate(got) if i not in used]
    return tp, fn, fp


def main() -> None:
    th = tomllib.load(open(paths.REPO_ROOT / "evals" / "thresholds.toml", "rb"))
    gt = json.loads(GT.read_text())
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    rebuild_counts = rebuild.rebuild(
        conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION
    )
    frame_ts = {r["frame_id"]: r["ts"] for r in conn.execute("SELECT frame_id, ts FROM frames")}
    got = [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY opened_ts, alert_id")]
    tp, fn, fp = match(gt["expected_alerts"], got, frame_ts)
    life = th["alerts"]["life_safety_rules"]
    life_exp = [e for e in gt["expected_alerts"] if e["rule"] in life]
    life_tp = [t for t in tp if t[0]["rule"] in life]
    span_days = (
        datetime.fromisoformat(max(frame_ts.values()))
        - datetime.fromisoformat(min(frame_ts.values()))
    ).total_seconds() / 86400
    esc = []
    for e in gt["expected_escalations"]:
        ok = any(a["rule"] == e["rule"] and a["escalated_frame_id"] == e["frame_id"]
                 and a["severity"] == e["severity"] for a in got)  # fmt: skip
        esc.append({**e, "found": ok})
    sev_ok = sum(a["opened_severity"] == e["severity"] for e, a in tp)
    report = {
        "expected": len(gt["expected_alerts"]),
        "raised": len(got),
        "recall": round(len(tp) / len(gt["expected_alerts"]), 3),
        "precision": round(len(tp) / len(got), 3) if got else None,
        "life_safety_recall": f"{len(life_tp)}/{len(life_exp)}",
        "false_alerts": len(fp),
        "scenario_days": round(span_days, 2),
        "false_alerts_per_day": round(len(fp) / span_days, 2),
        "severity_correct_on_tp": f"{sev_ok}/{len(tp)}",
        "escalations": esc,
        "missed": [(e["rule"], e["frame_id"]) for e in fn],
        "false_positives": [
            (a["rule"], a["opened_frame_id"], a["opened_ts"][11:16], a["message"]) for a in fp
        ],  # fmt: skip
        "rule_step_ms_p95": rebuild_counts["rule_step_ms_p95"],
        "rule_step_ms_max_allowed": th["latency"]["rule_time_p95_ms_max"],
        "rebuild": rebuild_counts,
        "thresholds": th["alerts"],
    }
    print(json.dumps(report, indent=1))
    out = paths.REPO_ROOT / "evals" / "results"
    out.mkdir(exist_ok=True)
    (out / "alerts.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
