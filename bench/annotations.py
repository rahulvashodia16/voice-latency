"""Apply isolated offline endpoint annotations without changing caller audio."""

import argparse
import csv
import json
from pathlib import Path

import soundfile as sf

from bench.trial import sha


def apply_labels(source, marks, output):
    data = json.loads(source.read_text())
    if output.parent.resolve() != source.parent.resolve():
        raise ValueError("The alternate manifest must stay next to the unchanged clips")
    with marks.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    edits = {r["file"]: r for r in rows}
    if len(edits) != len(rows):
        raise ValueError("Ambiguous marks")
    labels = []
    for turn in data["turns"]:
        name = turn["file"]
        clip = source.parent / name
        if clip.resolve().parent != source.parent.resolve():
            raise ValueError("Invalid clip")
        limit = sf.info(clip).duration * 1000
        raw = turn["end_ms"]
        row = edits.pop(name, None)
        lo, center, hi = (
            [float(row[k + "_ms"]) for k in ("earliest", "central", "latest")]
            if row
            else (max(0, raw - 20), raw, min(limit, raw + 20))
        )
        if not 0 < lo <= center <= hi <= limit:
            raise ValueError("Invalid range")
        turn["end_ms"] = center
        labels.append(dict(file=name, sha256=sha(clip), raw=raw, central=center, low=lo, high=hi))
    if edits:
        raise ValueError("Unmatched clip")
    with output.open("x") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return dict(original=sha(source), marks=sha(marks), manifest=sha(output), clips=labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "marks", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    print(json.dumps(apply_labels(args.source, args.marks, args.output), indent=2))
