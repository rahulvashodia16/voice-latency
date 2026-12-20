"""Where time went in an adjudicated trial. No worker or selection code uses this.

Only the reported receiver gap and eligibility flags determine outcome. The
intermediate times have a different origin (scheduled speech on the host).
Matched shifts describe co-occurring changes and do not assign causality.
"""

import argparse
import json
import math
import statistics as stats
from collections import Counter, defaultdict
from pathlib import Path

from bench.development import sheet
from bench.path_analysis import trace
from bench.runtime_check import call_rows
from bench.transcription import edits, words
from bench.trial import load_plan, sha

STAGES = (
    "first_local",
    "first_primary",
    "request",
    "token_wait",
    "first_token",
    "selection",
    "permission",
    "opening",
    "voice_wait",
    "voice",
    "commit",
    "release",
    "return_residual",
    "caller_ms",
)


def category(row):
    """Partition offers. Keep every other applicable flag in the original rows."""
    if row["success"]:
        return "useful_in_time"
    if not row["recorded"]:
        return "no_recording"
    if not row["aligned"] or row.get("first") is None:
        return "no_valid_alignment_or_start"
    if row["early"]:
        return "premature"
    if row["failures"]:
        return "pipeline_or_eligibility"
    if not row["quality"]:
        return "content_or_playout"
    if row.get("central_success"):
        return "boundary_uncertain"
    if not row["correct"]:
        raise ValueError("Unclassified offer")
    return "useful_late"


def detail(row, path):
    recorded = row["recorded"]
    actual = row.get("request", "")
    expected = words(row["question"])
    received = words(actual)
    result = dict(
        uid=row["uid"],
        arm=row["arm"],
        worker=row["worker"],
        index=row["index"],
        outcome=category(row),
        recorded=recorded,
        reviewed=row["reviewed"],
        correct=row["correct"],
        success=row["success"],
        failures=row["failures"],
        early=row["early"],
        caller_ms=row["ms"] if row["aligned"] else None,
        measured_request=bool(actual.strip()),
        reference_words=len(expected),
        word_edits=edits(expected, received),
        exact=bool(expected and expected == received),
        quality=row["quality"],
        opening_ok=row["opening"],
        complete_ok=row["complete"],
        safe=row["safe"],
    )
    if path is None:
        if recorded:
            raise ValueError("Missing worker path")
        return result
    if not recorded or row["worker"] != path["worker"] or row["ms"] != path["ms"]:
        raise ValueError("Different worker or timing record")
    for key in STAGES[:-1] + (
        "last_prerequisite",
        "drafts",
        "ready_at_selection",
        "preview_off",
        "held",
        "forced",
        "selections",
    ):
        result[key] = path.get(key)
    return result


def collect(folder, report):
    summary = json.loads((report / "summary.json").read_text())
    if (
        sha(folder / "schedule.json") != summary["schedule_sha256"]
        or sha(folder / "source.zip") != summary["source_sha256"]
    ):
        raise ValueError("Different schedule or source")
    settings = json.loads((folder / "schedule.json").read_text())
    scored = json.loads((report / "turns.json").read_text())
    offers = {}
    hosts = []
    for arm, original in settings["plans"].items():
        base = folder / f"{folder.name}-{arm}"
        plan, journal = load_plan(base)
        if plan != original:
            raise ValueError("Different trial")
        hosts.extend(dict(arm=arm, **x) for x in call_rows(base))
        completed = {e["label"]: e for e in journal if e["state"] == "recorded"}
        for label, indices in plan["calls"].items():
            saved = completed.get(label)
            call = None
            if saved:
                call = json.loads((base / (label + ".json")).read_text())
                if len(call["turns"]) != len(indices):
                    raise ValueError("Missing subturn")
            for i, index in enumerate(indices):
                key = (base.name, label, index)
                if key in offers:
                    raise ValueError("Nonunique offer")
                offers[key] = (arm, saved and saved["audio_sha256"], trace(call, i) if call else None)
    results = []
    for r in scored:
        key = r["run"], r["label"], r["index"]
        if key not in offers:
            raise ValueError("Duplicate or unknown result")
        arm, digest, diag = offers.pop(key)
        if arm != r["arm"] or digest != r.get("recording"):
            raise ValueError("Different recording or arm")
        results.append(detail(r, diag))
    if offers:
        raise ValueError("Dropped offers")
    for arm, data in summary["arms"].items():
        group = [x for x in results if x["arm"] == arm]
        if (
            len(group) != data["all"]["offered"]
            or sum(x["success"] for x in group) != data["all"]["correct_in_time"]
        ):
            raise ValueError("Totals disagree with original")
    return results, hosts


def quantiles(values):
    if not values:
        return dict(n=0, p50_ms=None, p95_ms=None)
    return dict(
        n=len(values),
        p50_ms=round(stats.median(values), 3),
        p95_ms=round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 3),
    )


def timing(rows, stage):
    if stage == "caller_ms":
        return [x[stage] for x in rows if x[stage] is not None and not x["early"]]
    return [x[stage] for x in rows if x.get(stage) is not None]


def summary_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["arm"], "both"].append(row)
        groups[row["arm"], row["worker"]].append(row)
    summary = []
    stages = []
    for (arm, worker), group in groups.items():
        timed = [x for x in group if x["measured_request"]]
        count = Counter(
            dict.fromkeys(
                (
                    "useful_in_time",
                    "useful_late",
                    "boundary_uncertain",
                    "content_or_playout",
                    "pipeline_or_eligibility",
                    "premature",
                    "no_valid_alignment_or_start",
                    "no_recording",
                ),
                0,
            )
        )
        count.update(x["outcome"] for x in group)
        exact = [x for x in group if x["exact"]]
        nonexact = [x for x in timed if not x["exact"]]
        summary.append(
            dict(
                arm=arm,
                worker=worker,
                offered=len(group),
                **count,
                measured_transcript=len(timed),
                exact=len(exact),
                exact_correct=sum(x["correct"] for x in exact),
                exact_hit=sum(x["success"] for x in exact),
                nonexact_correct=sum(x["correct"] for x in nonexact),
                nonexact_hit=sum(x["success"] for x in nonexact),
                measured_edits=sum(x["word_edits"] for x in timed),
                measured_words=sum(x["reference_words"] for x in timed),
                all_edits=sum(x["word_edits"] for x in group),
                all_reference=sum(x["reference_words"] for x in group),
                last_prerequisite=dict(
                    Counter(x.get("last_prerequisite") or "unobserved" for x in group)
                ),
            )
        )
        for stage in STAGES:
            values = timing(group, stage)
            stages.append(dict(arm=arm, worker=worker, stage=stage, **quantiles(values)))
    return summary, stages


def shifts(rows):
    groups = defaultdict(dict)
    for r in rows:
        key = r["worker"], r["index"]
        if key in groups[r["arm"]]:
            raise ValueError("Duplicate arm assignment")
        groups[r["arm"]][key] = r
    if "text" not in groups or "combined" not in groups:
        return []
    a, b = groups["text"], groups["combined"]
    if a.keys() != b.keys():
        raise ValueError("Unbalanced paired schedules")
    result = []
    for worker in ["both", *sorted({w for w, i in a})]:
        keys = [k for k in a if worker in ("both", k[0])]
        for stage in STAGES:
            changes = []
            for k in keys:
                if len(timing([a[k], b[k]], stage)) == 2:
                    changes.append(round(b[k][stage] - a[k][stage], 3))
            result.append(
                dict(
                    worker=worker,
                    stage=stage,
                    offered=len(keys),
                    faster=sum(x < 0 for x in changes),
                    slower=sum(x > 0 for x in changes),
                    **quantiles(changes),
                )
            )
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("trial", type=Path)
    cli.add_argument("report", type=Path)
    args = cli.parse_args()
    rows, hosts = collect(args.trial, args.report)
    summary, stages = summary_rows(rows)
    out = args.report / "diagnostics"
    out.mkdir(exist_ok=False)
    for name, table in (
        ("outcomes", rows),
        ("runtime", hosts),
        ("summary", summary),
        ("timing", stages),
        ("shifts", shifts(rows)),
    ):
        if table:
            sheet(out / (name + ".csv"), table)


if __name__ == "__main__":
    main()
