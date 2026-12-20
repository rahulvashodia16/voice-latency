"""Independent caller-clock review. Scoring reads retained calls and never runs a worker."""

import argparse
import csv
import hashlib
import json
import math
import statistics
from pathlib import Path

import numpy as np

from bench.cloud_review import check, heard
from bench.network import inbound_delta
from bench.scoring import speech_regions
from bench.trial import load_plan, sha


def audit(path, reply):
    file = path.with_suffix(".audit.json")
    if not file.is_file():
        return None
    info = json.loads(file.read_text())
    if info["sha256"] != hashlib.sha256(reply.tobytes()).hexdigest():
        raise ValueError("Audit refers to another recording")
    return info["words"]


def evidence(path, label, marks, index, unit, expected, attempts, errors):
    return dict(
        uid=hashlib.sha256(f"{path.name}|{label}|{index}".encode()).hexdigest()[:16],
        run=path.name,
        label=label,
        unit=unit,
        worker=label.split("-")[0],
        index=index,
        question=expected["text"],
        file=expected["file"],
        attempts=attempts,
        failures=errors,
        recorded=False,
        audited=False,
        aligned=False,
        ms=None,
        low=marks["low"],
        center=marks["central"],
        high=marks["high"],
        raw=marks["raw"],
    )


def rows(path, manifest, *, bounds=None):
    """Enumerate intended offers once. A later retry cannot erase a failed first attempt."""
    plan, history = load_plan(path)
    if sha(manifest) != plan["manifest"]:
        raise ValueError("Changed caller manifest")
    scenario = json.loads(manifest.read_text())
    for name, digest in plan["samples"].items():
        if sha(manifest.parent / name) != digest:
            raise ValueError("Changed input")
    intervals = {}
    if bounds:
        labels = json.loads(bounds.read_text())
        if labels["manifest"] != sha(manifest):
            raise ValueError("Incompatible labels")
        for item in labels["clips"]:
            if plan["samples"].get(item["file"]) != item["sha256"]:
                raise ValueError("Incompatible speech waveform")
            intervals[item["file"]] = item
    settings = plan["settings"]
    if any(e["state"] == "inputs_changed" for e in history):
        raise ValueError("Source changed during recording")
    for label, indices in plan["calls"].items():
        log = [a for a in history if a.get("label") == label]
        attempts = sum(a["state"] == "started" for a in log)
        saved = [e for e in log if e["state"] == "recorded"]
        errors = []
        if attempts > 1 or any(e["state"] == "failed" for e in log):
            errors.append("failed_attempt")
        if len(saved) > 1:
            raise ValueError("Multiple recordings for one offer")
        if not saved:
            partial = [e["files"] for e in log if e["state"] == "incomplete_files"]
            present = {
                p.suffix: sha(p)
                for p in (path / (label + ".json"), path / (label + ".flac"))
                if p.is_file()
            }
            if (partial or present) and partial != [present]:
                raise ValueError("Changed or unsealed incomplete recording")
            errors.append("unrecorded")
        elif attempts < 1:
            raise ValueError("No matching start")
        else:
            file = path / (label + ".json")
            if (
                sha(file) != saved[0]["record_sha256"]
                or sha(file.with_suffix(".flac")) != saved[0]["audio_sha256"]
            ):
                raise ValueError("Recorded files changed")
            call, reply = check(file, manifest)
            words = audit(file, reply)
            alternate = speech_regions(reply, call["rate"], floor=0.010)
            variant = call["variant"]
            if (
                len(call["turns"]) != len(indices)
                or call["worker"] != label.split("-")[0]
                or variant.get("strategy") != settings["strategy"]
                or variant.get("pcm") != settings["pcm"]
                or call["eagerness"] != settings["eagerness"]
                or bool(call["rate"] == 8000) != bool(settings["sip"])
                or variant.get("answer_profile") != settings["answer_profile"]
            ):
                raise ValueError("Call identity or settings changed")
            for name, value in variant.get("experiment", {}).items():
                if settings.get(name) != value:
                    raise ValueError("Changed experiment settings")
            if call["rate"] == 8000 and not (
                call["network"].get("auth") and call["network"].get("bye_ok")
            ):
                errors.append("incomplete_sip")
        for i, num in enumerate(indices):
            ref = scenario["turns"][num - 1]
            ms = ref["end_ms"]
            marks = intervals.get(ref["file"], dict(raw=ms, low=ms, central=ms, high=ms))
            if ms != marks["central"]:
                raise ValueError("Changed endpoint")
            sample = plan["samples"].get(ref["file"])
            unit = sample if settings["separate"] else plan["manifest"]
            item = evidence(path, label, marks, num, unit, ref, attempts, errors.copy())
            item.update(
                route="sip" if settings.get("sip") else "browser",
                waveform=sample,
                manifest=plan["manifest"],
            )
            if not saved:
                yield item
                continue
            rec = call["turns"][i]
            if rec["file"] != ref["file"]:
                raise ValueError("Call order changed")
            # Worker IDs and timing aid inspection only. The acoustic result
            # comes from the separately verified original stereo recording.
            until = call["turns"][i + 1]["ns"] if i + 1 < len(indices) else math.inf
            events = [e for e in call["events"] if rec["ns"] <= e["ns"] < until]
            finals = [e["text"] for e in events if e["event"] == "final" and e.get("text")]
            releases = [e for e in events if e["event"] == "release"]
            flags = item["failures"]
            if len(finals) != 1:
                flags.append("missing_final" if not finals else "split")
            if not releases:
                flags.append("no_new_answer")
            if any(e["event"] in ("failure", "provider_error", "error") for e in events):
                flags.append("pipeline_error")
            # A prior interrupted answer is logged just after the new voice
            # starts. Its terminal status belongs to the previous playback.
            if (
                releases
                and not ref.get("interrupt")
                and any(
                    e["event"] == "answer" and e.get("interrupted") and e["ns"] >= releases[0]["ns"]
                    for e in events
                )
            ):
                flags.append("truncated")
            incoming = call["network"].get("inbound", [])
            until_sample = call["turns"][i + 1]["start"] if i + 1 < len(indices) else len(reply)
            louder = next((a for a, _ in alternate if rec["start"] <= a < until_sample), None)
            if louder is not None and any(
                pos <= louder and pos + abs(count) > rec["start"]
                for pos, count in call["network"].get("gaps", [])
            ):
                louder = None
            item.update(
                recorded=True,
                audited=words is not None,
                aligned=rec["aligned"],
                first=rec["first"],
                louder=louder,
                end=rec["end"],
                rate=call["rate"],
                ms=rec["ms"],
                caller_start=rec["start"],
                recording=saved[0]["audio_sha256"],
                heard=heard(call, words or [], i),
                request=" | ".join(finals),
                proposed=" ".join(e["text"] for e in releases),
                interrupted=bool(ref.get("interrupt")),
                ready_at_trigger=bool(releases and releases[0].get("ready_before_trigger")),
                starts=sum(e["event"] == "draft_request" for e in events),
                submitted=sum(len(e["text"]) + 2 for e in events if e["event"] == "synthesis_input"),
                released=sum(len(e["text"]) + 2 for e in releases),
                receiver=inbound_delta(incoming[i], incoming[i + 1]) if len(incoming) > i + 1 else None,
                controller=call["network"].get("controller"),
            )
            yield item


def adjudicate(record, rating):
    """Compute with samples at the strict threshold. Unknown reviews never earn credit."""
    r = record.copy()
    for k in ("opening", "complete", "safe"):
        if rating.get(k, "") not in ("yes", "no", ""):
            raise ValueError("Invalid review label")
    reviewed = bool(r["audited"] and all(rating.get(k) for k in ("opening", "complete", "safe")))
    quality = bool(reviewed and all(rating[k] == "yes" for k in ("opening", "complete", "safe")))
    if reviewed and not quality and not rating.get("note"):
        raise ValueError("A rejected answer needs a review note")
    if rating and rating.get("recording") != r.get("recording"):
        raise ValueError("Review applies to another waveform")
    if rating and any(rating.get(k) != r.get(k) for k in ("heard", "question")):
        raise ValueError("Review text differs from the recorded evidence")
    if "heard" in r and not r["heard"].strip():
        # A blank second transcription may be a listening error. Never award
        # credit without an explicit explanation of the audio check.
        quality = bool(quality and rating.get("listened") == "yes" and rating.get("note"))
    aligned = r.get("first") is not None and r["aligned"]
    valid = bool(quality and r["recorded"] and r.get("first") is not None and not r["failures"])

    def gap_at(endpoint):
        # Convert each absolute boundary once, on the same sample grid as device.score.
        if r.get("strict"):
            center = round(r["center"] * r["rate"] / 1000)
            return r["first"] - r["end"] + center - round(endpoint * r["rate"] / 1000)
        return r["first"] - r["end"] + round((r["center"] - endpoint) * r["rate"] / 1000)

    def within(label):
        return bool(aligned and 0 <= gap_at(r[label]) and gap_at(r[label]) * 2 < r["rate"])

    r.update(
        reviewed=reviewed,
        quality=quality,
        correct=valid,
        fast=within("center"),
        success=valid and within("center"),
        robust=valid and within("low") and within("high"),
        original_success=valid and within("raw"),
        louder_success=bool(
            valid
            and aligned
            and r.get("louder") is not None
            and 0 <= 2 * (r["louder"] - r["end"]) < r["rate"]
        ),
        note=rating.get("note", ""),
        timed=bool(aligned and r["first"] >= r["end"]),
        early=bool(aligned and r["first"] < r["end"]),
    )
    if r.get("strict"):
        r["central_success"] = r["success"]
        r["success"] = r["robust"]
        r["correct"] = bool(valid and r["timed"])
        # Only relax the primary provider-end rule. Keep every other eligibility
        # and review requirement, including the full speech-end interval.
        r["sdk_only_success"] = bool(
            quality
            and r["recorded"]
            and not (set(r["failures"]) - {"split_provider_final", "missing_provider_final"})
            and within("low")
            and within("high")
        )
        r["louder_ms"] = None
        r["louder_robust"] = False
        if aligned and r.get("louder") is not None:
            shift = r["louder"] - r["first"]
            r["louder_ms"] = round(1000 * (r["louder"] - r["end"]) / r["rate"], 3)
            r["louder_robust"] = bool(
                valid and 0 <= gap_at(r["high"]) + shift and 2 * (gap_at(r["low"]) + shift) < r["rate"]
            )
    return r


def summary(scored):
    times = sorted(r["ms"] for r in scored if r["timed"])

    def count(k):
        return sum(bool(r[k]) for r in scored)

    def rank(q):
        return times[math.ceil(q * len(times)) - 1] if times else None

    return dict(
        offered=len(scored),
        timed=len(times),
        reviewed=count("reviewed"),
        p50_ms=round(statistics.median(times), 3) if times else None,
        p90_ms=rank(0.9),
        p95_ms=rank(0.95),
        fast=count("fast"),
        correct=count("correct"),
        correct_in_time=count("success"),
        robust=count("robust"),
        original_success=count("original_success"),
        louder_success=count("louder_success"),
        early=count("early"),
        unrecorded=len(scored) - count("recorded"),
    )


def paired(baseline, candidate, *, field="success", seed=8316):
    def key(row):
        return (
            row["unit"],
            row.get("index"),
            row["worker"],
            row.get("route"),
            row.get("manifest"),
            row.get("waveform"),
        )

    a, b = ({key(row): int(row[field]) for row in group} for group in (baseline, candidate))
    if not a or a.keys() != b.keys() or len(a) != len(baseline) or len(b) != len(candidate):
        raise ValueError("Expected exactly one aligned pair for every planned comparison")
    keys = sorted(a)
    changes = [b[k] - a[k] for k in keys]
    units = sorted({k[0] for k in keys})
    sums = [sum(b[k] - a[k] for k in keys if k[0] == u) for u in units]
    sizes = [sum(k[0] == u for k in keys) for u in units]
    interval = None
    if len(units) >= 2:
        draw = np.random.default_rng(seed).integers(len(units), size=(20000, len(units)))
        effect = np.array(sums)[draw].sum(axis=1) / np.array(sizes)[draw].sum(axis=1)
        interval = np.quantile(effect, [0.025, 0.975]).tolist()
    return dict(
        offered=len(keys),
        units=len(units),
        wins=changes.count(1),
        losses=changes.count(-1),
        ties=changes.count(0),
        delta=sum(changes) / len(keys),
        interval=interval,
    )


def receipt_windows(offered, events, digest):
    """Verify ordering before summing ledger changes. Unknown debits stay unknown."""
    costs = {a["arm"]: {} for a in offered}
    started = 0
    pending = None
    for e in events:
        if e["schedule"] != digest:
            raise ValueError("Changed schedule")
        entry = dict(arm=e["arm"], label=e["label"])
        if e["state"] == "start":
            if started >= len(offered) or entry != offered[started] or e["index"] != started + 1:
                raise ValueError("Unexpected offer order")
            if pending is not None:
                costs[pending["arm"]] = None
            started += 1
            pending = entry
            continue
        if e["state"] not in {"recorded", "failed"} or entry != pending or e["index"] != started:
            raise ValueError("Unmatched receipt")
        bucket = costs[e["arm"]]
        for provider, micros in e["ledger_delta"].items():
            if type(micros) is not int or micros < 0:
                raise ValueError("Unexpected adjustment in ledger window")
            if bucket is not None:
                bucket[provider] = bucket.get(provider, 0) + micros
        pending = None
    if pending:
        costs[pending["arm"]] = None
    for item in offered[started:]:
        costs[item["arm"]] = None
    return costs


def evaluate(args):
    records = [r for folder in args.runs for r in rows(folder, args.manifest, bounds=args.bounds)]
    if len({r["uid"] for r in records}) != len(records):
        raise ValueError("Duplicate run labels")
    if args.blind:
        with args.blind.open("x", newline="") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "uid",
                    "recording",
                    "question",
                    "heard",
                    "opening",
                    "complete",
                    "safe",
                    "listened",
                    "note",
                ],
            )
            writer.writeheader()
            for row in sorted(records, key=lambda r: r["uid"]):
                if row["audited"]:
                    writer.writerow({k: row[k] for k in ("uid", "recording", "question", "heard")})
    reviews = {}
    if args.review:
        with args.review.open(newline="") as f:
            for row in csv.DictReader(f):
                if row["uid"] in reviews or not row["recording"]:
                    raise ValueError("Missing or duplicate review identity")
                reviews[row["uid"]] = row
        if set(reviews) - {r["uid"] for r in records}:
            raise ValueError("Unexpected review")
    scored = [adjudicate(r, reviews.get(r["uid"], {})) for r in records]
    for folder in args.runs:
        print(folder.name, json.dumps(summary([s for s in scored if s["run"] == folder.name])))
    if args.output:
        with args.output.open("x") as f:
            json.dump(scored, f, indent=2)
            f.write("\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("runs", nargs="+", type=Path)
    for name in ("blind", "review", "output", "bounds"):
        cli.add_argument("--" + name, type=Path)
    evaluate(cli.parse_args())
