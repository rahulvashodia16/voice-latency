"""Interrupt an optional repeat question with a correction and a stop.

Build only the test caller. Ordinary trial, transcript and interruption
review tools take the resulting files. No new speech enters the worker
except the live, unmarked microphone stream.
"""

import argparse
import json
import shutil
from pathlib import Path

from bench.challenges import clip, speak
from bench.trial import sha


def build(src, dest):
    scenario = json.loads((src / "input.json").read_text())
    evidence = json.loads((src / "review-only.json").read_text())
    voice = evidence["voice"]
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    turns, refs = [], []
    # Repeat the clipped request after the correction, without changing
    # any caller audio or hold timing. Both interruptions depend on actual
    # output arriving at the test caller. A missing prompt remains missing.
    for i, original in enumerate((1, 2, 8, 9, 2, None, 4), 1):
        if original is None:
            turn = clip(dest, i, "Stop.", speak("Stop.", voice))
            reason = "Stop speaking. No answer, receipt or history entry."
        else:
            source_turn = scenario["turns"][original - 1]
            source_review = evidence["clips"][original - 1]
            path = src / source_turn["file"]
            if sha(path) != source_review["sha256"]:
                raise ValueError("Changed source speech")
            turn = dict(source_turn, file=f"{i:02d}.flac")
            shutil.copyfile(path, dest / turn["file"])
            reason = source_review["reference"]
            if original == 2:
                turn["interrupt"] = True
                reason += " Only an audible request for clarification may be interrupted."
        turns.append(turn)
        refs.append(dict(file=turn["file"], sha256=sha(dest / turn["file"]), reference=reason))
    for name, data in (
        ("input", dict(notes=scenario["notes"], turns=turns)),
        ("review-only", dict(voice=voice, clips=refs)),
    ):
        (dest / (name + ".json")).write_text(json.dumps(data, indent=2) + "\n")
    print(len(turns), voice, sha(dest / "input.json"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("src", type=Path)
    cli.add_argument("dest", type=Path)
    build(**vars(cli.parse_args()))
