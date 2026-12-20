"""Terminal Flux input during real SDK recognition, synthesis and history callbacks.

Run via test_terminal_sdk.py, under the worker interpreter with an empty environment.
Only synthetic markers enter the in-memory writer. No room or device is created.
"""

# ruff: noqa: E402
import asyncio
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.bind"}:
        raise RuntimeError("network disabled")
    if event == "open" and isinstance(args[0], (str, bytes)):
        if os.path.basename(os.fsdecode(args[0])).startswith(".env"):
            raise RuntimeError("credential files disabled")


if not sys.flags.isolated or any(k.endswith(("_KEY", "_SECRET", "_TOKEN")) for k in os.environ):
    raise RuntimeError("run via tests/test_terminal_sdk.py with a clean environment")
sys.addaudithook(offline)

from livekit import rtc

from workers import adaptive
from workers.playout import Playout
from workers.voice_streams import ProviderFault

QUESTION = "Which train goes to the museum?"
ANSWER = "Take the local train."
HEAD = b"\x21\x04" * 960
TAIL = b"\x50\x05" * 480


def frame(data):
    return rtc.AudioFrame(data, 24000, 1, len(data) // 2)


class NoProvider:
    model = voice = "synthetic"

    def __init__(self, *args):
        self.channel = SimpleNamespace()
        self.pending = {}

    def spare(self):
        return False


class Call(adaptive.Adaptive):
    def __init__(self, strategy, phase):
        spec = dict(cloud_strategy=strategy, eagerness="high")
        with (
            patch.object(adaptive, "auth", dict),
            patch.object(adaptive, "Flash", NoProvider),
            patch.object(adaptive, "Channel", NoProvider),
        ):
            super().__init__(None, MagicMock(live=True, ended=False), spec, None)
        self.writer = self.input.primary = Mock(send_bytes=AsyncMock(), send_json=AsyncMock())
        self._begin = Mock(wraps=self._begin)
        self.phase = phase
        self.held, self.resume, self.captured = (asyncio.Event() for _ in range(3))
        self.writes, self.frames, self.callbacks, self.requests = [], [], [], []
        self.playout = Playout(self.capture, Mock(), self.trace)
        self.playout.authorize = Mock(wraps=self.playout.authorize)
        self.playout.interrupt = Mock(wraps=self.playout.interrupt)
        self.sink = self.playout.sink(object())

    def submit(self):
        self.floor.total, self.floor.quiet = 1600, 1200
        self.input.emit(dict(event="StartOfTurn", turn_index=1, transcript=""))
        self.input.emit(dict(event="EndOfTurn", turn_index=1, transcript=QUESTION))

    async def generate(self, draft, history):
        self.requests.append(draft.text)
        draft.has_token = True
        self.buffer = self.audio[ANSWER] = adaptive.Audio()
        self._queue_audio(ANSWER, self.buffer, HEAD)
        if self.phase != "midphrase":
            self.buffer.chunks.put_nowait(None)
        self._publish(draft, ANSWER)
        draft.phrases.put_nowait(None)
        self.input.reconsider()

    def speak(self, text):
        # Bind the real generator now. The SDK can advance it after revocation.
        bound = super().speak(text)

        async def delayed():
            if self.phase == "ready":
                self.held.set()
                await self.resume.wait()
            async for part in bound:
                yield part

        return delayed()

    async def write(self, packet):
        self.frames.append(bytes(packet.data))
        await self.sink.write(packet)

    async def capture(self, source, packet):
        self.writes.append(bytes(packet.data))
        self.captured.set()
        if self.phase == "midphrase":
            # Keep the first RTC quantum in flight until interruption invalidates
            # both the rest of the SDK frame and every queued writer ticket.
            await self.resume.wait()

    async def terminal(self):
        if self.phase == "ready":
            # A subsequent complete turn already queued behind the current
            # final must not launch a draft while the reader handles the fault.
            yield SimpleNamespace(json=lambda: dict(event="StartOfTurn", turn_index=2, transcript=""))
            yield SimpleNamespace(json=lambda: dict(event="EndOfTurn", turn_index=2, transcript=QUESTION))
        if self.phase == "midphrase":
            raise RuntimeError("synthetic reader failure")
        yield SimpleNamespace(json=lambda: {"type": "Error", "error": "synthetic"})

    async def fail(self):
        if self.phase == "ready":
            await self.held.wait()
            assert self.buffer.ready and not self.writes and not self.delivered
        elif self.phase == "midphrase":
            await self.captured.wait()
            assert self.delivered and not self.final.voiced
            # Put the stale tail ahead of clear()'s EOF on the same event-loop
            # turn. The waiting consumer cannot have seen the failure yet.
            self.buffer.chunks.put_nowait(TAIL)
        else:
            assert self.phase == "callback" and self.final.voiced == 1
            assert self.callbacks == [(ANSWER, False, self.generation)]
        assert self.final.claimed and self.final.complete and self.generation
        self.before = b"".join(self.writes)
        offered = self.sink.write(frame(TAIL))
        try:
            await self.input._read(self.terminal())
            # No loop yield between the synthetic failure and this check.
            assert self.input.failed and not self.generation and not self.permission
            assert self.playout.blocked and self.sink.blocked
            self.playout.interrupt.assert_called_once()
            self.input.emit(dict(event="StartOfTurn", turn_index=3, transcript=""))
            self.input.emit(dict(event="EndOfTurn", turn_index=3, transcript=QUESTION))
            self.input.emit(ProviderFault("duplicate terminal event"))
        finally:
            self.resume.set()
            await offered

    def check(self):
        raw = b"".join(self.writes)
        sdk = b"".join(self.frames)
        for text, interrupted, generation in self.callbacks:
            self.remember(text, interrupted, generation=generation)
        self._begin.assert_called_once()
        assert self.requests == [QUESTION] and not self.sink.outstanding
        self.trace.failure.assert_not_called()
        expected = [dict(role="user", content=QUESTION)]
        if self.phase == "clean":
            assert self.callbacks == [(ANSWER, False, self.generation)]
            assert raw == sdk == HEAD
            expected.append(dict(role="assistant", content=ANSWER))
            self.playout.interrupt.assert_not_called()
        else:
            assert raw == self.before and self.playout.blocked and self.sink.blocked
            assert not self.generation and not self.selected and not self.drafts and not self.audio
            self.playout.interrupt.assert_called_once()
            if self.phase == "ready":
                assert not (raw or sdk)
            elif self.phase == "midphrase":
                assert raw == HEAD[:480] and HEAD.startswith(sdk) and sdk.startswith(raw)
            else:
                assert raw == sdk == HEAD
        assert self.playout.authorize.call_count == int(self.phase != "ready")
        assert self.history == expected
        return dict(
            strategy=self.strategy, phase=self.phase, bytes=len(raw), callbacks=len(self.callbacks),
            history=len(self.history) - 1, authorized=self.playout.authorize.call_count,
        )


async def livekit(call):
    from livekit.agents import AgentSession, APIConnectOptions
    from livekit.agents.voice import io

    from workers.livekit.agent import Desk, speech_session_options
    from workers.livekit.local import CloudChat, Microphone, Speaker

    class Sink(io.AudioOutput):
        def __init__(self):
            super().__init__(label="memory", capabilities=io.AudioOutputCapabilities(pause=False))
            self.duration = 0.0

        async def capture_frame(self, packet):
            await super().capture_frame(packet)
            self.duration += packet.duration
            await call.write(packet)

        def flush(self, interrupted=False):
            super().flush()
            if self.duration:
                self.on_playback_finished(playback_position=self.duration, interrupted=interrupted)
                self.duration = 0.0

        def clear_buffer(self):
            self.flush(True)

    mic, llm, voice = Microphone(call), CloudChat(call), Speaker(call)
    session = AgentSession(
        llm=llm, tts=voice, user_away_timeout=None, **speech_session_options({"cloud": True}),
        turn_handling=dict(turn_detection="manual", preemptive_generation=dict(enabled=False)),
    )
    session.output.audio = Sink()
    errors, faults = [], []
    session.on("error", errors.append)
    mic.on("error", faults.append)

    @session.on("conversation_item_added")
    def added(event):
        item = event.item
        if item.type == "message" and item.role == "assistant":
            call.callbacks.append((
                (item.text_content or "").strip(), item.interrupted,
                (item.extra or {}).get("voice_generation"),
            ))

    stream = mic.stream(conn_options=APIConnectOptions(max_retry=0, timeout=1))
    try:
        await session.start(Desk(call.trace, None, "live", local_prompt="Offline test."), record=False)
        call.submit()
        assert (await anext(stream)).type.value == "start_of_speech"
        transcript = await anext(stream)
        assert transcript.type.value == "final_transcript"
        assert (await anext(stream)).type.value == "end_of_speech"
        reply = session.generate_reply(user_input=transcript.alternatives[0].text)
        if call.phase in {"ready", "midphrase"}:
            await call.fail()
        await reply.wait_for_playout()
        if call.phase == "callback":
            await call.fail()
        if call.phase != "clean":
            try:
                unexpected = await anext(stream)
            except ExceptionGroup as group:
                fault, = group.exceptions
                assert isinstance(fault, ProviderFault)
            else:
                raise AssertionError(f"Unexpected STT event {unexpected.type}")
            assert len(faults) == 1 and not faults[0].recoverable
        else:
            assert not faults
    finally:
        call.resume.set()
        await stream.aclose()
        await mic.aclose()
        await session.aclose()
        await llm.aclose()
        await voice.aclose()
    assert not errors, errors


async def pipecat(call):
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.frames import frames as F
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMAssistantAggregator
    from pipecat.processors.frame_processor import FrameProcessor, FrameProcessorSetup
    from pipecat.utils.asyncio.task_manager import TaskManager

    from workers.pipecat.local import Microphone, Speaker, generation_hooks

    started, opened, ended = (asyncio.Event() for _ in range(3))
    finals, errors, onsets = [], [], []

    class Source(FrameProcessor):
        async def process_frame(self, packet, direction):
            await super().process_frame(packet, direction)
            if isinstance(packet, F.ProposedUserStartedSpeakingFrame):
                onsets.append(packet)
            if isinstance(packet, F.TranscriptionFrame):
                finals.append((packet.text, packet.finalized))
                await self.push_frame(F.LLMFullResponseStartFrame())
                async for phrase in call.reply(packet.text):
                    await self.push_frame(F.LLMTextFrame(phrase))
                await self.push_frame(F.LLMFullResponseEndFrame())
            else:
                await self.push_frame(packet, direction)

    class Sink(FrameProcessor):
        async def process_frame(self, packet, direction):
            await super().process_frame(packet, direction)
            if isinstance(packet, F.TTSAudioRawFrame):
                await call.write(frame(packet.audio))
            await self.push_frame(packet, direction)

    mic, src, voice = Microphone(call), Source(), Speaker(call)
    assistant = LLMAssistantAggregator(LLMContext([]))
    stopped = generation_hooks(src, assistant)
    processors = [mic, src, voice, Sink(), assistant]
    for left, right in zip(processors[:-1], processors[1:], strict=True):
        left.link(right)
    clock = SystemClock()
    clock.start()
    setup = FrameProcessorSetup(
        clock=clock, task_manager=TaskManager(), pipeline_worker=SimpleNamespace(app_resources=None)
    )

    @assistant.event_handler("on_after_process_frame")
    def observe(_, packet):
        if isinstance(packet, F.StartFrame):
            started.set()
        elif isinstance(packet, F.LLMFullResponseStartFrame):
            opened.set()

    @assistant.event_handler("on_assistant_turn_stopped")
    async def answer(_, message):
        call.callbacks.append(((message.content or "").strip(), message.interrupted, stopped.get()))
        ended.set()

    active = []
    try:
        for proc in processors:
            proc.add_event_handler("on_error", lambda _, packet: errors.append(packet))
            await proc.setup(setup)
            active.append(proc)
        await mic.queue_frame(F.StartFrame())
        await started.wait()
        call.submit()
        await opened.wait()
        if call.phase in {"ready", "midphrase"}:
            await call.fail()
        await ended.wait()
        if call.phase == "callback":
            await call.fail()
        if call.phase != "clean":
            await mic.reader
    finally:
        call.resume.set()
        for proc in active:
            await proc.cleanup()
    assert len(onsets) == 1 and finals == [(QUESTION, True)]
    if call.phase == "clean":
        assert not errors
    else:
        fault, = errors
        assert fault.processor is mic and fault.fatal and isinstance(fault.exception, ProviderFault)


async def scenario(run, strategy, phase):
    call = Call(strategy, phase)
    try:
        await run(call)
        if phase != "clean":
            # A delayed SDK send and a fresh output submission after the
            # fatal recognition signal must both be inert.
            try:
                await call.send(bytes(640))
            except ProviderFault:
                pass
            call.writer.send_bytes.assert_not_awaited()
            call.writer.send_json.assert_not_awaited()
            await call.sink.write(frame(TAIL))
        return call.check()
    finally:
        call.clear()
        await asyncio.gather(*tuple(call.tasks), return_exceptions=True)
        await call.input.close()
        await call.sink.close()


async def main(worker):
    run = {"livekit": livekit, "pipecat": pipecat}[worker]
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda _, report: unhandled.append(report["message"]))
    for strategy in ("adaptive", "assisted"):
        for phase in ("clean", "ready", "midphrase", "callback"):
            print(f"running {worker} {strategy} {phase}", flush=True)
            async with asyncio.timeout(10):
                row = await scenario(run, strategy, phase)
                # Observe teardown before asyncio.run() can cancel leaked tasks.
                while pending := asyncio.all_tasks() - {asyncio.current_task()}:
                    _, left = await asyncio.wait(pending, timeout=1)
                    assert not left, [t.get_coro().__qualname__ for t in left]
                assert not unhandled, unhandled
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    unhandled = []
    asyncio.run(main(sys.argv[1]))
    assert not unhandled, unhandled
