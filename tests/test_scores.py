"""Fix C: the About tab's scores come from evals/results, never hard-coded."""

import json

from perimeter_watch import scores


def test_summary_reads_current_results(tmp_path):
    alerts = {"expected": 10, "raised": 9, "recall": 0.9, "precision": 1.0, "false_alerts": 0,
              "missed": [["s3_obstruction", 32]]}  # fmt: skip
    (tmp_path / "alerts.json").write_text(json.dumps(alerts))
    reasons = tmp_path / "reasons.toml"
    reasons.write_text('[[miss]]\nrule = "s3_obstruction"\nframe = 32\nreason = "no blocking"\n')
    (tmp_path / "extraction_v4.json").write_text(
        json.dumps(
            {
                "heldout": {
                    "faithfulness": {"value": 1.0},
                    "completeness": {"value": 0.824},
                    "visibility_accuracy": {"value": 1.0},
                }
            }
        )
    )
    (tmp_path / "queries.json").write_text(json.dumps(
        {"queries": 15, "answer_accuracy": 0.8, "cited_frames_f1": 0.724}))  # fmt: skip
    text = scores.summary(tmp_path, prompt_version="v4", reasons=reasons)
    assert "9 of 10" in text and "0 false" in text
    assert "missed S3 obstruction at frame 32: no blocking" in text
    assert "1.00" in text and "0.82" in text
    # a query score measured on other extraction data is never quoted
    assert "12 of 15" not in text and "pending" in text


def test_query_score_quoted_only_when_measured_on_current_prompt(tmp_path):
    (tmp_path / "queries.json").write_text(json.dumps(
        {"queries": 15, "answer_accuracy": 0.8, "cited_frames_f1": 0.724,
         "prompt_version": "v4"}))  # fmt: skip
    text = scores.summary(tmp_path, prompt_version="v4")
    assert "12 of 15 accurate" in text and "0.724" in text  # never rounded up past a threshold


def test_query_score_is_labelled_with_provider(tmp_path):
    (tmp_path / "queries.json").write_text(json.dumps(
        {"queries": 15, "answer_accuracy": 0.8, "cited_frames_f1": 0.7, "prompt_version": "v4",
         "answered_by": {"cerebras": 15}, "models": {"cerebras": "qwen-3.8-27b"}}))  # fmt: skip
    assert "cerebras qwen-3.8-27b x15" in scores.summary(tmp_path, prompt_version="v4")


def test_summary_says_not_measured_when_missing(tmp_path):
    text = scores.summary(tmp_path, prompt_version="v9")
    assert "not measured" in text


def test_query_misses_listed_with_reasons(tmp_path):
    rows = [{"question": "A?", "accurate": False}, {"question": "B?", "accurate": True}]
    (tmp_path / "queries.json").write_text(json.dumps(
        {"queries": 2, "answer_accuracy": 0.5, "cited_frames_f1": 0.5, "prompt_version": "v4",
         "rows": rows}))  # fmt: skip
    reasons = tmp_path / "q.toml"
    reasons.write_text('[[miss]]\nquestion = "A?"\nreason = "why A"\n'
                       '[[miss]]\nquestion = "B?"\nreason = "why B"\n')  # fmt: skip
    text = scores.summary(tmp_path, prompt_version="v4", query_reasons=reasons)
    assert "Misses: A? (why A)" in text and "why B" not in text
