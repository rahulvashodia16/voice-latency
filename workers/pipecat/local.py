"""Streaming STT and TTS with Pipecat's user-turn and interruption handling."""

from contextlib import aclosing
from contextvars import ContextVar

from pipecat.frames import frames as F
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService
from pipecat.turns.eager_end_of_turn_mixin import EagerEndOfTurnSTTServiceMixin
from pipecat.utils.context.audio_context_manager import AudioContextManager
from pipecat.utils.text.base_text_aggregator import Aggregation, TextType
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator
from pipecat.utils.time import time_now_iso8601

from workers.local import DraftOrder, Phrases


def generation_hooks(llm, assistant):
    # Pipecat's assistant event has no context ID. The synchronous frame
    # hooks run in the task which creates the asynchronous event callback.
    emitted = ContextVar("voice_emitted", default=None)
    stopped = ContextVar("voice_stopped", default=None)

    @llm.event_handler("on_before_push_frame")
    def stamp(_, frame):
        if isinstance(frame, F.LLMFullResponseStartFrame):
            emitted.set(None)
        elif isinstance(frame, F.LLMTextFrame):
            emitted.set(getattr(frame.text, "generation", None))
            frame.metadata["voice_generation"] = emitted.get()
        elif isinstance(frame, F.LLMFullResponseEndFrame):
            frame.metadata["voice_generation"] = emitted.get()
            emitted.set(None)

    @assistant.event_handler("on_before_process_frame")
    def capture(_, frame):
        terminal = isinstance(frame, F.LLMFullResponseEndFrame)
        stopped.set(frame.metadata.get("voice_generation") if terminal else None)

    return stopped


class Microphone(EagerEndOfTurnSTTServiceMixin, STTService):
    def __init__(self, audio):
        super().__init__(
            settings=STTSettings(model=getattr(audio, "stt_model", "parakeet-tdt-110m"), language="en"),
            sample_rate=16000,
            enable_eager_end_of_turn=True,
        )
        self.audio = audio
        self.reader = None
        self.order = DraftOrder()
        for event in ("on_start_of_turn", "on_eager_end_of_turn", "on_turn_resumed", "on_end_of_turn"):
            self._register_event_handler(event)

    @property
    def supports_ttfs(self):
        return False

    def service_metadata_frame(self):
        frame = super().service_metadata_frame()
        frame.user_turn_strategies = self.eager_user_turn_strategies(enable_interruptions=True)
        return frame

    async def start(self, frame):
        await super().start(frame)
        self.reader = self.create_task(self.receive())

    async def cleanup(self):
        if self.reader:
            await self.cancel_task(self.reader)
        await super().cleanup()

    async def run_stt(self, audio):
        await self.audio.send(audio)
        yield None

    async def receive(self):
        try:
            async with aclosing(self.audio.events()) as stream:
                async for event, text in stream:
                    if event == "start":
                        await self.broadcast_frame(F.ProposedUserStartedSpeakingFrame)
                        await self._call_event_handler("on_start_of_turn", "")
                    elif event == "missed":
                        text.start()  # Single-use recovery ticket. Never a transcription frame.
                    elif event == "draft":
                        await self.order.submit(self._push_eager_end_of_turn, text, user_id=self._user_id)
                        await self._call_event_handler("on_eager_end_of_turn", text)
                    elif event == "resume":
                        if self.eager_end_of_turn_pending:
                            await self.order.cancel(self._cancel_eager_end_of_turn)
                        await self._call_event_handler("on_turn_resumed")
                    elif event == "end":
                        self._clear_eager_end_of_turn()
                        if text:
                            await self.push_frame(
                                F.TranscriptionFrame(text, self._user_id, time_now_iso8601(), finalized=True)
                            )
                        await self.broadcast_frame(F.ProposedUserStoppedSpeakingFrame)
                        await self._call_event_handler("on_end_of_turn", text)
        except Exception as exc:
            await self.push_error("Streaming recognition failed", exception=exc, fatal=True)


class Clauses(SimpleTextAggregator):
    def __init__(self, segments=Phrases):
        super().__init__()
        self.phrases = segments()

    async def aggregate(self, text):
        for phrase in self.phrases.feed(text):
            yield Aggregation(phrase, TextType.SENTENCE)

    async def flush(self):
        if last := self.phrases.flush():
            return Aggregation(last, TextType.SENTENCE)
        return None

    async def reset(self):
        self.phrases.flush()

    async def handle_interruption(self):
        await self.reset()


class PlaybackContexts(AudioContextManager):
    """Keep audio queued on the very same tick as the Pipecat 1.18 idle timeout."""

    def __init__(self, trace):
        super().__init__()
        self.trace = trace

    async def get(self, context_id, timeout):
        # Delegate to the SDK for keepalives, end markers and sample alignment.
        # A deadline can win wait_for even after its producer put PCM and
        # cleared the synthesizing flag. Never transfer a read to a new queue.
        queue = self._contexts[context_id]
        while True:
            try:
                return await super().get(context_id, timeout)
            except TimeoutError:
                if (
                    timeout <= 0
                    or self._contexts.get(context_id) is not queue
                    or queue.empty()
                ):
                    raise
                if self.trace is not None:
                    self.trace.log("playback_queue_recheck", queued=queue.qsize())


class Speaker(TTSService):
    def __init__(self, audio):
        super().__init__(
            push_start_frame=True,
            push_stop_frames=True,
            stop_frame_timeout_s=0.2,
            sample_rate=24000,
            settings=TTSSettings(model=getattr(audio, "tts_model", "phonon-31m-en"),
                                 voice=getattr(audio, "voice", "default"), language="en"),
        )
        # Install before setup creates the playback task. Only this speaker
        # instance changes. Other services use the stock context manager.
        self._audio_context_manager = PlaybackContexts(getattr(audio, "trace", None))
        self.audio = audio
        self._text_aggregator = Clauses(getattr(audio, "segments", Phrases))
        self.binding = ContextVar("tts_binding", default=None) if hasattr(audio, "generation") else None
        self.first = None
        self.draft = None

    def begin(self):
        self.discard()
        self.first = Phrases()

    def discard(self):
        self.first = None
        if self.draft:
            self.draft[1].cancel()
            self.draft = None

    def prepare(self, text):
        # Pipecat holds speculative text upstream. Render just its first phrase privately.
        if self.first:
            phrase = next(self.first.feed(text), None) if text is not None else self.first.flush()
            if phrase:
                stream = self.audio.speak(phrase)
                self.draft = (phrase, self.create_task(anext(stream, None)), stream)
                self.first = None

    async def cleanup(self):
        self.discard()
        await super().cleanup()

    async def process_frame(self, frame, direction):
        if self.binding is not None and isinstance(frame, F.LLMTextFrame):
            generation = frame.metadata.get("voice_generation")
            if not generation or generation != self.audio.generation:
                return
            # Clauses strips whitespace, so bind before aggregation. The
            # context ID disambiguates even a later invocation of run_tts.
            context_id = self._turn_context_id
            token = self.binding.set((context_id, generation))
            try:
                await super().process_frame(frame, direction)
            finally:
                self.binding.reset(token)
            if generation != self.audio.generation and self._turn_context_id == context_id:
                # The framework may already have opened a context before
                # run_tts. Cancel that obsolete context as an interruption.
                await self._handle_interruption(F.InterruptionFrame(), direction)
            return
        await super().process_frame(frame, direction)

    def run_tts(self, text, context_id):
        if self.binding is not None:
            from workers.adaptive import Released

            bound = self.binding.get()
            text = Released(text, bound[1] if bound and bound[0] == context_id else None)
        return self._run_tts(text, context_id)

    async def _run_tts(self, text, context_id):
        try:
            pending = self.draft
            self.draft = None
            self.first = None
            if pending and pending[0] == text.strip():
                if data := await pending[1]:
                    yield F.TTSAudioRawFrame(
                        audio=data, sample_rate=24000, num_channels=1, context_id=context_id
                    )
                stream = pending[2]
            else:
                if pending:
                    pending[1].cancel()
                stream = self.audio.speak(text)
            async for data in stream:
                yield F.TTSAudioRawFrame(
                    audio=data, sample_rate=24000, num_channels=1, context_id=context_id
                )
        except Exception as exc:
            yield F.ErrorFrame(error="Streaming synthesis failed", exception=exc, fatal=True)
