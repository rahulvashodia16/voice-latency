"""Score frozen, two-band acoustic stop probes without changing any decisions."""

import argparse
import csv
import json
import math
import re
import statistics
from collections import defaultdict
from pathlib import Path

import numpy as np

from bench.control_probe import digest, inputs
from bench.development import sheet

# Reference labels for the isolated *test* inputs. Never imported by the detector.
POSITIVE = re.compile(r"\b(stop|wait|pause|cancel|hold on)\b", re.I)
BANDS = ("linear", "PCMU")


def reference(directory, kind):
    if kind == "commands":
        labels = directory / "labels.jsonl"
        result = []
        with labels.open() as source:
            for line in source:
                row = json.loads(line)
                word = row["label"]
                if word in ("stop", "no"):
                    group = word
                elif word == "_silence_":
                    group = "noise"
                else:
                    group = "auxiliary" if row["is_unknown"] else "other_core"
                if (group == "noise") != (row["speaker_id"] is None):
                    raise ValueError("Invalid background label")
                result.append((row["id"], (group, word, row["speaker_id"])))
    elif kind == "short":
        labels = directory / "review-only.json"
        result = []
        for row in json.loads(labels.read_text()):
            text = row["source"]["text"]
            group = "nasal" if row["kind"] == "ack" else "command" if POSITIVE.search(text) else "no"
            result.append((f"{row['group']}-{row['kind']}", (group, text, row["voice"])))
    elif kind in ("test", "dev"):
        labels = directory / f"{kind}_results.csv"
        result = []
        with labels.open() as f:
            for row in csv.DictReader(f):
                if row["condition"] == "clean":
                    text = row["text"]
                    group = "command" if POSITIVE.search(text) else "other"
                    result.append((row["file"], (group, text, row["voice"])))
    else:
        raise ValueError("Unsupported label source")
    if len(result) != len(dict(result)):
        raise ValueError("Duplicate label")
    return dict(result), digest(labels)


def match(plan, rows, labels, actual):
    if not actual or actual != plan["inputs"] or set(actual) != set(labels):
        raise ValueError("Unexpected label set or different recordings")
    if list(plan["bands"]) != list(BANDS):
        raise ValueError("Unexpected band assignment")
    available = {(key, band) for key in actual for band in BANDS}
    combined = []
    for row in rows:
        key, band = row["id"], row["band"]
        if (key, band) not in available:
            raise ValueError("Duplicate or unexpected observation")
        available.remove((key, band))
        if (
            type(row["detected"]) is not bool
            or type(row["evaluations"]) is not int
            or row["evaluations"] < 0
            or type(row["decoder_ms"]) not in (int, float)
            or not math.isfinite(row["decoder_ms"])
            or row["decoder_ms"] < 0
            or row["detected"]
            and not row["evaluations"]
            or (row["sample_age_ms"] is None) != (row["evaluations"] == 0)
            or row["sample_age_ms"] is not None
            and (type(row["sample_age_ms"]) is not int or row["sample_age_ms"] < 0)
        ):
            raise ValueError("Invalid detector decision")
        group, word, speaker = labels[key]
        combined.append(dict(**row, group=group, word=word, speaker=speaker))
    if available:
        raise ValueError("Missing observations")
    return combined


def stats(rows, band, group):
    speakers = defaultdict(list)
    for r in rows:
        if r["speaker"] is not None:
            speakers[r["speaker"]].append(r["detected"])
    means = [statistics.fmean(v) for v in speakers.values()]
    macro = lo = hi = None
    if means:
        macro = statistics.fmean(means)
        if len(means) > 1:
            rng = np.random.default_rng(32019)
            draws = np.concatenate(
                [rng.choice(means, size=(100, len(means))).mean(axis=1) for _ in range(100)]
            )
            lo, hi = np.percentile(draws, [2.5, 97.5])
    n = len(rows)
    detected = sum(r["detected"] for r in rows)
    ages = [r["sample_age_ms"] for r in rows if r["detected"]]
    return dict(
        band=band,
        group=group,
        clips=n,
        checked=sum(bool(r["evaluations"]) for r in rows),
        detected=detected,
        rate=detected / n,
        sessions=len(means),
        macro_rate=macro,
        lower=lo,
        upper=hi,
        sessions_with_detection=sum(v > 0 for v in means),
        detected_age_median_ms=statistics.median(ages) if ages else None,
        median_probe_ms=statistics.median(r["decoder_ms"] for r in rows),
    )


def distinct(items, hashes):
    """Sensitivity for byte-identical WAVs. Never replace the full result."""
    by_audio = {}
    for row in items:
        key = (row["band"], hashes[row["id"]])
        prior = by_audio.setdefault(key, row)
        if any(prior[field] != row[field] for field in ("group", "word", "speaker", "detected")):
            raise ValueError("Inconsistent duplicate recordings")
    return list(by_audio.values())


def breakdown(items):
    summary = []
    for band in BANDS:
        subsets = defaultdict(list)
        for r in items:
            if r["band"] == band:
                subsets[r["group"]].append(r)
                if r["group"] not in ("stop", "command"):
                    subsets["all_other"].append(r)
        summary.extend(stats(v, band, k) for k, v in sorted(subsets.items()))
    return summary


def report(source, run, out):
    plan = json.loads((run / "plan.json").read_text())
    rows = [json.loads(line) for line in (run / "rows.jsonl").read_text().splitlines()]
    actual = {k: digest(p) for k, p in inputs(source, plan["kind"])}
    labels, label_hash = reference(source, plan["kind"])
    items = match(plan, rows, labels, actual)
    summary = breakdown(items)
    extra = []
    if plan["kind"] == "commands":
        lock = json.loads((source / "lock.json").read_text())
        if (
            lock["source_split"] != "test"
            or lock["rows"] != len(actual)
            or lock["sha256"]["labels.jsonl"] != label_hash
            or lock["sha256"]["index.jsonl"] != digest(source / "index.jsonl")
        ):
            raise ValueError("Source lock mismatch")
        unique = breakdown(distinct(items, actual))
        extra = [source / "lock.json", source / "index.jsonl", out / "unique-wav.csv"]
    out.mkdir(exist_ok=False, parents=True)
    # Exclude source speaker identities. Preserve opaque IDs for verification.
    sheet(out / "decisions.csv", [{k: v for k, v in r.items() if k != "speaker"} for r in items])
    sheet(out / "summary.csv", summary)
    if extra:
        sheet(out / "unique-wav.csv", unique)
    proof = dict(
        command=run.name,
        kind=plan["kind"],
        hashes=plan["hashes"],
        labels_sha256=label_hash,
        files={
            p.name: digest(p)
            for p in [
                run / "plan.json",
                run / "rows.jsonl",
                out / "decisions.csv",
                out / "summary.csv",
                Path(__file__),
                *extra,
            ]
        },
    )
    (out / "evidence.json").write_text(json.dumps(proof, indent=2) + "\n")
    for row in summary:
        print(row["band"], row["group"], row["detected"], "/", row["clips"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for item in ["source", "run", "output"]:
        cli.add_argument(item, type=Path)
    args = cli.parse_args()
    report(args.source, args.run, args.output)
