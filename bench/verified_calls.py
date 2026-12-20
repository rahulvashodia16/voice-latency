"""Independent callers for the lost-speech development study.

Build the microphone and the blinded grading information separately. Hidden
continuations never enter the text, call notes, worker settings or filenames.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from bench.challenges import RATE, clip, speak
from bench.trial import sha


def render(item, voice):
    text = item["text"]
    main = speak(text, voice)
    if "lost" in item and "correction" in item:
        raise ValueError("Ambiguous caller break")
    if "lost" in item:
        # Transmit just an onset. Do not add a corrected word to the
        # microphone script or to any message visible to the live agent.
        tail = speak(item["lost"], voice)[: round(RATE * 0.075)].copy()
        if len(tail) != round(RATE * 0.075) or np.max(np.abs(tail)) < 0.01:
            raise ValueError("Missing acoustic fragment")
        tail[-80:] *= np.linspace(1, 0, 80)
        return text, np.concatenate([main, np.zeros(round(RATE * 0.310)), tail])
    if "correction" in item:
        tail = speak(item["correction"], voice)
        return text + " " + item["correction"], np.concatenate(
            [main, np.zeros(round(RATE * 0.430)), tail]
        )
    return text, main


def build(source, destination, voice):
    raw = json.loads(source.read_text())
    if set(raw) != {"notes", "turns"} or len(raw["turns"]) != 10:
        raise ValueError("Expected ten requests")
    destination.mkdir(parents=True, exist_ok=False)
    turns, reviews = [], []
    for index, item in enumerate(raw["turns"], 1):
        fields = {2: {"lost"}, 8: {"correction"}}.get(index, set())
        if set(item) != {"text", "reference"} | fields or not all(
            isinstance(v, str) and v.strip() for v in item.values()
        ):
            raise ValueError("Unexpected structure")
        text, signal = render(item, voice)
        info = clip(destination, index, text, signal)
        turns.append(info)
        reviews.append(
            dict(file=info["file"], sha256=sha(destination / info["file"]), reference=item["reference"])
        )
    result = dict(notes=raw["notes"], turns=turns)
    if raw["turns"][1]["lost"].casefold() in json.dumps(result, ensure_ascii=False).casefold():
        raise ValueError("Hidden continuation present in manifest")
    for name, data in (("input", result), ("review-only", dict(voice=voice, clips=reviews))):
        path = destination / (name + ".json")
        path.write_text(json.dumps(data, indent=2) + "\n")
        print(name, len(turns), sha(path))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("voice", choices=("Karen", "Rishi"))
    build(**vars(p.parse_args()))
