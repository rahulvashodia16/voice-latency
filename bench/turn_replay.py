"""Replay the recorded recognition updates only. Measures opportunities, never audible hits."""

import argparse
import csv
import hashlib
import json
import statistics
from collections import Counter
from pathlib import Path

from control.rooms import ROOT
from workers.turn_policy import Planner, identity

CALLS = ROOT / "results/cloud/calls"


def decisions(events, *, planner_factory=Planner):
    planner = planner_factory()
    last_end = None
    attempted = Counter()
    originals = {}
    for event in events:
        kind = event["event"]
        text = event.get("text", "")
        when = event["ns"] / 1e9
        if kind in ("proposal", "raw_interim", "preview"):
            # Older logs contain only selected previews, no per-word confidences
            # and no raw microphone VAD series. Unknown evidence stays unknown.
            planner.observe(
                text,
                "secondary" if kind == "preview" else "primary",
                when,
                eager=kind == "proposal",
                confidence=event.get("confidence") or 0.0,
            )
        elif kind == "draft_request":
            attempted["baseline"] += 1
            originals.setdefault(identity(text), when)
        elif kind == "resumed":
            planner.resume()
        elif kind == "flux_trigger":
            last_end = when
        elif kind == "continuation":
            # A split final consumes a generation request unless it already existed.
            # Archived logs omit the split transcript. Report the uncertainty as bounds.
            attempted["splits"] += 1
            planner.resume(split=True)
        elif kind == "final":
            if last_end is None:
                raise ValueError("Missing primary trigger")
            request = planner.final(text)
            original = originals.get(identity(text), last_end)
            start = planner.started.get(request, last_end)
            yield dict(
                transcript=text,
                prompt=request,
                baseline=attempted["baseline"],
                private=planner.spent,
                final=int(request not in planner.started),
                splits=attempted["splits"],
                lead_ms=round(max(0, last_end - start) * 1000, 3),
                baseline_lead_ms=round(max(0, last_end - original) * 1000, 3),
                voice_eligible=request in planner.voicing and request in planner.latest.values(),
                hint=identity(text) != request,
            )
            originals = {}
            attempted.clear()
            planner = planner_factory()
            last_end = None


def replay(sets, *, planner_factory=Planner):
    for run in sets:
        for path in sorted((CALLS / run).glob("*.json")):
            if path.name.endswith(".audit.json"):
                continue
            call = json.loads(path.read_text())
            rows = list(decisions(call["events"], planner_factory=planner_factory))
            if len(rows) != len(call["turns"]):
                raise ValueError(f"Split or missing final in {path}")
            for i, row in enumerate(rows):
                yield dict(
                    run=run,
                    recording=path.stem,
                    turn=i + 1,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    **row,
                )


def stats(rows):
    low = sum(r["private"] + r["final"] for r in rows)
    result = dict(
        n=len(rows),
        baseline=sum(r["baseline"] for r in rows),
        planned=low,
        with_splits=low + sum(r["splits"] for r in rows),
        hints=sum(r["hint"] for r in rows),
        eligible=sum(r["voice_eligible"] for r in rows),
    )
    for name in ("baseline_lead_ms", "lead_ms"):
        lead = [r[name] for r in rows]
        result[name] = dict(
            matched=sum(t > 0 for t in lead),
            zero_inclusive_median=round(statistics.median(lead), 1),
            mean=round(statistics.mean(lead), 1),
        )
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--sets", nargs="+", default=["parcel23", "parcel23sip", "public23"])
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    rows = list(replay(args.sets))
    if not rows:
        cli.error("No recorded events")
    if args.output:
        with args.output.open("x") as dest:
            writer = csv.DictWriter(dest, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print(json.dumps(stats(rows), indent=2))
    for group in args.sets:
        print(group, json.dumps(stats([r for r in rows if r["run"] == group])))
