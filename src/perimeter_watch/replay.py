"""Replay the rules with other thresholds (E2): rebuild from the stored frames and the
extraction cache, no LLM call, and diff the alerts against the shipped config (D4, D21).
Thresholds are passed in, never written to global config, so concurrent viewers can't
affect each other."""

from perimeter_watch import config, ingest, paths, rebuild, store

FIELDS = ("severity", "opened_severity", "opened_ts", "escalated_ts", "closed_ts", "message")


def run(thresholds, scenario=None) -> list[dict]:
    sc = scenario or paths.default_scenario()
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, sc.frames, sc.telemetry)
    rebuild.rebuild_with_engine(
        conn,
        sc.extraction_cache,
        config.EXTRACTION_MODEL,
        config.PROMPT_VERSION,
        config.load_allowlist(sc.allowlist),
        thresholds,
    )
    rows = [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY alert_id")]
    conn.close()
    return rows


def diff(shipped: list[dict], replayed: list[dict]) -> dict[str, list[dict]]:
    """Episodes keyed by rule + episode key: added, removed, or changed in any field."""
    a = {(x["rule"], x["episode_key"]): x for x in shipped}
    b = {(x["rule"], x["episode_key"]): x for x in replayed}
    pick = lambda x: {k: x[k] for k in FIELDS}  # noqa: E731
    return {
        "added": [b[k] for k in b if k not in a],
        "removed": [a[k] for k in a if k not in b],
        "changed": [
            {"rule": k[0], "before": pick(a[k]), "after": pick(b[k])}
            for k in a
            if k in b and pick(a[k]) != pick(b[k])
        ],  # fmt: skip
    }


LABELS = {"opened_ts": "opened at", "escalated_ts": "escalated at", "closed_ts": "closed at",
          "severity": "severity", "opened_severity": "opened severity"}  # fmt: skip


def _fmt(field: str, value) -> str:
    if value in (None, ""):
        return "—"
    return str(value)[5:16].replace("T", " ") if field.endswith("_ts") else str(value)


def describe_change(change: dict) -> str:
    """'Loitering: opened at 12-19 00:15 → 12-19 00:53; severity warning → critical'."""
    from perimeter_watch.rules import ALERT_NAMES

    b, a = change["before"], change["after"]
    parts = [f"{LABELS[k]} {_fmt(k, b[k])} → {_fmt(k, a[k])}"
             for k in LABELS if b.get(k) != a.get(k)]  # fmt: skip
    name = ALERT_NAMES.get(change["rule"], change["rule"])
    return f"{name}: " + ("; ".join(parts) if parts else "wording only")
