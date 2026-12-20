"""Exercise cancellation through the installed RTC binary and decoded remote track."""

import argparse
import asyncio
import json
import math
import secrets
import time
from contextlib import AsyncExitStack
from pathlib import Path

import numpy as np
import soundfile as sf
from livekit import rtc

from control.rooms import Lab

RATE = 24000
FREQ = {"sent": 500, "superseded": 1100, "next": 1800}


def tone(hz, ms):
    t = np.arange(round(ms * RATE / 1000)) / RATE
    return (np.sin(2 * math.pi * t * hz) * 7000).astype("<i2").tobytes()


def power(pcm, hz):
    samples = np.frombuffer(pcm, dtype="<i2")
    phasor = np.exp(-2j * np.pi * np.arange(len(samples)) * hz / RATE)
    return round(2 * abs((samples * phasor).mean()), 1)


async def attempt(lab, fenced, out, iteration, delay):
    name = ("guarded" if fenced else "raw") + f"-{iteration:02d}"
    room = "race-" + secrets.token_hex(5)
    sender, receiver = rtc.Room(), rtc.Room()
    source = rtc.AudioSource(RATE, 1, queue_size_ms=40)
    subscribed = asyncio.get_running_loop().create_future()
    records, samples, actions = [], [], []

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
        stream = await subscribed
        stack.push_async_callback(stream.aclose)
        origin = time.monotonic()

        def now():
            return round(1000 * (time.monotonic() - origin), 2)

        async def listen():
            async for e in stream:
                pcm = bytes(e.frame.data)
                records.append(dict(ms=now(), **{k: power(pcm, v) for k, v in FREQ.items()}))
                samples.append(pcm)

        listener = asyncio.create_task(listen())
        guard = None
        if fenced:
            from workers.playout import Destination

            guard = Destination(source, rtc.AudioSource.capture_frame, rtc.AudioSource.clear_queue)
            stack.push_async_callback(guard.close)

        async def put(pcm):
            frame = rtc.AudioFrame(pcm, RATE, 1, len(pcm) // 2)
            if guard:
                await guard.write(frame)
            else:
                await source.capture_frame(frame)

        try:
            await asyncio.sleep(0.20)
            for _ in range(20):
                await put(tone(500, 10))
            await source.wait_for_playout()
            await asyncio.sleep(0.08)
            # The high second marker begins 200 ms into a 520 ms submission.
            # Cutting at 30-70 ms leaves several queue lengths before it.
            started = now()
            task = asyncio.create_task(put(tone(500, 200) + tone(1100, 320)))
            await asyncio.sleep(delay / 1000)
            in_flight = not task.done()
            cut = now()
            if guard:
                guard.clear()
            else:
                source.clear_queue()
            if in_flight:
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await asyncio.sleep(0.60)
            replacement = now()
            for _ in range(18):
                await put(tone(1800, 10))
            await source.wait_for_playout()
            await asyncio.sleep(0.25)
            actions.append(
                dict(
                    started=started,
                    cut=cut,
                    requested_ms=delay,
                    in_flight=in_flight,
                    replacement=replacement,
                )
            )
        finally:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
    hits = {k: [r["ms"] for r in records if r[k] >= 1000] for k in FREQ}
    summary = dict(
        name=name,
        in_flight=in_flight,
        **{k: len(v) for k, v in hits.items()},
        last_old_relative_ms=round(max(hits["sent"] + hits["superseded"], default=cut) - cut, 1),
    )
    if samples:
        sf.write(out / (name + ".flac"), np.frombuffer(b"".join(samples), "<i2"), RATE, subtype="PCM_16")
    (out / (name + ".json")).write_text(
        json.dumps(dict(summary=summary, actions=actions, frames=records))
    )
    print(summary, flush=True)
    return summary


async def run(out, modes):
    out.mkdir(parents=True, exist_ok=False)
    async with Lab() as lab:
        results = [
            await attempt(lab, mode == "guarded", out, i, d)
            for i, d in enumerate((30, 50, 70), 1)
            for mode in modes
        ]
    if any(
        not r["in_flight"]
        or min(r["sent"], r["next"]) < 4
        or (r["name"].startswith("guarded") and r["superseded"])
        for r in results
    ):
        raise RuntimeError("Stale audio or invalid positive control")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--modes", nargs="+", choices=["raw", "guarded"], default=["raw", "guarded"])
    args = cli.parse_args()
    asyncio.run(run(args.out, args.modes))
