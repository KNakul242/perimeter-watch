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

## Data

- `data/scenario/input/`: frames, telemetry (separate streams) and the vehicle allowlist. The only scenario data the pipeline reads; a test enforces this.
- `data/scenario/ground_truth/`: used by the eval harness only.
- `data/scenario/` is a signed-off dataset; check it with `python3 data/scenario/coverage_check.py --split data/scenario/input data/scenario/ground_truth`.

## Deploy

Streamlit Community Cloud, from `main`, entrypoint `streamlit_app.py`, Python 3.14. Secrets go in the app's secrets settings, never in the repo.
