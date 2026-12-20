"""Publish only the test caller's recordings. Recompute each gap from the stereo samples."""

import argparse
import csv
import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import soundfile as sf

from bench.device import read_inputs, score
from control.rooms import ROOT

CALLERS = ROOT / "bench/callers"
DEST = ROOT / "results/on-device"
ROUTES = {
    "independent": "public",
    "replay-balanced": "public",
    "replay-context": "public",
    "requests-balanced": "requests",
    "requests-direct": "requests",
    "transfer-base": "transfer",
    "transfer-prompt": "transfer",
    "transfer-adapter": "transfer",
    "transfer-adaptive": "transfer",
    "transfer-balanced": "transfer",
    "transfer-large": "transfer",
    "transfer-context": "transfer",
    "conversation": "conversation",
    "browser-adaptive": "conversation",
    "browser-balanced": "conversation",
    "browser-large": "conversation",
    "browser-context": "conversation",
    "parcel-base": "parcel",
    "parcel-context": "parcel",
    "phone-balanced": "conversation",
    "phone-shorter": "conversation",
    "phone-adaptive": "conversation",
    "phone-context": "conversation",
    "phone-low": "conversation",
    "phone-medium": "conversation",
    "phone-high": "conversation",
    "pause-low": "pause",
    "pause-medium": "pause",
    "pause-adaptive": "pause",
    "pause-balanced": "pause",
    "pause-749": "public",
}
WORKERS = {"livekit": "LiveKit", "pipecat": "Pipecat"}
PUBLIC_RUNS = {"independent": "", "replay-balanced": "replay-", "replay-context": "tuned-",
               "requests-balanced":"requests-", "requests-direct":"direct-"}
PUBLIC_AUDIO = ("public","requests")


def selected_turns(group, count):
    """A separate diagnostic repeats just the split public question, retaining its ID."""
    return [22] if group == "pause-749" else range(count)


def eagerness(group):
    if group.endswith(("-large", "-context")) or group in {"parcel-base", "phone-shorter"}:
        return "balanced"
    if group == "pilot-pipecat":
        return "adaptive"
    if group == "pause-749":
        return "low"
    speed = group.rpartition("-")[2]
    return speed if speed in {"adaptive", "balanced", "low", "high","direct"} else "medium"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def write_csv(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def timing(gap, aligned):
    if not aligned:
        return "uncertain"
    if gap is None:
        return "missing"
    if gap < 0:
        return "early"
    return "under" if gap < 500 else "late"


def phone_estimate(record):
    """Approximate RTP time zero on this Mac, never used for the pass count.

    Each turn after the first is scheduled exactly 100 ms after the last
    elapsed sample count. The first turn has an extra connection buffer.
    """
    rate = record["rate"]
    if rate != 8000 or len(record["turns"]) < 2:
        return None
    anchors = [
        (t["ns"] / 1e6 + 100 - offset * 1000 / rate)
        for t, offset in zip(record["turns"][1:], record["offsets"][1:], strict=True)
    ]
    return min(anchors), round(max(anchors) - min(anchors), 3)


def browser_intervals(record, samples):
    """Compare elapsed host and recorded time. The last interval includes hangup.

    The start command is issued just before the browser schedules the clip.
    Variations can include time in the driver. This field is diagnostic only.
    """
    if record["rate"] != 48000:
        return [None] * len(record["turns"])
    anchors = [(turn["ns"], turn["start"]) for turn in record["turns"]]
    closed = next((e["ns"] for e in record["events"] if e["event"]=="input_stats"), None)
    following = anchors[1:] + [(closed, samples)]
    return [
        None if end is None or final is None else
        round((end - ns) / 1e6 - 1000 * (final - first) / record["rate"], 3)
        for (ns, first), (end, final) in zip(anchors, following, strict=True)
    ]


def public_record(record, group, start, samples=None):
    # Keep timestamps and only the final text. Speculative text may never have played.
    turns = record["turns"]
    phone = phone_estimate(record)
    intervals = browser_intervals(record, samples)
    for i, turn in enumerate(turns):
        end = turns[i + 1]["ns"] if i + 1 < len(turns) else float("inf")
        events = [e for e in record["events"] if turn["ns"] <= e["ns"] < end]
        final = [e["text"] for e in events if e["event"] == "final" and e.get("text")]
        responses = [e["text"] for e in events if e["event"] == "answer" and not e.get("interrupted")]

        # Only compare clocks inside the agent. A revision may generate multiple
        # candidates, so never guess which request a given token belongs to.
        def times(kind, events=events):
            return [e["ns"] for e in events if e["event"] == kind]

        requests = times("llm_request")
        tokens = times("first_token" if record["worker"] == "livekit" else "model_token_before_gate")
        first_text = None
        if len(requests) == len(tokens) == 1 and tokens[0] >= requests[0]:
            first_text = round((tokens[0] - requests[0]) / 1e6, 3)
        finals = times("final")
        drafts = times("proposal")
        lead = relative = None
        if len(finals) == 1:
            if drafts and drafts[-1] <= finals[0]:
                lead = round((finals[0] - drafts[-1]) / 1e6, 3)
            if phone:
                relative = round(finals[0] / 1e6 - phone[0] - turn["end"] / 8, 3)
        yield dict(
            group=group,
            worker=record["worker"],
            turn=start + i + 1,
            question=turn["text"],
            recognized=" | ".join(final),
            segments=len(final),
            response=" | ".join(responses),
            planned_barge_in=turn.get("interrupt", False),
            requests=len(requests),
            single_request_ttft_ms=first_text,
            draft_before_final_ms=lead,
            sip_final_estimate_ms=relative,
            sip_anchor_spread_ms=phone[1] if phone else None,
            browser_interval_excess_ms=intervals[i],
            proposals=len(times("proposal")),
            cancelled=len(times("cancelled")),
            recognition_retries=len(times("recognition_retry")),
            syntax_checks=len(times("syntax_check")),
            detected_requests=sum(e.get("direct",False) for e in events if e["event"]=="syntax_check"),
            gap_ms=turn["ms"],
            timing=timing(turn["ms"], turn["aligned"]),
            start=turn["start"],
            end=turn["end"],
            first=turn["first"],
            aligned=turn["aligned"],
        )


def publish(src, group, worker, dest=DEST):
    """Whitelist benchmark audio and confirm the caller matches the reference before copying."""
    fixture = "transfer" if group == "pilot-pipecat" else ROUTES[group]
    manifest = CALLERS / fixture / "input.json"
    rate = 8000 if group.startswith("phone-") else 48000
    setting = eagerness(group)
    scenario, clips = read_inputs(manifest, rate)
    batch = 1 if fixture in PUBLIC_AUDIO else len(clips)
    for start in selected_turns(group, len(clips))[::batch]:
        name = f"{worker}-{start + 1:02d}" if fixture in PUBLIC_AUDIO else worker
        base = src / group / name
        record = json.loads(base.with_suffix(".json").read_text())
        pcm, sr = sf.read(base.with_suffix(".flac"), dtype="int16")
        if not (
            record["worker"] == worker
            and sr == rate == record["rate"]
            and record["eagerness"] == setting
            and record["notes"] == scenario.get("notes", "")
        ):
            raise ValueError(f"Configuration mismatch at {base}")
        variant = record.get("variant", {"adapter": None, "concise": False})
        guided = group not in {"independent", "transfer-base", "transfer-adapter", "pause-749"}
        expected_adapter = (
            sha(ROOT / "bench/adapter/selected.gguf") if group == "transfer-adapter" else None
        )
        if group.endswith("-context") or fixture=="requests" or (group == "replay-balanced" and variant["adapter"]):
            expected_adapter = sha(ROOT / "bench/adapter/conversations.gguf")
        if variant != {"concise": guided, "adapter": expected_adapter}:
            raise ValueError(f"Model variant mismatch at {base}")
        if record.get("large", False) != group.endswith("-large"):
            raise ValueError(f"Model size mismatch at {base}")
        expected = scenario["turns"][start : start + batch]
        for turn, ref in zip(record["turns"], expected, strict=True):
            if not ref.items() <= turn.items():
                raise ValueError(f"Unexpected caller at {base}")
        network = record["network"]
        if network.get("short_buffer", False) != (group == "phone-shorter"):
            raise ValueError(f"Unexpected telephone buffer configuration at {base}")
        score(
            pcm, rate, expected, clips[start : start + batch], record["offsets"], network.get("gaps", [])
        )
        for turn, ref in zip(record["turns"], expected, strict=True):
            if not ref.items() <= turn.items():
                raise ValueError(f"Score mismatch at {base}")
        relative = Path(name + ".flac") if group == "conversation" else Path(group, name + ".flac")
        target = dest / relative
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(base.with_suffix(".flac"), target)
        yield dict(
            recording=relative.as_posix(),
            sha256=sha(target),
            rate=rate,
            samples=len(pcm),
            source=fixture,
            source_sha256=sha(manifest),
            eagerness=setting,
            network=network,
            variant=variant,
            model="Qwen3.5 4B" if record.get("large") else "Qwen3.5 2B",
            offsets=record["offsets"],
            turns=list(public_record(record, group, start, len(pcm))),
        )


def summarize(rows):
    attempts = len(rows)
    measured = [t["gap_ms"] for t in rows if t["aligned"] and t["gap_ms"] is not None]

    def quantile(p):
        return round(float(np.percentile(measured, p)), 3) if measured else None

    return dict(
        attempts=attempts,
        timed=len(measured),
        median_ms=quantile(50),
        p95_ms=quantile(95),
        under_500=sum(t["timing"] == "under" for t in rows),
        under_with_30ms_margin=sum(30 <= x < 470 for x in measured),
        early=sum(x < 0 for x in measured),
        late=sum(x >= 500 for x in measured),
        missing=sum(t["timing"] == "missing" for t in rows),
        uncertain=sum(t["timing"] == "uncertain" for t in rows),
        split=sum(t["segments"] > 1 for t in rows),
    )


def stages(rows):
    """Keep differing denominators visible when stages overlap or requests are cancelled."""
    result=dict(attempts=len(rows),requests=sum(t["requests"] for t in rows),
                recognition_retries=sum(t["recognition_retries"] for t in rows))
    for key in ("single_request_ttft_ms","draft_before_final_ms","sip_final_estimate_ms"):
        values=[t[key] for t in rows if t[key] is not None]
        result[key+"_n"]=len(values)
        result[key+"_median"]=round(float(np.median(values)),3) if values else None
    return result


def paired_counts(turns,first,second):
    """Compare the same recordings on the same framework, including all missing answers."""
    def rows(group):
        return {(t["worker"],t["turn"]):t for t in turns if t["group"]==group}
    before,after=rows(first),rows(second)
    if not before or before.keys()!=after.keys() or any(t["question"]!=after[k]["question"] for k,t in before.items()):
        raise ValueError("Cannot pair different caller sets")
    for metric in ["started","useful_under_500"]:
        def passed(t,field=metric):
            return t["timing"]=="under" if field=="started" else bool(t[field])
        pairs=[(passed(t),passed(after[k])) for k,t in before.items()]
        yield dict(before=first,after=second,metric=metric,attempts=len(pairs),
                   both=pairs.count((True,True)),gained=pairs.count((False,True)),
                   lost=pairs.count((True,False)),neither=pairs.count((False,False)))


def review_scores(calls, path):
    """Join ratings to the exact audio that was reviewed. Fail on stale or missing rows."""
    with path.open() as f:
        review = list(csv.DictReader(f))
    grades = {(r["sha256"], int(r["turn"])): r for r in review}
    if len(grades) != len(review):
        raise ValueError("Duplicate grade")
    for c in calls:
        if c["source"] in PUBLIC_AUDIO:
            continue
        for turn in c["turns"]:
            r = grades.pop((c["sha256"], turn["turn"]))
            if (
                r["recording"] != c["recording"]
                or not r["reason"]
                or r["rating"] not in {"useful", "failed", "interrupted"}
            ):
                raise ValueError(f"Check rating for {c['recording']}")
            turn["rating"] = r["rating"]
            turn["reason"] = r["reason"]
            turn["useful_under_500"] = (
                r["rating"] == "useful" and turn["timing"] == "under" and turn["segments"] == 1
            )
    if grades:
        raise ValueError("Unmatched reviews")


def replays(calls):
    for call in calls:
        rows, rate = call["turns"], call["rate"]
        if call["source"] in PUBLIC_AUDIO:
            continue
        seconds = call["samples"] / rate
        starts = [round(max(0, t["start"] / rate - 0.12), 3) for t in rows] + [seconds]
        yield dict(
            id="on-device/" + call["recording"].removesuffix(".flac"),
            worker=rows[0]["worker"],
            seconds=round(seconds, 2),
            sha256=call["sha256"],
            turns=[
                dict(
                    question=t["question"],
                    answer=(
                        "Interrupted by caller"
                        if t["planned_barge_in"] and not t["response"]
                        else t["response"] or "No complete answer recorded"
                    ),
                    gap=t["gap_ms"] if t["aligned"] else None,
                    start=starts[i],
                    end=starts[i + 1],
                    rating=t["rating"],
                    reason=t["reason"],
                    heard=t["recognized"],
                    segments=t["segments"],
                )
                for i, t in enumerate(rows)
            ],
        )


def comparison(calls):
    for c in calls:
        if c["source"] in PUBLIC_AUDIO:
            continue
        rows = c["turns"]
        completed = [
            len(t["response"].split()) for t in rows if t["response"] and not t["planned_barge_in"]
        ]
        useful = [
            t
            for t in rows
            if t["rating"] == "useful" and t["segments"] == 1 and t["timing"] in {"under", "late"}
        ]
        yield dict(
            group=rows[0]["group"],
            worker=rows[0]["worker"],
            seconds=round(c["samples"] / c["rate"], 2),
            mean_words=round(float(np.mean(completed)), 1) if completed else None,
            assessed=len(rows),
            interrupted=sum(t["rating"] == "interrupted" for t in rows),
            useful_and_aligned=len(useful),
            useful_under_500=sum(t["useful_under_500"] for t in rows),
            requests=sum(t["requests"] for t in rows),
            **{
                k: v
                for k, v in summarize(rows).items()
                if k in ("median_ms", "p95_ms", "under_500", "early", "uncertain", "split")
            },
        )


def guest_calls(src, dest=DEST):
    """These callers hear and react to audio. Each recording has its own turn boundaries."""
    from bench.dialogue import RATE, check, wire
    from bench.local_dialogue import GOAL, NOTES, returned_pcm

    target = dest / "guests"
    target.mkdir(exist_ok=True, parents=True)
    for worker in WORKERS:
        root = src / "guests" / worker
        data = json.loads(root.with_suffix(".json").read_text())
        audio = root.with_suffix(".flac")
        pcm, sr = sf.read(audio, dtype="int16")
        if (
            data["worker"] != worker
            or not data["synthetic"]
            or data["goal"] != GOAL
            or data["notes"] != NOTES
            or len(pcm) != data["samples"]
            or sr != RATE
            or sha(audio) != data["recording_sha256"]
        ):
            raise ValueError(f"Unexpected caller in {audio}")
        check(pcm, data)
        for i, turn in enumerate(data["turns"]):
            usage = turn["caller_usage"]
            if i == 0:
                if usage["heard"] or usage["received_pcm_sha256"] is not None:
                    raise ValueError("Unexpected caller history")
                continue
            left, right = data["turns"][i - 1]["sent_frames"]
            heard = returned_pcm(wire(pcm[left:right, 1]))
            if not usage["heard"] or hashlib.sha256(heard).hexdigest() != usage["received_pcm_sha256"]:
                raise ValueError("Mismatch in visitor audio input")
        shutil.copyfile(audio, target / audio.name)
        save(target / (worker + ".json"), data)
        times = [round(t["start_frame"] / sr - 0.1, 3) for t in data["turns"]] + [len(pcm) / sr]
        yield dict(
            id="on-device/guests/" + worker,
            worker=worker,
            seconds=round(times[-1], 2),
            sha256=data["recording_sha256"],
            turns=[
                dict(
                    question=t["question"],
                    answer=data["answers"][i],
                    gap=t["first_audio_ms"],
                    heard=data["recognized"][i]
                    if len(data["recognized"]) == len(data["turns"])
                    else None,
                    start=times[i],
                    end=times[i + 1],
                )
                for i, t in enumerate(data["turns"])
            ],
        )


def decision(calls):
    """Only use the two development conversations to choose the live adapter."""
    scores = {}
    for variant in ("balanced", "context"):
        rows = [
            t
            for c in calls
            for t in c["turns"]
            if t["group"] in {"browser-" + variant, "transfer-" + variant}
        ]
        if len(rows) != 36:
            raise ValueError("Incomplete development comparison")
        scores[variant] = dict(
            attempts=len(rows),
            useful_under_500=sum(t["useful_under_500"] for t in rows),
            early=sum(t["timing"] == "early" for t in rows),
        )
    original, trained = scores["balanced"], scores["context"]
    use = (
        trained["useful_under_500"] > original["useful_under_500"]
        and trained["early"] <= original["early"]
    )
    return dict(scores=scores, selected="context" if use else "balanced")


def review_public(calls, group, path):
    with path.open() as f:
        rows = list(csv.DictReader(f))
    reviews = {r["recording"]: r for r in rows}
    if len(reviews) != len(rows):
        raise ValueError(f"Duplicate review in {path}")
    for c in calls:
        if c["turns"][0]["group"] != group:
            continue
        (t,) = c["turns"]
        r = reviews.pop(c["recording"])
        if (
            not r["reason"]
            or r["rating"] not in {"useful", "partial", "incorrect", "unverified"}
            or r["sha256"] != c["sha256"]
        ):
            raise ValueError(f"Check review for {c['recording']}")
        t.update(
            rating=r["rating"],
            reason=r["reason"],
            useful_under_500=r["rating"] == "useful" and t["timing"] == "under" and t["segments"] == 1,
        )
    if reviews:
        raise ValueError(f"Unmatched reviews in {path}")


def public_trials(calls, group):
    """Build local timing views without changing the original study or its answer rules."""
    prefix, name, intro = {
        "independent": ("", "First run", "The first run used fixed medium pauses and the original model."),
        "replay-balanced": ("R", "Balanced replay", "The replay used the selected live settings."),
        "replay-context": ("A", "Fine-tuned replay", "The experimental model used balanced pauses and conversation training."),
        "requests-balanced": ("B", "Balanced pauses", "The conversation model waited longer after speech that sounded like a statement."),
        "requests-direct": ("D", "Direct requests", "The conversation model could also use a short pause after an instruction."),
    }[group]
    trials, summaries = [], []
    for worker, label in WORKERS.items():
        all_rows, accepted = [], []
        for c in calls:
            if c["turns"][0]["group"] != group or c["turns"][0]["worker"] != worker:
                continue
            t = c["turns"][0]
            all_rows.append(t)
            rating, reason = t["rating"], t["reason"]
            if rating == "useful" and t["timing"] in ("under", "late") and t["segments"] == 1:
                accepted.append(t)
            pcm, sr = sf.read(DEST / c["recording"])
            blocks = 350
            peaks = np.max(np.abs(pcm[: len(pcm) // blocks * blocks].reshape(blocks, -1, 2)), axis=1)
            peaks = np.sqrt(peaks / np.maximum(np.max(peaks, axis=0), 0.02)).round(3).T.tolist()
            trials.append(
                dict(
                    id=f"{prefix}{label[0]}{t['turn']:02d}",
                    source="on-device/" + c["recording"],
                    worker=worker,
                    setting=t["timing"],
                    question=t["question"],
                    answer=t["response"],
                    status=f"{rating} · {reason}",
                    gap=t["gap_ms"] if t["aligned"] else None,
                    seconds=len(pcm) / sr,
                    peaks=peaks,
                    history="",
                    heard=t["recognized"],
                    end=t["end"] / len(pcm),
                    first=t["first"] / len(pcm) if t["first"] is not None else None,
                )
            )
        total, good = summarize(all_rows), summarize(accepted)
        summaries.append(
            dict(
                worker=worker,
                label=label,
                attempts=total["attempts"],
                valid=good["timed"],
                passed=good["under_500"],
                early=total["early"],
                inconclusive=0,
                stable_passed=0,
                speech_p50=total["median_ms"],
                speech_p95=total["p95_ms"],
                margin=total["under_with_30ms_margin"],
                uncertain=total["uncertain"],
                missing=total["missing"],
                valid_p50=good["median_ms"],
                valid_p95=good["p95_ms"],
                model_p50=None,
                tts_p50=None,
                started=total["under_500"],
            )
        )
    trials.sort(key=lambda t: (t["id"][-2:], t["worker"]))
    return dict(
        title=("Fresh requests · " if ROUTES[group]=="requests" else "Public questions · ") + name,
        phase="device",
        description=(
            intro + (" Twelve questions and twelve instructions from a separate selection of public speech. "
                     if ROUTES[group]=="requests" else " The same 31 public English recordings were used in each run. ")
        )
        + "Each recording started a fresh WebRTC call. "
        "No notes, answer library or advance transcript. The gap measures speech onset. "
        "Each response was also reviewed for usefulness. Match the last two digits to compare.",
        rows=summaries,
        trials=trials,
    )


def main():
    from bench.codec_probe import publish_echo

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path, nargs="?", default=ROOT / "runs/device")
    args = parser.parse_args()
    publish_echo(args.src, DEST)
    for file in ("acoustic-extended.json", "acoustic-retry.json"):
        shutil.copyfile(args.src / file, DEST / file)
    calls = [c for group in ROUTES for w in WORKERS for c in publish(args.src, group, w)]
    # The original pilot ended before the second recording could be saved.
    # Preserve the duplicate-response failure outside the paired comparison.
    (pilot,) = publish(args.src, "pilot-pipecat", "pipecat")
    save(DEST / "pilot-pipecat/record.json", pilot)
    review_scores(calls, DEST / "assessments.csv")
    winner = decision(calls)
    expected = (
        sha(ROOT / "bench/adapter/conversations.gguf") if winner["selected"] == "context" else None
    )
    if any(
        c["variant"]["adapter"] != expected for c in calls if c["turns"][0]["group"] == "replay-balanced"
    ):
        raise ValueError("Replay must use the selected development model")
    save(DEST / "selection.json", winner)
    for group, prefix in PUBLIC_RUNS.items():
        review_public(calls, group, DEST / (prefix + "review.csv"))
        save(DEST / (prefix + "dashboard.json"), public_trials(calls, group))
    write_csv(DEST / "comparison.csv", list(comparison(calls)))
    save(DEST / "measurements.json", calls)
    save(DEST / "calls.json", [*replays(calls), *guest_calls(args.src)])
    turns = [
        dict(
            recording=c["recording"],
            **t,
            **({} if "rating" in t else dict(rating="", reason="", useful_under_500="")),
        )
        for c in calls
        for t in c["turns"]
    ]
    write_csv(DEST / "turns.csv", turns)
    write_csv(DEST / "paired.csv", [
        row for a,b in [("independent","replay-balanced"),("replay-balanced","replay-context"),
                        ("phone-balanced","phone-shorter"),("parcel-base","parcel-context"),
                        ("browser-balanced","browser-context"),("transfer-balanced","transfer-context"),
                        ("requests-balanced","requests-direct")]
        for row in paired_counts(turns,a,b)
    ])
    rows = []
    diagnostics = []
    for group in ROUTES:
        for w in WORKERS:
            sample=[t for t in turns if t["worker"] == w and t["group"] == group]
            r = summarize(sample)
            diagnostics.append(dict(group=group, worker=w, **stages(sample)))
            rows.append(dict(group=group, worker=w, **r))
            print(group, w, r)
    write_csv(DEST / "summary.csv", rows)
    write_csv(DEST / "stages.csv", diagnostics)


if __name__ == "__main__":
    main()
