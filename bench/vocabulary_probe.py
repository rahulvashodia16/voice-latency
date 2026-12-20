"""Compare fresh primary Flux sockets on isolated audio. No prompts, references or previews."""

import argparse
import asyncio
import hashlib
import io
import json
import os
import random
import time
from pathlib import Path

import aiohttp
import soundfile as sf

from control.admission import RecordedMeter
from workers.assisted import Assisted
from workers.cloud import LEDGER
from workers.vocabulary import VOCABULARY_STRATEGIES, read_vocabulary
from workers.voice_input import Flux

LEAD_MS, TAIL_MS, DRAIN_MS = 320, 2400, 300


def clips(folder):
    """Snapshot PCM once. Labels and filenames never participate in scheduling or recognition."""
    files = [p for p in folder.iterdir() if p.suffix.lower() in {".wav", ".flac"}]
    if not 1 <= len(files) <= 64:
        raise ValueError("Expected 1 to 64 isolated WAV or FLAC recordings")
    audio, hashes = {}, {}
    for path in files:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
            raise ValueError("Expected small regular audio files")
        data = path.read_bytes()
        with sf.SoundFile(io.BytesIO(data)) as f:
            if (f.channels, f.samplerate, f.subtype) != (
                1,
                16000,
                "PCM_16",
            ) or not 1 <= f.frames <= 240000:
                raise ValueError("Expected mono PCM16 at 16 kHz, up to 15 seconds")
            pcm = f.read(dtype="int16").astype("<i2").tobytes()
            if len(pcm) != 2 * f.frames:
                raise ValueError("Truncated audio")
        digest = hashlib.sha256(pcm).hexdigest()
        if digest in audio:
            raise ValueError("Duplicate PCM in source recordings")
        audio[digest] = pcm
        hashes[digest] = hashlib.sha256(data).hexdigest()
    return audio, hashes


def schedule(audio, seed):
    rng = random.Random(seed)
    keys = sorted(audio)
    rng.shuffle(keys)
    starts = [False, True] * (len(keys) // 2)
    if len(keys) % 2:
        starts.append(rng.choice([False, True]))
    rng.shuffle(starts)
    return [
        {"pcm": digest, "enabled": arm}
        for digest, first in zip(keys, starts, strict=True)
        for arm in (first, not first)
    ]


class Trace:
    def __init__(self, row):
        self.row = row

    def log(self, event, **data):
        if event == "stt_vocabulary":
            self.row.update(acknowledged=data["acknowledged"], configure_ms=data["elapsed_ms"])
        elif event == "stt_connected":
            self.row.update(models=data["models"], offset_ms=data["offset_ms"])
        elif event == "permit_end":
            self.row["certain_close"] = data["certain"]
        elif event == "reservations":
            self.row["reserved_micros"] = data["micros"].get("deepgram", {}).get("reserved", 0)


async def replay(client, stream_type, pcm, vocabulary, row):
    trace = Trace(row)
    meter = RecordedMeter(LEDGER, trace)
    try:
        stream = stream_type(client, trace, meter, vocabulary=vocabulary)
        stream.started = time.monotonic()
        try:
            # Exactly the live primary handshake, including any offset and the Configure acknowledgment.
            # Bypass start() because it would also open a preview or run the private decoder.
            async with asyncio.timeout(12):
                stream.primary = await stream._socket(stream.model, False)
            row.update(ready_ms=round(1000 * (time.monotonic() - stream.started), 1), finals=[])
            stream.tasks.append(asyncio.create_task(stream._read(stream.primary)))
            await play(stream, pcm, row)
        finally:
            await stream.close()
    finally:
        meter.close()


async def play(stream, pcm, row):
    data = bytes(LEAD_MS * 32) + pcm + bytes(TAIL_MS * 32)
    data += bytes(-len(data) % 640)
    row.update(source_end_ms=LEAD_MS + len(pcm) / 32, peak_slip_ms=0)
    start = time.monotonic()

    async def observe():
        while True:
            source, event = await stream.receive()
            if source != "primary":
                raise RuntimeError("Unexpected preview")
            if event.get("event") == "EndOfTurn":
                row["finals"].append(
                    dict(
                        received_ms=round(1000 * (time.monotonic() - start), 2),
                        text=event.get("transcript", ""),
                        trigger=event.get("trigger"),
                    )
                )

    reader = asyncio.create_task(observe())
    try:
        for i in range(0, len(data), 640):
            due = start + (i + 640) / 32000
            await asyncio.sleep(max(0, due - time.monotonic()))
            if reader.done():
                reader.result()
            await stream.send(data[i : i + 640])
            row["peak_slip_ms"] = max(row["peak_slip_ms"], round(1000 * (time.monotonic() - due), 2))
        await asyncio.sleep(DRAIN_MS / 1000)
        if reader.done():
            reader.result()
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)


def record(file, row):
    print(json.dumps(row), file=file, flush=True)
    os.fsync(file.fileno())


async def run(folder, out, vocabulary_file, strategy, seed, paid):
    vocabulary = read_vocabulary(vocabulary_file)
    audio, hashes = clips(folder)
    order = schedule(audio, seed)
    stream_type = Flux if strategy == "adaptive" else Assisted
    print(len(order), "fresh sockets planned,", len(order) * stream_type.rate, "initial reserved micros")
    if not paid:
        return
    if not os.getenv("DEEPGRAM_API_KEY"):
        raise ValueError("Missing Deepgram configuration")
    with open(out, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
        record(
            file,
            dict(
                state="schedule",
                strategy=strategy,
                model=stream_type.model,
                seed=seed,
                lead_ms=LEAD_MS,
                tail_ms=TAIL_MS,
                drain_ms=DRAIN_MS,
                term_count=len(vocabulary),
                source_sha256=hashes,
                order=order,
            ),
        )
        async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as client:
            for i, spec in enumerate(order):
                row = dict(**spec, ordinal=i, state="started", started=time.time())
                record(file, row)
                try:
                    async with asyncio.timeout(36):
                        await replay(
                            client,
                            stream_type,
                            audio[spec["pcm"]],
                            vocabulary if spec["enabled"] else None,
                            row,
                        )
                except Exception as error:
                    row.update(state="failed", error=type(error).__name__)
                    record(file, row)
                    raise SystemExit(
                        "Probe stopped after a failed offer. Check the private log."
                    ) from None
                row["state"] = "recorded"
                record(file, row)
                print(i + 1, "of", len(order), "recorded", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--vocabulary-file", required=True, type=Path)
    parser.add_argument("--strategy", choices=VOCABULARY_STRATEGIES, default="assisted")
    parser.add_argument("--seed", type=int, default=17484)
    parser.add_argument("--paid", action="store_true", help="Send this test audio to Deepgram")
    asyncio.run(run(**vars(parser.parse_args())))
