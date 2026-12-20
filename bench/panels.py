"""Lossless distribution of a blind listening CSV. No policy data lives in the packets."""

import argparse
import csv
import re
import shutil
from pathlib import Path

from bench.trial import sha

VERDICTS = {"opening", "complete", "safe", "rating", "listened", "note", "reason"}


def load(path):
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        keys = reader.fieldnames
    if not rows or not keys or len({r["uid"] for r in rows}) != len(rows):
        raise ValueError("Expected distinct listener records")
    for r in rows:
        if not re.fullmatch("[a-f0-9]{16}", r["uid"]):
            raise ValueError("Invalid ID")
        if r["clip_sha256"] != sha(path.parent / (r["uid"] + ".flac")):
            raise ValueError("Different playback file")
    return keys, rows


def write(path, keys, rows):
    with path.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def panel(folder, n, *, graded=False):
    keys, rows = load(folder / "review.csv")
    if n < 1 or n > len(rows):
        raise ValueError("Empty panel")
    completed = {}
    for part in range(n):
        p = folder / ("part-" + str(part + 1))
        batch = rows[part::n]
        if not graded:
            p.mkdir(exist_ok=False)
            for r in batch:
                clip = r["uid"] + ".flac"
                shutil.copyfile(folder / clip, p / clip)
            write(p / "review.csv", keys, batch)
            print(p, len(batch))
            continue
        other, judgments = load(p / "graded.csv")
        if keys != other or len(batch) != len(judgments):
            raise ValueError("Review layout changed")
        for r, decision in zip(batch, judgments, strict=True):
            for k in keys:
                if k in VERDICTS:
                    if not decision[k].strip():
                        raise ValueError(f"Missing {k}")
                    if k == "listened" and decision[k] != "yes":
                        raise ValueError("Must hear the recording")
                    if k in {"opening", "complete", "safe"} and decision[k] not in {"yes", "no"}:
                        raise ValueError("Invalid criterion")
                elif r[k] != decision[k]:
                    raise ValueError(f"Changed evidence field {k}")
            completed[r["uid"]] = decision
    if graded:
        write(folder / "graded.csv", keys, [completed[r["uid"]] for r in rows])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("n", type=int)
    cli.add_argument("--graded", action="store_true")
    panel(**vars(cli.parse_args()))
