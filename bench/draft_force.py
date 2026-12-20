"""Replay the evidence *available at* manual-end attempts on earlier development calls.

A logged dispatch is not a completed sentence. In particular, draft tokens
are keyed to the displayed transcript, not the complete private evidence
packet. This deliberately optimistic match grants no rights to release.
"""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

from workers.turn_policy import identity


def observations(events):
    current = {}
    prefix = ""
    selected = ""
    drafted, ready = set(), set()
    for i, e in enumerate(events):
        kind = e["event"]
        if kind in ("speech_start", "continuation", "confirmed", "endpoint_abandoned"):
            current = {}
            prefix = selected if kind == "continuation" else ""
            drafted.clear()
            ready.clear()
        elif kind in ("raw_interim", "proposal"):
            current = e
        elif kind == "resumed":
            current = {}
        elif kind == "selection":
            selected = e["text"]
        elif kind == "draft_request":
            drafted.add(identity(e["text"]))
        elif kind == "draft_token":
            ready.add(identity(e["text"]))
        elif kind == "manual_end_requested":
            text = current.get("text", "")
            key = identity((prefix + " " + text).strip())
            observed = e.get("covered_ms") is not None and e.get("last_sound_ms") is not None
            scores = current.get("scores") or []
            last = scores[-1] if scores and len(scores) == len(text.split()) else None
            certain = type(last) in (int, float) and 0.99 <= last <= 1
            tail = e["covered_ms"] - e["last_sound_ms"] if observed else None
            yield dict(
                position=i,
                observed=observed,
                guarded=observed and "wait_ms" in e,
                words=len(text.split()),
                started=bool(text and key in drafted),
                token=bool(text and key in ready),
                eager=current.get("event") == "proposal",
                tail_ms=tail,
                uncertain=(tail < 0 or (tail < 160 and not certain)) if observed else None,
            )


def decisions(events):
    for row in observations(events):
        status, trigger = "unconfirmed", None
        for e in events[row["position"] + 1 :]:
            kind = e["event"]
            if kind in ("speech_start", "manual_end_requested"):
                break
            if kind == "flux_trigger":
                trigger = e.get("trigger")
            if kind in ("confirmed", "continuation", "endpoint_abandoned"):
                status = kind
                break
        yield dict(**row, manual=trigger == "manual", trigger=trigger, status=status)


def summaries(rows):
    groups = defaultdict(list)
    for row in rows:
        group = "unobserved" if not row["observed"] else row["sample"]
        groups[group].append(row)
        if row["observed"]:
            groups["observed"].append(row)
        if row["guarded"]:
            groups["guarded"].append(row)
    for group, items in sorted(groups.items()):
        rules = {
            "recorded": items,
            "no_draft": [row for row in items if not row["started"]],
            "no_token": [row for row in items if not row["token"]],
        }
        if group != "unobserved":
            rules.update(
                uncertain=[row for row in items if row["uncertain"]],
                uncertain_or_no_token=[row for row in items if row["uncertain"] or not row["token"]],
                uncertain_and_no_token=[row for row in items if row["uncertain"] and not row["token"]],
            )
        for key, subset in rules.items():
            line = dict(sample=group, condition=key, requests=len(subset))
            for mode, manual in (("manual", True), ("other", False)):
                for status in ("continuation", "confirmed"):
                    line[mode + "_" + status] = sum(
                        r["manual"] == manual and r["status"] == status for r in subset
                    )
            line["unresolved"] = sum(r["status"] not in ("continuation", "confirmed") for r in subset)
            yield line


def sheet(path, rows):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def collect(folder):
    index = Path("results/engineering/development/index.json")
    sets = {
        "earlier": [Path("runs") / run for g in json.loads(index.read_text()) for run in g["runs"]],
        "dev5": [
            Path("runs/dev5/dev5-" + a) for a in ("combined", "private", "confirmed", "early", "text")
        ],
    }
    paths = [Path(__file__).relative_to(Path.cwd()), Path("workers/turn_policy.py"), index]
    rows = []
    for sample, folders in sets.items():
        for src in folders:
            for worker in ("livekit", "pipecat"):
                p = src / f"{worker}.json"
                if not p.is_file():
                    continue
                if p in paths:
                    raise ValueError("Repeated development source")
                paths.append(p)
                trace = json.loads(p.read_text())["events"]
                for r in decisions(trace):
                    rows.append(dict(sample=sample, run=src.name, worker=worker, **r))
    folder.mkdir(parents=True, exist_ok=True)
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    (folder / "sources.json").write_text(json.dumps(hashes, indent=2, sort_keys=True) + "\n")
    sheet(folder / "requests.csv", rows)
    sheet(folder / "summary.csv", list(summaries(rows)))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    collect(cli.parse_args().folder)
