"""Inspect intact and incomplete calls without assigning partial results a score."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from bench.trial import load_plan, sha


def receipt(path, label):
    plan, items = load_plan(path)
    if label not in plan["calls"]:
        raise ValueError("Unexpected worker")
    own = [m for m in items if m.get("label") == label]
    records = [
        {".json": m["record_sha256"], ".flac": m["audio_sha256"]}
        for m in own
        if m["state"] == "recorded"
    ]
    partial = [m["files"] for m in own if m["state"] == "incomplete_files"]
    current = {ext: sha(path / (label + ext)) for ext in (".json", ".flac")}
    if records + partial != [current]:
        raise ValueError("Incomplete or changed diagnostic evidence")
    return current[".json"], bool(records)


def observe(events, checked):
    """Check for a completed source check since the last selection, once a gap exists."""
    counts = Counter(x["event"] for x in events)
    gap = permitted = False
    requests = []
    wait = []
    without = after = 0
    for e in events:
        kind = e["event"]
        if kind == "history_gap":
            gap = True
        if kind in ("selection", "speech_start", "continuation", "history_gap", "source_check_rejected"):
            permitted = False
            requests.clear()
        if not (gap and checked):
            continue
        if kind == "draft_request":
            requests.append(e["ns"])
        elif kind == "source_checked":
            if len(requests) != 1 or e["ns"] < requests[0]:
                raise ValueError("Ambiguous check attribution")
            wait.append(round((e["ns"] - requests.pop()) / 1e6, 3))
            permitted = True
        elif kind == "release":
            after += 1
            without += int(not permitted)
    return dict(
        **{
            k: counts[k]
            for k in (
                "history_gap",
                "endpoint_abandoned",
                "missed_question_sent",
                "source_check_started",
                "source_checked",
                "source_check_rejected",
                "verified_reply_withheld",
                "provider_error",
                "draft_error",
                "release",
            )
        },
        checked_policy_after_gap_releases=after,
        missing_prior_check=without,
        draft_to_check_ms=json.dumps(wait),
    )


def gap_path(events):
    """Inspect the turn with a unique known gap, also on an unfinished call.

    Worker windows locate the decision only. They cannot tell us what the
    caller heard. Do not align an incomplete recording by inference.
    """
    gaps = [i for i, e in enumerate(events) if e["event"] == "history_gap"]
    if len(gaps) != 1:
        raise ValueError("Expected one independently identifiable gap")
    gap, = gaps
    starts = [i for i, e in enumerate(events) if e["event"] == "speech_start"]
    start = max((i for i in starts if i < gap), default=None)
    if start is None:
        raise ValueError("Missing start before gap")
    stop = min((i for i in starts if i > gap), default=len(events))
    before, after = events[start:gap], events[gap:stop]
    abandoned = [e for e in before if e["event"] == "endpoint_abandoned"]
    if len(abandoned) != 1 or abandoned[0].get("reason") != "resumed":
        raise ValueError("Ambiguous or unrelated abandonment")
    ends = [e.get("covered_ms") for e in before if e["event"] == "selection"]
    restart = abandoned[0].get("restart_ms")
    if not ends or ends[-1] != abandoned[0].get("covered_ms"):
        raise ValueError("Cannot attribute last end")
    margin = restart - ends[-1] if None not in (restart, ends[-1]) else None
    sent = [e for e in after if e["event"] == "missed_question_sent"]
    return dict(
        selections=len(ends),
        ends_ms=json.dumps(ends),
        continuations=sum(e["event"] == "continuation" for e in before),
        restart_ms=restart,
        past_final_ms=margin,
        quiet_at_abandon_ms=abandoned[0].get("quiet_ms"),
        sent=len(sent),
        releases=sum(e["event"] == "release" for e in before + after),
        committed=sum(e["event"] == "history_committed" for e in before + after),
    )


def run(paths, cuts=False):
    for root in paths:
        for arm in ("ask", "verified"):
            path = root / (root.name + "-" + arm)
            for label in ("livekit", "pipecat"):
                digest, complete = receipt(path, label)
                trace = json.loads((path / (label + ".json")).read_text())
                if bool(trace.get("incomplete")) == complete or trace["worker"] != label:
                    raise ValueError("Trace identity")
                yield dict(
                    script=root.name,
                    arm=arm,
                    worker=label,
                    complete=complete,
                    sha256=digest,
                    **(gap_path(trace["events"]) if cuts else observe(trace["events"], arm == "verified")),
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--cuts", action="store_true", help="Inspect single-gap recovery")
    args = parser.parse_args()
    rows = list(run(args.paths, args.cuts))
    with args.dest.open("x", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
