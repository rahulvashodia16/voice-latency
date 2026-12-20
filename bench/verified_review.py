"""Blinded returns after a clipped correction. Preserve every scheduled offer.

Grade the same recordings as the standard paired report. A deliberately lost
request or a recovery prompt can only turn an ordinary pass into a miss.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

from bench.development import sheet
from bench.missed_review import verified_panel
from bench.outcomes import receipt_windows
from bench.study_guard import verify_runtime
from bench.study_report import grades, match, study
from bench.trial import sha

COUNTS = (
    "speech_start",
    "manual_end_requested",
    "flux_trigger",
    "endpoint_abandoned",
    "history_gap",
    "missed_question_request",
    "missed_question_ready",
    "missed_question_sent",
    "missed_question_failed",
    "source_check_started",
    "source_checked",
    "source_check_rejected",
    "verified_audio_withheld",
    "draft_error",
    "release",
    "history_committed",
    "prepared_pcm",
    "synthesis_input",
)


def events_for(call, index):
    turns = call["turns"]
    start = turns[index - 1]["ns"]
    stop = turns[index]["ns"] if index < len(turns) else float("inf")
    return [e for e in call["events"] if start <= e["ns"] < stop]


def inspect(row, events, cut):
    counts = Counter(e["event"] for e in events)
    fields = {k: row[k] for k in ("uid", "worker", "arm", "index", "recorded")}
    fields.update(cut=cut, **{k: counts[k] for k in COUNTS})
    if cut:
        row["failures"].append("clipped_request")
    if counts["missed_question_ready"] or counts["missed_question_sent"]:
        row["failures"].append("recovery_only")
    starts = [e["ns"] for e in events if e["event"] == "source_check_started"]
    ends = [e["ns"] for e in events if e["event"] == "source_checked"]
    sends = [e["ns"] for e in events if e["event"] == "synthesis_input"]
    fields["checked_to_voice_ms"] = (
        round((sends[0] - ends[0]) / 1e6, 2) if len(ends) == 1 and sends else None
    )
    fields["private_plan_ms"] = (
        round((ends[0] - starts[0]) / 1e6, 2) if len(ends) == len(starts) == 1 else None
    )
    return fields


def verify_panel(source, manifest, reviews):
    raw = json.loads(source.read_text())
    ref = json.loads(manifest.with_name("review-only.json").read_text())["clips"]
    actual = json.loads(manifest.read_text())
    if actual["notes"] != raw["notes"]:
        raise ValueError("Call notes changed")
    for case, item, truth in zip(raw["turns"], actual["turns"], ref, strict=True):
        if (
            item["text"]
            != " ".join([case["text"], *([case["correction"]] if "correction" in case else [])])
            or item["file"] != truth["file"]
            or truth["sha256"] != sha(manifest.parent / item["file"])
            or truth["reference"] != case["reference"]
        ):
            raise ValueError("Offer or grading criterion changed")
    if len(raw["turns"]) != 10 or sum("lost" in r for r in raw["turns"]) != 1:
        raise ValueError("Unexpected number of offers or losses")
    for grade in reviews.values():
        if grade["context"] != actual["notes"]:
            raise ValueError("Review context changed")
    return raw["turns"]


def evaluate(folder, manifest, source, panel, dest):
    reviews = verified_panel(panel)
    cases = verify_panel(source, manifest, reviews)
    report, rows = study(folder, manifest, panel / "graded.csv")
    schedule = folder / "schedule.json"
    data = json.loads(schedule.read_text())
    events = [json.loads(s) for s in (folder / "blocks.jsonl").read_text().splitlines()]
    costs = receipt_windows(data["order"], events, sha(schedule))
    arms, workers = {"ask", "verified"}, {"livekit", "pipecat"}
    expected = Counter((a, w, i) for a in arms for w in workers for i in range(1, len(cases) + 1))
    if Counter((r["arm"], r["worker"], r["index"]) for r in rows) != expected:
        raise ValueError("Unbalanced offers")
    base = data["plans"]["ask"]["settings"]
    treatment = data["plans"]["verified"]["settings"].copy()
    if (
        not base["clarify_missed"]
        or base.get("verify_missed")
        or not treatment.pop("verify_missed")
        or treatment != base
        or base["strategy"] != "assisted"
        or base["preview_asr"] != "v2-retry"
        or base["separate"]
        or base["sip"]
        or not base["isolated_input"]
        or base["answer_profile"] != "luna-default"
    ):
        raise ValueError("Changed treatment")
    logs, observations = {}, []
    original = {r["uid"]: (r["success"], r["correct"]) for r in rows}
    for r in rows:
        arm, label = r["arm"], r["label"]
        if r["recorded"] and (arm, label) not in logs:
            path = folder / (folder.name + "-" + arm) / (label + ".json")
            call = json.loads(path.read_text())
            verify_runtime(call, data["plans"][arm]["settings"])
            logs[arm, label] = call
        index = r["index"]
        if r["audited"] and json.loads(reviews[r["uid"]]["reference"]) != cases[index - 1]["reference"]:
            raise ValueError("Review reference changed")
        subset = events_for(logs[arm, label], index) if r["recorded"] else []
        observations.append(inspect(r, subset, "lost" in cases[index - 1]))
    scored, _ = grades(rows, reviews)
    for r in scored:
        old = original[r["uid"]]
        if (r["success"] and not old[0]) or (r["correct"] and not old[1]):
            raise ValueError("No additional pass may be awarded")
    report.update(match({a: [r for r in scored if r["arm"] == a] for a in sorted(arms)}, costs))
    report.update(
        caller_script=sha(source),
        review_key=sha(manifest.with_name("review-only.json")),
        analysis_sha256=sha(Path(__file__)),
    )
    dest.mkdir(exist_ok=False, parents=True)
    for name, obj in (("summary", report), ("turns", scored)):
        (dest / (name + ".json")).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    sheet(dest / "recovery.csv", observations)
    for a in sorted(arms):
        counts = [x for x in observations if x["arm"] == a]
        print(
            a,
            {
                k: sum(x[k] for x in counts)
                for k in COUNTS
                if k.startswith(("source_", "history_", "missed_"))
            },
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("folder", "manifest", "source", "panel", "dest"):
        cli.add_argument(key, type=Path)
    evaluate(**vars(cli.parse_args()))
