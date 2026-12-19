"""Scores for the dashboard's About tab, read from the latest eval results (never hard-coded),
so the page can't contradict the shipped data (Fix C). These are eval OUTPUTS, not ground truth;
the pipeline still never reads data/scenario/ground_truth (D52)."""

import json
import tomllib
from pathlib import Path

from perimeter_watch import paths

RESULTS = paths.REPO_ROOT / "evals" / "results"
REASONS = paths.REPO_ROOT / "evals" / "miss_reasons.toml"
QUERY_REASONS = paths.REPO_ROOT / "evals" / "query_miss_reasons.toml"
RULE_LABELS = {
    "night_person": "night person", "loitering": "loitering", "repeat_entry": "repeat entry",
    "daily_count": "daily count", "unknown_vehicle_garage": "unknown vehicle at garage",
    "s1_smoke_fire": "S1 smoke/fire", "s2_drone_safety": "S2 drone safety",
    "s3_obstruction": "S3 obstruction", "ambiguous_review": "ambiguous identity",
}  # fmt: skip


def _reasons(path: Path) -> dict[tuple[str, int], str]:
    try:
        with open(path, "rb") as f:
            return {(m["rule"], m["frame"]): m["reason"] for m in tomllib.load(f).get("miss", [])}
    except (OSError, ValueError):
        return {}


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def summary(results: Path = RESULTS, prompt_version: str | None = None,
            reasons: Path = REASONS, query_reasons: Path = QUERY_REASONS) -> str:  # fmt: skip
    from perimeter_watch import config

    pv = prompt_version or config.PROMPT_VERSION
    parts = []
    a = _load(results / "alerts.json")
    if a:
        why = _reasons(reasons)
        missed = [
            f"missed {RULE_LABELS.get(r, r)} at frame {f}"
            + (f": {why[(r, f)]}" if (r, f) in why else "")
            for r, f in a.get("missed", [])
        ]
        parts.append(
            f"Alerts: {round(a['recall'] * a['expected'])} of {a['expected']} expected, "
            f"{a['false_alerts']} false" + ("; " + "; ".join(missed) if missed else "") + "."
        )
    else:
        parts.append("Alerts: not measured.")
    x = _load(results / f"extraction_{pv}.json")
    if x and "heldout" in x:
        h = x["heldout"]
        parts.append(
            f"Extraction (prompt {pv}, held-out frames): faithfulness "
            f"{h['faithfulness']['value']:.2f}, completeness {h['completeness']['value']:.2f}, "
            f"visibility {h['visibility_accuracy']['value']:.2f}."
        )
    else:
        parts.append(f"Extraction (prompt {pv}): not measured.")
    q = _load(results / "queries.json")
    if q and q.get("prompt_version") == pv:
        by = q.get("answered_by") or {}
        who = ", ".join(f"{p} {q.get('models', {}).get(p, '')}".strip() + f" x{n}"
                        for p, n in by.items() if p) or "provider not recorded"  # fmt: skip
        parts.append(
            f"Questions ({who}): {round(q['answer_accuracy'] * q['queries'])} of "
            f"{q['queries']} accurate, cited-frame F1 {q['cited_frames_f1']:.3f}"
            + (
                f"; trap questions {q['traps_passed']} of {len(q['traps'])} pass"
                if q.get("traps")
                else ""
            )
            + "."
        )
        try:
            with open(query_reasons, "rb") as fh:
                why = {m["question"]: m["reason"] for m in tomllib.load(fh).get("miss", [])}
        except (OSError, ValueError):
            why = {}
        missed = [r["question"] for r in q.get("rows", []) if not r.get("accurate")]
        if missed:
            parts.append("Misses: " + "; ".join(
                f"{m} ({why[m]})" if m in why else m for m in missed) + ".")  # fmt: skip
    else:  # never quote a score measured on other extraction data
        parts.append(f"Questions: re-run on prompt {pv} pending.")
    return " ".join(parts)
