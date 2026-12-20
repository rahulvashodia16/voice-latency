"""Isolate partial transport faults on the installed LiveKit return track.

Injected tones and archived Flash samples are delivery controls only. No model,
provider or microphone is run. No control represents a caller answer.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import os
import random
import secrets
import time
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf
from livekit import rtc

from bench.dialogue_effects import write
from bench.native_race import RATE, power, tone
from bench.trial import sha
from bench.voice_recovery import Count
from control.rooms import Lab
from workers.adaptive import Adaptive
from workers.playout import Destination
from workers.voice_streams import ProviderFault

FREQUENCIES = {"primer": 500, "prefix": 1100, "end": 1500, "replacement": 1800}
PROBE = "Play the supplied fixture."


class Log(Count):
    def log(self, event, **fields):
        if event == "phrase_delivery":
            self.timing = fields
        super().log(event, **fields)


@asynccontextmanager
async def synthetic(text, voice, buffered):
    """Keep draft handles, generation checks and PCM admission in the loop."""
    trace = Log()
    with patch.dict(os.environ, OPENAI_API_KEY="disabled", ELEVENLABS_API_KEY="disabled"):
        agent = Adaptive(
            None,
            trace,
            dict(eagerness="high", cloud_strategy="assisted", experiment={"complete_voice": buffered}),
            None,
        )

    async def model(*args, **kwargs):
        yield text

    agent.tokens = model
    agent.speech.chunks = voice
    try:
        agent.select(PROBE)
        agent.confirm()
        responses = [p async for p in agent.reply(PROBE)]
        if len(responses) != 1 or responses[0].strip() != text:
            raise RuntimeError("Unexpected fixture segmentation")
        yield agent, agent.speak(responses[0])
    finally:
        agent.clear()
        await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)


async def decoded(lab, out, case, buffered, delay):
    name = f"{case}-{int(buffered)}-{delay}"
    room = "fault-" + secrets.token_hex(5)
    sender, receiver = rtc.Room(), rtc.Room()
    source = rtc.AudioSource(RATE, 1, queue_size_ms=40)
    subscribed = asyncio.get_running_loop().create_future()
    samples, records = [], []

    @receiver.on("track_subscribed")
    def ready(track, *_):
        if track.kind == rtc.TrackKind.KIND_AUDIO and not subscribed.done():
            subscribed.set_result(
                rtc.AudioStream(track, sample_rate=RATE, num_channels=1, frame_size_ms=10)
            )

    async with AsyncExitStack() as stack, asyncio.timeout(12):
        stack.push_async_callback(source.aclose)
        for client, label in [(receiver, "caller"), (sender, "speaker")]:
            await client.connect(lab.url, lab.token(room, label))
            stack.push_async_callback(client.disconnect)
        await sender.local_participant.publish_track(
            rtc.LocalAudioTrack.create_audio_track("voice", source),
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE, dtx=False),
        )
        track = await subscribed
        stack.push_async_callback(track.aclose)
        sink = Destination(source, rtc.AudioSource.capture_frame, rtc.AudioSource.clear_queue)
        stack.push_async_callback(sink.close)

        async def receive():
            async for e in track:
                pcm = bytes(e.frame.data)
                samples.append(pcm)
                records.append((time.monotonic(), {k: power(pcm, hz) for k, hz in FREQUENCIES.items()}))

        async def write_pcm(pcm):
            await sink.write(rtc.AudioFrame(pcm, RATE, 1, len(pcm) // 2))

        terminal = asyncio.Event()
        started = asyncio.Event()

        async def transport(text, *, live=None):
            if live is not None and not live():
                return
            started.set()
            yield tone(FREQUENCIES["prefix"], 180)
            await terminal.wait()
            if case == "disconnect":
                raise ProviderFault("injected connection loss", retryable=True)
            yield tone(FREQUENCIES["end"], 180)

        listener = asyncio.create_task(receive())
        try:
            await asyncio.sleep(0.20)
            await write_pcm(tone(FREQUENCIES["primer"], 180))
            await source.wait_for_playout()
            await asyncio.sleep(0.1)
            start = time.monotonic()
            async with synthetic("A diagnostic tone.", transport, buffered) as (agent, stream):

                async def pump():
                    try:
                        async for block in stream:
                            await write_pcm(block)
                    except ProviderFault:
                        return True
                    return False

                task = asyncio.create_task(pump())
                try:
                    await started.wait()
                    await asyncio.sleep(delay / 1000)
                    if case == "interrupt":
                        agent.clear()
                        sink.clear()
                    stop = time.monotonic()
                    terminal.set()
                    failed = await task
                    await source.wait_for_playout()
                    await asyncio.sleep(0.16)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                retries = agent.trace.count("speech_retry")
            await write_pcm(tone(FREQUENCIES["replacement"], 180))
            await source.wait_for_playout()
            await asyncio.sleep(0.22)
        finally:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
    readings = [dict(ms=round((at - start) * 1000, 2), **levels) for at, levels in records]
    hits = {k: [r["ms"] for r in readings if r[k] >= 1000] for k in FREQUENCIES}
    at = min(hits["prefix"], default=None)
    valid = (
        min(len(hits["primer"]), len(hits["replacement"])) >= 4
        and (case == "disconnect") == failed
        and not retries
        and ((len(hits["prefix"]) >= 4) if not buffered or case == "clean" else not hits["prefix"])
        and ((len(hits["end"]) >= 4) if case == "clean" else not hits["end"])
        and (not buffered or at is None or at >= (stop - start) * 1000)
    )
    wav = out / (name + ".flac")
    sf.write(wav, np.frombuffer(b"".join(samples), "<i2"), RATE, subtype="PCM_16")
    (out / (name + ".json")).write_text(json.dumps(readings))
    return dict(
        case=case,
        buffered=buffered,
        delay_ms=delay,
        trigger_ms=round((stop - start) * 1000, 2),
        first_prefix_ms=at,
        **{k: len(h) for k, h in hits.items()},
        failed=failed,
        retries=retries,
        valid=valid,
        recording=sha(wav),
    )


async def archives(folder, table):
    with table.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or len({r["recording"] for r in rows}) != len(rows):
        raise ValueError("Missing archived speech")
    results = []
    for row in rows:
        path = folder / row["recording"]
        if path.parent != folder or sha(path) != row["sha256"]:
            raise ValueError("Changed input")
        pcm, rate = sf.read(path, dtype="int16")
        if rate != RATE or pcm.ndim != 1:
            raise ValueError("Different PCM format")
        samples = pcm.astype("<i2").tobytes()
        onset = next(i for i, x in enumerate(pcm) if abs(int(x)) > 140)
        reference = samples[2 * max(0, onset - 192) :]
        cut = (len(samples) // 4) * 2
        for mode in ("clean", "disconnect", "odd"):

            async def transport(text, samples=samples, mode=mode, cut=cut, *, live=None):
                if live is not None and not live():
                    return
                for i in range(0, cut, 960):
                    yield samples[i : min(cut, i + 960)]
                if mode == "disconnect":
                    raise ProviderFault("lost", retryable=True)
                if mode == "odd":
                    yield b"x"
                else:
                    yield samples[cut:]

            submitted = bytearray()
            failed = False
            async with synthetic(row["text"], transport, True) as (a, stream):
                try:
                    async for chunk in stream:
                        submitted.extend(chunk)
                except ProviderFault:
                    failed = True
                ok = (
                    submitted == reference and not failed and a.final.voiced == 1
                    if mode == "clean"
                    else not submitted and failed and not a.final.voiced
                )
                results.append(
                    dict(
                        recording=path.name,
                        source=row["sha256"],
                        mode=mode,
                        sent_bytes=len(submitted),
                        output=hashlib.sha256(submitted).hexdigest(),
                        valid=bool(ok and not a.trace.count("speech_retry")),
                    )
                )
    return results


async def run(out, dest):
    out.mkdir(parents=True, exist_ok=False)
    dest.mkdir(parents=True, exist_ok=True)
    if any((dest / name).exists() for name in ("samples.csv", "rtc.csv", "sources.json")):
        raise ValueError("Existing report")
    table = Path("results/engineering/flash-delivery.csv")
    files = [
        Path(p)
        for p in (
            "bench/phrase_fault.py",
            "bench/native_race.py",
            "bench/voice_recovery.py",
            "workers/adaptive.py",
            "workers/playout.py",
            "workers/phrase_delivery.py",
            "workers/voice_recovery.py",
            "workers/voice_streams.py",
            "workers/voice_output.py",
            "control/rooms.py",
            ".local/bin/livekit-server",
            str(table),
        )
    ]
    schedule = [
        (case, buffered, delay)
        for case in ("disconnect", "interrupt", "clean")
        for buffered in (False, True)
        for delay in (100, 310)
    ]
    random.Random(88468).shuffle(schedule)
    inputs = {str(p): sha(p) for p in files}
    (dest / "sources.json").write_text(
        json.dumps(dict(inputs=inputs, schedule=schedule), indent=2) + "\n"
    )
    samples = await archives(Path("runs/flash-delivery-01"), table)
    write(dest / "samples.csv", samples)
    rtc_rows = []
    async with Lab() as lab:
        for case, buffered, delay in schedule:
            result = await decoded(lab, out, case, buffered, delay)
            rtc_rows.append(result)
            print(case, buffered, delay, result["valid"], flush=True)
            write(out / "partial.csv", rtc_rows)
    write(dest / "rtc.csv", rtc_rows)
    if any(not r["valid"] for r in samples + rtc_rows) or inputs != {str(p): sha(p) for p in files}:
        raise RuntimeError("Check controls, received samples or sources")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("dest", type=Path)
    asyncio.run(run(**vars(parser.parse_args())))
