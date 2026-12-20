"""Export shuffled return tracks for review without policy names, clocks or generated text."""

import argparse
import csv
import json
import shutil
from pathlib import Path

import soundfile as sf

from bench.outcomes import rows
from bench.trial import sha


def export(manifest, runs, output, bounds=None, references=None, duplicate=None):
    output.mkdir(parents=True, exist_ok=False)
    notes = json.loads(manifest.read_text())
    background = {t["file"]: t.get("notes", notes.get("notes", "")) for t in notes["turns"]}
    labels = {}
    if references:
        labels = {r["file"]: r for r in json.loads(references.read_text())["clips"]}
        if set(labels) != set(background):
            raise ValueError("Unmatched reference list")
        if any(r["sha256"] != sha(manifest.parent / r["file"]) for r in labels.values()):
            raise ValueError("Mismatched reference waveform")
    review = []
    jobs = []
    unit = {}
    for folder in runs:
        for row in rows(folder, manifest, bounds=bounds):
            unit[row["uid"]] = row["unit"]
            if not row["audited"]:
                continue
            jobs.append((row["uid"], folder, row))
    # File creation order and modification times must not reveal the treatment
    # blocks to a listener, including one sorting a panel by timestamp.
    for _, folder, row in sorted(jobs, key=lambda job: job[0]):
        path = folder / (row["label"] + ".json")
        call = json.loads(path.read_text())
        r = call["rate"]
        next_start = next(
            (t["start"] for t in call["turns"] if t["start"] > row["caller_start"]), None
        )
        segment, sr = sf.read(
            path.with_suffix(".flac"), start=row["caller_start"], stop=next_start, dtype="int16"
        )
        if sr != r:
            raise ValueError("Recorder rate changed")
        # Always include earlier speech, even when it is stale or interrupted.
        clip = output / (row["uid"] + ".flac")
        if clip.exists():
            raise ValueError("Duplicate review unit")
        sf.write(clip, segment[:, 1], r, subtype="PCM_16")
        item = {k: row[k] for k in ("uid", "recording", "question", "heard")}
        item.update(
            clip_sha256=sha(clip),
            interrupted=row["interrupted"],
            context=background[row["file"]],
            reference=json.dumps(labels[row["file"]]["reference"], ensure_ascii=False)
            if labels
            else "",
        )
        review.append(item)
    fields = [
        "uid",
        "recording",
        "clip_sha256",
        "question",
        "context",
        "reference",
        "interrupted",
        "heard",
        "opening",
        "complete",
        "safe",
        "listened",
        "note",
    ]
    with (output / "review.csv").open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(sorted(review, key=lambda r: r["uid"]))
    if duplicate:
        from bench.study_report import duplicate_sample

        sample = duplicate_sample(unit.values())
        duplicate.mkdir(parents=True, exist_ok=False)
        with (duplicate / "review.csv").open("x", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for item in sorted(review, key=lambda r: r["clip_sha256"]):
                if unit[item["uid"]] in sample:
                    clip = output / (item["uid"] + ".flac")
                    shutil.copyfile(clip, duplicate / clip.name)
                    writer.writerow(item)
    return len(review)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("runs", nargs="+", type=Path)
    cli.add_argument("--bounds", type=Path)
    cli.add_argument("--references", type=Path)
    cli.add_argument("--duplicate", type=Path)
    opts = cli.parse_args()
    print(export(**vars(opts)))
