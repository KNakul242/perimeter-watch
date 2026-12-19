# Real clip: source, licence, attribution

- Video: "Drone footage of a property used in business", Pexels,
  https://www.pexels.com/video/drone-footage-of-a-property-used-in-business-3622523/
- Licence: Pexels licence (free to use, modify and share; no attribution required, but given
  here): https://www.pexels.com/license/
- Source file: `source.mp4` (19.3 s, 2562×1440, 29.97 fps) is kept locally and not committed.
- Frames (`frames/`): 19 frames sampled at 1 per second with ffmpeg
  (`fps=1,scale=1280:-1`, `-q:v 3`); these are committed.
- Captions and zones (`input/frames.jsonl`, raw outputs in `vlm_raw.jsonl`): one call per frame
  to LLaVA-Llama3 8B (a vision adapter on Meta Llama 3; Llama 3.2 Vision can't be loaded by
  Ollama 0.40.24) via `adapters/caption_images.py`, JSON output, temperature 0, zone restricted
  to main_gate / back_perimeter / garage. Timestamps daytime (14:00), 1 s apart.
- Telemetry (`input/telemetry.jsonl`): SYNTHETIC, one reading 1 s before each frame; location =
  the image's zone (`zone_source: vlm_stand_in`, a stand-in for GPS + geofence); battery falling
  from 80; no GPS.
- Allowlist: copied unchanged from the text scenario.
- No ground truth: no scores are claimed for this scenario.
- Sources considered and dropped: the Dragon Lake Parking dataset (Dryad, CC0) has trajectory
  annotations only, no video; a Wikimedia Commons station fly-around (CC BY-SA 4.0) was replaced
  by this clip.
- Zone inferred from the image as a stand-in for GPS + geofence; telemetry synthetic; no ground
  truth, no scores.
