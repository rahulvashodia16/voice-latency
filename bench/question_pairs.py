"""Construct matched microphone prefixes to test whether an apparent question was final."""

import argparse
import json
from pathlib import Path

import numpy as np

from bench.challenges import RATE, clip, speak
from bench.trial import sha

# For each speaker the two cases start with the exact same utterance.
# Each isolated first part is also a possible request in a conversation.
PAIRS = (
    ("Could you show us?", "Where the nearest entrance is."),
    ("Will you tell them?", "How long the trip will take."),
    ("Can you remind me?", "Which room I should go to."),
    ("Could you read it?", "From the second paragraph onward."),
    ("Did he ask you?", "About the festival next year."),
    ("Can you hear me?", "Even with the window open."),
    ("Would you help her?", "Understand these instructions."),
    ("Do they know him?", "Or have they only seen his photograph."),
    ("Could you explain the price?", "Including delivery and taxes."),
    ("Can I change the date?", "I meant the time."),
    ("What's the plan?", "For the second day."),
    ("What will it cost?", "If I bring two more people."),
)
VOICES = ("Tessa", "Aman (English (India))", "Daniel", "Samantha")


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    for voice in VOICES:
        for i, (prefix, suffix) in enumerate(PAIRS):
            first, second = (speak(text, voice) for text in (prefix, suffix))
            for silence in (0, 400, 640, 900):
                pcm, text = first, prefix
                if silence:
                    pcm = np.concatenate((first, np.zeros(RATE * silence // 1000), second))
                    text += " " + suffix
                row = clip(out, len(rows) + 1, text, pcm)
                rows.append(
                    dict(
                        **row,
                        sha256=sha(out / row["file"]),
                        voice=voice,
                        pair=i + 1,
                        pause_ms=silence,
                        prefix_samples=len(first),
                    )
                )
    (out / "input.json").write_text(json.dumps(dict(turns=rows), indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    build(cli.parse_args().out)
