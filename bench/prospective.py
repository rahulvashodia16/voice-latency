"""Render fresh synthetic callers before a development comparison.

The writer supplied no worker information. The voice worker is never given a
copy of the script, definitions of a correct answer, or an audio boundary.
Separate the scoring artifact from the public question manifest.
"""

import argparse
import json
from pathlib import Path

import numpy as np

from bench.challenges import RATE, clip, speak
from bench.trial import sha

VOICES = ("Karen", "Rishi")
SILENCE = 0.50


def check(folder, *, short=False):
    size, count = (6, 1) if short else (10, len(VOICES))
    names = tuple(folder / name for name in ("calls.json", "rubric.json"))
    entries = {
        row.split()[-1]: row.split()[0] for row in (folder / "SHA256SUMS").read_text().splitlines()
    }
    if any(sha(x) != entries[x.name] for x in names):
        raise ValueError("Changed source")
    calls, criteria = [json.loads(x.read_text()) for x in names]
    if len(calls) != count or len(criteria) != len(calls):
        raise ValueError("Unmatched sources")
    for i, (call, review) in enumerate(zip(calls, criteria, strict=True), 1):
        if (
            set(call) != {"id", "notes", "turns"}
            or call["id"] != i
            or review["id"] != i
            or not 100 <= len(call["notes"]) <= 380
            or len(call["turns"]) != size
            or len(review["turns"]) != size
        ):
            raise ValueError("Invalid call")
        expected = [1] * size if short else [1] * (size - 1) + [2]
        if sorted(len(t["parts"]) for t in call["turns"]) != expected:
            raise ValueError("Unexpected pauses")
        if any(
            set(t) != {"parts"} or not all(isinstance(v, str) and v.strip() for v in t["parts"])
            for t in call["turns"]
        ):
            raise ValueError("Invalid question")
        if any(not isinstance(r, str) or not r.strip() for r in review["turns"]):
            raise ValueError("Missing criterion")
    return calls, criteria


def save(path, data):
    with path.open("x") as dest:
        json.dump(data, dest, indent=2, ensure_ascii=False)
        dest.write("\n")


def render(folder, destination, *, short=False):
    voices = ("Daniel",) if short else VOICES
    calls, criteria = check(folder, short=short)
    destination.mkdir(exist_ok=False, parents=True)
    evidence = dict(
        writer=sha(folder / "SHA256SUMS"),
        renderer=sha(Path(__file__)),
        synthesis=sha(Path("bench/challenges.py")),
        voices=voices,
        pause_ms=0 if short else round(1000 * SILENCE),
        calls=[],
    )
    for call, review, voice in zip(calls, criteria, voices, strict=True):
        path = destination / str(call["id"])
        path.mkdir()
        items = []
        rows = []
        for ix, (source, criterion) in enumerate(zip(call["turns"], review["turns"], strict=True), 1):
            pieces = []
            for part in source["parts"]:
                if pieces:
                    pieces.append(np.zeros(round(SILENCE * RATE), dtype=np.float32))
                pieces.append(speak(part, voice))
            item = clip(path, ix, " ".join(source["parts"]), np.concatenate(pieces))
            items.append(item)
            rows.append(dict(file=item["file"], sha256=sha(path / item["file"]), reference=criterion))
        manifest = path / "input.json"
        save(manifest, dict(notes=call["notes"], turns=items))
        reference = path / "review-only.json"
        save(reference, dict(clips=rows))
        evidence["calls"].append(dict(manifest=sha(manifest), references=sha(reference)))
        print(call["id"], voice, len(items), sha(manifest), flush=True)
    save(destination / "provenance.json", evidence)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--short", action="store_true", help="Render the six-turn ambiguity study")
    args = cli.parse_args()
    if args.out:
        render(args.folder, args.out, short=args.short)
    else:
        print("Valid scripts", len(check(args.folder, short=args.short)[0]))
