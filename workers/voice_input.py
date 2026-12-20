"""Cloud audio inputs. The primary stream owns turn boundaries and final text."""

import asyncio
import base64
import os
import time
from collections import deque

import aiohttp

from control.admission import Pressure
from workers.cloud import CLOUD_STT
from workers.common import STT_MODEL, STT_URL
from workers.vocabulary import vocabulary_terms
from workers.voice_streams import ProviderFault

TRANSCRIBE_URL = "wss://api.openai.com/v1/realtime?intent=transcription"
TRANSCRIBE = "gpt-live-transcribe"


def auth():
    return {"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]}


def transcription_config(delay):
    return dict(
        type="session.update",
        session=dict(
            type="transcription",
            audio={
                "input": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "transcription": {"model": TRANSCRIBE, "languages": ["en"], "delay": delay},
                    "turn_detection": None,
                }
            },
        ),
    )


class Input:
    """Share a bounded inbox. A stalled preview never delays primary input."""

    def __init__(self, session, trace, meter):
        self.session, self.trace, self.meter = session, trace, meter
        self.inbox = asyncio.Queue(96)
        self._idle_tail = 0
        self._wake = asyncio.Event()
        self._recheck = False
        self._hints = {}
        self._retiring = {}
        self.tasks = []
        self.sockets = []
        self.started = self.paid = self.count = 0
        self.failed = False
        self.on_failure = None
        self.permits = {}
        self.sent_bytes = {}
        self.renewed = 0.0

    def reserve(self):
        self.meter.reserve(self.provider, self.rate, self.model + " minute")
        self.paid += 60

    def tick(self, size):
        self.count += size
        now = time.monotonic()
        if self.permits and now - self.renewed > 25:
            for permit in self.permits.values():
                permit.pool.renew(permit)
            self.renewed = now
        while max(time.monotonic() - self.started, self.count / 32000) >= self.paid - 1:
            self.reserve()

    @staticmethod
    def empty_update(item):
        return (isinstance(item, dict) and item.get("event") == "Update"
                and item.get("transcript") in ("", None) and item.get("words") in ([], None))

    def recovery_blocked(self):
        # Queue order is FIFO. Only the uninterrupted tail of empty Updates
        # can be inert during a recovery. No control, hint or fault may hide
        # behind one. Keep the full queue intact for ordinary recognition.
        return self.failed or bool(self._hints) or self.inbox.qsize() > self._idle_tail

    def emit(self, item, source="primary"):
        if self.failed:
            return
        if source != "primary":
            if source not in {"local", "secondary"}:
                raise ValueError("Unrecognized preview source")
            # One latest transcript and one onset per optional recognizer.
            # Neither can take a control slot or block a manual endpoint.
            kind = item.get("event") == "start"
            key = (source, kind)
            if kind:
                self._hints.pop((source, False), None)
            self._hints.pop(key, None)
            self._hints[key] = (time.monotonic(), item)
        else:
            if self.inbox.full() and not isinstance(item, Exception):
                item = ProviderFault("recognition backpressure")
            if isinstance(item, Exception):
                # A terminal failure supersedes even an already queued final.
                # No preview, recheck or delayed primary message can revive it.
                self.failed = True
                self._hints.clear()
                self._recheck = False
                while not self.inbox.empty():
                    self.inbox.get_nowait()
            # Primary events overtake optional hints. A hint queued before
            # a resumption must not reappear as fresh evidence after it.
            if isinstance(item, dict) and item.get("event") in {"StartOfTurn", "EndOfTurn", "TurnResumed"}:
                self._hints.clear()
            self.inbox.put_nowait((source, item))
            self._idle_tail = min(self.inbox.qsize(), self._idle_tail + 1) if self.empty_update(item) else 0
        self._wake.set()
        if self.failed and self.on_failure:
            self.on_failure()

    def reconsider(self):
        """A private dependency changed. Never consume a primary control slot."""
        if not self.failed:
            self._recheck = True
            self._wake.set()

    async def receive(self):
        while self.inbox.empty():
            if self.failed:
                raise ProviderFault("recognition disconnected")
            if self._recheck:
                self._recheck = False
                return "recheck", None
            if self._hints:
                key = next(iter(self._hints))
                at, item = self._hints.pop(key)
                if time.monotonic() - at <= 0.25:
                    return key[0], item
                continue
            self._wake.clear()
            await self._wake.wait()
        source, item = self.inbox.get_nowait()
        if isinstance(item, Exception):
            self.failed = True  # Consuming the fault must never restore permission to speak.
            raise item
        return source, item

    async def _release(self, ws):
        permit = self.permits.pop(ws, None)
        certain = False
        try:
            # Close while the receive task is alive. Cancelling receive first
            # can make an abnormal 1006 look like a clean local shutdown.
            async with asyncio.timeout(1.5):
                await ws.close()
            certain = bool(ws.closed and ws.close_code == 1000 and ws.exception() is None)
        except (OSError, TimeoutError, aiohttp.ClientError):
            self.trace.log("recognition_close_uncertain")
        finally:
            if permit:
                permit.finish(certain=certain)

    def retire(self, ws):
        if ws not in self._retiring:
            self._retiring[ws] = asyncio.create_task(self._release(ws))
        return self._retiring[ws]

    async def close(self):
        await asyncio.gather(*(self.retire(ws) for ws in self.sockets), return_exceptions=True)
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.sent_bytes:
            self.trace.log(
                "recognition_usage",
                audio_ms=[n / 32 for n in self.sent_bytes.values()],
                elapsed_ms=round(1000 * (time.monotonic() - self.started)),
            )


class Flux(Input):
    model = CLOUD_STT
    provider = "deepgram"
    rate = 20_000
    offset_ms = 40
    end_confidence = 0.8

    def __init__(self, session, trace, meter, *, vocabulary=None):
        super().__init__(session, trace, meter)
        self.vocabulary = vocabulary_terms(vocabulary)
        self.preview = asyncio.Queue(12)
        self.preview_enabled = False
        self.primary = None
        self.turn = self.ended = self._requested_end = None
        self._paid_streams = {}
        self.secondary = None

    def tick(self, size):
        self.count += size
        now = time.monotonic()
        if now - self.renewed > 25:
            for ws, permit in list(self.permits.items()):
                if ws in self._retiring:
                    continue
                try:
                    permit.pool.renew(permit)
                except Pressure as error:
                    if ws is not self.primary:
                        self._disable("expired permit")
                        continue
                    raise ProviderFault("Recognition lease expired") from error
            self.renewed = now
        for ws, (model, start, covered) in self._paid_streams.items():
            if ws in self._retiring:
                continue
            # One authorization per admitted socket and minute. Keep totals
            # conservative for overrun and the in-flight microphone block.
            elapsed = max(now - start, (self.sent_bytes[ws] + size) / 32000)
            while elapsed >= covered - 1:
                self.meter.reserve(self.provider, self.rate, model + " minute")
                covered += 60
                self._paid_streams[ws] = (model, start, covered)

    async def _configure_vocabulary(self, ws):
        # The fresh socket has no reader or PCM yet. Never copy provider replies into the trace.
        start = time.monotonic()
        try:
            async with asyncio.timeout(3):
                await ws.send_json({"type": "Configure", "keyterms": list(self.vocabulary)})
                reply = await ws.receive_json()
        except (OSError, ValueError, TypeError, aiohttp.ClientError):
            reply = None
        confirmed = (
            isinstance(reply, dict)
            and reply.get("type") == "ConfigureSuccess"
            and reply.get("keyterms") == list(self.vocabulary)
            and reply.get("redact_usage", True) is True
        )
        self.trace.log(
            "stt_vocabulary", count=len(self.vocabulary), acknowledged=confirmed,
            elapsed_ms=round(1000 * (time.monotonic() - start)),
        )
        if not confirmed:
            raise ProviderFault("recognition vocabulary not confirmed")

    async def _socket(self, model, secondary):
        params = dict(
            model=model,
            encoding="linear16",
            sample_rate=16000,
            eot_threshold=self.end_confidence,
            eot_timeout_ms=1500,
        )
        if not secondary:
            params["eager_eot_threshold"] = 0.30
            if self.vocabulary is not None:
                params["redact_usage"] = "true"
        gate = getattr(self.meter, "admission", None)
        try:
            permit = gate.request("deepgram", optional=secondary) if gate else None
        except Pressure as exc:
            raise ProviderFault("recognition capacity") from exc
        try:
            self.meter.reserve(self.provider, self.rate, model + " minute")
        except BaseException:
            if permit:
                permit.finish(certain=True)
            raise
        start = time.monotonic()
        try:
            ws = await self.session.ws_connect(
                STT_URL,
                params=params,
                headers={"Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"]},
            )
        except BaseException:
            if permit:
                permit.finish(certain=False)
            raise
        if permit:
            self.permits[ws] = permit
        self.sent_bytes[ws] = 0
        self.sockets.append(ws)
        self._paid_streams[ws] = (model, start, 60)
        try:
            info = await ws.receive_json()
            if info.get("type") != "Connected":
                raise ProviderFault.category(info)
            if not secondary and self.vocabulary is not None:
                await self._configure_vocabulary(ws)
        except BaseException:
            await asyncio.shield(self.retire(ws))
            raise
        self.trace.log(
            "preview_connected" if secondary else "stt_connected",
            models=info.get("model_info") or info.get("models"),
            request_id=info.get("request_id"),
            offset_ms=0 if secondary else self.offset_ms,
            end_confidence=self.end_confidence,
        )
        if not secondary and self.offset_ms:
            await ws.send_bytes(bytes(32 * self.offset_ms))
            self.sent_bytes[ws] += 32 * self.offset_ms
        return ws

    async def start(self):
        self.started = time.monotonic()
        self.primary = await self._socket(self.model, False)
        self.tasks.append(asyncio.create_task(self._read(self.primary)))
        # Optional, independently paced recognition. Never block on a slow backup.
        try:
            async with asyncio.timeout(2.5):
                secondary = await self._socket(STT_MODEL, True)
        except (OSError, TimeoutError, ValueError, aiohttp.ClientError, ProviderFault) as exc:
            self.trace.log("preview_unavailable", kind=type(exc).__name__)
            return
        self.secondary = secondary
        self.preview_enabled = True
        self.tasks.append(asyncio.create_task(self._read(secondary, secondary=True)))
        self.tasks.append(asyncio.create_task(self._pump(secondary)))

    def _disable(self, reason):
        if self.preview_enabled:
            self.trace.log("preview_disconnected", reason=reason)
            self.preview_enabled = False
            if self.secondary is not None:
                self.retire(self.secondary)

    async def _pump(self, ws):
        try:
            while self.preview_enabled:
                frame = await self.preview.get()
                async with asyncio.timeout(0.5):
                    if self.preview_enabled:
                        await ws.send_bytes(frame)
                        self.sent_bytes[ws] += len(frame)
        except (TimeoutError, OSError, aiohttp.ClientError):
            self._disable("slow or disconnected")
        finally:
            await asyncio.shield(self.retire(ws))

    @staticmethod
    def _valid_preview(item):
        # Bad optional fields must never escape into the primary consumer.
        def confidence(value):
            return value is None or (type(value) in (int, float) and 0 <= value <= 1)

        words = item.get("words")
        return (
            isinstance(item["transcript"], str)
            and len(item["transcript"]) <= 4096
            and confidence(item.get("end_of_turn_confidence"))
            and (words is None or (
                isinstance(words, list)
                and all(isinstance(w, dict) and confidence(w.get("confidence")) for w in words)
            ))
        )

    async def _read(self, ws, secondary=False):
        error = ProviderFault("recognition disconnected")
        try:
            async for packet in ws:
                item = packet.json()
                if item.get("type") == "Error":
                    error = ProviderFault.category(item)
                    break
                if item.get("event") is None:
                    continue
                if secondary:
                    if self.preview_enabled and item.get("transcript"):
                        if not self._valid_preview(item):
                            self.trace.log("preview_dropped", reason="malformed")
                            continue
                        if item.get("words") is None:
                            item = dict(item, words=[])
                        self.emit(item, "secondary")
                else:
                    if item["event"] == "StartOfTurn":
                        self.turn = item.get("turn_index")
                    if item["event"] == "EndOfTurn":
                        self.ended = item.get("turn_index")
                    self.emit(item)
        except Exception as exc:
            # No reader failure may strand receive(). Cancellation during
            # normal teardown still propagates without a provider fault.
            self.trace.log("recognition_reader_failed", kind=type(exc).__name__, secondary=secondary)
        if secondary:
            self._disable("read")
        else:
            self.emit(error)

    async def send(self, pcm, **_):
        self.tick(len(pcm))
        async with asyncio.timeout(0.5):
            await self.primary.send_bytes(pcm)
            self.sent_bytes[self.primary] = self.sent_bytes.get(self.primary, 0) + len(pcm)
        if self.preview_enabled:
            try:
                self.preview.put_nowait(pcm)
            except asyncio.QueueFull:
                self._disable("backpressure")

    async def force(self, index):
        # The command carries no turn ID. Suppress any request overtaken by a
        # natural final, a new turn, or an unprocessed primary update.
        if (
            self.failed
            or index is None
            or self.turn != index
            or self.ended == index
            or self._requested_end == index
            or not self.inbox.empty()
        ):
            return False
        # Claim before yielding. TurnResumed can revise the text while the
        # socket write is pending. Another unaddressed command could end the
        # caller's next phrase. Uncertain sends also defer to a native final.
        self._requested_end = index
        async with asyncio.timeout(0.5):
            await self.primary.send_json({"type": "ForceEndTurn"})
        return not self.failed


class Transcription(Input):
    """Explicit OpenAI-only comparison. Manual acoustic endpoints, no ground truth."""

    model = TRANSCRIBE
    provider = "openai"
    rate = 20_000
    offset_ms = 0

    def __init__(self, session, trace, meter):
        super().__init__(session, trace, meter)
        from livekit import rtc

        self.resample = rtc.AudioResampler(16000, 24000, quality=rtc.AudioResamplerQuality.QUICK)
        self.preroll = deque(maxlen=12)
        self.talking = False
        self.serial = 0
        self.pending = deque()
        self.text = {}
        self.committed = {}
        self.deadlines = {}
        self.results = {}
        self.next_turn = 1
        self.active_at = 0

    async def start(self):
        self.reserve()
        self.started = time.monotonic()
        self.ws = await self.session.ws_connect(TRANSCRIBE_URL, headers=auth(), heartbeat=20)
        self.sockets.append(self.ws)
        await self.ws.send_json(transcription_config("minimal"))
        while True:
            packet = await self.ws.receive_json()
            if packet["type"] == "session.updated":
                break
            if packet["type"] == "error":
                raise ProviderFault.category(packet)
        self.trace.log("stt_connected", models=[self.model], offset_ms=0)
        self.tasks.append(asyncio.create_task(self._read()))

    commit_timeout = 5.0

    def _deadline(self, index):
        if index in self.deadlines:
            self.emit(ProviderFault("transcription commit timeout"))
            self.failed = True

    def _finish(self, index, text):
        """Only complete the oldest outstanding speech segment."""
        self.deadlines.pop(index).cancel()
        self.results[index] = text
        while self.next_turn in self.results:
            current = self.next_turn
            self.emit(
                dict(
                    event="EndOfTurn",
                    turn_index=current,
                    trigger="manual",
                    transcript=self.results.pop(current),
                )
            )
            self.next_turn += 1
            if self.next_turn <= self.serial:
                self.emit(dict(event="StartOfTurn", turn_index=self.next_turn))

    async def close(self):
        for timer in self.deadlines.values():
            timer.cancel()
        self.deadlines.clear()
        await super().close()

    async def _read(self):
        try:
            async for message in self.ws:
                event = message.json()
                kind = event["type"]
                if kind == "error" or kind.endswith(".failed"):
                    self.emit(ProviderFault.category(event))
                    return
                item = event.get("item_id")
                if kind == "input_audio_buffer.committed":
                    if not item or not self.pending or item in self.committed:
                        raise ValueError("Unexpected commit")
                    self.committed[item] = self.pending.popleft()
                if kind.endswith("input_audio_transcription.delta"):
                    if item is None or (item not in self.text and len(self.text) >= 5):
                        raise ValueError("Unexpected transcript")
                    self.text[item] = self.text.get(item, "") + event["delta"]
                    if len(self.text[item]) > 8192:
                        raise ValueError("Transcript too large")
                    # Live deltas may precede an item's commit. Until attribution
                    # is unambiguous, retain them privately without dispatch.
                    index = self.committed.get(item)
                    if index is None and self.talking and not self.pending:
                        index = self.serial
                    if index == self.next_turn:
                        self.emit(dict(event="Update", turn_index=index, transcript=self.text[item]))
                if kind.endswith("input_audio_transcription.completed"):
                    self.text.pop(item, None)
                    index = self.committed.pop(item)
                    self._finish(index, event["transcript"])
        except Exception as exc:
            self.trace.log("recognition_reader_failed", kind=type(exc).__name__, secondary=False)
        self.emit(ProviderFault("recognition disconnected"))

    async def send(self, pcm, *, floor, minimum):
        self.tick(len(pcm))
        payload = b"".join(bytes(f.data) for f in self.resample.push(bytearray(pcm)))
        if not self.talking:
            self.preroll.append(payload)
            if floor.voiced < 30:
                return
            self.active_at = floor.total
            self.talking = True
            self.serial += 1
            if self.serial == self.next_turn:
                self.emit(dict(event="StartOfTurn", turn_index=self.serial))
            payload = b"".join(self.preroll)
            self.preroll.clear()
        async with asyncio.timeout(0.6):
            await self.ws.send_json(
                dict(type="input_audio_buffer.append", audio=base64.b64encode(payload).decode("ascii"))
            )
            if floor.quiet >= max(240, minimum) or floor.total - self.active_at >= 25000:
                if self.serial - self.next_turn >= 4:
                    raise ProviderFault("recognition backpressure")
                self.pending.append(self.serial)
                self.deadlines[self.serial] = asyncio.get_running_loop().call_later(
                    self.commit_timeout, self._deadline, self.serial
                )
                await self.ws.send_json({"type": "input_audio_buffer.commit"})
                self.talking = False

    async def force(self, index):
        return False
