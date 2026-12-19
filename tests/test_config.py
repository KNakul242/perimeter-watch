"""Pipeline config: zones and thresholds in one place, allowlist from site data (D11, D49)."""

import json

import pytest

from conftest import REPO_ROOT
from perimeter_watch import config

GT = json.loads((REPO_ROOT / "data/scenario/ground_truth/ground_truth.json").read_text())


def test_zones_match_scenario():
    assert set(config.ZONES) == set(GT["zones"])


def test_thresholds_equal_ground_truth_values():
    # The pipeline keeps its own copy; this guards against the two drifting apart.
    t = config.THRESHOLDS
    for key, expected in GT["thresholds"].items():
        value = getattr(t, key)
        if hasattr(value, "strftime"):
            value = value.strftime("%H:%M")
        assert value == expected, key


def test_allowlist_loads_site_config():
    vehicles = config.load_allowlist()
    assert {(v["color"], v["make"], v["model"]) for v in vehicles} == {
        ("grey", "Honda", "Civic"),
        ("blue", "Ford", "F150"),
    }


@pytest.mark.parametrize(
    "entry", [{"color": "blue", "make": "Ford"}, {"color": "blue", "make": "", "model": "F150"}]
)
def test_allowlist_rejects_incomplete_entry(tmp_path, entry):
    # A partial entry would allowlist every vehicle matching fewer attributes (D49).
    p = tmp_path / "allowlist.json"
    p.write_text(json.dumps({"vehicles": [entry]}))
    with pytest.raises(ValueError, match="allowlist"):
        config.load_allowlist(p)
