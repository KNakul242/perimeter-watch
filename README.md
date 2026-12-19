# perimeter-watch

Drone security agent that fuses telemetry with frame captions to raise real-time alerts with cited evidence and answer questions about past footage.

## Setup

Python 3.12+ (developed on 3.13; the Streamlit Cloud host runs 3.14).

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pip install -e .                      # editable install for development
cp .env.example .env                                      # fill in values; never commit .env
```

## Run

```bash
.venv/bin/streamlit run streamlit_app.py
```

At startup the app loads the site config and rebuilds its SQLite database (`artifacts/perimeter.db`) from `data/scenario/input/` and the extraction cache (`artifacts/extraction_cache.jsonl`), with no LLM call. The database is read-only after that.

## Test and lint

```bash
.venv/bin/python -m pytest                       # default suite: offline, fast, deterministic
.venv/bin/python -m pytest tests/test_config.py::test_zones_match_scenario   # one test
.venv/bin/python -m pytest -m llm                # tests that call a real LLM (opt-in)
.venv/bin/ruff format . && .venv/bin/ruff check .
```

The coverage self-test (`data/scenario/example/run_selftest.sh`) needs GNU sed and is skipped on macOS.

## Pipeline and evals

```bash
ollama serve & ollama pull qwen3.5:9b                    # local extractor (D63)
.venv/bin/python -m perimeter_watch.extract --subset dev # or --subset all; cached, resumable
.venv/bin/python -m perimeter_watch.live                 # stream frames as if live; prints alerts
.venv/bin/python -m evals.extraction_eval                # completeness, faithfulness, recall@FPR
.venv/bin/python -m evals.alert_eval                     # alert P/R, escalations, false alerts/day
set -a; . ./.env; set +a; .venv/bin/python -m evals.query_eval   # 15 questions live (Cerebras, Groq fallback)
.venv/bin/python -m evals.experiments                    # confidence sweep, rule-change replay, latency
.venv/bin/python -m evals.scale_bench 1 30 100 365       # engine throughput vs days of history
```

End-to-end browser check (needs `pip install playwright==1.65.3 && playwright install chromium`):

```bash
.venv/bin/python e2e/browser_check.py https://perimeter-watch.streamlit.app/   # or a local URL
```

Thresholds are pre-registered in `evals/thresholds.toml`; results land in `evals/results/`.
Secrets: `CEREBRAS_API_KEY` (primary) and `GROQ_API_KEY` (fallback) in `.env` locally and in the app's secrets on Streamlit Cloud. The agent tries Cerebras, then Groq, then shows a saved answer (D70).

## Real clip scenario

A second scenario (sidebar: "Real clip (video)") runs a real drone clip through the same pipeline
(D73): 19 frames sampled at 1 fps, captioned with a zone per frame by a local vision model, then
the unchanged extractor, tables and rules. Telemetry is synthetic and the zone is inferred from
the image as a stand-in for GPS + geofence; there is no ground truth and no scores are claimed.
Source and licence: `data/real_clip/SOURCE.md`. To regenerate:

```bash
ollama pull llava-llama3:8b
.venv/bin/python adapters/caption_images.py data/real_clip 2026-12-20T14:00:00
.venv/bin/python -m perimeter_watch.extract --subset all --scenario real_clip
```

## Data

- `data/scenario/input/`: frames, telemetry (separate streams) and the vehicle allowlist. The only scenario data the pipeline reads; a test enforces this.
- `data/scenario/ground_truth/`: used by the eval harness only.
- `data/scenario/` is a signed-off dataset; check it with `python3 data/scenario/coverage_check.py --split data/scenario/input data/scenario/ground_truth`.

## Live demo

https://perimeter-watch.streamlit.app/

If you see a wake-up screen, click the button; it takes about 30 seconds.

## Deploy

Streamlit Community Cloud, from `main`, entrypoint `streamlit_app.py`, Python 3.14. Secrets go in the app's secrets settings, never in the repo.

Keep-alive: Streamlit Community Cloud sleeps an app after about 12 hours without a visit, so the app is opened by hand every 6 hours through the review period (D67).
