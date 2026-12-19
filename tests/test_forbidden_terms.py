"""The assigning company's name never reaches git (DEVELOPMENT_RULES §1a, D50, D59).

Terms are read from the local-only docs; this file never contains them.
"""

import subprocess

import pytest

from conftest import REPO_ROOT

TERMS_FILE = REPO_ROOT / "docs" / "specs" / "FORBIDDEN_TERMS.txt"


@pytest.fixture(scope="module")
def terms() -> list[str]:
    if not TERMS_FILE.exists():
        pytest.skip(f"{TERMS_FILE} absent (host/CI have no docs/); name check not run")
    found = [t.strip().lower() for t in TERMS_FILE.read_text().splitlines() if t.strip()]
    assert found, "FORBIDDEN_TERMS.txt is empty"
    return found


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout


def _hits(text: str, terms: list[str]) -> list[str]:
    low = text.lower()
    return [t for t in terms if t in low]


def test_no_term_in_tracked_files(terms):
    bad = []
    for rel in _git("ls-files").splitlines():
        path = REPO_ROOT / rel
        if not path.is_file():
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        if _hits(text, terms) or _hits(rel, terms):
            bad.append(rel)
    assert not bad, f"forbidden term in tracked files: {bad}"


def test_no_term_in_commit_messages(terms):
    assert not _hits(_git("log", "--all", "--format=%B"), terms)


def test_no_term_in_branch_names(terms):
    assert not _hits(_git("branch", "-a", "--format=%(refname)"), terms)
