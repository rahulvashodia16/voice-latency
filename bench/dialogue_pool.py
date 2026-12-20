"""Describe paired whole dialogues with the same methods and different callers.

Compute only descriptive results. The worker pair and all replies within a
conversation are repeated measurements on the same text and audio.
"""

import argparse
import csv
import json
import statistics
from itertools import combinations
from pathlib import Path

from bench.dialogue_effects import pairs, shifted, write
from bench.outcomes import summary


def collate(folders):
    arms = workers = None
    observed = set()
    manifests = set()
    records = []
    costs = []
    for folder in folders:
        info = json.loads((folder / "summary.json").read_text())
        turns = json.loads((folder / "turns.json").read_text())
        if not turns or len({t["manifest"] for t in turns}) != 1:
            raise ValueError("Expected one conversation")
        spoken = turns[0]["manifest"]
        if spoken in manifests or folder.name in {r["script"] for r in records}:
            raise ValueError("Duplicated conversation")
        manifests.add(spoken)
        if arms is None:
            arms = list(info["arms"])
            workers = sorted({r["worker"] for r in turns})
        if set(info["arms"]) != set(arms) or {r["arm"] for r in turns} != set(arms):
            raise ValueError("Study arms changed")
        with (folder / "diagnostics" / "outcomes.csv").open(newline="") as f:
            diagnostics = list(csv.DictReader(f))
        by_uid = {d["uid"]: d for d in diagnostics}
        if len(by_uid) != len(diagnostics):
            raise ValueError("Repeated diagnostic")
        for r in turns:
            if r["uid"] in observed:
                raise ValueError("Repeated turn")
            observed.add(r["uid"])
            d = by_uid.pop(r["uid"])
            if any(str(r[k]) != d[k] for k in ("worker", "arm", "index", "correct", "success")):
                raise ValueError("Changed turn")
            records.append(dict(**r, script=folder.name, diagnostics=d))
        if by_uid:
            raise ValueError("Extra diagnostics")
        for arm in arms:
            totals = info["arms"][arm]
            if set(totals["by_worker"]) != set(workers):
                raise ValueError("Changed workers")
            for worker in workers:
                group = [r for r in turns if r["arm"] == arm and r["worker"] == worker]
                expected = totals["by_worker"][worker]
                if not group or any(v != expected[k] for k, v in summary(group).items()):
                    raise ValueError("Summary mismatch")
            costs.append(dict(script=folder.name, arm=arm, **totals["all"]["ledger_micros"]))
    if len(manifests) < 2 or len(arms) < 2:
        raise ValueError("Expected several paired conversations")
    return records, costs, arms, workers


def measures(group):
    result = summary(group)
    grades = ("opening", "complete", "safe")
    for r in group:
        if not r["recorded"] and any(
            r[k] for k in (*grades, "reviewed", "correct", "timed", "success", "early", "fast")
        ):
            raise ValueError("Unrecorded offer credited")
    for name in grades:
        result[name] = sum(r[name] or 0 for r in group)
    # A failed block has no validated per-turn counters. Keep its offers
    # and its entire ledger window. Never infer its usage from these fields.
    for name in ("starts", "submitted", "released"):
        result[name] = sum(r[name] or 0 for r in group if r["recorded"])
    both = sum(shifted(row, -20) and shifted(row, 20) for row in group)
    result.update(both_20=both, held=sum(int(r["diagnostics"]["held"] or 0) for r in group))
    for name in ("request", "token_wait", "opening", "permission", "voice_wait", "return_residual"):
        values = [float(r["diagnostics"][name]) for r in group if r["diagnostics"][name]]
        result[name + "_n"] = len(values)
        result[name + "_p50"] = round(statistics.median(values), 2) if values else None
    return result


def compare(group, left, right):
    subset = [r for r in group if r["arm"] in {left, right}]
    table = []
    for script in sorted({r["script"] for r in subset}):
        table.extend(pairs([r for r in subset if r["script"] == script], right, left))
    result = dict(base=left, candidate=right, pairs=len(table))
    for metric in ("correct", "success", "both_20", "louder_success", "early"):
        for tag, value in (("gained", True), ("lost", False)):
            result[metric + "_" + tag] = sum(
                r["base_" + metric] != value and r["candidate_" + metric] == value for r in table
            )
    deltas = [
        row["candidate_ms"] - row["base_ms"]
        for row in table
        if all(
            row[arm + "_recorded"]
            and row[arm + "_aligned"]
            and row[arm + "_ms"] is not None
            and row[arm + "_ms"] >= 0
            for arm in ("candidate", "base")
        )
    ]
    result.update(
        timed_pairs=len(deltas),
        faster=sum(x < 0 for x in deltas),
        paired_median=round(statistics.median(deltas), 2) if deltas else None,
    )
    return result


def generate(folders, destination):
    rows, costs, arms, workers = collate(folders)
    pool, changes = [], []
    for script in ["all", *[f.name for f in folders]]:
        for worker in ["both", *workers]:
            group = [
                r for r in rows if script in {"all", r["script"]} and worker in {"both", r["worker"]}
            ]
            for arm in arms:
                one = [r for r in group if r["arm"] == arm]
                pool.append(dict(script=script, worker=worker, arm=arm, **measures(one)))
            for a, b in combinations(arms, 2):
                changes.append(dict(script=script, worker=worker, **compare(group, a, b)))
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in (("groups", pool), ("changes", changes), ("costs", costs)):
        write(destination / f"{name}.csv", data)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path)
    p.add_argument("folders", nargs="+", type=Path)
    generate(**vars(p.parse_args()))
