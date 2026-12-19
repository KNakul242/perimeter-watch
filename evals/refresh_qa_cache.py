"""Rebuild the dashboard's saved answers (D23) from the current extraction and rules.
Writes ONLY the suggested questions, so no answer from older data survives.
With --missing, answers only questions not yet cached (same data) and keeps the rest.
Usage: set -a; . ./.env; set +a; python -m evals.refresh_qa_cache [--missing]
"""

import json
import sys
import time

from perimeter_watch import agent, config, ingest, paths, rebuild, store


def main() -> None:
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    rebuild.rebuild(conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION)
    missing_only = "--missing" in sys.argv
    llm, cache = agent.default_chain(), (agent.load_cache() if missing_only else {})
    for q in agent.SUGGESTED_QUESTIONS:  # the banner is built from the alert cards, no LLM
        if missing_only and agent.cache_key(q) in cache:
            continue
        for attempt in range(3):
            res = agent.answer(conn, q, llm=llm, cache={})
            if res.source == "live":
                break
            time.sleep(30 * (attempt + 1))
        if res.source != "live":
            raise SystemExit(f"could not answer live: {q!r} ({res.source}); cache not written")
        cache[agent.cache_key(q)] = {
            "text": res.text,
            "cited_frames": res.cited_frames,
            "provider": res.provider,
        }
        print(f"ok  [{res.provider}] {res.cited_frames}  {q}", flush=True)
        time.sleep(1)
    agent.QA_CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True))
    print(f"wrote {len(cache)} answers for {config.EXTRACTION_MODEL} {config.PROMPT_VERSION}")


if __name__ == "__main__":
    main()
