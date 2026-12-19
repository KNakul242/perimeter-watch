"""Data paths resolve inside the repo, not inside site-packages (I-004)."""

from perimeter_watch import paths


def test_repo_root_contains_scenario_input():
    # Fails when the package is installed non-editable: __file__ then lives in
    # site-packages and every data path points there (the first deploy crash).
    assert (paths.REPO_ROOT / "data" / "scenario" / "input").is_dir(), paths.REPO_ROOT
