"""The pipeline opens no data path outside data/scenario/input/ and artifacts/ (D52).

An allowlist, not a denylist: generated/ and example/ hold facts too. Uses a
Python audit hook, so it sees every file open and sqlite connect made while
the pipeline's startup runs.
"""

import sys
from pathlib import Path

import pytest

from conftest import REPO_ROOT
from perimeter_watch import startup

ALLOWED = [
    REPO_ROOT / "data" / "scenario" / "input",
    REPO_ROOT / "artifacts",
    REPO_ROOT / "src",  # package code and lazy imports
    REPO_ROOT / ".venv",  # installed libraries
]

_recording: list[list[str]] = []


def _hook(event: str, args: tuple) -> None:
    if _recording and event in ("open", "sqlite3.connect") and args:
        target = args[0]
        if isinstance(target, (str, bytes, Path)):
            _recording[-1].append(target.decode() if isinstance(target, bytes) else str(target))


sys.addaudithook(_hook)


def _opened_during(fn) -> list[Path]:
    _recording.append([])
    try:
        fn()
    finally:
        paths = _recording.pop()
    return [Path(p).resolve() for p in paths if p not in (":memory:", "")]


def _violations(paths: list[Path]) -> list[Path]:
    inside_repo = [p for p in paths if p.is_relative_to(REPO_ROOT)]
    return [p for p in inside_repo if not any(p.is_relative_to(a) for a in ALLOWED)]


def test_startup_reads_only_allowed_paths():
    paths = _opened_during(startup.run)
    assert paths, "audit hook recorded nothing; the test would prove nothing"
    assert not _violations(paths)


def test_boundary_check_catches_ground_truth_read():
    gt = REPO_ROOT / "data" / "scenario" / "ground_truth" / "ground_truth.json"
    paths = _opened_during(lambda: gt.read_text())
    assert _violations(paths) == [gt.resolve()]


@pytest.mark.parametrize("sub", ["generated", "example"])
def test_boundary_check_catches_other_scenario_dirs(sub):
    target = next((REPO_ROOT / "data" / "scenario" / sub).glob("*.json"))
    assert _violations(_opened_during(target.read_text)) == [target.resolve()]
