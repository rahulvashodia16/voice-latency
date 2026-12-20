"""Retrospective audio review of fresh rooms with similar-sounding names.

Keep the content rating apart from timing, failed calls and actual use of the
optional dispute model. No worker can import the review record as its input.
"""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from bench.development import sheet
from bench.listening import export
from bench.outcomes import rows
from bench.study_guard import check_trace
from bench.study_report import grades, read_reviews
from bench.trial import load_plan, sha


def verify_packet(manifest, references, runs, ratings):
    """A complete re-export must agree with all non-judgment columns and clips."""
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "rebuilt"
        export(manifest, runs, target, references=references)
        decisions = read_reviews(ratings)
        seen = set()
        with (target / "review.csv").open(newline="") as stream:
            for original in csv.DictReader(stream):
                uid = original["uid"]
                judged = decisions[uid]
                seen.add(uid)
                if (
                    any(
                        judged[k] != value
                        for k, value in original.items()
                        if k not in {"safe", "complete", "opening", "note", "listened"}
                    )
                    or sha(ratings.parent / (uid + ".flac")) != original["clip_sha256"]
                ):
                    raise ValueError("Review evidence changed")
        if seen != decisions.keys():
            raise ValueError("Unexpected listening coverage")
        return decisions


def diagnostics(row, settings, data, notes):
    enabled = settings.get("resolve_disputes", False)
    row.update(enabled=enabled, dispute=False, unavailable=False, withheld=0)
    if not data:
        return
    trace = data["events"]
    config = trace[0]
    if (
        config["event"] != "config"
        or config["empty_history"] is not True
        or notes != data["notes"]
        or hashlib.sha256(notes.encode()).hexdigest() != config["notes_sha256"]
        or config.get("experiment", {}).get("resolve_disputes", False) is not enabled
        or data["variant"].get("experiment", {}).get("resolve_disputes", False) is not enabled
    ):
        raise ValueError("Unexpected name-test configuration")
    check_trace(row, trace)
    row["unavailable"] = row["preview_unavailable"]
    row["withheld"] = sum(e["event"] == "preview_dropped" for e in trace)
    row["dispute"] = any(e["event"] == "draft_request" and e.get("dispute") for e in trace)
    if row["dispute"] and not enabled:
        raise ValueError("Unplanned dispute generation")


def summarize(items):
    groups = defaultdict(list)
    for r in items:
        for family in ("all", r["family"]):
            for worker in ("all", r["worker"]):
                groups[r["run"], worker, family].append(r)
    for (run, worker, family), group in sorted(groups.items()):
        times = [r["ms"] for r in group if r["timed"]]
        fields = (
            "recorded",
            "reviewed",
            "dispute",
            "unavailable",
            "withheld",
            "opening",
            "complete",
            "safe",
            "quality",
            "correct",
            "success",
            "early",
        )
        yield dict(
            run=run,
            enabled=group[0]["enabled"],
            worker=worker,
            family=family,
            offered=len(group),
            **{field: sum(r[field] for r in group) for field in fields},
            timed=len(times),
            median_ms=round(median(times), 3) if times else None,
        )


def report(manifest, references, runs, ratings, output):
    turns = json.loads(manifest.read_text())["turns"]
    raw = json.loads(references.read_text())["clips"]
    labels = {r["file"]: r for r in raw}
    if len(labels) != len(raw) or len(raw) != len(turns):
        raise ValueError("Unmatched name prompts")
    decisions = verify_packet(manifest, references, runs, ratings)
    items = []
    for path in runs:
        plan, _ = load_plan(path)
        settings = plan["settings"]
        if not settings["separate"]:
            raise ValueError("Expected isolated tests")
        for row in rows(path, manifest):
            label = labels[row["file"]]
            if row["waveform"] != label["sha256"]:
                raise ValueError("Changed recording")
            row.update(family=label["family"], speaker=label["voice"], targeted=bool(settings["only"]))
            call = path / (row["label"] + ".json")
            data = json.loads(call.read_text()) if row["recorded"] else None
            diagnostics(row, settings, data, turns[row["index"] - 1]["notes"])
            items.append(row)
    scored, _ = grades(items, decisions)
    output.mkdir(parents=True, exist_ok=False)
    totals = list(summarize(scored))
    sheet(output / "summary.csv", totals)
    sheet(output / "offers.csv", scored)
    sheet(
        output / "inputs.csv",
        [
            dict(
                manifest=sha(manifest),
                references=sha(references),
                ratings=sha(ratings),
                run=run.name,
                plan=sha(run / ".trial/plan.json"),
            )
            for run in runs
        ],
    )
    for row in totals:
        if row["worker"] == row["family"] == "all":
            print(row)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("manifest", type=Path)
    p.add_argument("references", type=Path)
    p.add_argument("ratings", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("runs", type=Path, nargs="+")
    report(**vars(p.parse_args()))
