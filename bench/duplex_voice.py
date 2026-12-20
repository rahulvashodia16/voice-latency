"""Private development-only full duplex voice connection.

Only ordinary notes and microphone packets enter the voice service. No question
labels, endpoint marks or expected text. The application owns any delegation
so every paid generation can be reserved separately. No tools or account access.
"""

import asyncio
import base64
import math
import re
import time
from contextlib import AsyncExitStack, aclosing, asynccontextmanager

import aiohttp
import numpy as np
from scipy.signal import firwin, lfilter

from control.rooms import finish_cleanup
from workers.answer import instructions
from workers.response_text import ResponseText
from workers.tiers import DEFAULT, charge, request_body
from workers.voice_input import auth
from workers.voice_streams import Channel

URL = "wss://api.openai.com/v1/live/sessions"
MODEL = "gpt-live-1.2"
VOICE = "marin"
RATE = 24_000
# Audio-only active session, no standby or discounts. USD millionths.
PER_MINUTE = 50_000
ACTIVE_LIMIT = 120
HELD_SECONDS = 180
MAX_REQUESTS = 8
STYLE = """You are on a voice call. Start silently and wait for the caller. Use English.
Give the shortest useful complete answer. Start directly with the fact, result, step or limitation. Include every requested part and its conditions. Speak values with units. Use supplied notes as evidence. Do not assume facts about a policy or claim actions or live access.
Backchannel policy: Listen silently. No greetings, filler, acknowledgments or restating the question. Never begin with a bare yes or no.
Interruption policy: Stop promptly for a correction. Let the caller finish and use the latest correction.
Delegation policy: Answer directly from the notes and conversation when sufficient. Delegate to the backend for calculations or reasoning you need help with. It has no tools. Wait silently for needed results. Ask only for essential missing information."""
FORMAT = {"type": "audio/pcm", "rate": RATE}


class LiveProblem(RuntimeError):
    """Only bounded diagnostic labels, never payloads or provider messages."""


def voice_config(notes, eagerness="high"):
    if type(notes) is not str or len(notes) > 600 or eagerness not in {"medium", "high"}:
        raise ValueError("Invalid call settings")
    return dict(
        model=MODEL,
        instructions=STYLE + ("\nCall notes:\n" + notes if notes else ""),
        speech_eagerness=eagerness,
        audio=dict(format=FORMAT, output=dict(voice=VOICE)),
        delegation=dict(type="client"),
    )


def confirm(info, expected):
    model = info["model"]
    if (
        not info.get("id")
        or not isinstance(model, str)
        or not (model == MODEL or model.startswith(MODEL + "-20"))
        or info["audio"]["format"] != FORMAT
        or info["audio"]["output"]["voice"] != VOICE
        or info.get("speech_eagerness") != expected["speech_eagerness"]
        or info["delegation"]["type"] != "client"
        or info.get("instructions") != expected["instructions"]
        or info.get("input")
    ):
        raise LiveProblem("unexpected_session")


def amount(seconds):
    if (
        type(seconds) not in (int, float)
        or not math.isfinite(seconds)
        or not 0 < seconds <= HELD_SECONDS
    ):
        raise LiveProblem("invalid_duration")
    return math.ceil(math.ceil(seconds) * PER_MINUTE / 60)


class AudioInput:
    """Continuous 16→24 kHz PCM16, causal low-pass, zero initial state."""

    def __init__(self):
        self.taps = 3 * firwin(97, 7600, fs=48000)
        self.memory = np.zeros(len(self.taps) - 1)

    def pcm(self, data):
        if not isinstance(data, bytes) or not data or len(data) % 320 or len(data) > 3200:
            raise LiveProblem("input_frame")
        x = np.frombuffer(data, dtype="<i2")
        up = np.zeros(len(x) * 3)
        up[::3] = x
        filtered, self.memory = lfilter(self.taps, [1.0], up, zi=self.memory)
        return np.clip(np.rint(filtered[::2]), -32768, 32767).astype("<i2").tobytes()


def code(event):
    label = (event.get("error") or {}).get("code")
    return label if isinstance(label, str) and re.fullmatch(r"[a-zA-Z_]{1,55}", label) else "unknown"


def seconds(event):
    value = event["usage"]["seconds"]
    amount(value)
    return value


def texts(history):
    # Preserve what was observed; never put a previous answer in a caller message.
    items = []
    for role, text in history:
        if role not in ("user", "assistant") or not isinstance(text, str):
            raise LiveProblem("bad_transcript")
        if items and items[-1]["role"] == role:
            items[-1]["content"] += text
        elif text:
            items.append(dict(role=role, content=text))
    if not items or not any(x["role"] == "user" and x["content"].strip() for x in items):
        return []
    if sum(len(x["content"]) for x in items) > 10_000:
        raise LiveProblem("voice_history_limit")
    return items


class LiveSession:
    def __init__(self, meter, records, notes, emit, log, eagerness):
        self.meter, self.records, self.notes, self.emit, self.log = meter, records, notes, emit, log
        self.config = voice_config(notes, eagerness)
        self.rate = AudioInput()
        self.history = []
        self.generation = 0
        self.backend = None
        self.jobs = set()
        self.ids = set()
        self.lease = None
        self.sid = None
        self.closing = False
        self.settled = False
        self.ws = self.reader = self.writer = self.timer = None
        self.outbox = asyncio.Queue(256)
        self.pending = 0
        self.recent = 0
        self.fault = None
        self.packets = 0
        self.sent = 0
        self.received = 0
        self.emitted = 0

    def mark(self, kind, **data):
        self.records.append(dict(kind=kind, ns=time.monotonic_ns(), **data))

    def stop_for_fault(self, label):
        if not self.fault:
            self.fault = label
            self.mark("failure", cause=label)
            self.log("provider_error")

    async def ask(self, delegation_id, revision, current):
        # No preset answers or external search. Changes to the caller transcript
        # revoke a pending answer, including while waiting for the write permit.
        supplied = [dict(role="system", content=instructions(self.notes)), *current]
        body = request_body(DEFAULT, supplied)
        status = {}

        def admitted():
            if self.closing or revision != self.generation:
                raise LiveProblem("stale_request")
            return charge(self.meter, body, lambda **kw: status.update(kw))

        output = ""
        try:
            async with asyncio.timeout(10):
                proof = ResponseText(body["model"])
                async with aclosing(self.backend.request(body, before_send=admitted)) as stream:
                    async for event in stream:
                        proof.observe(event)
                        if event["type"] == "response.output_text.delta":
                            output += event["delta"]
                            if len(output) > 4096:
                                raise LiveProblem("too_large")
                if not proof.completed or status.get("status") != "response.completed" or not output.strip():
                    raise LiveProblem("incomplete_backend")
                if not self.closing and revision == self.generation:
                    await self.ws.send_json(
                        dict(
                            type="session.commentary.append", delegation_id=delegation_id, content=output
                        )
                    )
                    self.mark("answered_delegation", **status)
                else:
                    self.mark("late_delegation")
        except Exception as error:
            if not self.closing and revision == self.generation:
                self.stop_for_fault("backend_" + type(error).__name__)
            else:
                self.mark("late_delegation")

    def delegate(self, item):
        uid = item["id"]
        if (
            not isinstance(uid, str)
            or not uid
            or uid in self.ids
            or item["target"] != "client"
            or len(self.ids) >= MAX_REQUESTS
        ):
            raise LiveProblem("unexpected_delegation")
        self.ids.add(uid)
        current = texts(self.history)
        if not current:
            self.mark("no_caller_context")
            return
        self.generation += 1
        task = asyncio.create_task(self.ask(uid, self.generation, current))
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)

    def accept(self, event):
        kind = event["type"]
        if kind == "session.output_audio.delta":
            raw = base64.b64decode(event["delta"], validate=True)
            if len(raw) % 2 or not raw or len(raw) > RATE * 4:
                raise LiveProblem("voice_frame")
            self.received += len(raw)
            if self.closing:
                if max(raw) and np.max(abs(np.frombuffer(raw, dtype="<i2").astype("i4"))) > 80:
                    self.mark("tail_audio", samples=len(raw) // 2)
                return
            if self.pending + len(raw) > RATE * 4 or self.outbox.full():
                raise LiveProblem("voice_backlog")
            self.pending += len(raw)
            self.outbox.put_nowait(raw)
        elif kind in {"session.input_transcript.delta", "session.output_transcript.delta"}:
            role = "user" if kind.startswith("session.input_") else "assistant"
            value = event["delta"]
            if not isinstance(value, str):
                raise LiveProblem("transcript_type")
            if role == "user" and value.strip():
                self.generation += 1
            self.history.append((role, value))
            self.mark(
                "transcript", role=role, text=value, start=event.get("start_ms"), end=event.get("end_ms")
            )
        elif kind == "session.delegation.created":
            self.mark("delegation")
            if not self.closing:
                self.delegate(event["delegation"])
        elif kind == "session.usage.updated":
            new = seconds(event)
            if new < self.recent:
                raise LiveProblem("usage_backwards")
            self.recent = new
        elif kind == "session.closed":
            info = event["session"]
            confirm(info, self.config)
            final = seconds(event)
            if (
                not self.closing
                or info["id"] != self.sid
                or event["reason"] != "close_requested"
                or final < self.recent
            ):
                raise LiveProblem("unverified_close")
            self.meter.settle_openai(self.row, self.held, amount(final))
            self.settled = True
            self.mark("settlement", seconds=final, micros=amount(final))
            return True
        elif kind == "error":
            raise LiveProblem("service_" + code(event))
        elif kind in ("session.started", "session.updated", "response.event"):
            raise LiveProblem("unexpected_configuration")
        else:
            self.mark("other", name=kind if re.fullmatch(r"[a-z_.]{1,64}", kind) else "unknown")
        return False

    async def listen(self):
        try:
            while not self.accept(await self.ws.receive_json()):
                pass
        except Exception as exc:
            label = str(exc) if isinstance(exc, LiveProblem) else type(exc).__name__
            self.stop_for_fault(label)

    async def forward(self):
        try:
            while True:
                block = await self.outbox.get()
                try:
                    if not self.emitted:
                        self.mark("first_return")
                    await self.emit(block)
                    self.emitted += len(block)
                finally:
                    self.pending -= len(block)
                    self.outbox.task_done()
        except Exception as exc:
            self.stop_for_fault("output_" + type(exc).__name__)

    async def send(self, block):
        if self.fault or self.closing or not self.sid or self.ws.closed:
            raise LiveProblem("session_not_ready")
        pcm = self.rate.pcm(block)
        await self.ws.send_json(
            dict(type="session.input_audio.append", audio=base64.b64encode(pcm).decode("ascii"))
        )
        self.sent += len(pcm)
        self.packets += 1

    async def expire(self):
        try:
            async with asyncio.timeout(ACTIVE_LIMIT):
                while True:
                    if self.lease is not None:
                        self.meter.admission.renew(self.lease)
                    await asyncio.sleep(15)
        except TimeoutError:
            self.stop_for_fault("local_deadline")
        except Exception:
            self.stop_for_fault("permit_expired")
        if not self.ws.closed:
            async with asyncio.timeout(4):
                await self.ws.close()

    async def start(self, ws):
        self.ws = ws
        self.held = amount(HELD_SECONDS)
        self.row = self.meter.reserve("openai", self.held, MODEL + " live audio")
        self.mark("reserve", held=self.held)
        self.timer = asyncio.create_task(self.expire())
        await ws.send_json(dict(type="session.start", session=self.config))
        event = await ws.receive_json()
        if event["type"] == "error":
            raise LiveProblem("service_" + code(event))
        if event["type"] != "session.started":
            raise LiveProblem("unexpected_start")
        confirm(event["session"], self.config)
        self.sid = event["session"]["id"]
        self.mark("ready", voice=VOICE, model=MODEL)
        self.writer = asyncio.create_task(self.forward())
        self.reader = asyncio.create_task(self.listen())

    async def finish(self):
        self.closing = True
        self.generation += 1
        try:
            if self.reader and not self.reader.done() and not self.ws.closed:
                try:
                    async with asyncio.timeout(15):
                        await self.ws.send_json(dict(type="session.close"))
                        await asyncio.shield(self.reader)
                except Exception as exc:
                    self.stop_for_fault("closing_" + type(exc).__name__)
        finally:
            owners = [t for t in (self.timer, self.reader, self.writer, *self.jobs) if t]
            for task in owners:
                task.cancel()
            await asyncio.gather(*owners, return_exceptions=True)
            self.mark(
                "stopped",
                packets=self.packets,
                sent=self.sent,
                received=self.received,
                emitted=self.emitted,
                waiting=self.outbox.qsize(),
                settled=self.settled,
            )


@asynccontextmanager
async def voice(meter, records, notes, emit, log, *, eagerness="high"):
    """One independent voice session. Each backend request has its own billing guard."""
    state = LiveSession(meter, records, notes, emit, log, eagerness)
    permit = state.lease = meter.admission.request("openai")
    try:
        async with AsyncExitStack() as stack:
            client = await stack.enter_async_context(
                aiohttp.ClientSession(trust_env=False, cookie_jar=aiohttp.DummyCookieJar())
            )
            try:
                async with asyncio.timeout(12):
                    backend = Channel(client, "openai", "wss://api.openai.com/v1/responses", auth())
                    backend.admission = meter.admission
                    state.backend = await stack.enter_async_context(backend)
                    ws = await stack.enter_async_context(
                        client.ws_connect(URL, headers=auth(), heartbeat=20, max_msg_size=2**20)
                    )
                    await state.start(ws)
                yield state.send
            finally:
                await finish_cleanup(state.finish())
            if state.fault or not state.settled:
                raise LiveProblem(state.fault or "no_terminal_usage")
    finally:
        permit.finish(certain=state.settled)
