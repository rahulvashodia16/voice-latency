"""Fault-injected ElevenLabs transport check. No microphone, STT, LLM or latency score.

Use real Flash PCM and hold reads on selected sockets. Slow connections are a
controlled test, not a measurement of how often a provider is slow.
"""

import argparse
import asyncio
import time
import wave
from contextlib import closing
from pathlib import Path

from bench.marked_speech import plan
from bench.trial import durable, sha


def schedule():
    selected = [r for r in plan() if r["case"] in {"plain", "arithmetic"}]
    phases = [(0, True), (2500, False), (2500, True)]
    return [
        dict(text=row["text"], delay_ms=ms, enabled=on)
        for i, row in enumerate(selected)
        for ms, on in (phases if i % 2 == 0 else phases[::-1])
    ]


class DelayRead:
    """Hold only the incoming socket. No provider deadline or caller clock changes."""

    def __init__(self, socket, ms):
        self.socket = socket
        self.wait = ms / 1000
        self.first_write = None
        self.first_read = None

    @property
    def closed(self):
        return self.socket.closed

    async def send_json(self, data):
        await self.socket.send_json(data)
        if self.first_write is None:
            self.first_write = time.monotonic()

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await anext(self.socket)
        if self.first_read is None:
            self.first_read = time.monotonic()
            if self.wait and self.first_write:
                await asyncio.sleep(max(0, self.first_write + self.wait - time.monotonic()))
        return item

    async def close(self):
        return await self.socket.close()


class Link:
    def __init__(self, session, delay):
        self.session, self.delay = session, delay
        self.socket = None

    async def ws_connect(self, *args, **kwargs):
        if self.socket:
            raise RuntimeError("Unexpected second socket")
        self.socket = DelayRead(await self.session.ws_connect(*args, **kwargs), self.delay)
        return self.socket

    def post(self, *args, **kwargs):
        return self.session.post(*args, **kwargs)


class Count:
    turn = attempt = 1
    ended = False

    def __init__(self):
        self.events = []

    def log(self, event, **fields):
        self.events.append((event, time.monotonic()))

    def failure(self, error):
        self.log("failure")

    def count(self, key):
        return sum(name == key for name, _ in self.events)

    def first(self, key, start):
        return next((round((t - start) * 1000, 2) for name, t in self.events if name == key), None)


async def trial(row, path):
    import aiohttp

    from control.admission import RecordedMeter
    from workers.adaptive import Adaptive
    from workers.cloud import LEDGER

    text = row["text"]
    trace = Count()
    with closing(RecordedMeter(LEDGER, trace)) as meter:
        async with aiohttp.ClientSession() as http:
            link = Link(http, row["delay_ms"])
            agent = Adaptive(
                link,
                trace,
                {
                    "eagerness": "high",
                    "cloud_strategy": "assisted",
                    "experiment": {"recover_speech": row["enabled"]},
                },
                meter,
            )

            # Feed the same authorized fixture into the ordinary adaptive
            # synthesis path. Never connect the recognizer or text model.
            async def fixture(*args, **kwargs):
                yield text

            agent.tokens = fixture
            try:
                async with asyncio.timeout(20):
                    await agent.speech.start()
                    origin = time.monotonic()
                    request = "Read this text aloud."
                    agent.select(request)
                    agent.confirm()
                    answers = [a async for a in agent.reply(request)]
                    if len(answers) != 1 or answers[0].strip() != text:
                        raise RuntimeError("Invalid delivery input")
                    pcm = bytearray()
                    first = None
                    async for packet in agent.speak(answers[0]):
                        if first is None:
                            first = time.monotonic()
                        pcm.extend(packet)
                    if (
                        not pcm
                        or agent.final.voiced != 1
                        or any([True async for _ in agent.speak(answers[0])])
                    ):
                        raise RuntimeError("Missing or repeated delivery")
                    while agent.speech.channel.pending:
                        await asyncio.sleep(0.01)
                    await asyncio.gather(*tuple(agent.tasks))
                    if (
                        trace.count("failure")
                        or trace.count("release") != 1
                        or trace.count("speech_retry") > 1
                        or set(meter.ledger()) != {"elevenlabs"}
                    ):
                        raise RuntimeError("Unexpected synthesis attempts")
                    with wave.open(str(path), "wb") as dest:
                        dest.setnchannels(1)
                        dest.setsampwidth(2)
                        dest.setframerate(24000)
                        dest.writeframes(pcm)
                    observed = link.socket.first_read
                    return dict(
                        first_message_ms=round((observed - origin) * 1000, 2) if observed else None,
                        ready_ms=round((first - origin) * 1000, 2),
                        retry_ms=trace.first("speech_retry", origin),
                        used_http=bool(trace.count("speech_recovered")),
                        requests=trace.count("synthesis_input"),
                        released=trace.count("release"),
                        micros=meter.ledger()["elevenlabs"]["reserved"],
                        duration_ms=round(len(pcm) / 48, 2),
                        sha256=sha(path),
                    )
            finally:
                agent.clear()
                await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)
                await agent.speech.close()


async def run(folder, paid):
    offers = schedule()
    # Existing error recovery and HTTP standby share a single retry.
    print(
        len(offers),
        "phrases, at most",
        sum((len(r["text"]) + 2) * 360 for r in offers),
        "ElevenLabs micros",
    )
    if not paid:
        return
    from bench.paired import controller_lock
    from workers.cloud import LEDGER
    from workers.voice_output import Flash

    files = [
        Path(__file__),
        Path("bench/marked_speech.py"),
        *(
            Path("workers") / (n + ".py")
            for n in ("adaptive", "voice_recovery", "voice_output", "voice_streams")
        ),
    ]
    with controller_lock(LEDGER.parent):
        folder.mkdir(parents=True, exist_ok=False)
        with (folder / "plan.json").open("x") as f:
            durable(
                f,
                dict(
                    offers=offers,
                    model=Flash.model,
                    voice=Flash.voice,
                    sources={p.name: sha(p) for p in files},
                ),
            )
        with (folder / "offers.jsonl").open("x") as f:
            for i, row in enumerate(offers, 1):
                wav = folder / f"{i}.wav"
                durable(f, dict(index=i, **row, state="begin"))
                try:
                    result = await trial(row, wav)
                except Exception as exc:
                    durable(f, dict(index=i, **row, state="failed", error=type(exc).__name__))
                    raise RuntimeError("Voice recovery check failed, see local journal") from None
                durable(f, dict(index=i, **row, **result, state="recorded"))
                print(
                    i,
                    row["delay_ms"],
                    row["enabled"],
                    result["ready_ms"],
                    result["used_http"],
                    result["requests"],
                    result["micros"],
                    flush=True,
                )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(p.parse_args())))
