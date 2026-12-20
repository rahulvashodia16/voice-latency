"""Re-score the released cloud recordings offline. No credentials or network needed."""

import csv
import hashlib
import json
import math
import statistics
import zipfile
from collections import defaultdict
from pathlib import Path

import soundfile as sf

from bench.cloud_review import check, heard
from bench.dialogue import RATE, wire
from bench.scoring import speech_regions
from control.rooms import ROOT
from workers.cloud import key
from workers.tiers import DEFAULT, PROFILES


def totals(turns):
    valid = [(ms, ok) for ms, ok in turns if ms is not None and ms >= 0]
    times = sorted(ms for ms, _ in valid)
    return {
        "attempts": len(turns),
        "timed": len(times),
        "p50": round(statistics.median(times), 1) if times else None,
        "p95": round(times[math.ceil(0.95 * len(times)) - 1], 1) if times else None,
        "fast": sum(ms < 500 for ms in times),
        "fast_and_correct": sum(ok and ms < 500 for ms, ok in valid),
    }


def verify_trace(trial, *, profile=None):
    config = trial["events"][0]
    model, tier = PROFILES[profile or DEFAULT]
    if profile:
        events = trial["events"]
        answers = [e for e in events if e["event"] == "usage" and not e["intent"]]
        if (trial["variant"]["answer_profile"] != profile
                or not answers
                or any(e["tier"] != tier for e in events if e["event"] in ("cloud_ready", "draft_request"))
                or any(e["requested"] != tier for e in answers)
                or any(e["model"] != model or not e["tier"] for e in answers
                       if e["status"] == "response.completed")):
            raise ValueError("Inconsistent cloud answer profile")
        for e in events:
            if e["event"] == "usage" and e["intent"] and e["status"] == "response.completed":
                if (e["model"], e["tier"]) != PROFILES[DEFAULT]:
                    raise ValueError("Pause classifier changed")
    if config.get("condition") != "live" or config.get("models") not in (
        ["flux-general-en", model, "eleven_flash_v2_5"],
        ["flux-general-multi", model, "eleven_flash_v2_5"],
    ):
        raise ValueError("Unexpected provider configuration")
    flags = {e["event"] for e in trial["events"]}
    if "onnx_disabled" not in flags or (config.get("pcm") and "pcm_uplink" not in flags):
        raise ValueError("Missing runtime checks")
    if "variant" in trial:
        events = trial["events"]
        strategy = trial["variant"]["strategy"]
        recognizers = [e for e in events if e["event"] == "stt_connected"]
        previews = [e for e in events if e["event"] == "preview_connected"]
        multi = config["models"][0] == "flux-general-multi"
        expected = 0 if strategy == "final" else 2 if multi else 1
        if (
            len(recognizers) != 1
            or len(previews) != expected
            or not recognizers[0]["models"][0]["name"].startswith(config["models"][0] + "-v")
            or config["settings"]["eagerness"] != trial["eagerness"]
            or [e["strategy"] for e in events if e["event"] == "cloud_ready"] != [strategy]
            or any(e["model"] != config["models"][1] for e in events if e["event"] == "draft_request")
        ):
            raise ValueError("Provider events disagree with the saved settings")
        if multi and previews:
            models = [e["models"][0]["name"].split("-v")[0] for e in previews]
            if models != ["flux-general-multi", "flux-general-en"]:
                raise ValueError("Unexpected preview providers")
    if trial["rate"] == 8000:
        net = trial["network"]
        if not (net["auth"] and net["bye_ok"] and net["codec"] == "PCMU" and net["down"]):
            raise ValueError("Invalid SIP session")
    final = None
    for e in trial["events"]:
        if e["event"] == "final":
            final = key(e["text"])
        if e["event"] == "release" and (not final or key(e["request"]) != final):
            raise ValueError("Speech released before its matching final")


def verify(folder: Path, *, profiles=None):
    with (folder / "turns.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    by_file = defaultdict(list)
    for r in rows:
        by_file[r["recording"]].append(r)
    scores = defaultdict(list)
    expected, observed = {}, defaultdict(list)
    for name, records in by_file.items():
        first = records[0]
        run = first["run"]
        clip = (folder / name).resolve()
        if (
            not run.isalnum()
            or clip.parent != folder.resolve() / "calls" / run
            or clip.suffix != ".flac"
            or any(clip.with_suffix(s).is_symlink() for s in (".json", ".audit.json"))
        ):
            raise ValueError("Recording outside its declared run")
        callers = ROOT / "bench/callers"
        manifest = (callers / first["set"] / "input.json").resolve()
        if manifest.parent.parent != callers.resolve():
            raise ValueError("Unknown caller set")
        scenario = json.loads(manifest.read_text())
        filenames = [t["file"] for t in scenario["turns"]]
        trial, reply = check(clip.with_suffix(".json"), manifest)
        verify_trace(trial, profile=profiles[run] if profiles is not None else None)
        conditions = (first["set"], trial["rate"], trial["variant"], trial["eagerness"], filenames)
        if expected.setdefault(run, conditions) != conditions:
            raise ValueError(f"Inconsistent sessions in {run}")
        digest = hashlib.sha256(clip.read_bytes()).hexdigest()
        audit = json.loads(clip.with_suffix(".audit.json").read_text())
        if audit["sha256"] != hashlib.sha256(reply.tobytes()).hexdigest():
            raise ValueError("Audit audio mismatch")
        for i, (record, turn) in enumerate(zip(records, trial["turns"], strict=True), 1):
            ms = turn["ms"] if turn["aligned"] else None
            if (
                int(record["turn"]) != i
                or int(record["question_no"]) != filenames.index(turn["file"]) + 1
                or record["sha256"] != digest
                or record["set"] != first["set"]
                or record["run"] != first["run"]
                or record["worker"] != trial["worker"]
                or record["eagerness"] != trial["eagerness"]
                or record["strategy"] != trial["variant"]["strategy"]
                or record["route"] != ("SIP" if trial["rate"] == 8000 else "WebRTC")
                or record["question"] != turn["text"]
                or record["heard"] != heard(trial, audit["words"], i - 1)
                or record["correct"] not in {"yes", "no"}
                or (float(record["gap_ms"]) if record["gap_ms"] else None) != ms
            ):
                raise ValueError(f"Invalid score in {name} turn {i}")
            group = run, trial["worker"]
            observed[group].append(turn["file"])
            scores[group].append((ms, record["correct"] == "yes"))
    if not scores:
        raise ValueError("Empty study")
    if profiles is not None and profiles.keys() != expected.keys():
        raise ValueError("Incomplete profile comparison")
    for run, conditions in expected.items():
        for worker in ("livekit", "pipecat"):
            if observed[run, worker] != conditions[-1]:
                raise ValueError(f"Incomplete or repeated questions in {run} for {worker}")
    return {k: totals(group) for k, group in scores.items()}


def visitor_gaps(folder: Path):
    """Retain signed gaps, including interruptions that disqualify a complete dialogue."""
    record = json.loads((folder / "record.json").read_text())
    events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    verify_trace(dict(rate=RATE, events=events, network=record["network"]))
    audio = folder / "call.wav"
    pcm, rate = sf.read(audio, dtype="int16")
    audit = json.loads((folder / "record.audit.json").read_text())
    if (
        rate != RATE
        or pcm.shape != (record["samples"], 2)
        or not (record["cloud"] and record["synthetic"] and events[0]["cloud"])
        or record["worker"] != events[0]["worker"]
        or len(record["turns"]) != 3
        or len(record["answers"]) != 3
        or hashlib.sha256(audio.read_bytes()).hexdigest() != record["recording_sha256"]
        or hashlib.sha256(pcm[:, 1].tobytes()).hexdigest() != audit["sha256"]
    ):
        raise ValueError("Visitor recording mismatch")
    turns = record["turns"]
    gaps = []
    for i, turn in enumerate(turns):
        left = turn["start_frame"] - 800
        right = turns[i + 1]["start_frame"] if i < 2 else len(pcm)
        caller = speech_regions(pcm[left:right, 0], rate)
        agent = speech_regions(pcm[left:right, 1], rate)
        if not caller or not agent:
            raise ValueError("Missing visitor audio")
        end, onset = left + caller[-1][1], left + agent[0][0]
        gap = (onset - end) / 8
        if (end, onset, gap) != (turn["end_frame"], turn["first_frame"], turn["first_audio_ms"]):
            raise ValueError("Visitor gap mismatch")
        gaps.append(gap)
        if i < 2:
            a, b = turn["sent_frames"]
            if (
                not 0 <= a <= onset < b <= right
                or hashlib.sha256(wire(pcm[a:b, 1])).hexdigest() != turn["sent_pcmu_sha256"]
            ):
                raise ValueError("Visitor heard different audio")
    if record["complete"] != all(g > 0 for g in gaps):
        raise ValueError("Invalid visitor completion flag")
    return gaps


def check_freeze(folder: Path, scores):
    frozen = json.loads((folder / "freeze.json").read_text())
    archive = folder / "v23-source.zip"
    original = {}
    if archive.is_file():
        with zipfile.ZipFile(archive) as z:
            original = {n: z.read(n) for n in frozen["sha256"] if n.endswith(".py")}
    for relpath, expected in frozen["sha256"].items():
        path = (ROOT / relpath).resolve()
        # The pre-existing archive only included Python. Keep measured frontend
        # sources with the release when the live UI evolves. The same original
        # digest is mandatory for either location.
        saved = (folder / "v23-source" / relpath).resolve()
        if (relpath.startswith("client/") and saved.is_relative_to((folder/"v23-source").resolve())
                and saved.is_file()):
            path = saved
        if not path.is_relative_to(ROOT) or hashlib.sha256(
            original[relpath] if relpath in original else path.read_bytes()
        ).hexdigest() != expected:
            raise ValueError(f"Changed since measurement: {relpath}")
    for run in frozen["targets"]:
        if not run.isalnum():
            raise ValueError("Invalid run id")
        if not all((run, w) in scores for w in ("livekit", "pipecat")):
            raise ValueError(f"Missing reserved test: {run}")
        for clip in (folder / "calls" / run).glob("*.flac"):
            trial = json.loads(clip.with_suffix(".json").read_text())
            variant = trial["variant"]
            if (
                variant["engine_sha256"] != frozen["sha256"]["workers/cloud.py"]
                or variant["strategy"] != "overlap"
                or not variant["pcm"]
                or trial["eagerness"] != "high"
            ):
                raise ValueError("Reserved test used a different engine or settings")


if __name__ == "__main__":
    result_folder = ROOT / "results/cloud"
    scores = verify(result_folder)
    check_freeze(result_folder, scores)
    for (name, agent), stats in scores.items():
        print(name, agent, stats)
    for visit in sorted((result_folder / "calls/visitor").iterdir()):
        if visit.is_dir():
            print(visit.name, "SIP visitor gaps in ms", visitor_gaps(visit))
