# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

A drone security analyst agent: it fuses drone telemetry with frame captions to raise alerts with cited evidence, and answers questions about past footage. Built for an assignment; see `docs/specs/PROBLEM_STATEMENT.pdf`.

This file only points to the docs; it copies nothing from them, so it can't drift from them. The docs in `docs/` are local only (gitignored). If one is missing, say so and stop; don't guess its contents.

## Read before working

The docs govern how work proceeds; they are not background reading.

- `docs/specs/PROBLEM_STATEMENT.pdf`: the assignment. Wins every conflict.
- `docs/specs/VISION.md`: how to think (§4) and how to report to Nakul (§6). Re-read before each phase.
- `docs/specs/DEVELOPMENT_RULES.md`: git flow, TDD scope, eval pre-registration, code style, drift, logs, Definition of Done.
- `docs/specs/IMPLEMENTATION_PLAN.md`: architecture, the fixed architectural points (§2), phases with branch names and their Done-when.
- `docs/specs/DECISIONS.md`: confirmed decisions (D-entries). Read the relevant ones before changing anything they cover; don't relitigate them silently.

Below the PDF there is no fixed order between docs: raise a conflict with Nakul instead of picking a winner.

**If a decision or plan step doesn't hold up against what you find, stop and flag it before building** (DEVELOPMENT_RULES §7). Never build a silent workaround.

**After any context compaction:** re-read DEVELOPMENT_RULES §1, §1a and §7, and the current phase in IMPLEMENTATION_PLAN.

## Living logs

Kept by you, written at the point of use, not afterwards from memory (DEVELOPMENT_RULES §8):

- `docs/ISSUE_LOG.md`: every mistake, wrong assumption or silent decision, as `I-NNN` entries. Read open entries before each phase.
- `docs/EXPERIMENT_LOG.md`: what was tried, numbers, failures, key prompts, scale observations.

## Current state

Update this section at each merge into `develop`: phase, branch, what works, what blocks. Keep it to a few lines; details belong in the logs.

- All 8 phases merged; app live at https://perimeter-watch.streamlit.app/ from `main`. Keep-alive is a manual 6-hourly check (D67).
- Extraction: local `qwen3.5:9b`, prompt v4 (neutral examples, I-012, D69), cache in `artifacts/`. Engine: `timeline.py` (identity, coverage, controlled cooking smoke) + `rules.py`; alert text = templates (D66).
- Agent: Cerebras `qwen-3.8-27b` first, Groq fallback, then saved answers (D70); keys in `.env` / host secrets. Saved answers: `evals/refresh_qa_cache.py`.
- Dashboard: Alerts (evidence chain, replay panel), Live patrol (`live.stream_events`, shared with the CLI), Ask, Frames, Log, About (scores from `evals/results`). Two scenarios via the sidebar (D73): text patrol and a real clip (`data/real_clip`, captioned by `adapters/caption_images.py`).
- Process (D74, D75): work goes to the `staging` branch, deployed at https://perimeter-watch-real-video.streamlit.app/. Nakul runs an independent check there; only after his confirmation is `staging` merged to `develop` and `main` (stable app, both scenarios since D75). Never commit to `main` directly.
- Before calling anything done: `python -m pytest`, then `python e2e/browser_check.py <local URL>` and the deployed URL (the host reuses processes; see I-014, I-015, I-020, I-023, I-027).
- Rolled-back merges are undone with `git revert`; to bring that code back, revert the reverts first (a plain merge leaves the reverts in effect).
- Report and video are Nakul's (D51).

## Hard rules that are easy to break by accident

- The name of the company that set the assignment must never appear in a tracked file, commit message, branch name, prompt or UI text (DEVELOPMENT_RULES §1a). The terms are in `docs/specs/FORBIDDEN_TERMS.txt`; never copy them anywhere else.
- `data/scenario/` is signed off and read-only. The pipeline reads only `data/scenario/input/` and its own `artifacts/`; only `evals/` reads ground truth.
- Never commit to `main` or `develop` directly; one `feature/<name>` branch per phase, merged with `--no-ff`. Commit messages cite D-entries or issue ids.
- Don't set up CI, hooks or pipelines (D17); keep-alive is a manual check (D67).

## Commands

Setup, app, test and lint commands are created in phase 0A and documented in `README.md`. Existing data tooling (stdlib Python):

```bash
python3 data/scenario/coverage_check.py data/scenario/generated/frames_captioned.jsonl data/scenario/generated/ground_truth.json
python3 data/scenario/coverage_check.py --split data/scenario/input data/scenario/ground_truth
bash data/scenario/example/run_selftest.sh
```

`run_selftest.sh` uses GNU `sed -i`; on macOS it fails at the `split_leak` step unless GNU sed is first on `PATH`.
