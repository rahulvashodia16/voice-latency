"""Offline Pipecat timeout/producer collision, intended for the worker's CPython 3.12.

Use an empty environment and -I -B. Only the synthetic packet delivery is scheduled.
The baseline leaves SDK queue reads, timeout callbacks and frame processing intact.
The comparison retries an expired get ONLY if the same queue now contains data.
"""

# ruff: noqa: E402
# Install the network guard before importing worker dependencies.
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise RuntimeError("offline probe disallows network access")


sys.addaudithook(deny_network)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loguru import logger

logger.remove()
from pipecat.clocks.system_clock import SystemClock
from pipecat.frames import frames as F
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMAssistantAggregator
from pipecat.processors.frame_processor import FrameProcessor, FrameProcessorSetup
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import TransportParams
from pipecat.utils.asyncio.task_manager import TaskManager
from pipecat.utils.context.audio_context_manager import AudioContextManager

from workers.adaptive import Adaptive, Audio, Draft
from workers.pipecat.local import PlaybackContexts, Speaker, generation_hooks

RATE = 24_000
TEXT = "Synthetic reply."
QUERY = "Synthetic request."


class Fixture(Adaptive):
    """No SDK clients. Preserve production confirmation, release, generation and history."""

    def __init__(self):
        self.trace = SimpleNamespace(log=lambda *a, **kw: None, ended=False)
        self.epoch, self.history, self.tasks = 0, [], set()
        self.audio, self.drafts = {}, {}
        self.floor = SimpleNamespace(quiet=0, resumed=False, mark=lambda: None)
        self._gap_before = self._stall_timer = self.note_sounds = self.playout = None
        self.join_previews = self.clarify_missed = False
        self.max_drafts, self.strategy = 8, "adaptive"
        self.speech = SimpleNamespace(spare=lambda: False)
        self.clear()  # generation must be readable when Speaker detects the adapter.

    def turn(self):
        self.clear()
        self.permission = True
        self.selected = self.drafts[QUERY] = Draft(QUERY, QUERY)
        self.confirm()
        self.selected.phrases.put_nowait(TEXT)
        self.selected.phrases.put_nowait(None)
        self.audio[TEXT] = Audio()
        return self.audio[TEXT]


class Source(FrameProcessor):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)


class MemoryOutput(BaseOutputTransport):
    def __init__(self):
        super().__init__(
            TransportParams(
                audio_out_enabled=True,
                audio_out_10ms_chunks=2,
                audio_out_sample_rate=RATE,
            )
        )
        self.written = []
        self.ready = asyncio.Event()

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)
        self.ready.set()

    async def write_audio_frame(self, frame):
        self.written.append(bytes(frame.audio))
        return True


async def probe(mode, retry):
    call = Fixture()
    src, speaker, sink = Source(), Speaker(call), MemoryOutput()
    assert speaker.binding is not None
    assert type(speaker._audio_context_manager) is PlaybackContexts
    rechecks = []
    call.trace.log = lambda event, **fields: (
        rechecks.append(fields["queued"]) if event == "playback_queue_recheck" else None
    )
    if not retry:
        speaker._audio_context_manager = AudioContextManager()
    assistant = LLMAssistantAggregator(LLMContext([]))
    processors = [src, speaker, sink, assistant]
    for left, right in zip(processors[:-1], processors[1:], strict=True):
        left.link(right)
    stopped = generation_hooks(src, assistant)
    clock = SystemClock()
    clock.start()
    setup = FrameProcessorSetup(
        clock=clock,
        task_manager=TaskManager(),
        pipeline_worker=SimpleNamespace(app_resources=None),
        enable_metrics=True,
        enable_usage_metrics=True,
    )
    answers, errors, sent, reads, appends = asyncio.Queue(), [], [], [], []
    ready, cut, waiting, opened = (asyncio.Event() for _ in range(4))
    loop = asyncio.get_running_loop()
    for proc in processors:
        await proc.setup(setup)

    def on_error(proc, frame):
        errors.append(
            dict(
                stage=type(proc).__name__,
                fatal=bool(frame.fatal),
                category=frame.category.name if frame.category else None,
                zero_audio=frame.error.endswith("completed with no audio"),
            )
        )

    for proc in processors:
        proc.add_event_handler("on_error", on_error)

    @assistant.event_handler("on_after_process_frame")
    def observed(proc, frame):
        if isinstance(frame, F.StartFrame):
            ready.set()
        if isinstance(frame, F.LLMFullResponseStartFrame):
            opened.set()
        if isinstance(frame, F.InterruptionFrame):
            cut.set()

    @assistant.event_handler("on_assistant_turn_stopped")
    async def answer(proc, message):
        call.remember(message.content, message.interrupted, generation=stopped.get())
        answers.put_nowait((message.content.strip(), message.interrupted))

    armed = fired = False

    @speaker.event_handler("on_before_push_frame")
    def observe(proc, frame):
        nonlocal armed
        if isinstance(frame, F.TTSAudioRawFrame):
            sent.append(bytes(frame.audio))
        trigger = F.TTSAudioRawFrame if mode == "tail" else F.TTSStartedFrame
        if isinstance(frame, trigger) and not fired:
            armed = True

    # Small non-silent signed PCM markers, with a sub-chunk tail that must survive.
    # The opening is now private until ten milliseconds after onset. Keep
    # the seven-millisecond first packet and finish it in a second delivery.
    prefix = b"\x01\x03" * (RATE // 100) if mode == "tail" else b""
    body = b"\x02\x03" * (RATE * 43 // 1000)
    fresh = b"\x03\x03" * (RATE * 21 // 1000)
    old = call.turn()
    if prefix:
        split = 2 * RATE * 7 // 1000
        call._queue_audio(TEXT, old, prefix[:split])
        assert not old.ready and old.chunks.empty()
        call._queue_audio(TEXT, old, prefix[split:])
        assert old.ready and old.chunks.qsize() == 1

    def deliver():
        if mode != "empty":
            call._queue_audio(TEXT, old, body)
        old.chunks.put_nowait(None)

    manager = speaker._audio_context_manager
    read, append, schedule = manager.get, manager.append, loop.call_at

    async def record_append(cid, item):
        await append(cid, item)
        if isinstance(item, F.TTSAudioRawFrame):
            appends.append(len(item.audio))

    async def record_get(context_id, timeout):
        nonlocal fired
        queue = manager._contexts[context_id]
        task = asyncio.current_task()

        def order_timer(when, callback, *args, **kwargs):
            nonlocal fired
            if (
                asyncio.current_task() is not task
                or fired
                or not armed
                or not queue.empty()
                or getattr(callback, "__name__", "") != "_on_timeout"
            ):
                return schedule(when, callback, *args, **kwargs)
            fired = True
            waiting.set()
            if mode in ("edge", "tail"):
                # One event-loop iteration: wake the producer, then run the actual
                # asyncio deadline. Both tasks are ready before either can resume.
                def collision():
                    deliver()
                    callback(*args)

                return schedule(when, collision, **kwargs)
            if mode != "interrupt":
                delay = timeout / 3 if mode == "late" else -timeout / 2
                schedule(when + delay, deliver)
            return schedule(when, callback, *args, **kwargs)

        if armed and not fired:
            loop.call_at = order_timer
        try:
            return await read(context_id, timeout)
        except TimeoutError:
            same = manager._contexts.get(context_id) is queue
            reads.append(
                dict(
                    queued=queue.qsize(),
                    same=same,
                    busy=context_id in speaker._synthesizing_context_ids,
                    pcm_appended=len(appends),
                    pcm_pushed=len(sent),
                )
            )
            raise
        finally:
            if loop.call_at is order_timer:
                loop.call_at = schedule

    manager.get, manager.append = record_get, record_append

    async def emit():
        await src.push_frame(F.LLMFullResponseStartFrame())
        async for phrase in call.reply(QUERY):
            await src.push_frame(F.LLMTextFrame(phrase))
        await src.push_frame(F.LLMFullResponseEndFrame())

    def padded(packet):
        return packet + bytes(-len(packet) % sink.audio_chunk_size)

    try:
        await src.queue_frame(F.StartFrame())
        await ready.wait()
        await sink.ready.wait()
        await emit()
        await waiting.wait()
        if mode == "interrupt":
            await opened.wait()
            await src.push_frame(F.InterruptionFrame())
            await cut.wait()
            deliver()
        text, interrupted = await answers.get()
        raw = b"".join(sent)
        written = b"".join(sink.written)
        history = sum(h["role"] == "assistant" for h in call.history)
        result = dict(
            mode=mode,
            recheck=retry,
            timeout=speaker._stop_frame_timeout_s,
            reads=reads,
            rechecks=rechecks,
            pcm_appended=sum(appends),
            pcm_pushed=len(raw),
            sink_bytes=len(written),
            voiced=call.final.voiced,
            history=history,
            answer=bool(text),
            interrupted=interrupted,
            errors=list(errors),
        )
        print(json.dumps(result), flush=True)
        if retry and mode in ("edge", "tail"):
            assert len(rechecks) == 1 and rechecks[0] > 0
        else:
            assert not rechecks
        if mode in ("interrupt", "empty"):
            assert not (raw or written or history or text)
            assert interrupted == (mode == "interrupt")
            assert bool(errors) == (mode == "empty")
            if errors:
                assert errors[0]["zero_audio"] and not errors[0]["fatal"]
        elif retry or mode in ("early", "late"):
            assert raw == prefix + body and written == padded(raw)
            assert text == TEXT and history == 1 and not interrupted and not errors
        else:
            assert any(r["same"] and r["queued"] and not r["busy"] for r in reads), reads
            assert sum(appends) == len(prefix + body) and call.final.voiced == 1
            assert raw == prefix and written == padded(raw)
            assert all(e["zero_audio"] and not e["fatal"] for e in errors)
        # An equal-text follow-up must still succeed on its own generation.
        sent.clear()
        sink.written.clear()
        errors.clear()
        new = call.turn()
        call._queue_audio(TEXT, new, fresh)
        new.chunks.put_nowait(None)
        await emit()
        assert await answers.get() == (TEXT, False)
        assert b"".join(sent) == fresh and b"".join(sink.written) == padded(fresh)
        assert sum(h["role"] == "assistant" for h in call.history) == history + 1
        assert not errors
    finally:
        loop.call_at = schedule
        for proc in processors:
            await proc.cleanup()


async def verify_retirement():
    # Reusing a text label or context ID cannot authorize a timeout
    # recheck against a replacement queue. Cancellation stays visible.
    from unittest.mock import patch

    for outcome in ("replaced", "removed", "cancelled", "idle"):
        rechecks = []
        trace = SimpleNamespace(log=lambda *a, items=rechecks, **kw: items.append(kw))
        manager = PlaybackContexts(trace)
        await manager.create("sample")
        old = manager._contexts["sample"]
        fresh = object()

        async def expired(instance, context, timeout, *, outcome=outcome, fresh=fresh, old=old):
            if outcome == "cancelled":
                await instance.append(context, fresh)
                raise asyncio.CancelledError
            if outcome != "idle":
                old.put_nowait(object())
                instance.remove(context)
                if outcome == "replaced":
                    await instance.create(context)
                    await instance.append(context, fresh)
            raise TimeoutError

        with patch.object(AudioContextManager, "get", expired):
            try:
                await manager.get("sample", 0.2)
            except (TimeoutError, asyncio.CancelledError) as e:
                assert isinstance(e, asyncio.CancelledError) == (outcome == "cancelled")
            else:
                raise AssertionError("Swallowed queue termination")
        assert not rechecks
        if outcome in ("replaced", "cancelled"):
            assert await manager.get("sample", 0.2) is fresh
    manager = PlaybackContexts(None)
    await manager.create("sample")
    manager.keepalive("sample")
    await manager.append("sample", None)
    assert await manager.get("sample", 0.2) is None


async def main():
    await verify_retirement()
    for mode in ("early", "late", "edge", "tail", "interrupt", "empty"):
        for recheck in (False, True):
            async with asyncio.timeout(4):
                await probe(mode, recheck)
    print("All control assertions and same-text follow-ups passed.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
