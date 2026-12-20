"""Independent synthetic fields for comparing telephone recognition.

All four voices say all requests. No device labels or vocabulary steering.
Build before sending to any service and keep the source recordings private.
"""

import argparse
import json
from pathlib import Path

from bench.challenges import clip, speak
from bench.trial import sha

VOICES = ("Rishi", "Daniel", "Karen", "Samantha")
CASES = [
    ("calculation", "What is six times thirteen?"),
    ("calculation", "What is eight times twelve?"),
    ("calculation", "No, how much is five times eighteen?"),
    ("calculation", "What is four multiplied by three?"),
    ("variable", "What is A times nine in algebra?"),
    ("variable", "How do you write B times six?"),
    ("correction", "I meant eighty, not eighteen."),
    ("correction", "Please use five zero four. Sorry, five zero six."),
    ("correction", "From gate thirteen, not gate thirty."),
    ("correction", "Twelve passes, sorry, twenty passes."),
    ("time", "Does the clock say eight minutes past three?"),
    ("time", "Should I arrive at a quarter to five?"),
]


def build(dest):
    dest.mkdir(parents=True)
    turns, labels = [], []
    for name in VOICES:
        for category, request in CASES:
            turn = clip(dest, len(turns) + 1, request, speak(request, name))
            digest = sha(dest / turn["file"])
            turns.append(dict(turn, sha256=digest))
            labels.append(dict(file=turn["file"], family=category, voice=name))
    if len({t["sha256"] for t in turns}) != len(turns):
        raise ValueError("Duplicate synthesized clip")
    (dest / "input.json").write_text(json.dumps(dict(notes="", turns=turns), indent=2) + "\n")
    (dest / "families.json").write_text(json.dumps(labels, indent=2) + "\n")
    print("Built", len(turns), "utterances", sha(dest / "input.json"))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    build(p.parse_args().dest)
