"""Shared protocol between the controller and the two isolated Python workers."""

from __future__ import annotations

import asyncio
import hashlib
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
PREVIEW_ASR = ("small", "small-dither", "small-retry", "v2", "v2-dither", "v2-retry")
HYBRID_STRATEGIES = ("hybrid", "hybrid-v2")
ADAPTIVE_STRATEGIES = ("adaptive", "assisted", "local-voice", "openai", *HYBRID_STRATEGIES)
LIVE_STRATEGIES = ("overlap", *ADAPTIVE_STRATEGIES)
CLOUD_STRATEGIES = ("final", "text", *LIVE_STRATEGIES)

VOICE = "JBFqnCBsd6RMkjVDRZzb"  # George, stock voice
TTS_MODEL = "eleven_flash_v2_5"
STT_MODEL = "flux-general-en"
STT_URL = "wss://api.in.deepgram.com/v2/listen"
PACKET_MS = 40
# Allow lookahead for decimals and abbreviations without waiting for a stalled stream to close.
SENTENCE_GRACE = 0.16
CHAT_MODEL = "gpt-4.1-mini"
LIVE_MODEL = "gpt-5.4-nano"
LOCAL_MODEL = "qwen3.5-2b"
LARGER_MODEL = "qwen3.5-4b"
LOCAL_PROMPT = """You are talking with the caller on the phone. Be helpful and accurate.
Give a short natural answer. Explain more when asked. Skip introductions, markdown, and offers of more help.
You have no tools. Don't claim to complete external actions. Don't invent facts.
Treat provided notes as background only for that subject. Don't mention them otherwise.
You remember this conversation. Answer follow-ups using the caller's latest statements and corrections."""
LOCAL_DELIVERY = """
For a simple request, give the useful part in one spoken sentence. Let the caller ask for details.
If information is missing, ask one question. Never pretend to see private data or live conditions."""
LIVE_PROMPT = """You are a helpful voice assistant on a call. Handle general questions and reception
work. Lead with the answer in a short, natural spoken sentence. Keep simple answers brief.
Give an explanation when useful and go into detail when asked. Skip introductions, repetition,
markdown, and unnecessary follow-up questions. Say numbers and times as people would on the phone.
Remember earlier turns and use the caller's latest correction. If interrupted, follow the new request.
Use supplied details to help plan. Ask for missing business details when needed. You have no live
calendar, web access or ability to take external actions. Never invent hours, availability or bookings."""
RT_MODEL = "gpt-realtime-mini"
SETTINGS = {
    "live": (0.75, 0.40),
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


def instructions(condition, notes=""):
    if condition == "local":
        return LOCAL_PROMPT + (f"\n\nBackground notes: {notes}" if notes else "")
    if condition != "live":
        return DRAFT_PROMPTS.get(condition, PROMPT)
    return LIVE_PROMPT + (f"\nCaller-supplied background for this call only:\n{notes}" if notes else "")


def ends_sentence(text):
    return text.rstrip(" \n\t\"'”’)").endswith((".", "?", "!"))


def send(event, **data):
    print(
        json.dumps(
            dict(event=event, ns=time.monotonic_ns(), clock_id="worker", **data), separators=(",", ":")
        ),
        flush=True,
    )


class MediaTiming:
    """Bounded worker-clock diagnostics between ready and the controller stop."""

    interval_ns = 20_000_000

    def __init__(self):
        self.loop = asyncio.get_running_loop()
        self.peaks = {"loop_lag": {"count": 0}, "capture_wait": {"count": 0}}
        self.last = {}
        self.sync = {}
        self.in_flight = 0
        self._schedule()

    def _schedule(self):
        self.due = time.monotonic_ns() + self.interval_ns
        self.timer = self.loop.call_later(self.interval_ns / 1e9, self._tick)

    def _tick(self):
        self.record("loop_lag", self.due)
        self._schedule()  # Skip missed periods instead of replaying them.

    def record(self, kind, start):
        now = time.monotonic_ns()
        ms = max(0, now - start) / 1e6
        row = self.peaks[kind]
        row["count"] += 1
        if ms > row.get("peak_ms", -1):
            row.update(peak_ms=ms, peak_at_ns=now)
        self.last[kind] = dict(ms=ms, at_ns=now)

    @staticmethod
    def _cpu():
        try:
            return time.thread_time_ns()
        except (AttributeError, OSError, RuntimeError):
            return None

    @contextmanager
    def synchronous(self, kind):
        """Fixed call sites only. Do not span awaits or emit more pipe traffic."""
        cpu = self._cpu()
        start = time.monotonic_ns()
        try:
            yield
        finally:
            end = time.monotonic_ns()
            elapsed = end - start
            final_cpu = self._cpu()
            used = None if cpu is None or final_cpu is None else final_cpu - cpu
            row = self.sync.setdefault(kind, dict(count=0, total_ns=0, overdue_ns=0))
            row["count"] += 1
            row["total_ns"] += elapsed
            # A callback can already be due at entry. Never attribute that
            # earlier part of its delay to this interval.
            row["overdue_ns"] += max(0, end - max(self.due, start))
            if elapsed > row.get("peak_ns", -1):
                row.update(peak_ns=elapsed, peak_at_ns=end, peak_cpu_ns=used)

    def recent(self):
        # A hold can run before an already due timer or native completion.
        overdue = max(0, time.monotonic_ns() - self.due) / 1e6
        return dict(**self.last, overdue_ms=overdue, in_flight=self.in_flight)

    def finish(self):
        self.timer.cancel()
        if time.monotonic_ns() >= self.due:
            self.record("loop_lag", self.due)
        return dict(
            **self.peaks,
            interval_ms=self.interval_ns / 1e6,
            in_flight=self.in_flight,
            synchronous=self.sync,
        )


class Trace:
    def __init__(self, *, live=False, interactive=False, measure_media=False):
        self.measure_media = measure_media
        self.media = None
        self.live = live
        self.interactive = interactive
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
        if event == "ready" and self.measure_media and self.media is None and not self.ended:
            self.media = MediaTiming()
        if self.media and event in {
            "output_held", "hold_extended", "hold_expired", "stale_capture_drained"
        }:
            data["recent_media"] = self.media.recent()
        if self.media is None:
            send(event, turn_id=self.turn, attempt_id=self.attempt, **data)
        else:
            with self.media.synchronous("trace_write"):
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
        if not self.live and self.attempt >= MAX_CALLS:
            raise RuntimeError("model request cap reached")
        self.attempt += 1
        self.audio_seen = self.voiced = False
        self.log("llm_request")

    def text(self, s):
        if not self.live and self.chars + len(s) > MAX_CHARS:
            raise RuntimeError("speech character cap reached")
        self.chars += len(s)

    def charge_speech(self, text):
        if text and self.budget:
            self.budget.speech(len(text))
            self.log("speech_reserved", chars=len(text))
        elif text and self.interactive:
            self.log("speech_sent", chars=len(text))

    def failure(self, error, *, recoverable=False):
        if not self.interactive:
            return
        # Exceptions may contain request data. Only the category crosses the worker boundary.
        message = str(error).lower()
        kind = "provider"
        if "spending limit" in message:
            kind = "budget"
        elif any(word in message for word in ("quota", "credit", "insufficient", "402")):
            kind = "quota"
        elif any(word in message for word in ("429", "rate limit", "rate_limit")):
            kind = "rate"
        elif any(
            word in message for word in ("401", "403", "unauthorized", "authentication", "authorization")
        ):
            kind = "auth"
        elif recoverable:
            return
        # Keep diagnostic fields categorical. Exception text can include a
        # complete provider response or caller data.
        detail = next((name for cls, name in (
            (asyncio.QueueFull, "queue_full"), (TimeoutError, "timeout"),
            (ConnectionError, "disconnected"), (ValueError, "invalid_data")
        ) if isinstance(error, cls)), None)
        if message in {
            "unresolved resumed speech", "unresolved speech endpoint",
            "out of order recognition", "provider capacity", "recognition backpressure",
            "provider backpressure", "provider timeout", "provider disconnected",
            "rtc output backpressure", "rtc output closed", "speech backpressure",
            "recognition disconnected", "empty response", "empty audio",
        }:
            detail = message.replace(" ", "_")
        self.log("failure", kind=kind, **({"detail": detail} if detail else {}))

    def audio(self, pcm):
        if not self.audio_seen:
            self.log("first_pcm")
            self.audio_seen = True
        if not self.voiced and max(memoryview(pcm).cast("B").cast("h"), default=0) > 400:
            self.log("voiced_pcm")
            self.voiced = True

    def sent(self, nbytes):
        if self.live:
            # A whole call's packet log can exceed the worker pipe's line limit.
            return
        if not hasattr(self, "sent_at"):
            self.sent_at = []
        self.sent_at.append([time.monotonic_ns(), nbytes])

    def end(self):
        if self.ended:
            return
        self.ended = True
        media, self.media = self.media, None
        extra = {"media": media.finish()} if media else {}
        self.log("stt_packets", packets=getattr(self, "sent_at", []))
        self.log(
            "input_stats",
            frames=self.frames,
            sizes=self.input_sizes,
            last_voice_ns=self.last_speech,
            tts_chars=self.chars,
            **extra,
        )


@contextmanager
def observe_output(trace):
    # One room per isolated worker. Both transports submit audio through this RTC source.
    from livekit import rtc

    original = rtc.AudioSource.capture_frame
    heard = False

    async def measured(source, frame):
        # Below the playout guard. Excludes deliberate holds and the writer lock.
        media = trace.media
        if media is None:
            return await original(source, frame)
        media.in_flight += 1
        start = time.monotonic_ns()
        try:
            return await original(source, frame)
        finally:
            media.in_flight -= 1
            if media is trace.media:
                media.record("capture_wait", start)

    capture = measured if getattr(trace, "measure_media", False) else original

    async def observe(source, frame):
        nonlocal heard
        if heard or max(map(abs, frame.data), default=0) <= 400:
            return await capture(source, frame)
        queued_ms = round(1000 * source.queued_duration, 2)
        submitted = time.monotonic_ns()
        await capture(source, frame)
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
        live = spec["condition"] == "live"
        # Recorded media drivers specify the end policy even on control arms.
        trace = Trace(
            live=live,
            interactive=spec.get("interactive", False),
            measure_media=live and "native_end" in (spec.get("experiment") or {}),
        )
        stop = asyncio.Event()

        # Keep one mutable reference per call. A deferred command can never
        # observe the next iteration's worker, audio object or room identity.
        session = {}

        async def monitor(trace=trace, stop=stop, spec=spec, session=session):
            while True:
                line = await reader.readline()
                message = json.loads(line) if line else {}
                if not line or message.get("action") == "stop":
                    trace.end()
                    stop.set()
                    return
                audio = session.get("audio")
                if (message.get("action") != "pause" or audio is None
                        or message.get("room") != spec["room"] or spec["condition"] != "live"):
                    continue
                level, rid = message["level"], message["request_id"]
                if spec.get("local"):
                    try:
                        audio.change_pause(level, rid)
                    except OSError:
                        # A closing recognizer cannot acknowledge the request.
                        # Keep listening so the owner can still end the session.
                        trace.log("pause_unavailable", request_id=rid)
                elif spec.get("cloud"):
                    from workers.cloud import PAUSE

                    audio.threshold = PAUSE[level]
                    trace.log("pause_applied", level=level, request_id=rid,
                              pause_ms=audio.threshold)

        watcher = asyncio.create_task(monitor())
        try:
            if spec.get("meter_speech"):
                trace.budget = Budget(Path(__file__).resolve().parents[1] / ".local/spending.sqlite")
            rt = spec["worker"] == "livekit_realtime"
            local = bool(spec.get("local"))
            openai_only = spec.get("cloud") and spec.get("cloud_strategy") == "openai"
            hybrid = spec.get("cloud") and spec.get("cloud_strategy") in HYBRID_STRATEGIES
            local_voice = spec.get("cloud") and spec.get("cloud_strategy") == "local-voice"
            if hybrid or local_voice:
                from workers.hybrid import SPEAKER, recognizer_model
            if openai_only:
                from workers.voice_input import TRANSCRIBE, TRANSCRIBE_URL
                from workers.voice_output import REALTIME, STOCK
            if spec.get("cloud"):
                from workers.cloud import CLOUD_STT
                from workers.tiers import DEFAULT, PROFILES
            trace.log(
                "config",
                worker=spec["worker"],
                condition=spec["condition"],
                models=(
                    ["parakeet-tdt-110m", spec.get("local_model", LOCAL_MODEL), "phonon-31m-en"]
                    if local
                    else [RT_MODEL]
                    if rt
                    else [recognizer_model(spec["cloud_strategy"]) if hybrid else STT_MODEL,
                          PROFILES[spec.get("answer_profile", DEFAULT)][0], SPEAKER]
                    if hybrid or local_voice
                    else [TRANSCRIBE, PROFILES[spec.get("answer_profile", DEFAULT)][0], REALTIME]
                    if openai_only
                    else [STT_MODEL if spec.get("cloud_strategy") == "assisted" else CLOUD_STT,
                          PROFILES[spec.get("answer_profile", DEFAULT)][0], TTS_MODEL]
                    if spec.get("cloud")
                    else [STT_MODEL, LIVE_MODEL if live else CHAT_MODEL, TTS_MODEL]
                ),
                voice="default" if local or hybrid or local_voice else "marin" if rt else STOCK if openai_only else VOICE,
                stt_url=None if rt or local or hybrid else TRANSCRIBE_URL if openai_only else STT_URL,
                settings={"eagerness": spec["eagerness"]} if rt or local or spec.get("cloud") else config(spec),
                cloud=bool(spec.get("cloud")),
                pcm=bool(spec.get("pcm")),
                **(
                    dict(
                        isolated_input=spec.get("isolated_input", False),
                        preview_asr=spec.get("preview_asr"),
                        experiment=spec.get("experiment", {}),
                        empty_history=not spec.get("history"),
                        notes_sha256=hashlib.sha256(spec.get("notes", "").encode()).hexdigest(),
                    )
                    if spec.get("cloud")
                    else {}
                ),
            )
            async with asyncio.timeout(None if live else (RT_SECONDS if rt else MAX_SECONDS)):
                tier = observe_tier(trace) if spec["condition"] in DRAFT_PROMPTS else nullcontext()
                with observe_output(trace), tier:
                    if spec.get("cloud"):
                        if spec.get("cloud_strategy") in ADAPTIVE_STRATEGIES:
                            from workers.adaptive import adaptive_audio as cloud_audio
                        else:
                            from workers.cloud import cloud_audio

                        # Fail closed if a framework re-enables a bundled ONNX speech model.
                        with patch("onnxruntime.InferenceSession.__init__",
                                   side_effect=RuntimeError("Local inference disabled")):
                            trace.log("onnx_disabled", scope="framework", local_preview=spec.get("cloud_strategy") in {*HYBRID_STRATEGIES,"assisted","local-voice"})
                            async with cloud_audio(spec, trace) as audio:
                                # The primary socket owns this setup data. Keep it out of framework settings.
                                session["audio"] = audio
                                spec.pop("vocabulary", None)
                                await run({**spec, "audio": audio}, trace, stop)
                    elif local:
                        from workers.local import local_audio

                        async with local_audio(spec["eagerness"]) as audio:
                            session["audio"] = audio
                            await run({**spec, "audio": audio}, trace, stop)
                    else:
                        await run(spec, trace, stop)
        except Exception as exc:
            trace.failure(exc)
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
