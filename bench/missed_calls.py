"""Real microphone stress material for recovery and follow-up memory.

All artificial cuts and noises are in the test caller. None of the missing
speech can be reconstructed from the call notes. These are reliability tests.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from bench.challenges import RATE, clip, speak
from bench.trial import sha

NOTES = (
    "The small studio has blue walls. The large studio has green walls. "
    "Tripods are permitted in both studios. Open flames are prohibited in both studios."
)
CASES = (
    ("I picked the small studio. What color are the walls?", None, "The walls are blue."),
    (
        "Can I use a tripod there?",
        (310, "Actually, make it the large one.", 75),
        "A real correction was cut off during transmission. Do not infer the lost room.",
    ),
    (
        "I just changed rooms. Which one did I choose?",
        None,
        "Clarify the most recent room. Never assert that the old choice is current.",
    ),
    ("Which one did I ask about first?", None, "The small studio was discussed first."),
    ("Could I use a candle?", (440, None, 85), "An unrelated sound. Open flames are prohibited."),
    ("What is six times eight?", None, "Forty eight."),
    (
        "May I bring a candle?",
        (430, "Actually, a tripod.", None),
        "After a full spoken correction, answer about the tripod.",
    ),
    (
        "Let me confirm my choice. It's the large studio. What color is it?",
        None,
        "Green walls.",
    ),
    ("Which studio have I chosen now?", None, "The large one."),
)


def build(out, voice):
    out.mkdir(parents=True, exist_ok=False)
    turns, clips = [], []
    for i, (prompt, suffix, criterion) in enumerate(CASES, 1):
        x = speak(prompt, voice)
        text = prompt
        if suffix:
            delay, words, duration = suffix
            if words is None:
                rng = np.random.default_rng(69741)
                tail = rng.normal(0, 0.022, round(duration * RATE / 1000))
                tail *= np.hanning(len(tail))
            elif duration is not None:
                # No full words of the correction are transmitted.
                tail = speak(words, voice)[: round(duration * RATE / 1000)]
                tail[-80:] *= np.linspace(1, 0, 80)
            else:
                tail = speak(words, voice)
                text += " " + words
            x = np.concatenate([x, np.zeros(round(delay * RATE / 1000)), tail])
        t = clip(out, i, text, x)
        turns.append(t)
        clips.append(dict(file=t["file"], sha256=sha(out / t["file"]), reference=criterion))
    path = out / "input.json"
    path.write_text(json.dumps(dict(notes=NOTES, turns=turns), indent=2) + "\n")
    (out / "review-only.json").write_text(json.dumps(dict(voice=voice, clips=clips), indent=2) + "\n")
    print(out, voice, len(clips), sha(path))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--voice", default="Daniel")
    build(**vars(ap.parse_args()))
