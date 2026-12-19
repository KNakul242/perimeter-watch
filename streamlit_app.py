"""Dashboard entrypoint. Phase 0A: a bare page that proves the host works (D58)."""

import streamlit as st

from perimeter_watch import startup

st.set_page_config(page_title="Perimeter Watch", page_icon="🛰️")


@st.cache_resource  # once per server process; read-only afterwards (D59)
def _runtime() -> startup.Runtime:
    return startup.run()


runtime = _runtime()

st.title("Perimeter Watch")
st.caption("Drone security analyst: telemetry and frame captions to alerts with cited evidence.")
c = runtime.counts
st.info(
    f"Ingested {c['frames']} frames and {c['telemetry']} telemetry readings; "
    f"{c['telemetry_missing']} frames without earlier telemetry. "
    f"Site config: {len(runtime.allowlist)} known vehicles."
)
