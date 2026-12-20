"""Audit paced recognition comparisons against original audio and reference files."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import median

from bench.transcription import edits, words
from bench.trial import sha


def summarize(title, manifest, logs):
    turns = json.loads(manifest.read_text())["turns"]
    refs = {t["file"]: t for t in turns}
    if len(refs) != len(turns):
        raise ValueError("Duplicate input filename")
    rows = defaultdict(dict)
    for file in logs:
        for line in file.read_text().splitlines():
            raw = json.loads(line)
            name = raw.get("source", raw.get("file"))
            system = raw.get("system", raw.get("model"))
            if name not in refs or raw["sha256"] != sha(manifest.parent / name):
                raise ValueError("Wrong recognition waveform")
            turn = refs[name]
            if name in rows[system]:
                raise ValueError("Duplicate recognition offer")
            if "events" in raw:
                final = [e for e in raw["events"] if e["event"] == "EndOfTurn" and e["text"]]
                text = " ".join(e["text"] for e in final)
                if text != raw["transcript"]:
                    raise ValueError("Mismatched final")
                count = len(final)
                early = any(e["time_ms"] < turn["end_ms"] for e in final)
                boundary = final[-1]["time_ms"] - turn["end_ms"] if final else None
                # Retrospective earliest complete hypothesis. A split answer
                # may never have had any single hypothesis matching its final.
                matching = next(
                    (
                        e["time_ms"] - turn["end_ms"]
                        for e in raw["events"]
                        if e["text"] and words(e["text"]) == words(text)
                    ),
                    None,
                )
            else:
                # This arm has a caller-driven manual commit. Report only accuracy.
                text = raw["text"]
                count = early = boundary = matching = None
            ref = words(turn["text"])
            rows[system][name] = dict(
                n=len(ref),
                edits=edits(ref, words(text)),
                error=bool(raw.get("error")),
                ends=count,
                early=early,
                final=boundary,
                matching=matching,
                slip=raw.get("max_schedule_slip_ms"),
            )
    for name, group in rows.items():
        if group.keys() != refs.keys():
            raise ValueError(f"Unmatched blocks for {name}")
        records = list(group.values())
        boundaries = [r["final"] for r in records if r["final"] is not None]
        slips = [r["slip"] for r in records if r["slip"] is not None]
        matches = [r["matching"] for r in records if r["matching"] is not None]
        primary = rows.get("regional-en", {})
        total = sum(r["n"] for r in records)
        errors = sum(r["edits"] for r in records)
        yield dict(
            set=title,
            system=name,
            n=len(records),
            words=total,
            edits=errors,
            wer_pct=round(100 * errors / total, 2),
            exact=sum(r["edits"] == 0 for r in records),
            failures=sum(r["error"] for r in records),
            missing=sum(r["ends"] == 0 for r in records) if slips else None,
            splits=sum(r["ends"] > 1 for r in records) if slips else None,
            early=sum(r["early"] for r in records) if slips else None,
            median_end_ms=round(median(boundaries), 1) if boundaries else None,
            first_full_n=len(matches) if slips else None,
            first_full_median_ms=round(median(matches), 1) if matches else None,
            full_by_primary_end=(
                sum(
                    r["matching"] is not None
                    and primary[f]["final"] is not None
                    and r["matching"] <= primary[f]["final"]
                    for f, r in group.items()
                )
                if slips and primary.keys() == group.keys()
                else None
            ),
            max_pacing_slip_ms=max(slips) if slips else None,
        )


def report(root):
    screen = root / "runs/screen"
    public = root / "bench/callers/public/input.json"
    yield from summarize(
        "public",
        public,
        (
            sorted(screen.glob("rec-decode-*.jsonl"))
            + sorted(screen.glob("oa-*.jsonl"))
            + sorted(screen.glob("scribe-*.jsonl"))
        ),
    )
    for voice in ("challenge-1", "challenge-2"):
        for variant in ("clean", "noise"):
            name = voice + "-" + variant
            yield from summarize(
                name, root / "runs/inputs" / voice / variant / "input.json", [screen / (name + ".jsonl")]
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    records = list(report(Path(".")))
    with args.out.open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
