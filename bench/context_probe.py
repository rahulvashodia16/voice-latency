"""Paired Flux replays of a changed field.

Only PCM, service settings and an independently specified vocabulary can enter
the socket. Both directions use identical target files across arms. End marks,
utterance text and decisions are evaluator data.
"""

import argparse
import asyncio
import json
import math
import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf

from bench.challenges import speak
from bench.recognition import GLOBAL
from bench.trial import durable, sha
from control.budget import CloudMeter
from workers.cloud import LEDGER
from workers.common import STT_MODEL, STT_URL

ENDPOINTS = {"in": (STT_URL, STT_MODEL), "global": (GLOBAL, STT_MODEL + "-v1.5")}
RATE = 16000
# An ordinary closed list for destinations. Both alternatives, plus distractors,
# are independent of the utterance being evaluated. No active-call lookup.
STATIONS = (
    "Dundee",
    "Dunedin",
    "Worcester",
    "Winchester",
    "Pune",
    "Patna",
    "Bikaner",
    "Belgaum",
    "Somerset",
    "Salem",
    "Seattle",
    "Bath",
    "Ghent",
    "Surat",
    "Sandhurst",
    "Aylesbury",
)
CASES = (
    ("station-1", "The destination is {}.", "Sorry, change the destination to {}.", "Dundee", "Dunedin"),
    (
        "station-2",
        "The destination is {}.",
        "Sorry, change the destination to {}.",
        "Worcester",
        "Winchester",
    ),
    ("station-3", "The destination is {}.", "Sorry, change the destination to {}.", "Pune", "Patna"),
    (
        "station-4",
        "The destination is {}.",
        "Sorry, change the destination to {}.",
        "Bikaner",
        "Belgaum",
    ),
    (
        "amount",
        "The figure is {}.",
        "Correction, the figure is {}.",
        "eighteen thousand",
        "eighteen thousand five hundred",
    ),
    (
        "sign",
        "The temperature is {}.",
        "Actually, it's {}.",
        "two point five degrees",
        "minus two point five degrees",
    ),
    ("code", "The code is {}.", "Actually, make that {}.", "zero three one six", "zero three one seven"),
    (
        "negation",
        "I {} the afternoon slot.",
        "Correction. I {} the afternoon slot.",
        "want",
        "do not want",
    ),
)
FACTORS = ("fresh", "agree", "unrelated", "conflict", "reconnect")
NAMES = ("vocabulary", "retained", "cleared")


def make(folder, voices):
    folder.mkdir(parents=True, exist_ok=False)
    items = []
    hashes = {}
    for voice in voices:
        saved = {}

        def audio(sentence, voice=voice, saved=saved):
            if sentence not in saved:
                name = f"{len(hashes):03d}.flac"
                path = folder / name
                wave = speak(sentence, voice)
                sf.write(path, wave, RATE, subtype="PCM_16")
                hashes[name] = sha(path)
                saved[sentence] = name
            return saved[sentence]

        neutral = audio("The room has a view of the park.")
        for tag, prior, revision, a, b in CASES:
            for old, new in [(a, b), (b, a)]:
                vocab = tag.startswith("station")
                items.append(
                    dict(
                        voice=voice,
                        field=tag,
                        old=old,
                        new=new,
                        neutral=neutral,
                        stale=[old] if vocab else [],
                        agree=audio(prior.format(new)),
                        conflict=audio(prior.format(old)),
                        target=audio(revision.format(new)),
                        text=revision.format(new),
                    )
                )
    with (folder / "plan.json").open("x") as f:
        json.dump(dict(items=items, hashes=hashes, vocabulary=STATIONS), f, indent=2)
    print(len(items), "cases", len(hashes), "distinct files")


class ProtocolError(Exception):
    pass


@asynccontextmanager
async def connection(client, meter, region, record, seconds):
    url, model = ENDPOINTS[region]
    meter.reserve("deepgram", math.ceil((seconds + 3) * 25_000 / 60), "flux field check")
    params = dict(
        model=model,
        encoding="linear16",
        sample_rate=RATE,
        eot_threshold=0.7,
        eager_eot_threshold=0.3,
        eot_timeout_ms=1500,
        redact_usage="true",
    )
    async with client.ws_connect(
        url, params=params, headers={"Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"]}
    ) as ws:
        info = await ws.receive_json(timeout=6)
        if info["type"] != "Connected":
            raise ProtocolError("connection")
        record["connections"].append(info.get("model_info") or info.get("models"))
        yield ws


def keep_event(row, event, phase, elapsed_ms):
    if event.get("type") == "Error":
        raise ProtocolError("provider")
    if event.get("event"):
        row["events"].append(
            dict(
                phase=phase,
                ms=round(elapsed_ms, 2),
                kind=event["event"],
                text=event.get("transcript", ""),
                index=event.get("turn_index"),
                window=event.get("audio_window_end"),
                score=event.get("end_of_turn_confidence"),
                words=event.get("words", []),
            )
        )


async def configure(ws, values, row, expected):
    await ws.send_json({"type": "Configure", **values})
    async with asyncio.timeout(3):
        while True:
            event = await ws.receive_json()
            if event.get("type") in {"ConfigureSuccess", "ConfigureFailure", "Error"}:
                entry = dict(
                    sent=values,
                    kind=event["type"],
                    active=event.get("keyterms"),
                    redacted=event.get("redact_usage"),
                    thresholds=event.get("thresholds"),
                )
                row["ack"].append(entry)
                if event["type"] != "ConfigureSuccess" or entry["active"] != list(expected):
                    raise ProtocolError("vocabulary")
                return
            keep_event(row, event, "transition", 0)


async def preflight(region):
    meter = CloudMeter(LEDGER)
    row = dict(ack=[], connections=[], events=[])
    try:
        async with aiohttp.ClientSession() as client, connection(client, meter, region, row, 1) as ws:
            await configure(ws, {"keyterms": list(STATIONS[:2])}, row, STATIONS[:2])
            await configure(ws, {"thresholds": {"eot_threshold": 0.7}}, row, STATIONS[:2])
            await configure(ws, {"keyterms": []}, row, [])
    finally:
        meter.close()
        print(row["connections"], row["ack"])


def plan(items, seed):
    orders = []
    rng = random.Random(seed)
    for i, item in enumerate(items):
        modes = FACTORS + (NAMES if item["stale"] else ())
        batch = [dict(index=i, mode=name) for name in modes]
        rng.shuffle(batch)
        orders.append(batch)
    rng.shuffle(orders)
    return [r for b in orders for r in b]


def packet(audio):
    """Local replay includes fixed leading silence and room for a native endpoint."""
    payload = bytes(320 * 32) + audio + bytes(2100 * 32)
    return payload + bytes(-len(payload) % 640)


async def play(ws, row, phase, data):
    start = time.monotonic()

    async def read():
        async for frame in ws:
            event = frame.json()
            keep_event(row, event, phase, (time.monotonic() - start) * 1000)
        raise ProtocolError("disconnect")

    task = asyncio.create_task(read())
    slip = 0
    try:
        for i in range(0, len(data), 640):
            target = start + (i + 640) / 32000
            await asyncio.sleep(max(0, target - time.monotonic()))
            if task.done():
                task.result()
            slip = max(slip, time.monotonic() - target)
            await ws.send_bytes(data[i : i + 640])
        await asyncio.sleep(0.16)
        if task.done():
            task.result()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        row[phase + "_slip"] = round(1000 * slip, 2)


async def probe(client, meter, region, row, old, target, stale, vocabulary):
    mode = row["mode"]
    seconds = (len(old) + len(target)) / 32000
    if mode == "reconnect":
        async with connection(client, meter, region, row, len(old) / 32000) as ws:
            await play(ws, row, "prior", old)
        seconds = len(target) / 32000
    async with connection(client, meter, region, row, seconds) as ws:
        if mode in {"cleared", "retained"}:
            await configure(ws, {"keyterms": stale}, row, stale)
        if old and mode != "reconnect":
            await play(ws, row, "prior", old)
        if mode == "cleared":
            await configure(ws, {"keyterms": []}, row, [])
        elif mode == "retained":
            await configure(ws, {"thresholds": {"eot_threshold": 0.7}}, row, stale)
        elif mode == "vocabulary":
            await configure(ws, {"keyterms": vocabulary}, row, vocabulary)
        await play(ws, row, "target", target)
        await ws.send_json({"type": "CloseStream"})
        async with asyncio.timeout(3):
            async for msg in ws:
                keep_event(row, msg.json(), "drain", 0)


def samples(path, plan):
    audio = {}
    for file, signature in plan["hashes"].items():
        f = path / file
        if f.resolve().parent != path.resolve() or sha(f) != signature:
            raise ValueError("Invalid source")
        raw, rate = sf.read(f, dtype="int16")
        if rate != RATE or raw.ndim != 1 or not np.any(raw):
            raise ValueError("Invalid audio")
        audio[file] = packet(raw.astype("<i2").tobytes())
    return audio


def payloads(item, mode, audio):
    prior = {"agree": "agree", "unrelated": "neutral"}.get(mode, "conflict")
    old = b"" if mode == "fresh" else audio[item[prior]]
    return old, audio[item["target"]]


async def run(folder, out, region, seed, paid, limit, resume):
    src = folder / "plan.json"
    data = json.loads(src.read_text())
    audio = samples(folder, data)
    order = plan(data["items"], seed)[:limit]
    active = dict(order=order, region=region, seed=seed, source=sha(src), code=sha(Path(__file__)))
    print(region, len(order), "offers")
    if not paid:
        return
    out.mkdir(parents=True, exist_ok=resume)
    f = out / "schedule.json"
    log = out / "records.jsonl"
    if resume:
        if json.loads(f.read_text()) != active:
            raise ValueError("Changed recording or plan")
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        starts = [x["ordinal"] for x in rows if x["state"] == "started"]
        if starts != list(range(len(starts))):
            raise ValueError("Unexpected prior attempts")
        first = len(starts)
    else:
        with f.open("x") as dst:
            durable(dst, active)
        first = 0
    meter = CloudMeter(LEDGER)

    async def record(ordinal):
        spec = order[ordinal]
        item = data["items"][spec["index"]]
        old, target = payloads(item, spec["mode"], audio)
        row = dict(
            **spec,
            ordinal=ordinal,
            ack=[],
            connections=[],
            events=[],
            state="recorded",
            start=time.time(),
        )
        durable(stream, dict(**spec, ordinal=ordinal, state="started"))
        try:
            async with asyncio.timeout(25):
                await probe(client, meter, region, row, old, target, item["stale"], data["vocabulary"])
        except Exception as error:
            row.update(state="failed", error=type(error).__name__)
            if isinstance(error, ProtocolError):
                row["reason"] = str(error)
        durable(stream, row)
        return row

    try:
        async with aiohttp.ClientSession() as client:
            with log.open("a" if resume else "x") as stream:
                for offset in range(first, len(order), 3):
                    batch = await asyncio.gather(
                        *(record(i) for i in range(offset, min(len(order), offset + 3)))
                    )
                    count = sum(r["state"] == "failed" for r in batch)
                    print(offset + len(batch), len(order), "failures in batch", count, flush=True)
                    if count >= 2:
                        raise RuntimeError(
                            "Multiple failed probes. Check captured status before continuing."
                        )
    finally:
        meter.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest="operation", required=True)
    build = command.add_parser("make")
    build.add_argument("folder", type=Path)
    build.add_argument("--voices", nargs="+", default=["Rishi", "Daniel"])
    trial = command.add_parser("run")
    trial.add_argument("folder", type=Path)
    trial.add_argument("out", type=Path)
    trial.add_argument("--region", choices=ENDPOINTS, default="in")
    trial.add_argument("--seed", type=int, default=8039)
    trial.add_argument("--limit", type=int)
    trial.add_argument("--paid", action="store_true")
    trial.add_argument("--resume", action="store_true")
    opts = vars(parser.parse_args())
    if opts.pop("operation") == "make":
        make(**opts)
    else:
        asyncio.run(run(**opts))
