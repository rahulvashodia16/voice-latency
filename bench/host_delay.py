"""Relate the trial host's admission load to timing without removing any offers.

Use the load recorded before each setup, including the failed ones. Bins use
one and three times the number of logical CPUs, never an outcome. Do not
interpret an association in this table as a controlled intervention.
"""

import argparse
import csv
import hashlib
import json
import statistics
from collections import defaultdict
from pathlib import Path


def load_class(load, cpus):
    if cpus <= 0 or load < 0:
        raise ValueError("Invalid host measure")
    if load <= cpus:
        return "up_to_one"
    if load <= 3 * cpus:
        return "one_to_three"
    return "over_three"


def records(study, report, cpus):
    controls = report / "diagnostics"
    plan = study / "schedule.json"
    schedule = hashlib.sha256(plan.read_bytes()).hexdigest()
    if json.loads((report / "summary.json").read_text())["schedule_sha256"] != schedule:
        raise ValueError("Mismatched schedule")
    attempts = {}
    for line in (study / "blocks.jsonl").read_text().splitlines():
        item = json.loads(line)
        if item["state"] != "start":
            continue
        key = item["arm"], item["label"]
        if key in attempts or schedule != item["schedule"]:
            raise ValueError("Missing or duplicate offer")
        attempts[key] = item
    with (controls / "runtime.csv").open(newline="") as source:
        runtime = {(r["arm"], r["label"]): r for r in csv.DictReader(source)}
    with (controls / "outcomes.csv").open(newline="") as source:
        diagnostics = {r["uid"]: r for r in csv.DictReader(source)}
    calls = defaultdict(list)
    for turn in json.loads((report / "turns.json").read_text()):
        calls[turn["arm"], turn["label"]].append(turn)
    if calls.keys() != attempts.keys() or runtime.keys() != attempts.keys():
        raise ValueError("Incomplete trial")
    for key, turns in calls.items():
        host = runtime[key]
        setup = attempts[key]
        load = setup["load"][0]
        for turn in turns:
            event = diagnostics[turn["uid"]]
            if (
                event["arm"] != key[0]
                or turn["recorded"] != (host["recorded"] == "True")
                or event["success"] != str(turn["success"])
            ):
                raise ValueError("Timing mismatch")
            yield dict(
                arm=key[0],
                label=key[1],
                block=setup["index"],
                unit=turn["unit"],
                index=turn["index"],
                worker=turn["worker"],
                before=load,
                load=load_class(load, cpus),
                recorded=turn["recorded"],
                correct=turn["correct"],
                success=turn["success"],
                timing=turn["ms"] if turn["timed"] else None,
                ready=host["preview_start_ms"],
                unavailable=host["preview_unavailable"],
                dropped=host["preview_dropped"],
                loop=host["loop_peak_ms"],
                controller=host["controller_peak_ms"],
                first_local=event.get("first_local"),
                request=event.get("request"),
                permission=event.get("permission"),
                token=event.get("token_wait"),
                audio=event.get("voice_wait"),
                residual=event.get("return_residual"),
            )


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        for name in {row["load"], "all"}:
            groups[name, row["arm"]].append(row)
    for (load, arm), group in sorted(groups.items()):
        calls = list({r["block"]: r for r in group}.values())
        line = dict(
            load=load,
            arm=arm,
            calls=len(calls),
            offers=len(group),
            recorded=sum(r["recorded"] for r in group),
            useful=sum(r["correct"] for r in group),
            timely=sum(r["success"] for r in group),
            missing_preview=sum(int(r["unavailable"] or 0) > 0 for r in calls),
            stale_updates=sum(int(r["dropped"] or 0) for r in calls),
        )
        for name in (
            "before",
            "ready",
            "loop",
            "controller",
            "first_local",
            "request",
            "permission",
            "token",
            "audio",
            "residual",
            "timing",
        ):
            counted = calls if name in ("before", "ready", "loop", "controller") else group
            values = [float(r[name]) for r in counted if r[name] not in (None, "")]
            line[name + "_n"] = len(values)
            line[name + "_p50"] = round(statistics.median(values), 2) if values else None
        yield line


def save(path, entries):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(entries[0]))
        writer.writeheader()
        writer.writerows(entries)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("study", type=Path)
    p.add_argument("report", type=Path)
    p.add_argument("--cpus", type=int, required=True)
    args = p.parse_args()
    source = list(records(args.study, args.report, args.cpus))
    summary = list(summarize(source))
    save(args.report / "diagnostics" / "load.csv", source)
    save(args.report / "diagnostics" / "load-summary.csv", summary)
    for entry in summary:
        print(entry["load"], entry["arm"], entry["offers"], entry["timely"], entry["timing_p50"])
