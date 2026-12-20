"""Separate retrospective microphone diagnostics on frozen earlier callers."""

import argparse
import csv
import json
import os
from pathlib import Path

import numpy as np

from bench.mic_delivery_audit import reference, trial
from bench.trial import durable, sha

ARM = {
    "speaker": ("speaker-v1", ("combined", "overlap", "text")),
    "heldout": ("independent-v1", ("combined", "text")),
}
ROOT = Path("results/engineering")
FLOOR = 0.003 * 32768


def active(block):
    return bool(len(block) == 480 and np.mean(block.astype(float) ** 2) >= FLOOR**2)


def describe(source, row):
    edges = []
    spans = row.get("runs", [])
    extra = row.get("between_mic_runs", [])
    table = {tuple(r["span"]): r for r in extra}
    for left, right in zip(spans, spans[1:], strict=False):
        pos = left["mic"][1], right["mic"][0]
        if pos[0] == pos[1]:
            continue
        mark = table[pos]
        a, b = left["source"][1], right["source"][0]
        if mark["frames"] == 480:
            edges.append(
                (
                    mark["peak"] <= 1,
                    a == b,
                    active(source[max(0, a - 480) : a]),
                    active(source[b : b + 480]),
                )
            )
    start = row.get("at_saved_start", {})
    return dict(
        continuity=row["diagnostic"],
        different=start.get("different"),
        outside=start.get("outside"),
        exact=start.get("different") == 0 and start.get("outside") == 0,
        unmatched=row.get("unmatched_frames"),
        unmatched_peak=max((r["peak"] for r in row.get("unmatched_source", [])), default=0)
        if spans
        else None,
        extra=row.get("extra_frames_between_matches"),
        gap480=bool(edges),
        quiet480=any(q for q, *_ in edges),
        quiet_adjacent=any(q and consistent for q, consistent, _, _ in edges),
        quiet_near=any(q and c and (left_on or right_on) for q, c, left_on, right_on in edges),
        quiet_between=any(q and c and left_on and right_on for q, c, left_on, right_on in edges),
    )


def inventory():
    audit = {}
    for cohort, (panel, arms) in ARM.items():
        original = ROOT / cohort / "turns.json"
        manifest = Path(".local/work/holdout") / panel / "annotated.json"
        labels = json.loads(original.read_text())
        sources = json.loads(manifest.read_text())["turns"]
        audit[cohort] = {"calls": sha(original), "input": sha(manifest)}
        cases = {}
        for arm in arms:
            run = f"{cohort}-held-1-{arm}"
            folder = Path("runs") / (cohort + "-held-1") / run
            calls = {v["label"]: v for v in labels if v["run"] == run}
            rows = list(trial(manifest, folder))
            if len(rows) != 48 or set(calls) != {r["label"] for r in rows}:
                raise ValueError("Missing observations")
            for r in rows:
                c = calls[r["label"]]
                name = sources[c["index"] - 1]["file"]
                if c["unit"] != r.get("source_sha256") or r["diagnostic"] not in (
                    "continuous",
                    "inspect",
                    "missing_recording",
                    "indeterminate",
                ):
                    raise ValueError("Observation not verified")
                if name not in cases:
                    cases[name] = reference(manifest.parent / name)
                yield (
                    dict(
                        cohort=cohort,
                        arm=arm,
                        worker=c["worker"],
                        clip=c["index"],
                        uid=c["uid"],
                        recorded=c["recorded"],
                        aligned=c["aligned"],
                        success=c["success"],
                        correct=c["correct"],
                        source_sha=c["unit"],
                        record_sha=r.get("recording_sha256"),
                        **describe(cases[name], r),
                    ),
                    audit,
                )


def groups(rows):
    for cohort, (_, arms) in ARM.items():
        for arm in arms:
            group = [r for r in rows if r["cohort"] == cohort and r["arm"] == arm]
            aligned = [r for r in group if r["aligned"]]
            yield dict(
                cohort=cohort,
                arm=arm,
                offers=len(group),
                aligned=len(aligned),
                **{
                    k: sum(bool(r[k]) for r in aligned)
                    for k in (
                        "exact",
                        "gap480",
                        "quiet480",
                        "quiet_adjacent",
                        "quiet_near",
                        "quiet_between",
                    )
                },
                unmatched_gt80=sum((r["unmatched_peak"] or 0) > 80 for r in aligned),
                successes=sum(r["success"] for r in group),
                success_and_exact=sum(r["success"] and r["exact"] for r in group),
                success_and_near=sum(r["success"] and r["quiet_near"] for r in group),
            )


def export(out):
    rows, meta = [], {}
    for row, audit in inventory():
        rows.append(row)
        meta.update(audit)
    out.mkdir(parents=True, exist_ok=False)
    for key, entries in [("offers.csv", rows), ("historical.csv", list(groups(rows)))]:
        with (out / key).open("x", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(entries[0]))
            w.writeheader()
            w.writerows(entries)
    with (out / "historical.json").open("x") as f:
        durable(
            f,
            dict(
                seals=meta,
                files={
                    p.name: sha(p)
                    for p in (
                        Path(__file__),
                        Path("bench/mic_delivery_audit.py"),
                        out / "historical.csv",
                        out / "offers.csv",
                    )
                },
            ),
        )


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    export(**vars(cli.parse_args()))
