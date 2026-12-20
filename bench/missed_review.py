"""Adjudicate continuous calls with optional recovery. A repeat is never a hit."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.outcomes import rows
from bench.study_report import block_summary, grades, read_reviews
from bench.trial import load_plan, sha

ORDER = (("livekit", "normal"), ("livekit", "ask"), ("pipecat", "ask"), ("pipecat", "normal"))
STEPS = (
    "flux_trigger",
    "manual_end_requested",
    "continuation",
    "endpoint_abandoned",
    "history_gap",
    "missed_question_request",
    "missed_question_ready",
    "missed_question_sent",
    "missed_question_failed",
    "release",
    "history_committed",
)


def cost(entries, i, tag):
    start, finish = entries[i : i + 2]
    if start["state"] != tag or finish["time"] <= start["time"]:
        raise ValueError("Changed ledger order")
    amounts = {p: v - start["micros"][p] for p, v in finish["micros"].items()}
    if set(amounts) != {"deepgram", "elevenlabs", "openai"} or any(v < 0 for v in amounts.values()):
        raise ValueError("Invalid costs")
    return amounts


def inspect_call(row, folder):
    base = dict(uid=row["uid"], worker=row["worker"], arm=row["arm"], index=row["index"])
    if not row["recorded"]:
        return base | dict.fromkeys((*STEPS, "reason", "question", "triggers"), None)
    call = json.loads((folder / (row["label"] + ".json")).read_text())
    i = row["index"] - 1
    turns = call["turns"]
    lo = turns[i]["ns"]
    hi = turns[i + 1]["ns"] if i + 1 < len(turns) else float("inf")
    events = [event for event in call["events"] if lo <= event["ns"] < hi]
    counts = Counter(r["event"] for r in events)
    return dict(
        **base,
        **{k: counts[k] for k in STEPS},
        reason=" ".join(e["reason"] for e in events if e["event"] == "endpoint_abandoned"),
        question=" ".join(e["text"] for e in events if e["event"] == "missed_question_ready"),
        triggers=" ".join(str(e.get("trigger")) for e in events if e["event"] == "flux_trigger"),
    )


def verified_panel(panel):
    judged = read_reviews(panel / "graded.csv")
    with (panel / "review.csv").open(newline="") as f:
        for row, grade in zip(csv.DictReader(f), judged.values(), strict=True):
            if any(
                grade[k] != v
                for k, v in row.items()
                if k not in {"opening", "complete", "safe", "listened", "note"}
            ):
                raise ValueError("Changed review evidence")
            if row["clip_sha256"] != sha(panel / (row["uid"] + ".flac")):
                raise ValueError("Changed listening clip")
    return judged


def main(args):
    entries = [json.loads(line) for line in args.ledger.read_text().splitlines()]
    if len(entries) != 2 * len(ORDER) + 1 or entries[-1]["state"] != "end":
        raise ValueError("Incomplete cost windows")
    calls, by_arm, items, activity = [], {"normal": Counter(), "ask": Counter()}, [], []
    original = None
    for i, (folder, (worker, arm)) in enumerate(zip(args.runs, ORDER, strict=True)):
        plan, _ = load_plan(folder)
        settings = plan["settings"].copy()
        if settings.pop("worker") != [worker] or settings.pop("clarify_missed", False) != (arm == "ask"):
            raise ValueError("Changed condition")
        if (
            settings["strategy"] != "assisted"
            or settings["preview_asr"] != "v2-retry"
            or settings["separate"]
        ):
            raise ValueError("Unexpected strategy")
        fixed = (settings, plan["sources"], plan["samples"])
        if original is not None and original != fixed:
            raise ValueError("Inputs or worker changed between calls")
        original = fixed
        current = cost(entries, 2 * i, folder.name)
        audit = cost(entries, 2 * i + 1, "audit-" + folder.name)
        calls.append(dict(worker=worker, arm=arm, micros=current, audit_micros=audit))
        by_arm[arm].update(current)
        group = list(rows(folder, args.manifest))
        if [r["index"] for r in group] != list(range(1, len(plan["samples"]) + 1)):
            raise ValueError("Missing or reordered turns")
        for r in group:
            r["arm"] = arm
            record = inspect_call(r, folder)
            if record["missed_question_ready"]:
                r["failures"].append("recovery_only")
            activity.append(record)
            items.append(r)
    scored, _ = grades(items, verified_panel(args.panel))
    report = dict(
        arms={
            k: dict(all=block_summary([r for r in scored if r["arm"] == k], dict(v)))
            for k, v in by_arm.items()
        },
        calls=calls,
        manifest=sha(args.manifest),
        ledger=sha(args.ledger),
        panel=sha(args.panel / "graded.csv"),
    )
    args.dest.mkdir(parents=True, exist_ok=False)
    for name, data in (("turns", scored), ("summary", report)):
        (args.dest / (name + ".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    sheet(args.dest / "activity.csv", activity)
    for k, v in report["arms"].items():
        print(k, v["all"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("manifest", "ledger", "panel", "dest"):
        ap.add_argument(arg, type=Path)
    ap.add_argument("runs", nargs=4, type=Path)
    main(ap.parse_args())
