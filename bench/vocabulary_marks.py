"""Validate the isolated PCM bank and seal independently marked speech ends before replay."""

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path

from bench.vocabulary_material import digest, inspect_pcm, now, recipe, save


def verify(root):
    private = root / "private"
    plan = private / "plan.lock.json"
    audio = json.loads((private / "audio.lock.json").read_text())
    source = private / "reference.json"
    template = root / "listen/template.csv"
    if (digest(plan), digest(source), digest(template)) != (
        audio["plan_sha256"],
        audio["reference_sha256"],
        audio["template_sha256"],
    ):
        raise ValueError("Changed material manifest")
    for name, expected in json.loads(plan.read_text())["hashes"].items():
        path = (
            Path(__file__).with_name("vocabulary_material.py") if name == "builder" else private / name
        )
        if digest(path) != expected:
            raise ValueError("Recipe or builder changed")
    rules, prompts = recipe(root)
    records = json.loads(source.read_text())
    if len(records) != audio["clips"] or len(records) != rules["clips"]:
        raise ValueError("Missing recordings")
    references = {}
    for i, (record, prompt) in enumerate(zip(records, prompts, strict=True), 1):
        path = root / "audio" / f"clip-{i:02d}.wav"
        if path.is_symlink() or any(record[key] != value for key, value in prompt.items()):
            raise ValueError("Changed link or prompt")
        data = inspect_pcm(path)
        if (path.name, digest(path), len(data) // 2, hashlib.sha256(data).hexdigest()) != (
            record["file"],
            record["source_sha256"],
            record["samples"],
            record["pcm"],
        ) or record["pcm"] in references:
            raise ValueError("Changed or duplicate recording")
        references[record["pcm"]] = record
    if {p.name for p in (root / "audio").iterdir()} != {r["file"] for r in records}:
        raise ValueError("Unexpected audio folder contents")
    return references, rules


def seal(root, marks, references):
    with marks.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, strict=True))
    by_name = {r["file"]: r for r in rows}
    if len(rows) != len(references) or len(by_name) != len(rows):
        raise ValueError("Each clip requires one independent mark")
    ends = {}
    for key, ref in references.items():
        row = by_name.get(ref["file"], {})
        if (row.get("source_sha256"), row.get("samples")) != (ref["source_sha256"], str(ref["samples"])):
            raise ValueError("Mark does not match its recording")
        boundary = row.get("end_sample", "")
        if not boundary.isdecimal() or not 0 < int(boundary) <= ref["samples"]:
            raise ValueError(f"Missing or invalid exclusive end in {ref['file']}")
        ends[key] = int(boundary)
    private = root / "private"
    save(
        private / "marks.lock.json",
        dict(
            created=now(),
            audio_sha256=digest(private / "audio.lock.json"),
            marks_sha256=digest(marks),
            end_sample=ends,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--seal", type=Path, metavar="MARKS_CSV")
    args = parser.parse_args()
    os.umask(0o077)
    refs, protocol = verify(args.root)
    print(len(refs), "unique verified mono 16 kHz PCM16 recordings", protocol["setup"], protocol["seed"])
    if args.seal:
        seal(args.root, args.seal, refs)
        print(len(refs), "marks sealed")
