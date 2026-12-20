"""Run inside each worker environment. No provider client, room or physical audio."""

import asyncio
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from workers.adaptive import Adaptive, Audio, Draft


class Call(Adaptive):
    """Keep the production release, synthesis and history paths, using in-memory inputs."""

    phrases = ("The garden.", "Use the gate.")

    def __init__(self):
        spec = dict(
            cloud_strategy="adaptive", eagerness="high",
            experiment={"clarify_missed": True, "verify_missed": True},
        )
        with patch.dict(os.environ, OPENAI_API_KEY="unused", ELEVENLABS_API_KEY="unused"):
            super().__init__(None, MagicMock(live=True, ended=False), spec, None)
        self.playout = MagicMock()
        self.speech = MagicMock()
        self.speech.spare.return_value = False
        self.clear()

    async def _deltas(self, body, *, intent=False, retry_of=None, check=None):
        if intent:
            yield "1"
            return
        assert check is self.selected and check.check_sources and retry_of is None
        yield '{"parts":[]}'

    def invalid_turn(self):
        self.clear()
        self._mark_gap()
        question = "Which one did I choose?"
        self.select(question)
        self.confirm()
        return question

    def assert_rejected(self):
        self.trace.log.assert_any_call("source_check_rejected")
        self.trace.log.assert_any_call("verified_reply_withheld")
        self.trace.failure.assert_not_called()
        assert not self.answers() and not self.audio and not self.delivered
        assert self.final.claimed and self.final.memory_closed and not self.final.complete

    def next_turn(self):
        self.clear()
        question = "What else is open?"
        self.permission = True
        self.selected = self.drafts[question] = Draft(question, question)
        self.confirm()
        self.packet = (160 + self.epoch).to_bytes(2, "little") * 480
        for phrase in self.phrases:
            self.selected.phrases.put_nowait(phrase)
            buf = self.audio[phrase] = Audio(ready=True)
            buf.chunks.put_nowait(self.packet)
            buf.chunks.put_nowait(None)
        self.selected.phrases.put_nowait(None)
        return question

    def answers(self):
        return [h["content"].strip() for h in self.history if h["role"] == "assistant"]


async def livekit(interrupt):
    from livekit.agents import AgentSession
    from livekit.agents.voice import io

    from workers.livekit.agent import Desk
    from workers.livekit.local import CloudChat, Speaker

    audio = Call()
    held, play, fresh, old_done = (asyncio.Event() for _ in range(4))
    packets, messages, errors = [], [], []

    class Sink(io.AudioOutput):
        def __init__(self):
            super().__init__(label="in-memory", capabilities=io.AudioOutputCapabilities(pause=False))
            self.duration = 0.0

        async def capture_frame(self, frame):
            await super().capture_frame(frame)
            packets.append(bytes(frame.data))
            self.duration += frame.duration

        def flush(self):
            super().flush()
            if self.duration:
                self.on_playback_finished(playback_position=self.duration, interrupted=False)
                self.duration = 0.0

        def clear_buffer(self):
            super().flush()
            if self.duration:
                self.on_playback_finished(playback_position=0.0, interrupted=True)
                self.duration = 0.0

    class Delayed(Desk):
        async def llm_node(self, ctx, tools, model_settings):
            async for chunk in super().llm_node(ctx, tools, model_settings):
                yield chunk
            if getattr(model_settings, "voice_generation", None) not in (None, old_generation):
                fresh.set()

        async def tts_node(self, text, model_settings):
            generation = getattr(model_settings, "voice_generation", None)
            if generation is None:
                async for frame in super().tts_node(text, model_settings):
                    yield frame
                return
            old = generation == old_generation
            try:
                if old:
                    held.set()
                await play.wait()
                if not old:
                    await old_done.wait()
                async for frame in super().tts_node(text, model_settings):
                    yield frame
            finally:
                if old:
                    old_done.set()

    llm, speaker = CloudChat(audio), Speaker(audio)
    session = AgentSession(
        llm=llm, tts=speaker, vad=None, user_away_timeout=None,
        turn_handling=dict(turn_detection="manual", preemptive_generation=dict(enabled=False)),
    )
    session.output.audio = Sink()
    session.on("error", lambda e: errors.append(e))

    @session.on("conversation_item_added")
    def added(event):
        msg = event.item
        if msg.type == "message" and msg.role == "assistant":
            messages.append(msg)

    await session.start(Delayed(audio.trace, None, "live", local_prompt="Offline test."), record=False)
    try:
        old_generation = None
        rejected = session.generate_reply(user_input=audio.invalid_turn())
        await rejected.wait_for_playout()
        audio.assert_rejected()
        assert not errors and not packets and not fresh.is_set()
        question = audio.next_turn()
        old_generation = audio.generation
        first = session.generate_reply(user_input=question)
        await held.wait()
        if interrupt:
            session.interrupt()
        second = session.generate_reply(user_input=audio.next_turn())
        await fresh.wait()
        # Force the obsolete SDK task to ask for the same words first.
        assert list(audio.final.allowed) == list(audio.phrases)
        play.set()
        await first.wait_for_playout()
        await second.wait_for_playout()
        assert not errors, errors
        assert b"".join(packets) == audio.packet * len(audio.phrases)
        assert messages[-1].extra.get("voice_generation") == audio.generation
        for msg in messages:
            audio.remember(msg.text_content, msg.interrupted, generation=msg.extra.get("voice_generation"))
        assert audio.answers() == [" ".join(audio.phrases)]
    finally:
        play.set()
        await session.aclose()
        await llm.aclose()
        await speaker.aclose()


async def pipecat(interrupt):
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.frames import frames as F
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMAssistantAggregator
    from pipecat.processors.frame_processor import FrameProcessorSetup
    from pipecat.services.openai.llm import OpenAILLMService
    from pipecat.utils.asyncio.task_manager import TaskManager

    from workers.pipecat.local import Speaker, generation_hooks

    audio = Call()
    held, play, ready, opened, interrupted = (asyncio.Event() for _ in range(5))
    emitted, callbacks, done = (asyncio.Queue() for _ in range(3))
    packets, ids, errors, gates = [], [], [], []
    rejected = asyncio.Event()

    class Chat(OpenAILLMService):
        def create_client(self, **kwargs):
            return SimpleNamespace(close=AsyncMock())

        async def _process_context(self, context):
            text = context.get_messages()[-1]["content"]
            async for piece in audio.reply(text):
                await self._push_llm_text(piece)
            emitted.put_nowait(None)

    class Delayed(Speaker):
        async def run_tts(self, text, context_id):
            ids.append(context_id)
            if not held.is_set():
                held.set()
                await play.wait()
            async for frame in super().run_tts(text, context_id):
                yield frame

    chat, voice, assistant = Chat(), Delayed(audio), LLMAssistantAggregator(LLMContext([]))
    stopped = generation_hooks(chat, assistant)
    processors = [chat, voice, assistant]
    chat.link(voice)
    voice.link(assistant)
    clock = SystemClock()
    clock.start()
    setup = FrameProcessorSetup(
        clock=clock, task_manager=TaskManager(), pipeline_worker=SimpleNamespace(app_resources=None)
    )
    for processor in processors:
        await processor.setup(setup)
        processor.add_event_handler("on_error", lambda _, frame: errors.append(frame))

    @voice.event_handler("on_before_push_frame")
    def capture(_, frame):
        if isinstance(frame, F.TTSAudioRawFrame):
            packets.append(frame.audio)

    @assistant.event_handler("on_after_process_frame")
    def observe(_, frame):
        if isinstance(frame, F.StartFrame):
            ready.set()
        elif isinstance(frame, F.LLMFullResponseStartFrame):
            opened.set()
        elif isinstance(frame, F.InterruptionFrame):
            interrupted.set()
        elif isinstance(frame, F.LLMFullResponseEndFrame):
            rejected.set()

    @assistant.event_handler("on_assistant_turn_stopped")
    async def finish(_, message):
        if not message.content and not stopped.get() and not message.interrupted:
            return
        # Delay the callback itself, including its read of the generation.
        gate = asyncio.Event()
        gates.append(gate)
        callbacks.put_nowait((gate, message))
        await gate.wait()
        audio.remember(message.content, message.interrupted, generation=stopped.get())
        done.put_nowait(stopped.get())

    async def submit():
        context = LLMContext([{"role": "user", "content": audio.next_turn()}])
        await chat.queue_frame(F.LLMContextFrame(context))
        await emitted.get()

    async def resume(callback):
        callback[0].set()
        return await done.get()

    try:
        await chat.queue_frame(F.StartFrame())
        await ready.wait()
        context = LLMContext([{"role": "user", "content": audio.invalid_turn()}])
        await chat.queue_frame(F.LLMContextFrame(context))
        await emitted.get()
        await rejected.wait()
        audio.assert_rejected()
        assert not packets and not ids and not errors
        opened.clear()
        await submit()
        await held.wait()
        await opened.wait()
        if interrupt:
            await chat.push_frame(F.InterruptionFrame())
            await interrupted.wait()
        await submit()
        if not interrupt:
            assert not packets
            assert list(audio.final.allowed) == list(audio.phrases)
        play.set()
        stale, first = await callbacks.get(), await callbacks.get()
        assert ids[0] != ids[-1]
        assert packets == [audio.packet] * len(audio.phrases)
        assert not stale[1].content
        assert not interrupt or stale[1].interrupted
        assert first[1].content.strip() == " ".join(audio.phrases)
        assert not first[1].interrupted
        generation = audio.generation
        await submit()
        second = await callbacks.get()
        assert await resume(first) == generation
        assert await resume(stale) != audio.generation
        assert not audio.answers()
        assert await resume(second) == audio.generation
        assert audio.answers() == [" ".join(audio.phrases)]
        assert not errors, errors
    finally:
        play.set()
        for gate in gates:
            gate.set()
        for processor in processors:
            await processor.cleanup()


async def main(worker):
    run = {"livekit": livekit, "pipecat": pipecat}[worker]
    async with asyncio.timeout(10):
        await run(False)
        await run(True)
    print(f"{worker} passed local rejection, overlapping answers and interruption")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
