"""Pipecat worker. Flux owns both tentative and confirmed user turns."""

import asyncio
import os
import sys

from loguru import logger

logger.remove()
logger.add(sys.stderr, level="WARNING", diagnose=False, backtrace=False)

from pipecat.frames import frames as F
from pipecat.observers.base_observer import BaseObserver
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport
from pipecat.workers.runner import WorkerRunner

from workers.anticipate import Prediction
from workers.endpoint import QuietEnd
from workers.quick import DRAFT_PROMPTS, GeneralDraft

from workers.common import (
    CHAT_MODEL,
    LIVE_MODEL,
    LOCAL_MODEL,
    SENTENCE_GRACE,
    TTS_MODEL,
    VOICE,
    config,
    ends_sentence,
    instructions,
    serve,
    STT_URL,
    PACKET_MS,
)


class FlushSentence(F.ControlFrame):
    """Serialize a delayed flush with text, cancellations and interruptions."""


class LiveSpeech(ElevenLabsTTSService):
    pending_flush = None
    timer = None

    async def process_frame(self, frame, direction):
        if isinstance(frame, FlushSentence):
            if self.pending_flush is frame:
                self.pending_flush = None
                remaining = await self._text_aggregator.flush()
                if remaining:
                    await self.stop_text_aggregation_metrics()
                    await self._handle_aggregated_text(self._aggregated_text_frame(remaining))
            return
        if isinstance(
            frame,
            (F.LLMTextFrame, F.LLMFullResponseEndFrame, F.InterruptionFrame, F.CancelFrame, F.EndFrame),
        ):
            if self.timer:
                self.timer.cancel()
            self.pending_flush = None
            if isinstance(frame, F.LLMTextFrame) and ends_sentence(frame.text):
                marker = self.pending_flush = FlushSentence()
                self.timer = asyncio.get_running_loop().call_later(
                    SENTENCE_GRACE, lambda: self.create_task(self.queue_frame(marker))
                )
        await super().process_frame(frame, direction)


class Tap(BaseObserver):
    def __init__(self, trace):
        super().__init__()
        self.t = trace
        self.seen = set()
        self.parts = []

    async def on_push_frame(self, data):
        f = data.frame
        if f.id in self.seen:
            return
        self.seen.add(f.id)
        t = self.t
        if isinstance(f, F.InputAudioRawFrame):
            t.input(len(f.audio) / 2 / f.sample_rate / f.num_channels, f.audio)
        elif isinstance(f, F.InterimTranscriptionFrame):
            t.log("interim", text=f.text)
        elif isinstance(f, F.TranscriptionFrame):
            t.log("final", text=f.text)
        elif isinstance(f, F.LLMFullResponseStartFrame):
            self.parts = []
        elif isinstance(f, F.LLMTextFrame):
            if f.text:
                if not self.parts:
                    t.log("first_token")
                self.parts.append(f.text)
        elif isinstance(f, F.LLMFullResponseEndFrame):
            if self.parts:
                t.log("generated", text="".join(self.parts))
        elif isinstance(f, F.TTSAudioRawFrame):
            t.audio(f.audio)
        elif isinstance(f, F.BotStartedSpeakingFrame):
            t.log("state", state="speaking")
        elif isinstance(f, F.BotStoppedSpeakingFrame):
            t.log("state", state="listening")
        elif isinstance(f, F.UserTurnResponseCancelFrame):
            t.log("cancelled")
        elif isinstance(f, F.MetricsFrame):
            for metric in f.data:
                if type(metric).__name__ == "LLMUsageMetricsData":
                    t.log(
                        "usage",
                        input_tokens=metric.value.prompt_tokens,
                        output_tokens=metric.value.completion_tokens,
                    )
        elif isinstance(f, F.ErrorFrame):
            t.log(
                "provider_error",
                kind=type(f).__name__,
                fatal=bool(f.fatal),
                zero_audio=str(f.error).endswith("completed with no audio"),
            )
            t.failure(f"{f.category} {f.error}", recoverable=not f.fatal)


async def run(spec, t, stop):
    local = bool(spec.get("local"))
    cloud = bool(spec.get("cloud"))
    local_end = QuietEnd(t) if spec["condition"] in ("G", "G5") else None
    predictor = local_end or (
        Prediction(t, spec["condition"] == "F") if spec["condition"] in ("F", "N") else None
    )

    general = spec["condition"] in DRAFT_PROMPTS
    if (t.live or general) and not local_end and not local and not cloud:
        predictor = GeneralDraft(t)

    class Flux(DeepgramFluxSTTService):
        """Publish the same 40 ms PCM batches as the LiveKit adapter."""

        def __init__(self, **kwargs):
            self.pending = bytearray()
            super().__init__(**kwargs)

        async def _handle_turn_info(self, data):
            if predictor:
                event = data.get("event")
                text = data.get("transcript", "")
                if event == "EndOfTurn":
                    if local_end:
                        t.log("flux_trigger", trigger=data.get("trigger"))
                    pending = predictor.pending
                    final_text = predictor.final(text)
                    if pending and final_text != pending:
                        await self._handle_turn_resumed("TurnResumed")
                    data = {**data, "transcript": final_text}
                elif event == "TurnResumed":
                    # The prediction follows intent, not a particular silence.
                    return
                elif event in ("Update", "EagerEndOfTurn"):
                    t.log("raw_interim", text=text)
                    action, topic = (
                        predictor.update(text, eager=event == "EagerEndOfTurn")
                        if t.live
                        else predictor.update(text)
                    )
                    if action == "prepare":
                        await self._handle_eager_end_of_turn(topic, data)
                        return
                    if action == "hold":
                        return
                    if action == "cancel":
                        await self._handle_turn_resumed("TurnResumed")
                    data = {**data, "event": "Update"}
            await super()._handle_turn_info(data)

        async def _transport_send_audio(self, audio):
            self.pending.extend(audio)
            size = 32 * PACKET_MS
            while len(self.pending) >= size:
                packet = bytes(self.pending[:size])
                del self.pending[:size]
                t.sent(len(packet))
                await super()._transport_send_audio(packet)
                if local_end and local_end.request_end(packet):
                    await self.force_end_turn()

    class Chat(OpenAILLMService):
        async def _process_context(self, context):
            t.request()
            self.measured_first = False
            if cloud:
                text = next(m["content"] for m in reversed(context.get_messages())
                            if m.get("role") == "user")
                async for piece in spec["audio"].reply(text):
                    await self._push_llm_text(piece)
                return
            if local:
                voice.begin()
                stt.order.started.set()
            result = await super()._process_context(context)
            if local:
                voice.prepare(None)
            return result

        async def _push_llm_text(self, text):
            if text and not self.measured_first:
                self.measured_first = True
                t.log("model_token_before_gate")
            if local:
                voice.prepare(text)
            await super()._push_llm_text(text)

    class Speech(LiveSpeech if t.live else ElevenLabsTTSService):
        async def _send_context_init(self, context_id):
            t.charge_speech(" ")
            await super()._send_context_init(context_id)

        async def _send_text(self, text, context_id):
            t.text(text)
            t.charge_speech(text)
            t.log("synthesis_input", text=text)
            await super()._send_text(text, context_id)

    opts = config(spec)
    transport = LiveKitTransport(
        url=spec["url"],
        token=spec["token"],
        room_name=spec["room"],
        params=LiveKitParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            audio_in_sample_rate=16000,
            audio_out_sample_rate=24000,
            audio_in_user_tracks=False,
            audio_out_10ms_chunks=2,
            **({"audio_out_queue_size_ms": 120} if local or cloud else {}),
        ),
    )
    if cloud and spec.get("pcm"):
        from workers.cloud import MicrophonePackets
        packets = MicrophonePackets(t, spec["caller_identity"])

        @transport.event_handler("on_data_received")
        async def microphone(transport, data, participant_id):
            if data == b"PCM?" and participant_id == packets.caller:
                await transport.send_message("PCM!", participant_id)
                return
            try:
                for frame in packets.decode(data, participant_id):
                    await transport.input().push_audio_frame(F.InputAudioRawFrame(
                        audio=bytes(frame.data), sample_rate=16000, num_channels=1
                    ))
            except ValueError as exc:
                t.failure(exc)
                stop.set()

    if local or cloud:
        from workers.pipecat.local import Microphone, Speaker

        stt = Microphone(spec["audio"])
        voice = Speaker(spec["audio"])
        model_name = spec["audio"].model if cloud else spec.get("local_model", LOCAL_MODEL)
        options = {"api_key": os.environ["OPENAI_API_KEY"]} if cloud else spec["local"]
        llm = Chat(**options, settings=Chat.Settings(model=model_name, temperature=0))

        @llm.event_handler("on_after_process_frame")
        async def acknowledge_cancel(service, frame):
            if isinstance(frame, F.UserTurnResponseCancelFrame):
                voice.discard()
                stt.order.withdrawn.set()
    else:
        stt = Flux(
            api_key=os.environ["DEEPGRAM_API_KEY"],
            url=STT_URL,
            sample_rate=16000,
            enable_eager_end_of_turn="eager_eot_threshold" in opts,
            vad_force_turn_endpoint=False,
            settings=DeepgramFluxSTTService.Settings(**opts),
        )
        model_name = LIVE_MODEL if t.live else CHAT_MODEL
        llm = Chat(
            api_key=os.environ["OPENAI_API_KEY"],
            service_tier="priority" if general else None,
            settings=Chat.Settings(
                model=model_name,
                **(
                    {"extra": {"store": False, "reasoning_effort": "none"}}
                    if t.live
                    else {"temperature": 0, "max_completion_tokens": 32, "extra": {"store": False}}
                ),
            ),
        )
        voice = Speech(
            api_key=os.environ["ELEVENLABS_API_KEY"],
            auto_mode=True,
            sample_rate=24000,
            settings=Speech.Settings(model=TTS_MODEL, voice=VOICE),
        )
    prompt = spec.get("local_prompt") or instructions(
        "local" if local else spec["condition"], spec.get("notes", "")
    )
    messages = [{"role": "system", "content": prompt}]
    if spec.get("history"):
        messages.append({"role": "assistant", "content": spec["history"]})
    # Pipecat's implicit strategies construct a local Smart Turn model before STT metadata arrives.
    user_params = None
    if cloud:
        user_params = LLMUserAggregatorParams(
            user_turn_strategies=stt.eager_user_turn_strategies(enable_interruptions=True)
        )
        if hasattr(spec["audio"], "generation"):
            # An empty turn can deliberately cancel playback. Pipecat's
            # synthetic recovery message would bypass this worker's rule
            # that every reply requires a current, committed primary text.
            user_params.empty_user_turn = None
    agg = LLMContextAggregatorPair(LLMContext(messages), user_params=user_params)
    stopped = None
    if cloud and hasattr(spec["audio"], "generation"):
        from workers.pipecat.local import generation_hooks

        stopped = generation_hooks(llm, agg.assistant())
    pipeline = Pipeline(
        [transport.input(), stt, agg.user(), llm, voice, transport.output(), agg.assistant()]
    )

    worker = PipelineWorker(
        pipeline,
        enable_rtvi=False,
        idle_timeout_secs=None,
        observers=[Tap(t)],
        params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
    )
    runner = WorkerRunner(handle_sigint=False, check_dangling_tasks=False)

    @worker.event_handler("on_pipeline_started")
    async def started(worker, frame):
        t.log("ready")

    @stt.event_handler("on_start_of_turn")
    async def begin(stt, text):
        t.begin()

    @stt.event_handler("on_eager_end_of_turn")
    async def eager(stt, text):
        t.log("proposal", text=text)

    @stt.event_handler("on_turn_resumed")
    async def resumed(stt):
        t.log("resumed")

    @stt.event_handler("on_end_of_turn")
    async def final(stt, text):
        if not local or text:
            t.log("provider_end", text=text)
        t.receiving = False

    @agg.user().event_handler("on_user_turn_stopped")
    async def commit(aggregator, strategy, message):
        t.log("committed", text=message.content)

    @agg.assistant().event_handler("on_assistant_turn_stopped")
    async def answer(aggregator, message):
        if stopped is not None:
            spec["audio"].remember(message.content, message.interrupted, generation=stopped.get())
        elif cloud:
            spec["audio"].remember(message.content, message.interrupted)
        t.log("answer", text=message.content, interrupted=message.interrupted)

    async def warm():
        if local or cloud:
            return
        try:
            await llm._client.models.retrieve(model_name, timeout=5)
            t.log("llm_connection_ready")
        except Exception as error:
            t.log("warmup_error", kind=type(error).__name__)

    await runner.add_workers(worker)
    warmup = asyncio.create_task(warm())
    job = asyncio.create_task(runner.run())
    waiter = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait((waiter, job), return_when=asyncio.FIRST_COMPLETED)
    finally:
        warmup.cancel()
        await asyncio.gather(warmup, return_exceptions=True)
        waiter.cancel()
        if not job.done():
            await runner.cancel()
        await job


if __name__ == "__main__":
    asyncio.run(serve(run))
