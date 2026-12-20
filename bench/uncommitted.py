"""Retrospective word availability *before* the sender's file-driven commit."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from bench.transcription import words


def clock(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid microphone clock")
    return value


def timing(row):
    end = clock(row["end_ms"])
    commit = clock(row["commit"])
    finished = clock(row["finished"])
    if not 0 < end < commit <= finished or "error" in row:
        raise ValueError("Incomplete timing")
    reference, submitted = words(row["reference"]), words(row["text"])
    if not reference or not submitted:
        raise ValueError("Blank question")
    last = 0
    text = ""
    before = []
    for at, fragment in row["deltas"]:
        if not last <= clock(at) <= finished or not isinstance(fragment, str):
            raise ValueError("Malformed delta")
        last = at
        text += fragment
        if at < commit:
            before.append((round(at - end, 4), words(text)))
    if words(text) != submitted:
        raise ValueError("Reassembled stream differs from the completed transcription")
    out = dict(
        commit_ms=round(commit - end, 4),
        deltas_before=len(before),
        deltas_after_or_at=len(row["deltas"]) - len(before),
        exact_final=int(reference == submitted),
    )
    for kind, target in (("reference", reference), ("transcript", submitted)):
        matches = [time for time, snapshot in before if snapshot == target]
        # Only the earlier deltas can supply an opportunity. Terminal agreement
        # alone cannot promote a match or move it back to an earlier timestamp.
        stable = None
        if target == submitted:
            for time, snapshot in reversed(before):
                if snapshot != target:
                    break
                stable = time
        out[f"{kind}_first_ms"] = matches[0] if matches else None
        out[f"{kind}_through_commit_ms"] = stable
    return out


def ledger(manifest, logs):
    ref = json.loads(manifest.read_text())["turns"]
    expected = {item["file"]: item for item in ref}
    if len(ref) != len(expected) or not ref:
        raise ValueError("Missing or duplicated source")
    seen, hashes = {}, set()
    for log in logs:
        for line in log.read_text().splitlines():
            row = json.loads(line)
            item = expected.get(row["file"])
            if item is None or row["file"] in seen or row["sha256"] in hashes:
                raise ValueError("Unknown or repeated recording")
            source = manifest.parent / item["file"]
            if (
                source.resolve().parent != manifest.parent.resolve()
                or hashlib.sha256(source.read_bytes()).hexdigest() != row["sha256"]
                or item["end_ms"] != row["end_ms"]
                or item["text"] != row["reference"]
                or row["model"] != "gpt-live-transcribe"
                or row["delay"] != "minimal"
            ):
                raise ValueError("Source, reference, setting or end mark changed")
            seen[row["file"]] = dict(sha256=row["sha256"], **timing(row))
            hashes.add(row["sha256"])
    if seen.keys() != expected.keys():
        raise ValueError("Incomplete recording set")
    return [seen[name] for name in expected]


def summary(rows):
    for kind in ("reference", "transcript"):
        for reading in ("first", "through_commit"):
            key = f"{kind}_{reading}_ms"
            times = [r[key] for r in rows if r[key] is not None]
            yield dict(
                target=kind,
                rule=reading,
                n=len(rows),
                before_commit=len(times),
                median_ms=round(median(times), 2) if times else None,
                **{f"by_{limit}_ms": sum(t <= limit for t in times) for limit in (0, 120, 250, 500)},
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    rows = ledger(
        Path("bench/callers/public/input.json"), sorted(Path("runs/screen").glob("oa-*.jsonl"))
    )
    args.out.mkdir(exist_ok=True, parents=True)
    for title, data in (("deltas", rows), ("availability", list(summary(rows)))):
        with (args.out / f"{title}.csv").open("x", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=data[0])
            writer.writeheader()
            writer.writerows(data)
