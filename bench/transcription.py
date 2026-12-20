"""Paced, independent recognition screen. File boundaries are not an endpoint benchmark."""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import re
import time
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from control.budget import CloudMeter
from workers.cloud import LEDGER
from workers.voice_input import TRANSCRIBE as MODEL
from workers.voice_input import TRANSCRIBE_URL as URL
from workers.voice_input import auth, transcription_config

RATE = 24000


def words(text):
    return re.findall(r"\w+(?:'\w+)*", text.casefold().replace("’", "'"))


def edits(a, b):
    previous = list(range(len(b) + 1))
    for i, word in enumerate(a, 1):
        row = [i]
        for j, other in enumerate(b, 1):
            row.append(min(previous[j] + 1, row[-1] + 1, previous[j - 1] + (word != other)))
        previous = row
    return previous[-1]


def summarize(rows):
    refs = [words(r["reference"]) for r in rows]
    total = sum(map(len, refs))
    distances = [edits(ref, words(r.get("text", ""))) for ref, r in zip(refs, rows, strict=True)]
    return dict(
        n=len(rows),
        exact=distances.count(0),
        errors=sum(distances),
        words=total,
        wer=round(sum(distances) / total, 4) if total else None,
        failures=sum("error" in r for r in rows),
    )


async def connect(session, delay):
    ws = await session.ws_connect(URL, headers=auth())
    try:
        await ws.send_json(transcription_config(delay))
        while True:
            reply = await ws.receive_json()
            if reply["type"] == "session.updated":
                return ws
            if reply["type"] == "error":
                raise ValueError(reply["error"].get("code"))
    except BaseException:
        await ws.close()
        raise


async def transcribe(ws, samples, row):
    """Pass only PCM to the service. Log event times on the local wall clock."""
    started = time.monotonic()

    def now():
        return round((time.monotonic() - started) * 1000, 2)

    async def send():
        frame = RATE // 50
        for i in range(0, len(samples), frame):
            chunk = samples[i : i + frame]
            await asyncio.sleep(max(0, started + (i + len(chunk)) / RATE - time.monotonic()))
            await ws.send_json(
                dict(type="input_audio_buffer.append", audio=base64.b64encode(chunk).decode("ascii"))
            )
        row["commit"] = now()
        await ws.send_json({"type": "input_audio_buffer.commit"})

    row["deltas"] = []
    async with asyncio.TaskGroup() as group:
        group.create_task(send())
        while True:
            msg = await ws.receive_json()
            kind = msg["type"]
            if kind.endswith("input_audio_transcription.delta"):
                row["deltas"].append([now(), msg["delta"]])
            elif kind.endswith("input_audio_transcription.completed"):
                row.update(finished=now(), text=msg["transcript"])
                return
            elif kind == "error" or kind.endswith("failed"):
                raise RuntimeError(kind)


async def screen(args):
    src = json.loads(args.manifest.read_text())
    turns = src["turns"][(args.start - 1) :][: args.count]
    if not turns or args.start < 1 or args.count < 1:
        raise ValueError("No requested caller audio")
    args.output.parent.mkdir(exist_ok=True, parents=True)
    rows = []
    with args.output.open("x") as dest:
        meter = CloudMeter(LEDGER)
        try:
            async with aiohttp.ClientSession() as session:
                for item in turns:
                    path = (args.manifest.parent / item["file"]).resolve()
                    if path.parent != args.manifest.parent.resolve():
                        raise ValueError("A recording must sit beside its manifest")
                    samples, rate = sf.read(path, dtype="float32")
                    if samples.ndim != 1 or not 0 < len(samples) < 50 * rate:
                        raise ValueError("Expected a short mono clip")
                    samples = resample_poly(samples, RATE, rate)
                    # Fixed tail, irrespective of the marked last word or reference text.
                    samples = (np.clip(np.pad(samples, (0, RATE // 5)), -1, 1) * 32767).astype("<i2")
                    row = dict(
                        file=path.name,
                        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                        model=MODEL,
                        delay=args.delay,
                        end_ms=item["end_ms"],
                        reference=item["text"],
                    )
                    limit = 12 + len(samples) / RATE
                    meter.reserve("openai", math.ceil(limit / 60) * 20000, MODEL)
                    try:
                        async with asyncio.timeout(limit):
                            ws = await connect(session, args.delay)
                            try:
                                await transcribe(ws, samples, row)
                            finally:
                                await ws.close()
                    except Exception as exc:
                        row["error"] = type(exc).__name__
                    print(json.dumps(row, ensure_ascii=False), file=dest, flush=True)
                    rows.append(row)
                    if row.get("error"):
                        raise RuntimeError(f"Stopped after {row['error']}")
                    print(path.name, row.get("text"), round(row["finished"] - row["end_ms"]))
        finally:
            meter.close()
            print(json.dumps(summarize(rows)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--paid", action="store_true", required=True)
    parser.add_argument("--delay", default="minimal", choices=("minimal", "low", "medium"))
    parser.add_argument("--start", default=1, type=int)
    parser.add_argument("--count", default=1, type=int)
    asyncio.run(screen(parser.parse_args()))
