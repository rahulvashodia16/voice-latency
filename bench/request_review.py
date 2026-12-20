"""Blind assessment for the separate on-device direct-request comparison.

No keys or cloud calls. Validate the attempted calls and return-track hashes
before exporting the sound and again when joining the ratings. Ratings assess
only the spoken answer, leaving clock and overlap checks to device_results.
"""

import argparse
import csv
import hashlib
import tempfile
from pathlib import Path

import soundfile as sf

from bench.device_results import PUBLIC_RUNS, WORKERS, publish
from bench.trial import load_plan, sha

GROUPS = ("requests-balanced", "requests-direct")
RATINGS = {"useful", "partial", "incorrect", "unverified"}


def verified(src, dest):
    for group in GROUPS:
        plan, log = load_plan(src / group)
        if any(e["state"] in ("failed", "inputs_changed", "interrupted") for e in log):
            raise ValueError(
                "Missing or failed on-device attempt. Preserve as a miss for separate reporting."
            )
        expected = set(plan["calls"])
        if not plan["settings"].get("local") or len(expected) != 48:
            raise ValueError("Unexpected local trial")
        for worker in WORKERS:
            for row in publish(src, group, worker, dest):
                relative = Path(row["recording"])
                label = relative.stem
                expected.remove(label)
                saved = [e for e in log if e["label"] == label]
                if [e["state"] for e in saved] != ["started", "recorded"]:
                    raise ValueError("Attempts differ from the registered plan")
                if saved[1]["audio_sha256"] != row["sha256"] or saved[1]["record_sha256"] != sha(
                    (src / relative).with_suffix(".json")
                ):
                    raise ValueError("Changed on-device evidence")
                (item,) = row["turns"]
                uid = hashlib.sha256(f"{relative}/{row['sha256']}".encode()).hexdigest()[:16]
                yield uid, relative, row["sha256"], item["question"]
        if expected:
            raise ValueError("Unmatched recordings")


def write_csv(path, records):
    with path.open("x", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def export(src, out):
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        items = []
        for uid, relative, digest, question in verified(src, Path(tmp)):
            x, rate = sf.read(Path(tmp) / relative, dtype="int16")
            clip = out / (uid + ".flac")
            sf.write(clip, x[:, 1], rate, subtype="PCM_16")
            items.append(
                dict(
                    uid=uid,
                    recording=digest,
                    clip_sha256=sha(clip),
                    question=question,
                    heard="",
                    rating="",
                    listened="",
                    reason="",
                )
            )
        write_csv(out / "review.csv", sorted(items, key=lambda x: x["uid"]))


def join(src, out):
    with (out / "graded.csv").open(newline="") as file:
        raw = list(csv.DictReader(file))
    reviews = {r["uid"]: r for r in raw}
    if len(raw) != len(reviews):
        raise ValueError("Duplicate judgments")
    summaries = {k: [] for k in GROUPS}
    with tempfile.TemporaryDirectory() as tmp:
        for uid, relative, digest, question in verified(src, Path(tmp)):
            r = reviews.pop(uid)
            if (
                r["recording"] != digest
                or r["question"] != question
                or r["clip_sha256"] != sha(out / (uid + ".flac"))
                or r["rating"] not in RATINGS
                or r["listened"] != "yes"
                or not r["reason"].strip()
            ):
                raise ValueError("Missing or stale review")
            summaries[relative.parent.name].append(
                dict(
                    recording=relative.as_posix(), sha256=digest, rating=r["rating"], reason=r["reason"]
                )
            )
    if reviews:
        raise ValueError("Unmatched reviews")
    for name, records in summaries.items():
        write_csv(out / (PUBLIC_RUNS[name] + "review.csv"), records)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("src", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--join", action="store_true")
    args = cli.parse_args()
    (join if args.join else export)(args.src, args.out)
