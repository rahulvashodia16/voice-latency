"""Recompute timing from caller recordings independently of the agent's output text."""

import argparse
import base64
import csv
import json
from math import ceil
from statistics import median

import soundfile as sf

from bench import device
from bench.interview import RATE, digest
from bench.scoring import speech_regions
from control.rooms import ROOT

DIR = ROOT / "results/interview"


def read(path):
    return json.loads(path.read_text())


def interruption(pcm, turn, previous):
    """First real caller onset through trailing energy of the interrupted answer."""
    mic = speech_regions(pcm[:, 0], RATE)
    onset = next((a for a, _ in mic if turn["start"] <= a < turn["end"]), None)
    if onset is None or previous["first"] is None:
        return None
    response = speech_regions(pcm[:, 1], RATE)
    tail = [b for a, b in response if previous["first"] <= a < turn["end"]]
    if not tail or max(tail) < onset:
        return None
    return round((max(tail) - onset) / 48, 3)


def call(folder, worker):
    root = DIR / folder
    data = read(root / "run" / f"{worker}.json")
    path = root / "run" / data["recording"]
    case, clips = device.read_inputs(root / "call.json", RATE)
    if digest(root / "call.json") != read(root / "freeze.json")["inputs"]:
        raise ValueError("Caller manifest changed")
    if digest(path) != data["sha256"]:
        raise ValueError("Recording changed")
    pcm, sr = sf.read(path, dtype="int16")
    if sr != RATE or pcm.shape[1] != 2:
        raise ValueError("Expected 48 kHz stereo")
    device.score(pcm, sr, case["turns"], clips, data["offsets"], data["gaps"])
    for i, (turn, stored) in enumerate(zip(case["turns"], data["turns"], strict=True)):
        if digest(root / turn["file"]) != turn["sha256"] or any(turn[k] != stored[k] for k in turn):
            raise ValueError(f"Cannot reproduce {folder}/{worker} turn {i + 1}")
        if i and case["turns"][i - 1].get("interrupt"):
            stored["stop_ms"] = interruption(pcm, turn, case["turns"][i - 1])
    return case, data, path


def grade(turn, useful):
    gap = turn["ms"]
    if gap is None:
        return "Missing"
    if not turn["aligned"]:
        return "Uncertain"
    if gap < 0:
        return "Early"
    if not useful:
        return "Content miss"
    return "In time" if gap < 500 else "Late"


def summary(turns):
    times = sorted(t["ms"] for t in turns if t["aligned"] and t["ms"] is not None and t["ms"] >= 0)
    timely = [t for t in turns if t["verdict"] == "In time"]
    early = sum(t["verdict"] == "Early" for t in turns)
    robust = sum(30 <= t["ms"] < 470 for t in timely)
    return dict(
        n=len(turns),
        timely=len(timely),
        early=early,
        robust=robust,
        passed=len(timely) >= 0.9 * len(turns) and not early,
        median=round(median(times), 1) if times else None,
        p95=round(times[ceil(0.95 * len(times)) - 1], 1) if times else None,
        aligned_returns=len(times),
    )


def build():
    rubric = read(DIR / "review.json")
    records, rows = [], []
    for folder, group in rubric.items():
        for worker in ("livekit", "pipecat"):
            case, data, path = call(folder, worker)
            turns = data["turns"]
            review = group[worker]
            if len(turns) != len(review):
                raise ValueError("Every turn needs a review")
            mode = case["setting"]
            for i, (t, mark) in enumerate(zip(turns, review, strict=True), 1):
                if mark is not True and not isinstance(mark, str):
                    raise ValueError("Mark as accepted or supply a reason")
                if "switch" in t:
                    mode = t["confirmed"]["level"]
                    if mode != t["switch"]:
                        raise ValueError("Pause mismatch")
                t["mode"] = mode
                t["review"] = "" if mark is True else mark
                t["verdict"] = grade(t, mark is True)
                if t.get("interrupt"):
                    t["verdict"] = "Interrupted"
                rows.append(
                    [
                        folder,
                        worker,
                        i,
                        mode,
                        t["question"],
                        " / ".join(t["heard"]),
                        " / ".join(t["answers"]),
                        t.get("expect"),
                        t["aligned"],
                        t["ms"],
                        t["verdict"],
                        t["review"],
                        t.get("stop_ms"),
                    ]
                )
            records.append(
                dict(
                    group=group["name"],
                    folder=folder,
                    worker=worker,
                    turns=turns,
                    notes=case["notes"],
                    voice=case["voice"],
                    setting=case["setting"],
                    stats=summary(turns) if folder != "switch" else None,
                    audio=base64.b64encode(path.read_bytes()).decode("ascii"),
                )
            )
    with (DIR / "turns.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            "call worker number mode question recognized generated expected aligned gap_ms result comment stop_ms".split()
        )
        w.writerows(rows)
    stats = {r["folder"] + "/" + r["worker"]: r["stats"] for r in records if r["stats"]}
    (DIR / "summary.json").write_text(json.dumps(stats, indent=2) + "\n")
    template = (ROOT / "presentation/interview.html").read_text()
    payload = json.dumps(records, ensure_ascii=False).replace("<", r"\u003c")
    (DIR / "Listen.html").write_text(template.replace("/*CALLS*/", payload))
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    build()
