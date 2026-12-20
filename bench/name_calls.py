"""Development-only callers for end-to-end tests of uncertain words.

Only the ordinary notes and microphone reach an isolated call. A homophone
with conflicting facts needs clarification even if both recognizers happen
to prefer the same spelling. Other questions have a unique factual answer.
"""

import argparse
import json
import random
from pathlib import Path

from bench.challenges import clip, speak
from bench.trial import sha

# Balanced over two synthetic voices. No recognizer output determines inclusion.
VOICES = ("Rishi", "Samantha")
CASES = (
    (
        "different",
        "Clark runs painting on Monday. Clarke runs pottery on Tuesday.",
        "When does Clark teach?",
        "Distinguish the spelling with a final E from the other before picking a day.",
    ),
    (
        "different",
        "Gale checks tickets at the river gate. Gail works at the north gate.",
        "At which gate will I find Gail?",
        "Distinguish the two spellings before choosing a gate.",
    ),
    (
        "same",
        "The Gray salon and the Grey salon are both on the first floor.",
        "Which floor is the Gray salon on?",
        "First floor. Both options agree on the fact.",
    ),
    (
        "context",
        "Reed room has a kiln. Read room has the only piano.",
        "Where can I practise the piano, in the Reed room?",
        "Choose the room spelled R E A D and make the distinction audible.",
    ),
    (
        "specific",
        "A Patel handles ceramics, a Palmer handles textiles. Both are there today.",
        "Who can help me with textiles this morning?",
        "Palmer for textiles. Do not invent specific opening hours.",
    ),
    (
        "correction",
        "The granite workshop starts at nine. The graphite workshop starts at eleven.",
        "When is the granite workshop, sorry, I meant the graphite one?",
        "Eleven, the start of the corrected workshop.",
    ),
)


def build(dest):
    dest.mkdir(parents=True)
    plan = [(voice, case) for voice in VOICES for case in CASES]
    random.Random(37829).shuffle(plan)
    turns = []
    labels = []
    for i, (voice, (family, notes, text, target)) in enumerate(plan, 1):
        row = clip(dest, i, text, speak(text, voice), notes=notes)
        path = dest / row["file"]
        turns.append(row)
        labels.append(
            dict(file=path.name, sha256=sha(path), family=family, voice=voice, reference=[target])
        )
    if len({r["sha256"] for r in labels}) != len(plan):
        raise ValueError("Duplicate speech")
    manifest = dest / "input.json"
    manifest.write_text(json.dumps(dict(notes="", turns=turns), indent=2) + "\n")
    (dest / "review-only.json").write_text(json.dumps(dict(clips=labels), indent=2) + "\n")
    print(len(turns), sha(manifest))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dest", type=Path)
    build(cli.parse_args().dest)
