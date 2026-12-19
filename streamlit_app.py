"""Perimeter Watch dashboard (D27): alerts with their evidence chain, Q&A, frames, log.

The database is rebuilt once per server process with no LLM call and is read-only afterwards
(D58, D59). Live questions go to the agent behind rate limits; suggested questions are answered
from the committed cache, so the app never shows a dead screen (D23).
"""

import dataclasses
import hashlib
import logging
import sys
import time
import uuid
from pathlib import Path

import pandas as pd
import streamlit as st


def _drop_stale_package() -> None:
    """Streamlit Cloud may run a newly deployed script in the old Python process, where
    perimeter_watch modules from an earlier deploy are still loaded; new code would then call
    names the old modules don't have (I-023, same family as I-014). If the package source
    changed since it was loaded, drop it from sys.modules so the imports below load it fresh."""
    h = hashlib.sha256()
    for f in sorted((Path(__file__).resolve().parent / "src" / "perimeter_watch").rglob("*.py")):
        h.update(f.read_bytes())
    fingerprint = h.hexdigest()
    loaded = sys.modules.get("perimeter_watch")
    if loaded is not None and getattr(loaded, "_code_fingerprint", None) != fingerprint:
        for name in [m for m in sys.modules if m.split(".")[0] == "perimeter_watch"]:
            del sys.modules[name]
    import perimeter_watch

    perimeter_watch._code_fingerprint = fingerprint


_drop_stale_package()

from perimeter_watch import (  # noqa: E402 (after the stale-module check)
    agent,
    config,
    paths,
    patrol,
    queries,
    replay,
    rules,
    scores,
    startup,
    store,
    tools,
)
from perimeter_watch.ratelimit import RateLimiter  # noqa: E402 (after the stale-module check)

log = logging.getLogger(__name__)
st.set_page_config(page_title="Perimeter Watch", page_icon="🛰️", layout="wide")

SEVERITY = {"critical": "🔴 Critical", "warning": "🟠 Warning", "review": "🔵 Review",
            "info": "⚪ Info"}  # fmt: skip
RULE_NAMES = rules.ALERT_NAMES
SUGGESTED = agent.SUGGESTED_QUESTIONS


# Scenario (D73): every tab reads the chosen scenario's input, cache and database. Caches and
# database paths are keyed by scenario, so the two can never mix.
SCENARIOS = paths.scenarios()
SC_NAME = st.sidebar.selectbox("Scenario", list(SCENARIOS), key="scenario",
                               format_func=lambda k: SCENARIOS[k].label)  # fmt: skip
SC = SCENARIOS[SC_NAME]
# Keyed on a build id: Streamlit keeps cache_resource across redeploys in the same process, so
# keying only on the function's source served a database built by older code (I-014).
BUILD = startup.scenario_build_id(SC)


SECONDS = SC_NAME == "real_clip"  # the clip's frames are a second apart: show HH:MM:SS
CLIP_IDENTITY_NOTE = (
    "This clip's captions give no make or model, so each vehicle sighting can't be matched to "
    "an earlier one and opens its own alert. That's the identity limit described in the "
    "report, shown on real footage."
)


def sk(name: str) -> str:
    """Session-state key scoped to the scenario, so state never crosses scenarios (I-027)."""
    return f"{SC_NAME}::{name}"


@st.cache_resource  # once per server process, build and scenario (D59)
def _runtime(build: str, scenario: str) -> startup.Runtime:
    return startup.run(SCENARIOS[scenario])


@st.cache_resource
def _conn(build: str, scenario: str):
    return store.connect_readonly(_runtime(build, scenario).db_path)


@st.cache_resource
def _limiter() -> RateLimiter:
    # per viewer: 5 live questions / 10 min; daily: Cerebras requests (D70)
    return RateLimiter(per_key=5, window_s=600, daily=agent.CEREBRAS_DAILY_REQUESTS)


def _secrets():
    try:
        return st.secrets
    except Exception:  # no secrets file locally: keys come from the environment
        return None


def _viewer() -> str:
    """Rate-limit key: the browser session. Behind Streamlit Cloud's proxy the client IP may be
    shared by every viewer, which would make one bucket for everyone."""
    st.session_state.setdefault("viewer", str(uuid.uuid4()))
    return st.session_state["viewer"]


def ask(question: str) -> agent.Result:
    """Cached answers are free; a live question passes the rate limits first and is charged
    the provider requests it actually made (D23)."""
    cache = agent.load_cache() if SC_NAME == "default" else {}  # saved answers: default only
    live = agent.cache_key(question) not in cache
    if live:
        ok, reason = _limiter().allow(_viewer(), time.time())
        if not ok:
            return agent.Result(reason + " Suggested questions still answer instantly.",
                                source="rate_limited")  # fmt: skip
    lim = _limiter()
    chain = agent.default_chain(secrets=_secrets(), cerebras_allowed=lim.remaining(time.time()) > 0)
    # saved=cache too: the all-providers-down fallback must use this scenario's saved answers
    res = agent.answer(_conn(BUILD, SC_NAME), question, llm=chain, cache=cache, saved=cache)
    if live:
        lim.charge(res.provider_calls.get("cerebras", 0), time.time())
    return res


def show_answer(res: agent.Result) -> None:
    who = {"cerebras": "Cerebras", "groq": "Groq"}.get(res.provider or "", "")
    cfg = agent.PROVIDERS.get(res.provider or "", {})
    model = cfg.get("model", "")
    labels = {"cache": "saved answer", "saved_fallback": "saved answer (live answers paused)",
              "live": f"live answer · {who} {model}".strip(), "refusal": "fixed refusal",
              "rate_limited": "not answered (question limit)",
              "unavailable": "live answers paused", "rejected": "not answered",
              "step_limit": f"live answer · {who} (step limit)"}  # fmt: skip
    label = labels.get(res.source, res.source)
    st.markdown(res.text)
    st.caption(f"Source: {label}" + (f" · cites {len(res.cited_frames)} frame(s)"
                                       if res.cited_frames else ""))  # fmt: skip
    if res.cited_frames:
        with st.expander("Cited frames"):
            q = "SELECT * FROM frame_context WHERE frame_id = ?"
            rows = [_conn(BUILD, SC_NAME).execute(q, (f,)).fetchone() for f in res.cited_frames]
            rows = [r for r in rows if r is not None]  # a cited frame may not exist here
            st.dataframe(
                pd.DataFrame([{"frame": r["frame_id"], "time": queries.stamp(r["ts"], SECONDS),
                               "zone": r["zone"], "caption": r["caption"]} for r in rows]),
                hide_index=True, use_container_width=True,
            )  # fmt: skip


def highlight(caption: str, span: str) -> str:
    """The cited span marked inside the full caption, so a reader sees it in context."""
    return (
        caption.replace(span, f":orange-background[**{span}**]", 1) if span in caption else caption
    )


def zone_label(zone: str | None) -> str:
    return zone.replace("_", " ") if zone else "zone unknown"


def evidence(alert_id: int) -> None:
    """Why it fired (D2a). Consecutive telemetry readings collapse to first, last and count."""
    tag = {"observed": ":blue-background[👁 observed]", "derived": ":violet-background[⚙ derived]",
           "inferred": ":orange-background[✨ inferred]"}  # fmt: skip
    items = queries.evidence_chain(_conn(BUILD, SC_NAME), alert_id)
    i = 0
    while i < len(items):
        item = items[i]
        when = queries.clock(item["ts"], SECONDS)
        if item["source"] == "telemetry":
            run = [item]
            while i + 1 < len(items) and items[i + 1]["source"] == "telemetry":
                i += 1
                run.append(items[i])
            a, b = run[0]["telemetry"], run[-1]["telemetry"]
            span = (
                when
                if len(run) == 1
                else f"{when}–{queries.clock(run[-1]['ts'], SECONDS)}, {len(run)} readings"
            )
            st.markdown(
                f"{tag[item['kind']]} · telemetry {span} over {zone_label(item['zone'])} · "
                f"battery {a['battery_pct']:.0f}→{b['battery_pct']:.0f}% · altitude "
                f"{a['altitude_m']:.0f}→{b['altitude_m']:.0f} m"
            )
        elif item["source"] == "observation":
            note = f" · **{item['note']}**" if item.get("note") else ""
            st.markdown(
                f"{tag[item['kind']]} · frame {item['frame_id']} · {when} · "
                f"{zone_label(item['zone'])} · confidence {item['confidence']:.2f}{note}  \n"
                f"> {highlight(item['caption'], item['span'])}"
            )
        else:
            state = (item["presence_state"] or "").replace("_", " ")
            gone = (f" · confirmed absent at frame {item['absent_frame_id']}"
                    if item.get("absent_frame_id") else "")  # fmt: skip
            st.markdown(
                f"{tag[item['kind']]} · presence at {zone_label(item['zone'])} from frame "
                f"{item['frame_id']} to frame {item['end_frame_id']} · {state}{gone}"
            )
        i += 1


@st.cache_data(show_spinner=False)
def _replay_diff(loiter_passes: int, battery_pct: int, build: str, scenario: str) -> dict:
    t = dataclasses.replace(config.THRESHOLDS, loiter_min_passes=loiter_passes,
                            battery_low_pct=battery_pct)  # fmt: skip
    sc = SCENARIOS[scenario]
    return replay.diff(replay.run(config.THRESHOLDS, sc), replay.run(t, sc))


def replay_panel() -> None:
    """E2: change a threshold, rerun the rules from the extraction cache (no model call)."""
    with st.expander("Replay: change a threshold and rerun the rules (no model call)"):
        t = config.THRESHOLDS
        a, b = st.columns(2)
        passes = a.slider("Loitering: minimum patrol passes", 2, 5, t.loiter_min_passes,
                          key=sk("replay-passes"))  # fmt: skip
        battery = b.slider("Drone safety: low-battery threshold (%)", 10, 40, t.battery_low_pct,
                           key=sk("replay-battery"))  # fmt: skip
        d = _replay_diff(passes, battery, BUILD, SC_NAME)
        if not any(d.values()):
            st.caption("Same alerts as the shipped configuration.")
            return
        st.caption(f"Against the shipped config: {len(d['added'])} added, "
                   f"{len(d['removed'])} removed, {len(d['changed'])} changed.")  # fmt: skip
        for x in d["added"]:
            name = RULE_NAMES.get(x["rule"], x["rule"])
            st.markdown(f"➕ **{name}** {queries.stamp(x['opened_ts'], SECONDS)}: "
                        f"{x['message']}")  # fmt: skip
        for x in d["removed"]:
            name = RULE_NAMES.get(x["rule"], x["rule"])
            st.markdown(f"➖ **{name}** {queries.stamp(x['opened_ts'], SECONDS)}: "
                        f"{x['message']}")  # fmt: skip
        for c in d["changed"]:
            st.markdown(f"✏️ {replay.describe_change(c)}")


def alerts_tab(conn) -> None:
    if SECONDS:
        st.info(CLIP_IDENTITY_NOTE)
    replay_panel()
    rank = {"critical": 0, "warning": 1, "review": 2, "info": 3}
    rows = sorted(conn.execute("SELECT * FROM alerts ORDER BY opened_ts, alert_id").fetchall(),
                  key=lambda r: rank[r["severity"]])  # critical first, then by time  # fmt: skip
    order = ["critical", "warning", "review", "info"]
    chosen = st.multiselect("Severity", order, default=order,
                            format_func=lambda s: SEVERITY[s])  # fmt: skip
    for pos, a in enumerate(r for r in rows if r["severity"] in chosen):
        with st.container(border=True):
            left, right = st.columns([3, 1])
            left.markdown(f"**{SEVERITY[a['severity']]} · {RULE_NAMES.get(a['rule'], a['rule'])}**")
            when = queries.stamp(a["opened_ts"], SECONDS)
            right.caption(f"opened {when}" + (f" · {a['zone'].replace('_', ' ')}"
                                              if a["zone"] else ""))  # fmt: skip
            st.write(a["message"])
            st.markdown(f"**Recommended:** {a['recommendation']}")
            meta = []
            if a["escalated_ts"]:
                meta.append(f"escalated {a['opened_severity']} → {a['severity']} at "
                            f"{queries.clock(a['escalated_ts'], SECONDS)}")  # fmt: skip
            if a["passes"]:
                meta.append(f"{a['passes']} passes")
            meta.append(
                f"closed {queries.clock(a['closed_ts'], SECONDS)}" if a["closed_ts"] else "open"
            )
            st.caption(" · ".join(meta))
            with st.expander("Why it fired — evidence chain", expanded=pos == 0):
                evidence(a["alert_id"])
            key = sk(f"explain-{a['alert_id']}-{pos}")  # scenario + position: never repeats
            if st.button("Explain with AI", key=f"btn-{key}"):
                opened = queries.clock(a["opened_ts"], SECONDS)
                st.session_state[key] = ask(
                    f"Explain the {a['rule']} alert opened at {opened} "
                    f"({a['message']}) and what the property owner should do."
                )
            if key in st.session_state:
                show_answer(st.session_state[key])


def ask_tab() -> None:
    st.write("Ask about the patrol. Answers cite the frames they rely on.")
    saved = agent.load_cache() if SC_NAME == "default" else {}
    offered = [q for q in SUGGESTED if agent.cache_key(q) in saved]  # only instant answers
    cols = st.columns(2)
    for i, q in enumerate(offered):
        if cols[i % 2].button(q, key=f"sq-{i}", use_container_width=True):
            st.session_state[sk("asked")] = q
    with st.form("ask", clear_on_submit=False):
        q = st.text_input("Your question", max_chars=agent.MAX_INPUT_CHARS, key=sk("ask-input"),
                          placeholder="e.g. How often did the F150 come in today?")  # fmt: skip
        if st.form_submit_button("Ask") and q.strip():
            st.session_state[sk("asked")] = q.strip()
            st.session_state.setdefault(sk("answers"), {}).pop(q.strip(), None)  # a fresh answer
    asked = st.session_state.get(sk("asked"))
    if asked:
        st.markdown(f"**Q:** {asked}")
        answers = st.session_state.setdefault(sk("answers"), {})
        if asked not in answers:  # computed once per ask, never on unrelated reruns
            with st.spinner("Answering…"):
                answers[asked] = ask(asked)
        show_answer(answers[asked])


@st.cache_data
def _thumbnails_for(scenario: str, build: str) -> dict[int, str]:
    import base64

    return {fid: "data:image/jpeg;base64," + base64.b64encode(p.read_bytes()).decode()
            for fid, p in SCENARIOS[scenario].frame_images().items()}  # fmt: skip


def _thumbnails() -> dict[int, str]:
    return _thumbnails_for(SC_NAME, BUILD)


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
    thumbs = _thumbnails() if SC.images_dir else {}
    st.dataframe(pd.DataFrame([{
        **({"image": thumbs.get(f["frame_id"])} if thumbs else {}),
        "frame": f["frame_id"], "time": queries.stamp(f["ts"], SECONDS),
        "zone": zone_label(f["zone"]),
        "objects": "; ".join(o["description"] for o in f["objects"]) or (f.get("note") or ""),
        "alerts": ", ".join(f["alerts"]),
        "flags": " ".join(filter(None, [
            "no telemetry" if flags[f["frame_id"]]["telemetry_missing"] else "",
            "poor visibility" if flags[f["frame_id"]]["visibility"] == "poor" else ""])),
        "caption": caps[f["frame_id"]],
    } for f in frames]), hide_index=True, use_container_width=True,
       column_config=(
           {"image": st.column_config.ImageColumn("frame image")} if thumbs else None))  # fmt: skip


def _midnight(conn) -> str:
    """Say "past midnight" only when the patrol's dates actually differ."""
    lo, hi = conn.execute("SELECT min(ts), max(ts) FROM frames").fetchone()
    return ", past midnight" if lo[:10] != hi[:10] else ""


def frames_tab(conn) -> None:
    lo, hi = tools.patrol_window(conn)
    st.caption("All filters apply together. Times are HH:MM on the patrol clock "
               f"(this patrol: {lo} to {hi}{_midnight(conn)}).")  # fmt: skip
    a, b, c, d = st.columns(4)
    start = a.text_input("From", lo, key=sk("frames-from"))
    end = b.text_input("To", hi, key=sk("frames-to"))
    zone = c.selectbox("Zone", ["any", "main_gate", "garage", "back_perimeter"],
                       format_func=lambda z: z if z == "any" else zone_label(z),
                       key=sk("frames-zone"))  # fmt: skip
    term = d.text_input(
        "Object", "", placeholder="truck, white van, person, smoke", key=sk("frames-object")
    )
    try:
        out = tools.search_frames(conn, start, end, term, None if zone == "any" else zone)
    except ValueError as e:
        st.warning(f"Use HH:MM for times, e.g. 23:55{_midnight(conn)}.")
        log.info("bad time window %r–%r: %s", start, end, e)
        return
    applied = [
        f"{start} to {end}",
        f"zone {zone if zone == 'any' else zone_label(zone)}",
        f"object '{term}'" if term.strip() else "",
    ]
    st.caption(f"{len(out['frames'])} frames with activity · " + " · ".join(filter(None, applied)))
    _frames_table(out["frames"], conn)


def log_tab(conn) -> None:
    lines = queries.log_lines(conn, SECONDS)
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
    )
    if SC_NAME == "real_clip":
        st.markdown("**Real clip:** zone inferred from the image as a stand-in for GPS + "
                    "geofence; telemetry synthetic; no ground truth, no scores. Captions by a "
                    "vision model (LLaVA-Llama3 8B), one frame per second; source and licence "
                    "in `data/real_clip/SOURCE.md` (Pexels licence).")  # fmt: skip
    else:
        st.markdown("**Scores** (on the development scenario, not proof of generalization): "
                    + scores.summary())  # fmt: skip
    c = rt.counts
    st.caption(f"Rebuilt at startup with no model call: {c['frames']} frames, "
               f"{c['telemetry']} telemetry readings, {c['observations']} observations, "
               f"{c['entities']} entities. Rule time p95 {c['rule_step_ms_p95']} ms.")  # fmt: skip


BADGE = {
    "critical": "🔴 CRITICAL",
    "warning": "🟠 WARNING",
    "review": "🔵 REVIEW",
    "info": "⚪ INFO",
}
TIMING_NOTE = "cached extraction; live extraction p50 1.9 s / p95 6.8 s on a laptop"


def _patrol() -> patrol.PatrolSession:
    key = f"patrol::{SC_NAME}"  # one session per scenario
    if st.session_state.get(f"{key}::build") != BUILD:  # older code or data: start over
        st.session_state.pop(key, None)
        st.session_state[f"{key}::build"] = BUILD
    if key not in st.session_state:
        st.session_state[key] = patrol.PatrolSession(SC)
        st.session_state[sk("patrol_playing")] = False
    st.session_state["patrol"] = st.session_state[key]
    return st.session_state[key]


def _show_frame(e) -> None:
    f = e.frame
    tel = ("no telemetry yet (zone unknown)" if f["telemetry_missing"] else
           f"zone **{(f['zone'] or '?').replace('_', ' ')}** · battery {f['battery_pct']:.0f}% · "
           f"altitude {f['altitude_m']:.0f} m")  # fmt: skip
    st.markdown(f"**Frame {f['frame_id']} · {queries.stamp(f['ts'], SECONDS)}** · {tel}")
    st.markdown(f"> {f['caption']}")
    status = f["status"]
    (st.warning if "not confirmed" in status else st.caption)(f"Visibility: {status}")
    if f["objects"]:
        st.caption("Seen: " + "; ".join(f["objects"]))
    for text in f["signs"]:
        st.info(f'Sign text: "{text}" — treated as data, no action.')
    st.caption(f"Processed in {e.ms:.2f} ms ({TIMING_NOTE})")


def _feed(s: patrol.PatrolSession) -> None:
    cards = s.cards()
    st.markdown(f"**Alert feed** · {len(cards)} so far")
    if not cards:
        st.caption("No alerts yet.")
    for c in cards:
        with st.container(border=True):
            sev = BADGE[c["severity"]]
            if c["escalated_ts"]:
                sev += f" · escalated {c['opened_severity']} → {c['severity']}"
            st.markdown(f"**{sev}** · {RULE_NAMES.get(c['rule'], c['rule'])}")
            st.write(c["message"])
            extra = f" · {c['evidence'] - 1} later sighting(s) added" if c["evidence"] > 1 else ""
            st.caption(f"opened {queries.stamp(c['opened_ts'], SECONDS)}{extra}")


def patrol_tab() -> None:
    s = _patrol()
    st.caption("Frames and telemetry stream in arrival order through the same pipeline as "
               "`python -m perimeter_watch.live`, using only past context. Extraction comes "
               "from the cache: no model is called.")  # fmt: skip
    c1, c2, c3, c4 = st.columns([1, 1, 1, 2])

    def toggle_play() -> None:  # runs before the rerun, so the label is right immediately
        st.session_state[sk("patrol_playing")] = not st.session_state.get(
            sk("patrol_playing"), False
        )

    playing = st.session_state.get(sk("patrol_playing"), False)
    c1.button("⏸ Pause" if playing else "▶ Play", key="patrol-play", on_click=toggle_play,
              use_container_width=True)  # fmt: skip
    step = c2.button("⏭ Step", key="patrol-step", use_container_width=True)
    if c3.button("⟲ Restart", key="patrol-restart", use_container_width=True):
        s.reset()
        st.session_state[sk("patrol_playing")] = playing = False
    speed = c4.select_slider("Speed (frames per second)", [1, 2, 5, 10], value=2,
                             key="patrol-speed")  # fmt: skip
    if SC_NAME == "default":  # the presets are times in the text patrol
        j1, j2 = st.columns([3, 1])
        preset = j1.selectbox("Jump to", list(patrol.PRESETS), key=sk("patrol-preset"))
        if j2.button("Go", key="patrol-go", use_container_width=True):
            s.jump_to(patrol.PRESETS[preset])
            st.session_state[sk("patrol_last")] = []
    if step:
        st.session_state[sk("patrol_last")] = s.step()

    @st.fragment(run_every=1 if playing and not s.done else None)
    def live_view() -> None:
        if st.session_state.get(sk("patrol_playing")) and not s.done:
            shown = []
            for _ in range(speed):
                shown += s.step()
            st.session_state[sk("patrol_last")] = shown
        p50, p95 = s.timing()
        end = " · end of patrol" if s.done else ""
        st.caption(f"{s.frames_seen} frames processed · per-frame p50 {p50:.2f} ms / "
                   f"p95 {p95:.2f} ms ({TIMING_NOTE}){end}")  # fmt: skip
        left, right = st.columns([3, 2])
        with left:
            last = st.session_state.get(sk("patrol_last"), [])
            for line in patrol.reading_lines(last):
                if "still open" in line:
                    st.caption(line)
                else:
                    st.error(line)
            frames = [e for e in last if e.kind == "frame"]
            if frames:
                _show_frame(frames[-1])
                for a in frames[-1].alerts:
                    verb = {"opened": "New alert", "escalated": "Escalated",
                            "evidence": "Evidence added to"}[a["change"]]  # fmt: skip
                    st.error(f"{verb}: {BADGE[a['severity']]} {a['message']}")
            elif not last:
                st.info("Press Step or Play, or jump to a moment.")
        with right:
            _feed(s)

    live_view()


def _isolated(body, *args) -> None:
    """Run one tab's body so its error stays in that tab (I-027). Streamlit's own control-flow
    exceptions (rerun, stop) are re-raised, never swallowed."""
    try:
        body(*args)
    except Exception as e:  # noqa: BLE001 - shown in the tab, logged with the traceback
        if type(e).__module__.startswith("streamlit"):
            raise
        log.exception("tab %s failed", body.__name__)
        st.error(f"This tab hit an error ({type(e).__name__}); the other tabs are unaffected.")


def main() -> None:
    rt, conn = _runtime(BUILD, SC_NAME), _conn(BUILD, SC_NAME)
    st.title("Perimeter Watch")
    st.caption("Drone security analyst for one property: alerts with cited evidence, and answers "
               "about past footage.")  # fmt: skip
    if SECONDS:  # many alerts on the clip: a count by rule
        st.info(queries.alert_counts_summary(conn, SECONDS))
    else:  # one clause per alert card, never an LLM (D66)
        st.info(queries.alert_summary(conn)[0])
    if SC.synthetic_telemetry:
        st.caption("Real clip: zone inferred from the image as a stand-in for GPS + geofence; "
                   "telemetry synthetic; no ground truth, no scores.")  # fmt: skip
    counts = dict(
        conn.execute("SELECT severity, count(*) FROM alerts GROUP BY severity").fetchall()
    )
    m = st.columns(5)
    m[0].metric("Frames", rt.counts["frames"])
    m[1].metric("Telemetry readings", rt.counts["telemetry"])
    m[2].metric("Critical", counts.get("critical", 0))
    m[3].metric("Warning", counts.get("warning", 0))
    m[4].metric("Info / review", counts.get("info", 0) + counts.get("review", 0))
    tabs = st.tabs(["Alerts", "Live patrol", "Ask", "Frames", "Log", "About"])
    bodies = [(alerts_tab, (conn,)), (patrol_tab, ()), (ask_tab, ()), (frames_tab, (conn,)),
              (log_tab, (conn,)), (about_tab, (rt,))]  # fmt: skip
    for tab, (body, args) in zip(tabs, bodies, strict=True):
        with tab:
            _isolated(body, *args)


main()
