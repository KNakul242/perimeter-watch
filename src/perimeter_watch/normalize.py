"""Deterministic normalization of extracted attribute values (D55).

The verbatim span stays on the row for faithfulness; identity matching and the allowlist use
the normalized value. Mappings are general vocabulary, not this scenario's wording (rules §3).
"""

import re

# Upper-body garments collapse to "top": a drone sees a coloured torso, not the cut of a hoodie.
GARMENTS = {
    "top", "hoodie", "hooded", "sweatshirt", "shirt", "t-shirt", "tshirt", "jacket",
    "sweater", "jumper", "coat", "apron", "vest", "jersey", "blouse", "fleece",
}  # fmt: skip
COLOURS = {
    "black", "white", "grey", "red", "blue", "green", "yellow", "orange", "purple",
    "pink", "brown", "silver", "beige", "navy", "dark", "light",
}  # fmt: skip
SPELLINGS = {"gray": "grey"}


def _singular(token: str) -> str:
    return token[:-1] if token.endswith("s") and token[:-1] in GARMENTS else token


def _tokens(text: str) -> list[str]:
    return [_singular(SPELLINGS.get(t, t)) for t in re.findall(r"[a-z0-9\-]+", text.lower())]


def normalize(key: str, raw: str) -> str:
    raw = str(raw).strip()
    if key == "text":
        return raw  # signs are evidence verbatim
    if key == "blocking":
        return "true" if raw else "false"
    tokens = _tokens(raw)
    if key == "top":
        colours = [t for t in tokens if t in COLOURS]
        garment = ["top"] if any(t in GARMENTS for t in tokens) else []
        return " ".join(colours + garment) or " ".join(tokens)
    if key in ("make", "model"):
        return re.sub(r"[\s\-]", "", raw.lower())
    return " ".join(tokens)
