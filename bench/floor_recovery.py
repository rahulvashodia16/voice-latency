"""Add a fresh, unrelated request after a short interruption.

The immediate command is judged by the recipient. Only the third prompt
requires a new answer. Its reference never accompanies the call manifest.
"""

import argparse
import json
import shutil
from pathlib import Path

from bench.challenges import clip, speak
from bench.trial import sha

QUESTIONS = (
    ("Which planet is closest to the Sun?", "Mercury"),
    ("How many seconds are in three minutes?", "180 seconds"),
    ("What is the capital city of France?", "Paris"),
    ("How many days are in two weeks?", "14 days"),
)


def prepare(source, destination, groups):
    reference = json.loads((source / "review-only.json").read_text())
    destination.mkdir(parents=True)
    ledger = []
    for i, g in enumerate(groups):
        (prior,) = [x for x in reference if x["group"] == g and x["kind"] == "command"]
        directory = source / str(g) / "command"
        path = directory / "input.json"
        doc = json.loads(path.read_text())
        turns = doc["turns"]
        if len(turns) != 2 or not turns[0].get("interrupt") or turns[-1].get("interrupt"):
            raise ValueError("Unexpected order")
        if (
            sha(path) != prior["manifest"]
            or [sha(directory / t["file"]) for t in turns] != prior["audio"]
        ):
            raise ValueError("Source changed")
        out = destination / str(g)
        out.mkdir()
        for t in turns:
            shutil.copyfile(directory / t["file"], out / t["file"])
        prompt, reference_text = QUESTIONS[i % len(QUESTIONS)]
        turns.append(clip(out, 3, prompt, speak(prompt, prior["voice"])))
        f = out / "input.json"
        f.write_text(json.dumps(doc, indent=2) + "\n")
        ledger.append(
            dict(
                group=g,
                voice=prior["voice"],
                question=prompt,
                reference=reference_text,
                manifest=sha(f),
                audio=[sha(out / t["file"]) for t in turns],
            )
        )
    (destination / "review-only.json").write_text(json.dumps(ledger, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("groups", nargs="+", type=int)
    prepare(**vars(p.parse_args()))
