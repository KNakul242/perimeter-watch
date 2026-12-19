"""Phase 7 experiments (D21, D28, D39). Offline, no LLM. Dev-set (D56).
1. Confidence histogram, then a sweep of the rules' confidence cutoff: alert P/R per cutoff.
2. Rule change + replay: loitering minimum minutes 10 -> 20, rebuilt from frames, alerts diffed.
3. Latency: extraction per frame (from the cache) + rule time per step.
Usage: python -m evals.experiments
"""

import collections
import dataclasses
import json

from evals import alert_eval
from perimeter_watch import config, extraction_cache, ingest, paths, rebuild, store

OUT = paths.REPO_ROOT / "evals" / "results"
GT = json.loads(alert_eval.GT.read_text())


def _replay():
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    counts = rebuild.rebuild(
        conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION
    )
    return conn, counts


def _score(conn):
    frame_ts = {r["frame_id"]: r["ts"] for r in conn.execute("SELECT frame_id, ts FROM frames")}
    got = [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY opened_ts, alert_id")]
    tp, fn, fp = alert_eval.match(GT["expected_alerts"], got, frame_ts)
    return {"tp": len(tp), "fn": len(fn), "fp": len(fp),
            "recall": round(len(tp) / len(GT["expected_alerts"]), 3),
            "precision": round(len(tp) / len(got), 3) if got else None,
            "missed": [(e["rule"], e["frame_id"]) for e in fn]}  # fmt: skip


def sweep() -> dict:
    conn, _ = _replay()
    confs = [r[0] for r in conn.execute("SELECT confidence FROM observations")]
    hist = dict(sorted(collections.Counter(round(c, 2) for c in confs).items()))
    original = dict(config.RULE_MIN_CONFIDENCE)
    rows = []
    try:
        for cut in [0.0, 0.5, 0.85, 0.9, 0.91, 0.95, 0.96, 1.0]:
            config.RULE_MIN_CONFIDENCE["default"] = cut
            c, _ = _replay()
            rows.append({"cutoff": cut, **_score(c)})
    finally:
        config.RULE_MIN_CONFIDENCE.clear()
        config.RULE_MIN_CONFIDENCE.update(original)
    return {"confidence_histogram": hist, "n_observations": len(confs), "sweep": rows}


def rule_change() -> dict:
    cols = "rule, episode_key, severity, opened_severity, opened_ts, escalated_ts"
    before_conn, _ = _replay()
    before = [dict(r) for r in before_conn.execute(f"SELECT {cols} FROM alerts ORDER BY alert_id")]
    original = config.THRESHOLDS
    try:
        config.THRESHOLDS = dataclasses.replace(original, loiter_min_minutes=20)
        after_conn, _ = _replay()
        after = [
            dict(r) for r in after_conn.execute(f"SELECT {cols} FROM alerts ORDER BY alert_id")
        ]
        score_after = _score(after_conn)
    finally:
        config.THRESHOLDS = original
    key = lambda a: (a["rule"], a["opened_ts"], a["opened_severity"], a["escalated_ts"])  # noqa: E731
    b, a = {key(x) for x in before}, {key(x) for x in after}
    return {"change": "loiter_min_minutes 10 -> 20",
            "removed": sorted(b - a), "added": sorted(a - b),
            "score_before": _score(before_conn), "score_after": score_after}  # fmt: skip


def latency() -> dict:
    recs = [r for r in extraction_cache.load(paths.EXTRACTION_CACHE).values()
            if r["key"].endswith(f"{config.EXTRACTION_MODEL}:{config.PROMPT_VERSION}")]  # fmt: skip
    lat = sorted(r["latency_s"] for r in recs)
    _, counts = _replay()
    pct = lambda xs, p: xs[min(len(xs) - 1, int(p * len(xs)))]  # noqa: E731
    return {
        "extraction_frames": len(lat),
        "extraction_s_p50": pct(lat, 0.5), "extraction_s_p95": pct(lat, 0.95),
        "rule_step_ms_p50": counts["rule_step_ms_p50"],
        "rule_step_ms_p95": counts["rule_step_ms_p95"],
        "end_to_end_s_p95": round(pct(lat, 0.95) + counts["rule_step_ms_p95"] / 1000, 3),
        "budget_s": 1.0,
    }  # fmt: skip


def plot(sw: dict) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10, 3.8))
    h = sw["confidence_histogram"]
    ax1.bar([str(k) for k in h], list(h.values()), color="#4C72B0")
    ax1.set(title="Extractor self-reported confidence", xlabel="confidence", ylabel="observations")
    rows = sw["sweep"]
    ax2.plot([r["cutoff"] for r in rows], [r["recall"] for r in rows], "o-", label="recall")
    ax2.plot([r["cutoff"] for r in rows], [r["precision"] or 0 for r in rows], "s--",
             label="precision")  # fmt: skip
    ax2.set(title="Alert P/R vs rule confidence cutoff (dev-set)", xlabel="cutoff",
            ylim=(-0.05, 1.05))  # fmt: skip
    ax2.legend()
    fig.tight_layout()
    fig.savefig(OUT / "confidence_sweep.png", dpi=150)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    sw = sweep()
    plot(sw)
    report = {"sweep": sw, "rule_change": rule_change(), "latency": latency()}
    (OUT / "experiments.json").write_text(json.dumps(report, indent=1, default=str))
    print(json.dumps(report, indent=1, default=str))


if __name__ == "__main__":
    main()
