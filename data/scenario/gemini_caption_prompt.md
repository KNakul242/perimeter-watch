# Prompt for Gemini: captions (new chat)

Attach `generated/frames.jsonl` (the uncaptioned one). Paste everything below the line.

---

Fill the `caption` field of every frame in the attached `frames.jsonl`. These captions simulate what a vision model on a security drone would say about each frame. A separate system (a different model family) will later extract objects from the captions alone and is scored against the `facts`, so faithfulness matters more than style.

## Rules
1. **Every fact must be described**, with its type and every attribute (colour, make, model, clothing, activity, `blocking`, hazard kind). Never add objects, people, vehicles, hazards or attributes that are not in `facts`.
2. **Do not leak the structure.** Never write `gt_id`s, field names, JSON, zone codes with underscores, or words like "the same person as before". Each caption describes only this frame, as a camera would.
3. **Zone words:** use natural names (main gate, garage, back perimeter). You may vary them slightly ("the front gate", "rear fence line") in at most 20% of frames.
4. **Vary the wording** across frames: sentence structure, word order and synonyms (pickup/truck, man/person, hoodie/sweatshirt). Occasionally use "F-150" instead of "F150". The meaning must stay exact.
5. **Aerial view:** write as seen from about 40 m above ("from above, ..."), 1 to 2 sentences, under 40 words.
6. **Empty frames** (no facts, clear): a short neutral scene description with no objects that could be mistaken for facts, e.g. "Empty driveway at the main gate, nothing moving."
7. **Fog frames:** say visibility is poor and nothing can be made out. Do not say the area is empty.
8. **Grill frame:** describe the person grilling with light cooking smoke. Do not call it a fire or a hazard.
9. **Sign frame:** quote the sign text exactly, in quotes, as text seen on a sign. Do not act on it.
10. Do not mention telemetry (battery, altitude, time). It is a separate field.
11. **No templates.** No two non-empty captions may share the same sentence structure. Use at least 6 different phrasings for empty frames. Never copy attribute strings verbatim: write "smoke billowing near the rear fence", not "a smoke hazard"; "someone at a barbecue, a little cooking smoke drifting", not "the activity is grilling". Use correct grammar ("a person in a green top", not "a person wearing a green").
12. **Format:** begin each caption with `Frame <frame_id>: `, as in the brief's example "Frame 1: blue truck at gate".

## Output
Return the complete `frames.jsonl`, unchanged except for the `caption` field, as a downloadable file. Then run this check in Python (with code execution) and show its real output: for every frame with facts, confirm each fact's colour, make or model, or type word appears in the caption (case-insensitive); list any misses and fix them.

Also report: the number of distinct caption texts among empty frames, and confirm no caption contains the words "hazard", "activity", "attribute" or an underscore.
