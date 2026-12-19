"""Perimeter Watch dashboard (D27): alerts with their evidence chain, Q&A, frames, log.

The database is rebuilt once per server process with no LLM call and is read-only afterwards
(D58, D59). Live questions go to the agent behind rate limits; suggested questions are answered
from the committed cache, so the app never shows a dead screen (D23).
"""

import os
import time
import uuid

import pandas as pd
import streamlit as st

from perimeter_watch import agent, queries, startup, store, tools
from perimeter_watch.ratelimit import RateLimiter

st.set_page_config(page_title="Perimeter Watch", page_icon="🛰️", layout="wide")

SEVERITY = {"critical": "🔴 Critical", "warning": "🟠 Warning", "review": "🔵 Review",
            "info": "⚪ Info"}  # fmt: skip
RULE_NAMES = {
    "night_person": "Person at night", "loitering": "Loitering",
    "repeat_entry": "Repeat entry", "daily_count": "Daily entry count",
    "unknown_vehicle_garage": "Unknown vehicle at garage", "s1_smoke_fire": "Smoke / fire",
    "s2_drone_safety": "Drone safety", "s3_obstruction": "Obstruction",
    "ambiguous_review": "Identity needs review",
}  # fmt: skip
SUGGESTED = [
    "What happened between 12:00 and 12:30?",
    "Show all truck events",
    "When was the white van seen?",
    "Show all people at the main gate",
    "What happened between 23:55 and 00:20?",
    "When did the drone report low battery?",
    "When was the unknown vehicle at the garage?",
]
SUMMARY_KEY = agent.cache_key("Summarize the whole patrol in one sentence.")


# Keyed on a build id: Streamlit keeps cache_resource across redeploys in the same process, so
# keying only on the function's source served a database built by older code (I-014).
BUILD = startup.build_id()


@st.cache_resource  # once per server process and build (D59)
def _runtime(build: str) -> startup.Runtime:
    return startup.run()


@st.cache_resource
def _conn(build: str):
    return store.connect_readonly(_runtime(build).db_path)


@st.cache_resource
def _limiter() -> RateLimiter:
    return RateLimiter(per_key=5, window_s=600, daily=25)


def _api_key() -> str | None:
    try:
        return st.secrets.get("GROQ_API_KEY") or os.environ.get("GROQ_API_KEY")
    except Exception:  # no secrets file locally
        return os.environ.get("GROQ_API_KEY")


def _viewer() -> str:
    ip = getattr(st.context, "ip_address", None)
    if ip:
        return ip
    st.session_state.setdefault("viewer", str(uuid.uuid4()))
    return st.session_state["viewer"]


def ask(question: str) -> agent.Result:
    """Cached answers are free; a live question passes the rate limits first (D23)."""
    cache = agent.load_cache()
    if agent.cache_key(question) not in cache:
        ok, reason = _limiter().allow(_viewer(), time.time())
        if not ok:
            return agent.Result(reason + " Suggested questions still answer instantly.",
                                source="rate_limited")  # fmt: skip
    return agent.answer(_conn(BUILD), question, llm=agent.groq_client(_api_key()), cache=cache)


def show_answer(res: agent.Result) -> None:
    label = {"cache": "saved answer", "live": "live answer"}.get(res.source, res.source)
    st.markdown(res.text)
    st.caption(f"Source: {label}" + (f" · cites {len(res.cited_frames)} frame(s)"
                                       if res.cited_frames else ""))  # fmt: skip
    if res.cited_frames:
        with st.expander("Cited frames"):
            rows = [_conn(BUILD).execute("SELECT * FROM frame_context WHERE frame_id = ?", (f,))
                    .fetchone() for f in res.cited_frames]  # fmt: skip
            st.dataframe(
                pd.DataFrame([{"frame": r["frame_id"], "time": r["ts"][5:16].replace("T", " "),
                               "zone": r["zone"], "caption": r["caption"]} for r in rows]),
                hide_index=True, use_container_width=True,
            )  # fmt: skip


def highlight(caption: str, span: str) -> str:
    return caption.replace(span, f"**{span}**", 1) if span and span in caption else caption


def evidence(alert_id: int) -> None:
    for item in queries.evidence_chain(_conn(BUILD), alert_id):
        tag = {"observed": "👁 observed", "derived": "⚙ derived", "inferred": "✨ inferred"}
        when = item["ts"][11:16]
        if item["source"] == "observation":
            st.markdown(
                f"{tag[item['kind']]} · frame {item['frame_id']} · {when} · "
                f"{item['zone'] or 'zone unknown'} · confidence {item['confidence']:.2f}  \n"
                f"> {highlight(item['caption'], item['span'])}"
            )
        elif item["source"] == "event":
            state = (item["presence_state"] or "").replace("_", " ")
            st.markdown(
                f"{tag[item['kind']]} · presence at {item['zone']} from frame {item['frame_id']} "
                f"to frame {item['end_frame_id']} · state: {state}"
            )
        else:
            t = item["telemetry"]
            st.markdown(
                f"{tag[item['kind']]} · telemetry {when} over {item['zone']} · "
                f"battery {t['battery_pct']:.0f}% · altitude {t['altitude_m']:.0f} m"
            )


def alerts_tab(conn) -> None:
    rows = conn.execute("SELECT * FROM alerts ORDER BY opened_ts, alert_id").fetchall()
    order = ["critical", "warning", "review", "info"]
    chosen = st.multiselect("Severity", order, default=order,
                            format_func=lambda s: SEVERITY[s])  # fmt: skip
    for a in [r for r in rows if r["severity"] in chosen]:
        with st.container(border=True):
            left, right = st.columns([3, 1])
            left.markdown(f"**{SEVERITY[a['severity']]} · {RULE_NAMES.get(a['rule'], a['rule'])}**")
            when = a["opened_ts"][5:16].replace("T", " ")
            right.caption(f"opened {when}" + (f" · {a['zone'].replace('_', ' ')}"
                                              if a["zone"] else ""))  # fmt: skip
            st.write(a["message"])
            st.markdown(f"**Recommended:** {a['recommendation']}")
            meta = []
            if a["escalated_ts"]:
                meta.append(f"escalated {a['opened_severity']} → {a['severity']} at "
                            f"{a['escalated_ts'][11:16]}")  # fmt: skip
            if a["passes"]:
                meta.append(f"{a['passes']} passes")
            meta.append(f"closed {a['closed_ts'][11:16]}" if a["closed_ts"] else "open")
            st.caption(" · ".join(meta))
            with st.expander("Why it fired — evidence chain"):
                evidence(a["alert_id"])
            key = f"explain-{a['alert_id']}"
            if st.button("Explain with AI", key=f"btn-{key}"):
                st.session_state[key] = ask(
                    f"Explain the {a['rule']} alert opened at {a['opened_ts'][11:16]} "
                    f"({a['message']}) and what the property owner should do."
                )
            if key in st.session_state:
                show_answer(st.session_state[key])


def ask_tab() -> None:
    st.write("Ask about the patrol. Answers cite the frames they rely on.")
    cols = st.columns(2)
    for i, q in enumerate(SUGGESTED):
        if cols[i % 2].button(q, key=f"sq-{i}", use_container_width=True):
            st.session_state["asked"] = q
    with st.form("ask", clear_on_submit=False):
        q = st.text_input("Your question", max_chars=agent.MAX_INPUT_CHARS,
                          placeholder="e.g. How often did the F150 come in today?")  # fmt: skip
        if st.form_submit_button("Ask") and q.strip():
            st.session_state["asked"] = q.strip()
    if "asked" in st.session_state:
        st.markdown(f"**Q:** {st.session_state['asked']}")
        show_answer(ask(st.session_state["asked"]))


def _frames_table(frames: list[dict], conn) -> None:
    if not frames:
        st.info("No frames with activity match. That doesn't prove nothing happened: "
                "check coverage of that zone and time.")  # fmt: skip
        return
    flags = {r["frame_id"]: r for r in conn.execute(
        "SELECT c.frame_id, c.telemetry_missing, x.visibility FROM frame_context c "
        "LEFT JOIN frame_extractions x USING (frame_id)")}  # fmt: skip
    caps = {
        r["frame_id"]: r["caption"] for r in conn.execute("SELECT frame_id, caption FROM frames")
    }
    st.dataframe(pd.DataFrame([{
        "frame": f["frame_id"], "time": f"{f['date'][5:]} {f['time']}", "zone": f["zone"],
        "objects": "; ".join(o["description"] for o in f["objects"]),
        "alerts": ", ".join(f["alerts"]),
        "flags": " ".join(filter(None, [
            "no telemetry" if flags[f["frame_id"]]["telemetry_missing"] else "",
            "poor visibility" if flags[f["frame_id"]]["visibility"] == "poor" else ""])),
        "caption": caps[f["frame_id"]],
    } for f in frames]), hide_index=True, use_container_width=True)  # fmt: skip


def frames_tab(conn) -> None:
    by_time, by_object = st.columns(2)
    with by_time:
        st.markdown("**By time** (HH:MM on the patrol clock)")
        a, b = st.columns(2)
        start = a.text_input("From", "12:00")
        end = b.text_input("To", "12:30")
    with by_object:
        st.markdown("**By object**")
        a, b = st.columns(2)
        term = a.text_input("Object", "", placeholder="truck, white van, person, smoke")
        zone = b.selectbox("Zone", ["any", "main_gate", "garage", "back_perimeter"])
    try:
        if term.strip() or zone != "any":
            out = tools.find_sightings(conn, term, None if zone == "any" else zone)
            st.caption(f"{len(out['frames'])} frames match '{term or 'anything'}'"
                       + ("" if zone == "any" else f" at {zone}"))  # fmt: skip
        else:
            out = tools.frames_between(conn, start, end)
            st.caption(f"{len(out['frames'])} frames with activity; "
                       f"{out['frames_without_activity']} empty frames in the window")  # fmt: skip
        _frames_table(out["frames"], conn)
    except ValueError as e:
        st.warning(f"Couldn't read that query: {e}")


def log_tab(conn) -> None:
    lines = queries.log_lines(conn)
    st.caption("One line each time something arrives in a zone, in the brief's log format.")
    st.dataframe(pd.DataFrame([{"frame": x["frame_id"], "log": x["text"]} for x in lines]),
                 hide_index=True, use_container_width=True)  # fmt: skip


def about_tab(rt: startup.Runtime) -> None:
    st.markdown(
        "**How it works.** Telemetry and frame captions arrive as two streams and are joined "
        "in time order. A local language model (Qwen 3.5 9B) turned each caption into "
        "structured facts once, each with the exact words it came from; that output is cached. "
        "Everything after that is deterministic code: who is the same object across frames, "
        "where absence is confirmed (a zone must be in clear view), and the alert rules. "
        "The rules, not a model, decide every alert, so the same input always gives the same "
        "alerts. A second model (Qwen 3.8 27B) only answers questions, through four narrow "
        "search tools, and must cite frames.\n\n"
        "**What 'not seen' means.** The drone patrols, so each zone is in view only now and "
        "then. Absence counts only when the zone was in clear view; fog confirms nothing.\n\n"
        "**Scores (on the development scenario, not proof of generalization).** Alerts: "
        "10/10 expected, 0 false. Extraction faithfulness 1.0; completeness 0.82 on held-out "
        "frames. Questions: 12/15 accurate."
    )
    c = rt.counts
    st.caption(f"Rebuilt at startup with no model call: {c['frames']} frames, "
               f"{c['telemetry']} telemetry readings, {c['observations']} observations, "
               f"{c['entities']} entities. Rule time p95 {c['rule_step_ms_p95']} ms.")  # fmt: skip


def main() -> None:
    rt, conn = _runtime(BUILD), _conn(BUILD)
    st.title("Perimeter Watch")
    st.caption("Drone security analyst for one property: alerts with cited evidence, and answers "
               "about past footage.")  # fmt: skip
    summary = agent.load_cache().get(SUMMARY_KEY)
    if summary:
        st.info(summary["text"])
    counts = dict(
        conn.execute("SELECT severity, count(*) FROM alerts GROUP BY severity").fetchall()
    )
    m = st.columns(5)
    m[0].metric("Frames", rt.counts["frames"])
    m[1].metric("Telemetry readings", rt.counts["telemetry"])
    m[2].metric("Critical", counts.get("critical", 0))
    m[3].metric("Warning", counts.get("warning", 0))
    m[4].metric("Info / review", counts.get("info", 0) + counts.get("review", 0))
    tabs = st.tabs(["Alerts", "Ask", "Frames", "Log", "About"])
    with tabs[0]:
        alerts_tab(conn)
    with tabs[1]:
        ask_tab()
    with tabs[2]:
        frames_tab(conn)
    with tabs[3]:
        log_tab(conn)
    with tabs[4]:
        about_tab(rt)


main()
