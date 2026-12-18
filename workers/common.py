"""Shared protocol between the controller and the two isolated Python workers."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import traceback
from contextlib import aclosing, contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from control.budget import Budget
from workers.quick import DRAFT_PROMPTS

PROMPT = """You run a fictional appointment desk. Give one direct spoken answer in ten words or less. Spell out numbers. Start with the answer. No greetings or filler.
If a request refers to an unspecified time or day (then, that, that one) without a previous offer, ONLY ask which day or time. Never assume the free slot. If a previous offer exists, confirm a clear acceptance with its day and time. Honor the last correction. Never claim an actual booking.
Hours are nine AM to five PM. The only free slot is Thursday at three PM."""
VOICE = "JBFqnCBsd6RMkjVDRZzb"  # George, stock voice
TTS_MODEL = "eleven_flash_v2_5"
STT_MODEL = "flux-general-en"
STT_URL = "wss://api.in.deepgram.com/v2/listen"
PACKET_MS = 40
CHAT_MODEL = "gpt-4.1-mini"
RT_MODEL = "gpt-realtime-mini"
SETTINGS = {
    "A": (0.70, None),
    "B1": (0.70, 0.60),
    "B2": (0.70, 0.40),
    "C1": (0.50, None),
    "C2": (0.90, None),
    "E": (0.70, 0.40),
    "F": (0.50, 0.40),
    "G": (0.50, 0.40),
    "H": (0.70, 0.40),
    "H5": (0.70, 0.40),
    "G5": (0.50, 0.40),
    "N": (0.50, None),
}
MAX_CALLS = 5
MAX_CHARS = 240
MAX_SECONDS = 35
RT_SECONDS = 25


def send(event, **data):
    print(
        json.dumps(
            dict(event=event, ns=time.monotonic_ns(), clock_id="worker", **data), separators=(",", ":")
        ),
        flush=True,
    )


class Trace:
    def __init__(self):
        self.turn = 0
        self.attempt = 0
        self.chars = 0
        self.receiving = False
        self.audio_seen = False
        self.voiced = False
        self.frames = 0
        self.input_sizes = {}
        self.last_speech = 0
        self.ended = False
        self.budget = None

    def log(self, event, **data):
        send(event, turn_id=self.turn, attempt_id=self.attempt, **data)

    def input(self, duration, pcm):
        self.frames += 1
        ms = round(duration * 1000, 1)
        self.input_sizes[str(ms)] = self.input_sizes.get(str(ms), 0) + 1
        if self.frames == 1:
            self.log("input_audio", frame_ms=ms)
        # Diagnostic only. No server-side subtraction enters the caller's score.
        if max(memoryview(pcm).cast("B").cast("h"), default=0) > 900:
            if not self.last_speech:
                self.log("input_voice")
            self.last_speech = time.monotonic_ns()

    def begin(self):
        if not self.receiving:
            self.turn += 1
            self.receiving = True
            self.log("speech_start")

    def request(self):
        if self.attempt >= MAX_CALLS:
            raise RuntimeError("model request cap reached")
        self.attempt += 1
        self.audio_seen = self.voiced = False
        self.log("llm_request")

    def text(self, s):
        if self.chars + len(s) > MAX_CHARS:
            raise RuntimeError("speech character cap reached")
        self.chars += len(s)

    def charge_speech(self, text):
        if text and self.budget:
            self.budget.speech(len(text))
            self.log("speech_reserved", chars=len(text))

    def audio(self, pcm):
        if not self.audio_seen:
            self.log("first_pcm")
            self.audio_seen = True
        if not self.voiced and max(memoryview(pcm).cast("B").cast("h"), default=0) > 400:
            self.log("voiced_pcm")
            self.voiced = True

    def sent(self, nbytes):
        if not hasattr(self, "sent_at"):
            self.sent_at = []
        self.sent_at.append([time.monotonic_ns(), nbytes])

    def end(self):
        if self.ended:
            return
        self.ended = True
        self.log("stt_packets", packets=getattr(self, "sent_at", []))
        self.log(
            "input_stats",
            frames=self.frames,
            sizes=self.input_sizes,
            last_voice_ns=self.last_speech,
            tts_chars=self.chars,
        )


@contextmanager
def observe_output(trace):
    # One room per isolated worker. Both transports submit audio through this RTC source.
    from livekit import rtc

    original = rtc.AudioSource.capture_frame
    heard = False

    async def observe(source, frame):
        nonlocal heard
        if heard or max(map(abs, frame.data), default=0) <= 400:
            return await original(source, frame)
        queued_ms = round(1000 * source.queued_duration, 2)
        submitted = time.monotonic_ns()
        await original(source, frame)
        heard = True
        trace.log("output_accepted", submitted_ns=submitted, queued_ms=queued_ms)

    with patch.object(rtc.AudioSource, "capture_frame", observe):
        yield


@contextmanager
def observe_tier(trace):
    """Record the tier the server actually returned, including any fallbacks."""
    from openai import AsyncStream

    original = AsyncStream.__aiter__

    async def observe(stream):
        seen = False
        async with aclosing(original(stream)) as chunks:
            async for chunk in chunks:
                if not seen and getattr(chunk, "service_tier", None):
                    seen = True
                    trace.log("model_tier", tier=chunk.service_tier, model=chunk.model)
                yield chunk

    with patch.object(AsyncStream, "__aiter__", observe):
        yield


def config(spec):
    final, early = SETTINGS[spec["condition"]]
    params = dict(model=STT_MODEL, eot_threshold=final, eot_timeout_ms=5000)
    if early is not None:
        params["eager_eot_threshold"] = early
    return params


async def serve(run):
    """One process per framework, one room at a time, reset all conversation state."""
    reader = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    send("boot")
    while raw := await reader.readline():
        spec = json.loads(raw)
        if spec.get("action") != "start":
            continue
        trace = Trace()
        stop = asyncio.Event()

        async def monitor(trace=trace, stop=stop):
            while True:
                line = await reader.readline()
                if not line or json.loads(line).get("action") == "stop":
                    trace.end()
                    stop.set()
                    return

        watcher = asyncio.create_task(monitor())
        try:
            if spec.get("meter_speech"):
                trace.budget = Budget(Path(__file__).resolve().parents[1] / ".local/spending.sqlite")
            rt = spec["worker"] == "livekit_realtime"
            trace.log(
                "config",
                worker=spec["worker"],
                condition=spec["condition"],
                models=([RT_MODEL] if rt else [STT_MODEL, CHAT_MODEL, TTS_MODEL]),
                voice="marin" if rt else VOICE,
                stt_url=None if rt else STT_URL,
                settings={"eagerness": spec["eagerness"]} if rt else config(spec),
            )
            async with asyncio.timeout(RT_SECONDS if rt else MAX_SECONDS):
                tier = observe_tier(trace) if spec["condition"] in DRAFT_PROMPTS else nullcontext()
                with observe_output(trace), tier:
                    await run(spec, trace, stop)
        except Exception as exc:
            # Avoid provider responses and tokens in the published event stream.
            location = [
                Path(f.filename).name + ":" + str(f.lineno)
                for f in traceback.extract_tb(exc.__traceback__)[-5:]
            ]
            trace.log("error", kind=type(exc).__name__, location=location)
            if os.environ.get("VOICE_DEBUG") == "1":
                traceback.print_exc(file=sys.stderr)
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            trace.end()
            if trace.budget:
                trace.budget.close()
            send("done")
