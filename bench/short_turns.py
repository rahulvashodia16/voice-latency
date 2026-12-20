"""Real-time interruption challenges from independently heard synthetic clips.

Keep one nasal acknowledgment and one spoken command per qualifying voice.
Select by audio digest before replay and ignore every classifier output.
"""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.challenges import RATE, clip, speak
from bench.trial import sha

OPENING = "Could you explain how an acoustic guitar produces sound?"
CONTROLS = ("Stop.", "Wait!", "No!")


def select(folder):
    groups = defaultdict(dict)
    with (folder / "test_results.csv").open() as stream:
        for row in csv.DictReader(stream):
            if row["condition"] != "clean":
                continue
            if row["hum"] == "1" and row["question"] == "0":
                role = "ack"
            elif row["text"] in CONTROLS:
                role = row["text"]
            else:
                continue
            group = groups[row["voice"]]
            digest = sha(folder / row["file"])
            if role not in group or digest < group[role]["digest"]:
                group[role] = dict(file=row["file"], digest=digest, text=row["text"])
    voices = sorted(k for k in groups if "ack" in groups[k])
    for i, voice in enumerate(voices):
        yield voice, groups[voice]["ack"], groups[voice][CONTROLS[i % len(CONTROLS)]]


def build(source, dest):
    selected = list(select(source))
    if not selected:
        raise ValueError("No independently identified nasal acknowledgments")
    dest.mkdir(parents=True)
    records = []
    for i, (voice, ack, command) in enumerate(selected, 1):
        first = speak(OPENING, voice)
        for kind, item in (("ack", ack), ("command", command)):
            folder = dest / str(i) / kind
            folder.mkdir(parents=True)
            path = source / item["file"]
            x, sr = sf.read(path, dtype="float32")
            peak = np.max(np.abs(x))
            if sr != RATE or x.ndim != 1 or peak < 0.01 or sha(path) != item["digest"]:
                raise ValueError("Unexpected source signal")
            turns = [
                clip(folder, 1, OPENING, first, interrupt=True),
                clip(folder, 2, item["text"], x * (0.73 / peak)),
            ]
            out = folder / "input.json"
            out.write_text(json.dumps(dict(notes="", turns=turns), indent=2) + "\n")
            records.append(
                dict(
                    group=i,
                    voice=voice,
                    kind=kind,
                    source=item,
                    manifest=sha(out),
                    audio=[sha(folder / t["file"]) for t in turns],
                )
            )
        print(i, voice, ack["text"], command["text"])
    (dest / "review-only.json").write_text(json.dumps(records, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    args = p.parse_args()
    build(args.source, args.dest)
