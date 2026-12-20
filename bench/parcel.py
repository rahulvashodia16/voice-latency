"""Build the separate caller for the multi-turn training comparison. Writes files only."""

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.fixtures import RATE, speak

NOTES = (
    "The courier's standard parcel weight limit is six kilograms. The drop-off desk is on Willow "
    "Street. Same-day delivery costs eleven pounds per parcel."
)
QUESTIONS = [
    "I need to send a parcel. Where do I drop it off?",
    "It weighs eight kilograms. Will that qualify for your standard service?",
    "Sorry, it actually weighs five. Is that within the limit?",
    "How much would same day delivery cost for two parcels?",
    "Can you arrange a pickup for me?",
    "How late is the desk open on Mondays?",
    "Switching topics. Why does a ball bounce?",
    "What is seventeen plus twenty six?",
    "Can you see how much battery is left on my phone?",
    "How heavy was my parcel again?",
]


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    turns = []
    for i, words in enumerate(QUESTIONS, 1):
        clip = speak(words, "Rishi (English (India))", 167)
        name = f"{i}.flac"
        data = np.pad(clip * 0.78 / np.max(np.abs(clip)), (0, RATE // 8))
        sf.write(out / name, data, RATE, subtype="PCM_16")
        turns.append(dict(text=words, file=name, end_ms=round(1000 * len(clip) / RATE, 3)))
    (out / "input.json").write_text(json.dumps(dict(notes=NOTES, turns=turns), indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    build(parser.parse_args().out)
