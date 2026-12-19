"""Extraction wiring (D3): request building, response parsing, retries, cache records.

These tests mock the model. They prove the wiring around the LLM, not extraction quality,
which the eval measures (DEVELOPMENT_RULES §2).
"""

import json
import urllib.error

import pytest

from perimeter_watch import extract, extraction_cache

CAPTION = "Frame 9: A person in a red hoodie stands at the gate."
GOOD = {
    "visibility": {"value": "clear", "span": ""},
    "observations": [
        {
            "object_type": "person",
            "span": "A person in a red hoodie",
            "confidence": 0.9,
            "attributes": [{"key": "top", "span": "red hoodie", "value": "red hoodie"}],
        }
    ],
}


def test_request_is_one_frame_with_strict_schema():
    req = extract.build_request(CAPTION)
    assert req["format"] == extract.SCHEMA
    assert req["options"]["temperature"] == 0
    user = [m for m in req["messages"] if m["role"] == "user"]
    assert len(user) == 1 and CAPTION in user[0]["content"]  # no neighbouring frames (D63)


def test_schema_constrains_keys_and_types():
    item = extract.SCHEMA["properties"]["observations"]["items"]
    keys = item["properties"]["attributes"]["items"]["properties"]["key"]["enum"]
    assert set(keys) == set(extract.ATTRIBUTE_KEYS)
    assert "sign" in item["properties"]["object_type"]["enum"]


def test_parse_accepts_valid_output():
    assert extract.parse_output(json.dumps(GOOD)) == GOOD


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        json.dumps({"observations": []}),  # no visibility
        json.dumps({**GOOD, "observations": [{"object_type": "person"}]}),  # missing fields
        json.dumps({**GOOD, "visibility": {"value": "dark", "span": ""}}),  # bad enum
    ],
)
def test_parse_rejects_output_outside_schema(text):
    with pytest.raises(extract.ExtractionError):
        extract.parse_output(text)


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_extract_frame_builds_cache_record():
    client = FakeClient([json.dumps(GOOD)])
    rec = extract.extract_frame(9, CAPTION, client, model="m", prompt_version="p")
    assert rec["key"] == extraction_cache.cache_key(9, CAPTION, "m", "p")
    assert rec["output"] == GOOD and rec["error"] is None
    assert rec["latency_s"] >= 0


def test_extract_frame_retries_transport_and_parse_errors():
    client = FakeClient([urllib.error.URLError("down"), "garbage", json.dumps(GOOD)])
    rec = extract.extract_frame(9, CAPTION, client, model="m", prompt_version="p", retries=2)
    assert client.calls == 3 and rec["output"] == GOOD


def test_extract_frame_gives_up_with_error_record():
    client = FakeClient(["garbage"] * 3)
    rec = extract.extract_frame(9, CAPTION, client, model="m", prompt_version="p", retries=2)
    assert rec["output"] is None and "ExtractionError" in rec["error"]
