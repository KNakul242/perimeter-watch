"""Query eval (D8): the 15 ground-truth queries asked live, scored on cited frames.
Accurate = cites an expected frame and cited-frame F1 >= 0.5 (pre-registered). Answers are
written to the committed QA cache, so the dashboard serves them with no LLM call (D23).
Usage: set -a; . ./.env; set +a; python -m evals.query_eval
"""

import json
import time
import tomllib

from perimeter_watch import agent, config, ingest, paths, rebuild, store

GT = paths.REPO_ROOT / "data" / "scenario" / "ground_truth" / "ground_truth.json"
SUMMARY_Q = "Summarize the whole patrol in one sentence."


def f1(cited: list[int], expected: list[int]) -> float:
    c, e = set(cited), set(expected)
    if not c or not e:
        return 0.0
    p, r = len(c & e) / len(c), len(c & e) / len(e)
    return round(2 * p * r / (p + r), 3) if p + r else 0.0


def accurate(cited, expected, min_f1: float = 0.5) -> bool:
    return bool(set(cited) & set(expected)) and f1(cited, expected) >= min_f1


def _ask(conn, q: str, llm) -> agent.Result:
    for attempt in range(4):
        res = agent.answer(conn, q, llm=llm, cache={})
        if res.source != "unavailable":
            return res
        time.sleep(30 * (attempt + 1))  # rate limited: wait out the token window
    return res


def main() -> None:
    th = tomllib.load(open(paths.REPO_ROOT / "evals" / "thresholds.toml", "rb"))["queries"]
    conn = store.connect(":memory:")
    store.init_schema(conn)
    ingest.ingest(conn, paths.FRAMES, paths.TELEMETRY)
    rebuild.rebuild(conn, paths.EXTRACTION_CACHE, config.EXTRACTION_MODEL, config.PROMPT_VERSION)
    llm = agent.default_chain()  # Cerebras first, Groq on failure (D70)
    cache, rows = agent.load_cache(), []
    for q in json.loads(GT.read_text())["queries"]:
        t = time.perf_counter()
        res = _ask(conn, q["question"], llm)
        secs = round(time.perf_counter() - t, 1)
        score = f1(res.cited_frames, q["answer_frame_ids"])
        ok = accurate(res.cited_frames, q["answer_frame_ids"], th["answer_accurate_min_f1"])
        rows.append({"question": q["question"], "expected": q["answer_frame_ids"],
                     "cited": res.cited_frames, "dropped": res.dropped_citations, "f1": score,
                     "accurate": ok, "source": res.source, "tools": res.tool_calls,
                     "seconds": secs, "answer": res.text, "provider": res.provider,
                     "provider_calls": res.provider_calls})  # fmt: skip
        if res.source == "live":
            cache[agent.cache_key(q["question"])] = {
                "text": res.text,
                "cited_frames": res.cited_frames,
            }
        print(
            f"{'OK ' if ok else 'MISS'} f1={score:.2f} {secs:5.1f}s [{res.provider}] "
            f"{q['question']}",
            flush=True,
        )
        time.sleep(1)
    summary = _ask(conn, SUMMARY_Q, llm)
    if summary.source == "live":
        cache[agent.cache_key(SUMMARY_Q)] = {
            "text": summary.text,
            "cited_frames": summary.cited_frames,
        }
    agent.QA_CACHE.write_text(json.dumps(cache, indent=1, sort_keys=True))
    n = len(rows)
    report = {
        "model": agent.MODEL,
        "queries": n,
        "answer_accuracy": round(sum(r["accurate"] for r in rows) / n, 3),
        "cited_frames_f1": round(sum(r["f1"] for r in rows) / n, 3),
        "latency_s_p50": sorted(r["seconds"] for r in rows)[n // 2],
        "thresholds": th,
        "summary": summary.text,
        "rows": rows,
    }
    (paths.REPO_ROOT / "evals" / "results" / "queries.json").write_text(
        json.dumps(report, indent=1)
    )
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    main()
