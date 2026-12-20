"""Joint audit of a stop during playback and the next unrelated question.

Timing always starts at the recorded microphone's annotated sample. A
successful halt, single new answer and early first useful sample are distinct.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

import soundfile as sf

from bench.cloud_review import heard
from bench.development import sheet
from bench.interruptions import assess, elapsed, evidence
from bench.outcomes import audit
from bench.scoring import speech_regions


def followup(trial, rating, digest):
    first, command, fresh = trial["turns"]
    if not first.get("interrupt") or command.get("interrupt") or fresh.get("interrupt"):
        raise ValueError("Not a three-turn recovery trial")
    if (
        rating.get("digest") != digest
        or type(rating["useful"]) is not bool
        or not rating.get("note")
        or rating["listened"] != "yes"
    ):
        raise ValueError("Missing listening decision or changed recording")
    interrupts = Counter(r["event"] for r in trial["events"] if command["ns"] <= r["ns"] < fresh["ns"])
    post = [r for r in trial["events"] if fresh["ns"] <= r["ns"]]
    counts = Counter(r["event"] for r in post)
    errors = Counter(
        r["event"]
        for r in trial["events"]
        if r["event"]
        in {
            "error",
            "failure",
            "provider_error",
            "speech_retry",
            "draft_retry",
        }
    )
    complete = [r for r in post if r["event"] == "answer" and not r.get("interrupted")]
    gap = None if fresh["first"] is None else fresh["first"] - fresh["end"]
    usable = bool(
        fresh["aligned"]
        and gap is not None
        and gap >= 0
        and rating["useful"]
        and counts["final"] == counts["llm_request"] == counts["answer"] == len(complete) == 1
        and counts["release"] > 0
        and not errors
    )
    return dict(
        question=fresh["text"],
        followup_ms=elapsed(fresh["first"], fresh["end"], trial["rate"]),
        aligned=fresh["aligned"],
        useful=usable,
        under_half_second=bool(usable and 2 * gap < trial["rate"]),
        command_requests=interrupts["llm_request"],
        command_history=interrupts["history_committed"],
        finals=counts["final"],
        requests=counts["llm_request"],
        answers=counts["answer"],
        history=counts["history_committed"],
        errors=dict(errors),
        digest=digest,
        note=rating["note"],
    )


def inspect(folder, item, commands, labels):
    key = folder.name + "/" + item["worker"] + "/3"
    decision = labels[key]
    row = dict(key=key, missing=item["missing"])
    result = assess(item, commands[item["key"]])
    if item["missing"]:
        if decision["listened"] != "missing" or decision["useful"]:
            raise ValueError("Missing recording cannot pass")
        return dict(
            **row, useful=False, under_half_second=False, clean_recovery=False, note=decision["note"]
        )
    path = folder / (item["worker"] + ".json")
    trial = json.loads(path.read_text())
    pcm, rate = sf.read(path.with_suffix(".flac"), dtype="int16")
    fresh = trial["turns"][2]
    regions = [(a, b) for a, b in speech_regions(pcm[:, 1], rate) if b > fresh["start"]]
    words = audit(path, pcm[:, 1])
    label = followup(trial, decision, item["digest"])
    if rate != trial["rate"] or (regions[0][0] if regions else None) != fresh["first"]:
        raise ValueError("First sample does not reproduce")
    return dict(
        **row,
        route=item["route"],
        command=item["request"],
        old_ends_ms=result["old_ends_ms"],
        stopped=result["command_stopped"],
        stopped_early=result["command_under_500"],
        **label,
        heard=heard(trial, words, 2),
        clean_recovery=bool(
            result["command_under_500"]
            and label["useful"]
            and not label["command_requests"]
            and not label["command_history"]
            and label["history"] == 1
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("commands", type=Path)
    parser.add_argument("labels", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    commands = json.loads(args.commands.read_text())
    labels = json.loads(args.labels.read_text())
    rows = []
    for name in sorted({k.split("/")[0] for k in commands}):
        folder = args.root / name
        for item in evidence(folder):
            rows.append(inspect(folder, item, commands, labels))
    if len(commands) != len(rows) or len(labels) != len(rows) or set(labels) != {r["key"] for r in rows}:
        raise ValueError("Review mismatch")
    sheet(args.out, rows)
    for k in ("missing", "stopped_early", "useful", "under_half_second", "clean_recovery"):
        print(k, sum(bool(row.get(k)) for row in rows), "/", len(rows))


if __name__ == "__main__":
    main()
