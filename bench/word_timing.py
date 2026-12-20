"""Check a recognition timestamp against the marked speech end in archived audio.

The clock here is the signal sent by bench.recognition. The callback arrives
on a third clock which already has the leading silence removed. Nothing from
this analysis is used to authorize an answer or modify a timing judgment.
"""

import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

SERVICES = ("regional", "regional-en", "global-en")
LEAD_MS = 400  # bench.recognition.capture prepends 400 ms before feeding audio.


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def measure(row, end_ms):
    offset = row["offset_ms"]
    ends = [e for e in row["events"] if e["event"] == "EndOfTurn" and e.get("text")]
    if len(ends) != row["ends"]:
        raise ValueError("Different number of final transcripts")
    origin = LEAD_MS + offset
    if min(offset, end_ms) < 0 or not math.isfinite(end_ms + offset):
        raise ValueError("Invalid signal clock")

    def distance(seconds):
        if seconds is None:
            return None
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Invalid recognition timestamp")
        return round(1000 * seconds - origin - end_ms, 3)

    last = ends[-1] if ends else {}
    words = last.get("words") or []
    word = distance(words[-1].get("end")) if words else None
    window = distance(last.get("window"))
    return dict(
        system=row["system"],
        index=row["index"],
        ends=len(ends),
        exact=bool(ends) and row.get("edits") == 0,
        end_ms=end_ms,
        origin_ms=origin,
        word_ms=word,
        window_ms=window,
        lag_ms=None if word is None or window is None else round(window - word, 3),
        arrival_ms=round(last["time_ms"] - end_ms, 3) if last else None,
        slip_ms=row.get("max_schedule_slip_ms"),
    )


def evaluate(sample, manifest, paths, services=SERVICES):
    turns = json.loads(manifest.read_text())["turns"]
    remaining = {(i, system) for i in range(1, len(turns) + 1) for system in services}
    items = []
    for path in paths:
        for row in map(json.loads, path.read_text().splitlines()):
            if row["system"] not in services:
                continue
            key = row["index"], row["system"]
            if key not in remaining:
                raise ValueError("Duplicate or extra recognition")
            remaining.remove(key)
            turn = turns[key[0] - 1]
            if row["source"] != turn["file"] or row["sha256"] != digest(manifest.parent / turn["file"]):
                raise ValueError("Different audio")
            metrics = measure(row, turn["end_ms"])
            items.append(dict(sample=sample, sha256=row["sha256"], **metrics))
    if remaining:
        raise ValueError("Missing offers")
    return items


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["sample"], row["system"]].append(row)
    for (sample, system), items in sorted(groups.items()):
        timed = [r for r in items if r["word_ms"] is not None and r["window_ms"] is not None]
        summary = dict(
            sample=sample,
            system=system,
            offers=len(items),
            splits=sum(r["ends"] > 1 for r in items),
            timed=len(timed),
            exact=sum(r["exact"] for r in timed),
        )
        for field in ("word", "window"):
            vals = [r[field + "_ms"] for r in timed]
            summary[field + "_before"] = sum(v < 0 for v in vals)
            summary[field + "_before_exact"] = sum(r["exact"] and r[field + "_ms"] < 0 for r in timed)
            for name, calc in (("min", min), ("median", median), ("max", max)):
                summary[f"{field}_{name}_ms"] = calc(vals) if vals else None
        yield summary


def run(folder):
    folder.mkdir(exist_ok=True, parents=True)
    data = []
    sources = [Path(__file__), Path("bench/recognition.py")]
    for sample, source, screens in (
        ("public", "bench/callers/public", ["rec-decode-01", "rec-decode-02"]),
        ("challenge-1", "runs/inputs/challenge-1/clean", ["challenge-1-clean"]),
        ("challenge-2", "runs/inputs/challenge-2/clean", ["challenge-2-clean"]),
    ):
        manifest = Path(source) / "input.json"
        files = [Path("runs/screen") / f"{name}.jsonl" for name in screens]
        data.extend(evaluate(sample, manifest, files))
        sources.extend((manifest, *files))
    for name, rows in (("timings", data), ("summary", list(summarize(data)))):
        with (folder / f"{name}.csv").open("w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    hashes = {str(p.resolve().relative_to(Path.cwd())): digest(p) for p in sources}
    (folder / "sources.json").write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    run(parser.parse_args().folder)
