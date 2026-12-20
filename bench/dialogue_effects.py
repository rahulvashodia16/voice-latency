"""Describe an arm change on an adjudicated conversation, retaining every offer.

Keep diagnostic event counts separate from caller timing. A joined proposal
can describe a later selection yet never actually reach a particular provider.
"""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from workers.turn_policy import identity


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def landmarks(events):
    """Count chronological coverage per selected segment, before the first release."""
    observed = Counter()
    candidates = set()
    selected = False
    for e in events:
        k = e["event"]
        observed[k] += 1
        if k == "draft_request":
            if e.get("joint_hearing") and not e.get("dispute"):
                raise ValueError("Joint recognition evidence without a dispute")
            observed["dispute_requests"] += int(bool(e.get("dispute")))
            observed["joint_requests"] += int(bool(e.get("joint_hearing")))
        if k == "permit_end" and not e["certain"]:
            observed["permit_uncertain"] += 1
        if k in {"continuation", "speech_start", "endpoint_abandoned", "control_stop"}:
            candidates.clear()
            selected = False
        elif k == "joined_preview":
            candidates.add(e["request"])
        elif k == "selection":
            selected = identity(e["text"]) in candidates and not e.get("hint")
            observed["matched_selection"] += int(selected)
        elif k == "confirmed":
            observed["matched_confirmation"] += int(selected)
            candidates.clear()
            selected = False
    return {
        key: observed[key]
        for key in (
            "preview",
            "preview_unavailable",
            "preview_dropped",
            "joined_preview",
            "matched_selection",
            "matched_confirmation",
            "manual_end_deferred",
            "manual_end_requested",
            "continuation",
            "resumed",
            "flux_trigger",
            "confirmed",
            "endpoint_abandoned",
            "conditional_hold",
            "draft_request",
            "draft_error",
            "draft_retry",
            "speech_retry",
            "synthesis_input",
            "synthesis_skipped",
            "permit_uncertain",
            "cancelled",
            "history_skipped",
            "mic_backlog",
            "dispute_requests",
            "joint_requests",
        )
    }


def shifted(row, delta_ms):
    if not row["correct"] or not row["aligned"] or row["first"] is None:
        return False
    gap = row["first"] - row["end"] - round(delta_ms * row["rate"] / 1000)
    return 0 <= 2 * gap < row["rate"]


def pairs(rows, alternative, baseline="combined"):
    groups = defaultdict(dict)
    for row in rows:
        key = row["worker"], row["index"]
        if row["arm"] in groups[key]:
            raise ValueError("Duplicate scored arm")
        groups[key][row["arm"]] = row
    if not groups:
        raise ValueError("No offers")
    for (worker, index), by_arm in sorted(groups.items()):
        if alternative == baseline or set(by_arm) != {baseline, alternative}:
            raise ValueError("Incomplete pair")
        old, new = by_arm[baseline], by_arm[alternative]
        for k in ("manifest", "waveform", "question", "route"):
            if old[k] != new[k]:
                raise ValueError("Changed caller")
        result = dict(worker=worker, index=index, arm=alternative)
        for label, row in (("base", old), ("candidate", new)):
            if shifted(row, 0) != row["success"]:
                raise ValueError("Unexpected timing or policy")
            result.update(
                {
                    label + "_" + key: row.get(key)
                    for key in (
                        "uid",
                        "recorded",
                        "aligned",
                        "ms",
                        "quality",
                        "correct",
                        "fast",
                        "success",
                        "early",
                        "louder_success",
                        "starts",
                        "submitted",
                        "released",
                    )
                }
            )
            result[label + "_both_20"] = shifted(row, -20) and shifted(row, 20)
        for name in ("correct", "success"):
            result[name + "_delta"] = int(new[name]) - int(old[name])
        yield result


def write(dest, rows):
    if not rows:
        raise ValueError("Expected records")
    with dest.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate(trial, report, baseline="combined"):
    summary = json.loads((report / "summary.json").read_text())
    turns = json.loads((report / "turns.json").read_text())
    schedule = json.loads((trial / "schedule.json").read_text())
    if summary["schedule_sha256"] != digest(trial / "schedule.json"):
        raise ValueError("Different schedule")
    if summary["source_sha256"] != digest(trial / "source.zip"):
        raise ValueError("Different source archive")
    others = sorted(set(summary["arms"]) - {baseline})
    if not others or baseline not in summary["arms"]:
        raise ValueError("Missing conversation contrast")
    tables = {}
    for alternate in others:
        subset = [r for r in turns if r["arm"] in {baseline, alternate}]
        tables[alternate] = list(pairs(subset, alternate, baseline))
    table = tables[others[0]]
    results = []
    for method, spec in summary["arms"].items():
        plan = schedule["plans"][method]
        if plan["settings"]["separate"] or spec["all"]["offered"] != len(table):
            raise ValueError("Require conversation pairs")
        for worker, described in spec["by_worker"].items():
            group = [r for r in turns if r["arm"] == method and r["worker"] == worker]
            if (
                len(group) != described["offered"]
                or sum(r["correct"] for r in group) != described["correct"]
                or sum(r["success"] for r in group) != described["correct_in_time"]
                or len({(r["recorded"], r["label"], r.get("recording")) for r in group}) != 1
            ):
                raise ValueError("Altered summary or partial call")
            first = group[0]
            meta = dict(
                arm=method,
                worker=worker,
                model=plan["settings"]["answer_profile"],
                offers=len(group),
                recorded=first["recorded"],
            )
            base = trial / (trial.name + "-" + method)
            if first["recorded"]:
                p = base / (first["label"] + ".json")
                data = json.loads(p.read_text())
                if (
                    data["recording_sha256"] != first["recording"]
                    or digest(p.with_suffix(".flac")) != first["recording"]
                ):
                    raise ValueError("Different return recording")
                extra = landmarks(data["events"])
            else:
                extra = dict.fromkeys(landmarks([]))
            results.append(dict(**meta, **extra))
    write(report / "activity.csv", results)
    if len(others) > 1:
        for alternate, comparison in tables.items():
            if len(table) != len(comparison):
                raise ValueError("Different pair counts")
            write(report / f"paired-{baseline}-{alternate}.csv", comparison)
        for left, right in combinations(others, 2):
            subset = [r for r in turns if r["arm"] in {left, right}]
            write(report / f"paired-{left}-{right}.csv", list(pairs(subset, right, left)))
        return
    write(report / "paired.csv", table)
    for label in ("base", "candidate"):
        print(
            label,
            *(
                sum(bool(x[label + "_" + k]) for x in table)
                for k in ("fast", "correct", "success", "both_20", "early")
            ),
        )
    for k in ("correct", "success"):
        print(k, dict(Counter(row[k + "_delta"] for row in table)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--baseline", default="combined")
    generate(**vars(parser.parse_args()))
