"""Extraction metrics (D8) under the pre-registered matching rule in evals/thresholds.toml."""

import math

from perimeter_watch.normalize import normalize


def attr_matches(key: str, gt_value, extracted: str) -> bool:
    if key == "blocking":
        return bool(gt_value) and extracted == "true"
    gt = str(gt_value)
    if key == "activity":
        gt = gt.split(",")[0]
    want = normalize(key, gt).lower().split()
    have = normalize(key, extracted).lower().split()
    return bool(want) and all(t in have for t in want)


def _score(gt: dict, ob: dict) -> int:
    return sum(
        1
        for k, v in gt["attributes"].items()
        if k in ob["attributes"] and attr_matches(k, v, ob["attributes"][k]["value"])
    )


def pair_objects(gt_objs: list[dict], ex_objs: list[dict]) -> dict[int, int]:
    """GT index -> extracted index; same type, one-to-one, greedy by most matching attributes."""
    cands = sorted(
        (
            (-_score(g, e), gi, ei)
            for gi, g in enumerate(gt_objs)
            for ei, e in enumerate(ex_objs)
            if g["type"] == e["object_type"]
        )
    )
    pairs, used = {}, set()
    for _, gi, ei in cands:
        if gi not in pairs and ei not in used:
            pairs[gi] = ei
            used.add(ei)
    return pairs


def completeness(frames: dict) -> tuple[int, int]:
    """(matched attributes, GT attributes) over frames {id: (gt_objs, extracted_objs)}."""
    hit = total = 0
    for gt_objs, ex_objs in frames.values():
        pairs = pair_objects(gt_objs, ex_objs)
        for gi, g in enumerate(gt_objs):
            total += len(g["attributes"])
            if gi in pairs:
                hit += _score(g, ex_objs[pairs[gi]])
    return hit, total


def object_precision(frames: dict) -> tuple[int, int]:
    matched = total = 0
    for gt_objs, ex_objs in frames.values():
        matched += len(pair_objects(gt_objs, ex_objs))
        total += len(ex_objs)
    return matched, total


def faithfulness(caption: str, raw_output: dict) -> tuple[int, int]:
    """(faithful items, items) on the model's raw output: objects and attributes (D8)."""
    ok = total = 0
    for o in raw_output["observations"]:
        total += 1
        ok += o["span"] in caption
        for a in o["attributes"]:
            total += 1
            ok += (
                bool(a["span"]) and a["span"] in caption and a["value"].lower() in a["span"].lower()
            )
    return ok, total


def rates_at(
    pos: list[float | None], neg: list[float | None], cutoff: float
) -> tuple[float, float]:
    """pos: confidence of each GT object's paired detection (None = missed).
    neg: max object confidence in each fact-less frame (None = no object)."""
    recall = sum(c is not None and c >= cutoff for c in pos) / len(pos) if pos else 0.0
    fpr = sum(c is not None and c >= cutoff for c in neg) / len(neg) if neg else 0.0
    return recall, fpr


def operating_point(pos, neg, fpr_max: float) -> tuple[float, float, float] | None:
    """(cutoff, recall, fpr) with max recall s.t. fpr <= fpr_max; None if unreachable.
    Candidate cutoffs are the observed confidences, so nothing is interpolated."""
    best = None
    for cut in sorted({c for c in pos + neg if c is not None}, reverse=True):
        r, f = rates_at(pos, neg, cut)
        if f <= fpr_max and (best is None or r > best[1]):
            best = (cut, r, f)
    return best


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)
