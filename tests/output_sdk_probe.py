"""Run both installed transports over synthetic PCM with no account, room or network."""

# ruff: noqa: E402
import asyncio
import json
import os
import sys
from array import array
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise RuntimeError("network disabled")
    if event == "open" and isinstance(args[0], (str, bytes)):
        if os.path.basename(os.fsdecode(args[0])).startswith(".env"):
            raise RuntimeError("credential files disabled")


if not sys.flags.isolated or any(k.endswith(("_KEY", "_SECRET", "_TOKEN")) for k in os.environ):
    raise RuntimeError("run via tests/test_output_sdk.py")
sys.addaudithook(offline)

from livekit import rtc

from workers.adaptive import Adaptive, Audio, Draft
from workers.playout import protect_playout

RATE = 24000
ASK = "What happens next?"
WORDS = ("Move ahead.", "Wait for the signal.")
ANSWER = " ".join(WORDS)
NATIVE_CAPTURE = rtc.AudioSource.capture_frame


class MemorySource:
    """Replace room-backed I/O below the actual playout guard."""

    def __init__(self, sample_rate, num_channels, queue_size_ms, loop=None):
        assert (sample_rate, num_channels, queue_size_ms) == (RATE, 1, 60)
        self.sample_rate, self.num_channels = sample_rate, num_channels
        self._ffi_handle = SimpleNamespace(disposed=False)
        self.packets = []
        self.queued_duration = 0.0
        self.attempts = self.submissions = 0
        self.resumed = False

    def instrument(self, mode, call):
        self.mode = mode
        self._ffi_handle.disposed = mode == "disposed"
        guarded = self.capture_frame

        async def forward(frame):
            self.submissions += 1
            if self.submissions == 1:
                # Between the SDK and protected destination. No terminal error.
                if mode == "skipped":
                    return
                if mode == "changed":
                    payload = bytearray(frame.data)
                    payload[-1] ^= 1
                    frame = rtc.AudioFrame(bytes(payload), RATE, 1, len(payload) // 2)
                if mode == "held":
                    call.playout.hold(pending=True)
                    task = asyncio.create_task(guarded(frame))
                    for _ in range(3):
                        await asyncio.sleep(0)
                    assert not task.done() and not self.packets
                    call.playout.resume()
                    self.resumed = True
                    await task
                    return
            await guarded(frame)

        self.capture_frame = forward

    async def capture_frame(self, frame):
        self.attempts += 1
        if self.mode == "disposed":
            # Exercise the real installed SDK's disposed handle branch.
            return await NATIVE_CAPTURE(self, frame)
        if self.mode == "refused" and self.attempts == 2:
            # Pipecat catches exactly this type of exception in publish_audio.
            raise RuntimeError("InvalidState")
        if self.mode in {"cleared", "queued"}:
            self.queued_duration = 0.047
        self.packets.append(bytes(frame.data))

    def clear_queue(self):
        self.queued_duration = 0.0

    async def wait_for_playout(self):
        if self.mode == "cleared":
            self.clear_queue()
        self.queued_duration = 0.0

    async def aclose(self):
        self._ffi_handle.disposed = True


class Call(Adaptive):
    def __init__(self, mode):
        self.trace = MagicMock(live=True, ended=False)
        self.epoch, self.history, self.tasks = 0, [], set()
        self.audio, self.drafts = {}, {}
        self.floor = SimpleNamespace(quiet=0, resumed=False, mark=lambda: None)
        self._gap_before = self._stall_timer = self.note_sounds = self.playout = None
        self.join_previews = self.clarify_missed = False
        self.max_drafts, self.strategy = 8, "assisted"
        self.speech = SimpleNamespace(spare=lambda: False)
        self.clear()
        self.mode, self.callback = mode, asyncio.Event()
        self.permission = True
        self.selected = self.drafts[ASK] = Draft(ASK, ASK)
        self.confirm()
        self.expected = bytearray()
        for i, word in enumerate(WORDS):
            self.selected.phrases.put_nowait(word)
            buf = self.audio[word] = Audio()
            # Long pre-roll, irregular lengths, distinct nonzero tails.
            body = array("h", [500 + (n * 17 + i) % 18031 for n in range(1491 + i)]).tobytes()
            self._queue_audio(word, buf, bytes(540) + body[:984])
            self._queue_audio(word, buf, body[984:])
            buf.chunks.put_nowait(None)
            self.expected.extend(bytes(384) + body)
        self.selected.phrases.put_nowait(None)

    def callback_received(self, text, interrupted, generation):
        assert not self.callback.is_set()
        assert " ".join(text.split()) == ANSWER and not interrupted and generation == self.generation
        assert self.final.complete and self.final.voiced == len(WORDS)
        self.remember(text, interrupted, generation=generation)
        self.callback.set()

    async def result(self, sink):
        await self.callback.wait()
        while self.tasks:
            await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
            await asyncio.sleep(0)
        pcm = b"".join(sink.packets)
        good = pcm.startswith(self.expected) and not any(pcm[len(self.expected) :])
        assert good == (self.mode in {"clean", "held", "cleared", "queued"})
        if self.mode == "held":
            assert sink.resumed
        if self.mode == "disposed":
            assert sink.attempts > 0 and not pcm
        if self.mode == "skipped":
            assert 0 < len(pcm) < len(self.expected)
        if self.mode == "refused":
            # An SDK chunk spans two native writes and may end in padding.
            # Only the first native write can have reached the destination.
            assert sink.attempts == 2, (sink.attempts, len(pcm))
            assert pcm == self.expected[: 2 * RATE // 100]
        return dict(
            mode=self.mode,
            callbacks=int(self.callback.is_set()),
            native_bytes=len(pcm),
            offered_bytes=len(self.expected),
            complete_samples=good,
            history=sum(e["role"] == "assistant" for e in self.history),
        )


async def livekit(call):
    from livekit.agents import AgentSession
    from livekit.agents.voice.room_io._output import _ParticipantAudioOutput

    from workers.livekit.agent import Desk, speech_session_options
    from workers.livekit.local import CloudChat, Speaker

    # Use the installed output's own byte stream, forwarding loop and drain.
    # An already subscribed synthetic sink replaces room publication.
    output = _ParticipantAudioOutput(None, sample_rate=RATE, num_channels=1, track_publish_options=None)
    output._audio_source.instrument(call.mode, call)
    output._subscribed_fut.set_result(None)
    output._forwarding_task = asyncio.create_task(output._forward_audio())
    llm, speaker = CloudChat(call), Speaker(call)
    session = AgentSession(
        llm=llm,
        tts=speaker,
        user_away_timeout=None,
        **speech_session_options({"cloud": True}),
        turn_handling=dict(turn_detection="manual", preemptive_generation=dict(enabled=False)),
    )
    session.output.audio = output
    errors = []
    session.on("error", errors.append)

    @session.on("conversation_item_added")
    def received(event):
        item = event.item
        if item.type == "message" and item.role == "assistant":
            call.callback_received(
                item.text_content, item.interrupted, (item.extra or {}).get("voice_generation")
            )

    try:
        await session.start(Desk(call.trace, None, "live", local_prompt="Offline."), record=False)
        reply = session.generate_reply(user_input=ASK)
        await reply.wait_for_playout()
        assert not errors, errors
        return await call.result(output._audio_source)
    finally:
        await session.aclose()
        await output.aclose()
        await llm.aclose()
        await speaker.aclose()


async def pipecat(call):
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.frames import frames as F
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMAssistantAggregator
    from pipecat.processors.frame_processor import FrameProcessor, FrameProcessorSetup
    from pipecat.transports.livekit.transport import (
        LiveKitOutputTransport,
        LiveKitParams,
        LiveKitTransportClient,
    )
    from pipecat.utils.asyncio.task_manager import TaskManager

    from workers.pipecat.local import Speaker, generation_hooks

    class Source(FrameProcessor):
        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            await self.push_frame(frame, direction)

    # Retain the installed publisher, including its disconnected and refused
    # paths. Substitute only the three operations that would join a room.
    class Client(LiveKitTransportClient):
        def __init__(self):
            self._connected = call.mode != "disconnected"
            self._audio_source = rtc.AudioSource(RATE, 1, queue_size_ms=120)
            self._audio_source.instrument(call.mode, call)
            self.setup, self.connect, self.disconnect = AsyncMock(), AsyncMock(), AsyncMock()

    client = Client()
    transport = LiveKitOutputTransport(
        SimpleNamespace(cleanup=AsyncMock()),
        client,
        LiveKitParams(
            audio_out_enabled=True,
            audio_out_sample_rate=RATE,
            audio_out_10ms_chunks=2,
            audio_out_queue_size_ms=120,
        ),
    )
    src, speaker = Source(), Speaker(call)
    assistant = LLMAssistantAggregator(LLMContext([]))
    processors = [src, speaker, transport, assistant]
    for left, right in zip(processors[:-1], processors[1:], strict=True):
        left.link(right)
    stopped = generation_hooks(src, assistant)
    ready = asyncio.Event()
    clock = SystemClock()
    clock.start()
    setup = FrameProcessorSetup(
        clock=clock, task_manager=TaskManager(), pipeline_worker=SimpleNamespace(app_resources=None)
    )

    @assistant.event_handler("on_after_process_frame")
    def observed(_, frame):
        if isinstance(frame, F.StartFrame):
            ready.set()

    @assistant.event_handler("on_assistant_turn_stopped")
    async def received(_, message):
        call.callback_received(message.content, message.interrupted, stopped.get())

    active, errors = [], []
    try:
        for processor in processors:
            processor.add_event_handler("on_error", lambda _, frame: errors.append(frame))
            await processor.setup(setup)
            active.append(processor)
        await src.queue_frame(F.StartFrame())
        await ready.wait()
        await src.push_frame(F.LLMFullResponseStartFrame())
        async for phrase in call.reply(ASK):
            await src.push_frame(F.LLMTextFrame(phrase))
        await src.push_frame(F.LLMFullResponseEndFrame())
        result = await call.result(client._audio_source)
        assert not errors, errors
        return result
    finally:
        for processor in active:
            await processor.cleanup()


async def main(worker):
    run = {"livekit": livekit, "pipecat": pipecat}[worker]
    modes = ["clean", "held", "queued", "cleared", "skipped", "changed", "disposed"]
    if worker == "pipecat":
        modes += ["refused", "disconnected"]
    for mode in modes:
        print(f"running {worker} {mode}", flush=True)
        call = Call(mode)
        with patch.object(rtc, "AudioSource", MemorySource):
            async with asyncio.timeout(5), protect_playout(call.trace) as call.playout:
                print(json.dumps(await run(call)), flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
