"""Reproduce processing-tier scores locally without making paid requests."""

import csv
import hashlib
import json
from collections import defaultdict

import numpy as np

from bench.cloud_score import totals, verify
from bench.tier_screen import schedule
from control.rooms import ROOT
from workers.cloud import key
from workers.tiers import PROFILES

FOLDER = ROOT / "results/tiers"


def records(name):
    with (FOLDER / name).open(newline="") as f:
        return list(csv.DictReader(f))


def graded(*, clean=False):
    ratings = records("clean-ratings.csv" if clean else "ratings.csv")
    verdicts = {(r["question"], r["answer"]): r["correct"] for r in ratings}
    if len(verdicts) != len(ratings) or not set(verdicts.values()) <= {"yes", "no"}:
        raise ValueError("Duplicate or invalid rating")
    source = FOLDER / ("clean.jsonl" if clean else "text.jsonl")
    rows = [json.loads(s) for s in source.read_text().splitlines()]
    if {(r["question"], r["answer"]) for r in rows} != set(verdicts):
        raise ValueError("Ratings do not cover exactly the observed responses")
    for row, (profile, question, reference, messages) in zip(rows, schedule(clean=clean), strict=True):
        if (
            row["profile"] != profile
            or row["question"] != question
            or row["reference"] != reference
            or row["heard"] != messages[-1]["content"]
            or row["prompt_sha256"] != hashlib.sha256(json.dumps(messages).encode()).hexdigest()
        ):
            raise ValueError("Changed input or order")
        ok = verdicts[question, row["answer"]] == "yes"
        if ok and (row.get("status") != "response.completed" or not row["answer"].strip()):
            raise ValueError("Missing or incomplete answer rated correct")
        yield row, ok


def recognition_check():
    initial = {(r["profile"], r["question"]): ok for r, ok in graded()}
    paired = [(initial[r["profile"], r["question"]], ok) for r, ok in graded(clean=True)]
    return dict(
        pairs=len(paired), recognized=sum(a for a, _ in paired), corrected=sum(b for _, b in paired)
    )


def text_scores():
    by_profile = defaultdict(list)
    for row, ok in graded():
        by_profile[row["profile"]].append((row, ok))

    for profile, trials in by_profile.items():
        base = by_profile[profile.split("-")[0] + "-default"]
        paired = [
            r["phrase_ms"] - b["phrase_ms"]
            for (r, _), (b, _) in zip(trials, base, strict=True)
            if "phrase_ms" in r and "phrase_ms" in b
        ]
        stats = totals([(r.get("phrase_ms"), ok) for r, ok in trials])
        # Resample paired questions, so each profile gets the same mix of easy and difficult turns.
        samples = np.random.default_rng(6219).choice(paired, size=(10_000, len(paired)))
        low, high = np.percentile(np.median(samples, axis=1), [2.5, 97.5])
        yield dict(
            profile=profile,
            n=len(trials),
            confirmed=sum((r.get("model"), r.get("tier")) == PROFILES[profile] for r, _ in trials),
            token_p50=totals([(r.get("token_ms"), ok) for r, ok in trials])["p50"],
            phrase_p50=stats["p50"],
            phrase_p95=stats["p95"],
            correct=sum(ok for _, ok in trials),
            phrase_fast_correct=stats["fast_and_correct"],
            paired_delta=round(float(np.median(paired)), 1),
            ci_low=round(float(low), 1),
            ci_high=round(float(high), 1),
            faster_than_standard=sum(x < 0 for x in paired),
        )


def confirmed_replies(events, profile):
    """Count only spoken answers with an unambiguous receipt from the matching draft writer."""
    turns = defaultdict(list)
    for e in events:
        turns[e.get("turn_id")].append(e)
    count = 0
    for turn in turns.values():
        finals = [key(e["text"]) for e in turn if e["event"] == "final"]
        answers = [e["text"].strip() for e in turn if e["event"] == "answer"]
        if len(finals) != 1 or len(answers) != 1:
            continue
        winners = [
            e
            for e in turn
            if e["event"] == "draft_result"
            and key(e["prompt"]) == finals[0]
            and e["text"].strip() == answers[0]
        ]
        if len(winners) != 1:
            continue
        w = winners[0]
        receipts = [
            (e["model"], e["tier"])
            for e in turn
            if e["event"] == "usage"
            and not e["intent"]
            and e["status"] == "response.completed"
            and e["prompt"] == w["prompt"]
            and e["backup"] == w["backup"]
            and e["ns"] <= w["ns"]
        ]
        count += receipts == [PROFILES[profile]]
    return count


def voice_scores():
    plan = json.loads((FOLDER / "runs.json").read_text())
    scores = verify(FOLDER, profiles=plan)
    groups = defaultdict(list)
    for r in records("turns.csv"):
        groups[r["run"]].append((float(r["gap_ms"]) if r["gap_ms"] else None, r["correct"] == "yes"))
    for run, profile in plan.items():
        usage = []
        drafts = spoken = 0
        for p in sorted((FOLDER / "calls" / run).glob("*.flac")):
            trial = json.loads(p.with_suffix(".json").read_text())
            spoken += confirmed_replies(trial["events"], profile)
            if trial["rate"] == 8000 and not trial["network"].get("short_buffer"):
                raise ValueError("Expected the short-buffer SIP bridge")
            v = trial["variant"]
            for file, field in (("cloud", "engine_sha256"), ("tiers", "tiers_sha256")):
                if v[field] != hashlib.sha256((ROOT / f"workers/{file}.py").read_bytes()).hexdigest():
                    raise ValueError(f"Changed {file} implementation since measurement")
            if v["strategy"] != "overlap" or not v["pcm"] or trial["eagerness"] != "high":
                raise ValueError("Unexpected preparation or eligibility settings")
            for e in trial["events"]:
                drafts += e["event"] == "draft_request"
                if e["event"] == "usage" and not e["intent"] and e["status"] == "response.completed":
                    usage.append((e["model"], e["tier"]))
        paired = groups[run]
        yield dict(
            run=run,
            route="SIP" if trial["rate"] == 8000 else "WebRTC",
            profile=profile,
            **totals(paired),
            correct=sum(ok for _, ok in paired),
            livekit_p50=scores[run, "livekit"]["p50"],
            pipecat_p50=scores[run, "pipecat"]["p50"],
            livekit_hits=scores[run, "livekit"]["fast_and_correct"],
            pipecat_hits=scores[run, "pipecat"]["fast_and_correct"],
            drafts=drafts,
            receipts=len(usage),
            confirmed=usage.count(PROFILES[profile]),
            confirmed_replies=spoken,
        )


if __name__ == "__main__":
    print(recognition_check())
    for results in (text_scores, voice_scores):
        for item in results():
            print(item)
