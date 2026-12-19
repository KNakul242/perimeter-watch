"""Data gate: the signed-off scenario passes its coverage check (D38, D48)."""

import subprocess
import sys

import pytest

from conftest import REPO_ROOT

SCENARIO = REPO_ROOT / "data" / "scenario"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True)


def test_merged_dataset_passes_coverage_check():
    r = _run(
        sys.executable,
        str(SCENARIO / "coverage_check.py"),
        str(SCENARIO / "generated" / "frames_captioned.jsonl"),
        str(SCENARIO / "generated" / "ground_truth.json"),
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_split_streams_pass_coverage_check():
    r = _run(
        sys.executable,
        str(SCENARIO / "coverage_check.py"),
        "--split",
        str(SCENARIO / "input"),
        str(SCENARIO / "ground_truth"),
    )
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(
    sys.platform == "darwin",
    reason="run_selftest.sh uses GNU `sed -i`; skipped on macOS by Nakul's choice (I-002)",
)
def test_coverage_check_selftest():
    r = _run("bash", str(SCENARIO / "example" / "run_selftest.sh"))
    assert r.returncode == 0 and "SELFTEST OK" in r.stdout, r.stdout + r.stderr
