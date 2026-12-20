"""Verify a measured cloud call against its stereo recording. Only --audit sends audio."""

import argparse
import asyncio
import hashlib
import io
import json
import math
import os
import statistics
from pathlib import Path

import aiohttp
import soundfile as sf

from bench.device import read_inputs, score
from control.budget import CloudMeter
from workers.cloud import LEDGER


def check(path, manifest):
    trial = json.loads(path.read_text())
    if trial.get("incomplete"):
        raise ValueError("Incomplete attempt is ineligible for review")
    if not trial["variant"].get("cloud") or not trial["events"][0].get("cloud"):
        raise ValueError("Expected cloud results")
    digest = trial.get("recording_sha256")
    if digest and digest != hashlib.sha256(path.with_suffix(".flac").read_bytes()).hexdigest():
        raise ValueError("Recording hash mismatch")
    config = trial["events"][0]
    if config["worker"] != trial["worker"] or config.get("pcm", False) != trial["variant"].get(
        "pcm", False
    ):
        raise ValueError("Worker or transport mismatch")
    data, rate = sf.read(path.with_suffix(".flac"), dtype="int16")
    if rate != trial["rate"] or data.ndim != 2 or data.shape[1] != 2:
        raise ValueError("Invalid recording")
    scenario, clips = read_inputs(manifest, rate)
    index = {row["file"]: i for i, row in enumerate(scenario["turns"])}
    ix = [index[row["file"]] for row in trial["turns"]]
    turns = [scenario["turns"][i] for i in ix]
    notes = scenario.get("notes", "")
    if len(turns) == 1:
        notes = turns[0].get("notes", notes)
    if trial["notes"] not in (notes, notes.strip()):
        raise ValueError("Background mismatch")
    score(data, rate, turns, [clips[i] for i in ix], trial["offsets"], trial["network"].get("gaps", []))
    for row, recorded in zip(turns, trial["turns"], strict=True):
        if not row.items() <= recorded.items():
            raise ValueError(f"Timing or caller mismatch in {path}")
    return trial, data[:, 1]


async def transcribe(path, trial, reply, *, audit=False):
    # Independent second recognition pass on the receiver track. It never reaches the agent.
    out = path.with_suffix(".audit.json")
    rate = trial["rate"]
    digest = hashlib.sha256(reply.tobytes()).hexdigest()
    if out.exists():
        data = json.loads(out.read_text())
        if data["sha256"] != digest:
            raise ValueError("The reviewed recording changed")
        return data["words"]
    if not audit:
        return []
    buffer = io.BytesIO()
    # Lossless compression keeps long, mostly silent receiver tracks below upload timeouts.
    sf.write(buffer, reply, rate, format="FLAC", subtype="PCM_16")
    meter = CloudMeter(LEDGER)
    try:
        meter.reserve("deepgram", math.ceil(len(reply) / (60 * rate)) * 20_000, "nova-3-audit")
    finally:
        meter.close()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as client:
        async with client.post(
            "https://api.in.deepgram.com/v1/listen",
            params={"model": "nova-3", "language": "en", "punctuate": "true"},
            headers={
                "Content-Type": "audio/flac",
                "Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"],
            },
            data=buffer.getvalue(),
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                raise RuntimeError(f"Deepgram returned {response.status}")
            result = await response.json()
    words = result["results"]["channels"][0]["alternatives"][0]["words"]
    with out.open("x") as stream:
        json.dump(dict(sha256=digest, words=words), stream)
    return words


def heard(trial, words, index):
    turns = trial["turns"]
    start = turns[index]["start"]
    end = turns[index + 1]["start"] if index + 1 < len(turns) else math.inf
    return " ".join(
        w.get("punctuated_word", w["word"]) for w in words if start <= w["start"] * trial["rate"] < end
    )


def summarize(trial, words):
    turns = trial["turns"]
    ms = []
    for i, row in enumerate(turns):
        audio = heard(trial, words, i)
        if row["aligned"] and row["ms"] is not None and row["ms"] >= 0:
            ms.append(row["ms"])
        print(i + 1, row["ms"], "!" if not row["aligned"] else "", audio)
    return {
        "turns": len(turns),
        "nonnegative": len(ms),
        "under500_raw": sum(t < 500 for t in ms),
        "p50": round(statistics.median(ms), 1) if ms else None,
        "p95": sorted(ms)[math.ceil(0.95 * len(ms)) - 1] if ms else None,
    }


def journal_paths(folders, manifest):
    """Only submit committed complete pairs, even after a recoverable failure."""
    from bench.trial import load_plan, sha

    emitted = set()
    for folder in folders:
        plan, log = load_plan(folder)
        if plan["manifest"] != sha(manifest) or any(e["state"] == "inputs_changed" for e in log):
            raise ValueError("Incompatible recording plan")
        for row in log:
            if row["state"] != "recorded":
                continue
            label = row["label"]
            path = folder / (label + ".json")
            if (
                label not in plan["calls"]
                or path.resolve().parent != folder.resolve()
                or path.resolve() in emitted
                or sha(path) != row["record_sha256"]
                or sha(path.with_suffix(".flac")) != row["audio_sha256"]
            ):
                raise ValueError("Changed or duplicate recording in trial")
            emitted.add(path.resolve())
            yield path


async def main(args):
    files = list(journal_paths(args.results, args.manifest)) if args.journal else args.results
    for path in files:
        trial, reply = check(path, args.manifest)
        words = await transcribe(path, trial, reply, audit=args.audit)
        print(path)
        print(summarize(trial, words))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("results", type=Path, nargs="+")
    cli.add_argument(
        "--journal",
        action="store_true",
        help="Read complete recordings from run directories, excluding failed offers",
    )
    cli.add_argument(
        "--audit", action="store_true", help="Transcribe agent playback using paid Deepgram"
    )
    asyncio.run(main(cli.parse_args()))
