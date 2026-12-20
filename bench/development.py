"""Summarize reviewed development calls separately from scheduled independent studies."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from bench.outcomes import rows, summary
from bench.study_report import grades, read_reviews
from bench.transcription import edits, words
from bench.trial import load_plan, sha


def sheet(dest, items):
    keys = list(dict.fromkeys(k for r in items for k in r))
    with dest.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(
            {
                k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                for k, v in r.items()
            }
            for r in items
        )


def review(folder, manifest, runs):
    judged = read_reviews(folder / "graded.csv")
    for uid, item in judged.items():
        if item["clip_sha256"] != sha(folder / (uid + ".flac")):
            raise ValueError("Clip changed after review")
    items = [r for path in runs for r in rows(path, manifest)]
    scored, _ = grades(items, judged)
    for r in scored:
        ref = words(r["question"])
        r["ref_words"] = len(ref)
        r["word_edits"] = edits(ref, words(r.get("request", "")))
        r["exact"] = r["word_edits"] == 0
    return scored


def summarize(path, scored):
    plan, log = load_plan(path)
    settings = plan["settings"]
    for worker in ["all", *settings["worker"]]:
        group = [
            r for r in scored if r["run"] == path.name and (worker == "all" or r["worker"] == worker)
        ]
        stats = summary(group)
        names = {r["label"] for r in group if r["recorded"]}
        ledger = Counter()
        missing = 0
        for name in names:
            events = json.loads((path / (name + ".json")).read_text())["events"]
            costs = [e["micros"] for e in events if e["event"] == "reservations"]
            if len(costs) == 1:
                ledger.update({k: v["unresolved"] + v["posted"] for k, v in costs[0].items()})
            else:
                missing += 1
        work = {
            k: sum(r.get(k, 0) for r in group)
            for k in (
                "opening",
                "complete",
                "safe",
                "exact",
                "word_edits",
                "ref_words",
                "starts",
                "submitted",
                "released",
                "ready_at_trigger",
            )
        }
        yield dict(
            run=path.name,
            worker=worker,
            strategy=settings["strategy"],
            route=group[0]["route"],
            **stats,
            **work,
            missing_ledgers=missing,
            ledger_estimate_micros=dict(ledger),
            load1=round(log[0]["host_load"][0], 2) if log[0].get("host_load") else None,
            plan_sha256=sha(path / ".trial/plan.json"),
        )


def report(index, dest):
    dest.mkdir(parents=True, exist_ok=True)
    turns = []
    results = []
    for bundle in json.loads(index.read_text()):
        paths = [Path("runs") / run for run in bundle["runs"]]
        scored = review(Path(bundle["review"]), Path(bundle["manifest"]), paths)
        turns.extend(scored)
        for path in paths:
            results.extend(summarize(path, scored))
    if len({r["uid"] for r in turns}) != len(turns):
        raise ValueError("A call occurs in more than one review bundle")
    sheet(dest / "turns.csv", turns)
    sheet(dest / "summary.csv", results)
    print(len(turns), "reviewed offers in", len(set(r["run"] for r in turns)), "runs")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("index", type=Path)
    cli.add_argument("dest", type=Path)
    report(**vars(cli.parse_args()))
