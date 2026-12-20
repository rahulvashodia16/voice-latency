"""LiveKit streaming adapters shared by both live audio backends."""

import asyncio
import uuid
from contextlib import aclosing

from livekit import rtc
from livekit.agents import llm, stt, tts

from workers.local import Phrases


def packet_input(room, trace, stop, caller, *, window=None):
    from livekit.agents.voice.io import AudioInput

    from workers.cloud import MicrophonePackets

    decoder = MicrophonePackets(trace, caller)
    frames = asyncio.Queue(maxsize=window.capacity if window is not None else 50)

    class Input(AudioInput):
        async def __anext__(self):
            return await frames.get()

    @room.on("data_received")
    def receive(packet):
        if stop.is_set():
            return
        if packet.topic == "pcm" and packet.participant:
            if packet.data == b"PCM?" and packet.participant.identity == caller:
                asyncio.create_task(room.local_participant.publish_data(
                    b"PCM!", reliable=True, destination_identities=[caller]
                ))
                return
            try:
                for frame in decoder.decode(packet.data, packet.participant.identity):
                    if window is not None:
                        window.arrive(frame.samples_per_channel, pcm=frame.data if window.check_quiet else None)
                    frames.put_nowait(frame)
            except (ValueError, asyncio.QueueFull) as exc:
                if window is not None:
                    window.abort()
                trace.failure(exc)
                stop.set()

    return Input(label="WebRTC microphone")


class CloudChat(llm.LLM):
    def __init__(self, audio):
        super().__init__()
        self.audio = audio

    def chat(self, *, chat_ctx, conn_options, tools=None, **kwargs):
        return CloudStream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class CloudStream(llm.LLMStream):
    async def _run(self):
        text = next(m.text_content for m in reversed(self._chat_ctx.items)
                    if m.type == "message" and m.role == "user")
        label = uuid.uuid4().hex
        async for piece in self._llm.audio.reply(text):
            generation = getattr(piece, "generation", None)
            self._event_ch.send_nowait(llm.ChatChunk(
                id=label, delta=llm.ChoiceDelta(
                    role="assistant", content=piece,
                    extra={"voice_generation": generation} if generation else None,
                )
            ))


class Microphone(stt.STT):
    def __init__(self, audio):
        super().__init__(
            capabilities=stt.STTCapabilities(
                streaming=True, interim_results=True, offline_recognize=False
            )
        )
        self.audio = audio

    async def _recognize_impl(self, *args, **kwargs):
        raise NotImplementedError("Streaming input required")

    def stream(self, *, conn_options, **kwargs):
        return Recognition(stt=self, sample_rate=16000, conn_options=conn_options)


class Recognition(stt.RecognizeStream):
    async def _run(self):
        audio = self._stt.audio

        async def receive():
            def emit(kind, text=""):
                alternatives = [stt.SpeechData(language="en", text=text)] if text else []
                self._event_ch.send_nowait(stt.SpeechEvent(type=kind, alternatives=alternatives))

            async with aclosing(audio.events()) as stream:
                async for event, text in stream:
                    if event == "start":
                        emit(stt.SpeechEventType.START_OF_SPEECH)
                    elif event == "missed":
                        text.start()  # Single-use recovery ticket. Never an STT transcript.
                    elif event == "draft":
                        # LiveKit supersedes a changed preflight and releases only a matching final.
                        emit(stt.SpeechEventType.PREFLIGHT_TRANSCRIPT, text)
                    elif event == "end":
                        if text:
                            emit(stt.SpeechEventType.FINAL_TRANSCRIPT, text)
                        emit(stt.SpeechEventType.END_OF_SPEECH)

        async with asyncio.TaskGroup() as group:
            reader = group.create_task(receive())
            async for frame in self._input_ch:
                if isinstance(frame, rtc.AudioFrame):
                    await audio.send(bytes(frame.data))
            reader.cancel()


class Speaker(tts.TTS):
    def __init__(self, audio):
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=True), sample_rate=24000, num_channels=1
        )
        self.audio = audio

    synthesize = tts.TTS._synthesize_with_stream

    def stream(self, *, conn_options):
        return Synthesis(tts=self, conn_options=conn_options)


class Synthesis(tts.SynthesizeStream):
    async def _run(self, output_emitter):
        output_emitter.initialize(
            request_id=uuid.uuid4().hex,
            sample_rate=24000,
            num_channels=1,
            mime_type="audio/pcm",
            frame_size_ms=20,
            stream=True,
        )
        audio = self._tts.audio
        adaptive = hasattr(audio, "generation")
        phrases = getattr(audio, "segments", Phrases)()
        started = False
        async for piece in self._input_ch:
            if isinstance(piece, str):
                if adaptive and (
                    not audio.generation or getattr(piece, "generation", None) != audio.generation
                ):
                    # A silent return after push_text is an SDK provider
                    # failure. End the superseded synthesis as cancellation.
                    raise asyncio.CancelledError
                if not started:
                    output_emitter.start_segment(segment_id=uuid.uuid4().hex)
                    started = True
                # Each adaptive piece is already a whole phrase. Preserve its
                # generation through the final queue, before strip() loses it.
                units = (piece,) if adaptive else phrases.feed(piece)
                for phrase in units:
                    async for data in audio.speak(phrase):
                        output_emitter.push(data)
                if adaptive and piece.generation != audio.generation:
                    raise asyncio.CancelledError
            elif started:
                if last := phrases.flush():
                    async for data in self._tts.audio.speak(last):
                        output_emitter.push(data)
                output_emitter.end_segment()
                started = False
