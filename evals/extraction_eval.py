"""Extraction eval (D8): completeness, faithfulness, object precision, visibility, recall at FPR,
latency. Scored against evals/thresholds.toml; the cutoff is chosen on dev, scored on held-out.

Only the eval harness reads ground truth (D52). Usage: python -m evals.extraction_eval
"""

import json
import statistics
import tomllib
from pathlib import Path

from evals import metrics
from perimeter_watch import config, extraction_cache, ingest, paths, rebuild, store

GT_DIR = paths.REPO_ROOT / "data" / "scenario" / "ground_truth"
THRESHOLDS = paths.REPO_ROOT / "evals" / "thresholds.toml"


def _db():
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    rebuild.rebuild(conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION)
    return conn


def _load(conn):
    facts = {}
    with open(GT_DIR / "frame_facts.jsonl") as f:
        for line in f:
            r = json.loads(line)
            facts[r["frame_id"]] = r
    extracted = {r["frame_id"]: dict(r) for r in conn.execute("SELECT * FROM frame_extractions")}
    obs = {}
    for r in conn.execute("SELECT * FROM observations ORDER BY observation_id"):
        obs.setdefault(r["frame_id"], []).append(
            {"object_type": r["object_type"], "confidence": r["confidence"],
             "attributes": json.loads(r["attributes"])}
        )  # fmt: skip
    return facts, extracted, obs


def _split_scores(ids, facts, extracted, obs, raw, captions, cutoff=None) -> dict:
    ids = [i for i in ids if i in extracted]
    keep = lambda o: cutoff is None or o["confidence"] >= cutoff  # noqa: E731
    frames = {i: (facts[i]["facts"], [o for o in obs.get(i, []) if keep(o)]) for i in ids}
    comp = metrics.completeness(frames)
    prec = metrics.object_precision(frames)
    faith = [metrics.faithfulness(captions[i], raw[i]) for i in ids]
    faith = (sum(a for a, _ in faith), sum(b for _, b in faith))
    vis_ok = sum(
        (facts[i]["visibility"] == "clear") == (extracted[i]["visibility"] == "clear") for i in ids
    )
    pos, neg = [], []
    for i in ids:
        gt, ex = facts[i]["facts"], obs.get(i, [])
        if gt:
            pairs = metrics.pair_objects(gt, ex)
            pos += [ex[pairs[g]]["confidence"] if g in pairs else None for g in range(len(gt))]
        else:
            neg.append(max((o["confidence"] for o in ex), default=None))
    lat = sorted(extracted[i]["latency_s"] for i in ids if extracted[i]["latency_s"] is not None)

    def rate(k_n):
        k, n = k_n
        return {"value": round(k / n, 3) if n else None, "k": k, "n": n,
                "wilson95": [round(x, 3) for x in metrics.wilson(k, n)]}  # fmt: skip

    return {
        "frames": len(ids),
        "completeness": rate(comp),
        "faithfulness": rate(faith),
        "object_precision": rate(prec),
        "visibility_accuracy": rate((vis_ok, len(ids))),
        "fog_poor": all(
            extracted[i]["visibility"] == "poor" for i in ids if facts[i]["visibility"] != "clear"
        ),
        "pos": pos,
        "neg": neg,
        "latency_s": {
            "p50": round(statistics.median(lat), 2) if lat else None,
            "p95": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 2) if lat else None,
        },
    }


def main() -> None:
    th = tomllib.load(open(THRESHOLDS, "rb"))
    conn = _db()
    facts, extracted, obs = _load(conn)
    captions = {f["frame_id"]: f["caption"] for f in ingest.read_frames(paths.FRAMES)}
    raw = {
        r["frame_id"]: r["output"] for r in extraction_cache.load(paths.EXTRACTION_CACHE).values()
    }
    dev = set(th["subset"]["dev"])
    held = [i for i in sorted(facts) if i not in dev]
    report = {"model": config.EXTRACTION_MODEL, "prompt_version": config.PROMPT_VERSION,
              "missing_frames": sorted(set(facts) - set(extracted))}  # fmt: skip
    d = _split_scores(sorted(dev), facts, extracted, obs, raw, captions)
    ops = {}
    for name, target in (("fpr_2pct", 0.02), ("fpr_5pct", 0.05)):
        op = metrics.operating_point(d["pos"], d["neg"], target)
        ops[name] = {"cutoff": op[0], "dev_recall": op[1], "dev_fpr": op[2]} if op else None
    report["dev"] = d
    report["operating_points"] = ops
    if any(i in extracted for i in held):
        h = _split_scores(held, facts, extracted, obs, raw, captions)
        for op in ops.values():
            if op:
                r, f = metrics.rates_at(h["pos"], h["neg"], op["cutoff"])
                op["heldout_recall"], op["heldout_fpr"] = round(r, 3), round(f, 3)
        report["heldout"] = h
    for split in ("dev", "heldout"):
        if split in report:
            report[split].pop("pos"), report[split].pop("neg")
    t = th["extraction"]
    report["thresholds"] = t | th["extraction"]["operating_points"]
    print(json.dumps(report, indent=1, default=str))
    out = paths.REPO_ROOT / "evals" / "results"
    out.mkdir(exist_ok=True)
    Path(out / f"extraction_{config.PROMPT_VERSION}.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
