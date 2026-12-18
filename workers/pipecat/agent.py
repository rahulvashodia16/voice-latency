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
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.elevenlabs.tts import ElevenLabsTTSService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport
from pipecat.workers.runner import WorkerRunner

from workers.anticipate import Prediction
from workers.endpoint import QuietEnd
from workers.quick import DRAFT_PROMPTS, GeneralDraft

from workers.common import CHAT_MODEL, PROMPT, TTS_MODEL, VOICE, config, serve, STT_URL, PACKET_MS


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
            t.log("provider_error", kind=type(f).__name__)


async def run(spec, t, stop):
    local_end = QuietEnd(t) if spec["condition"] in ("G", "G5") else None
    predictor = local_end or (
        Prediction(t, spec["condition"] == "F") if spec["condition"] in ("F", "N") else None
    )

    general = spec["condition"] in DRAFT_PROMPTS
    if general and not local_end:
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
                    action, topic = predictor.update(text)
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
            return await super()._process_context(context)

        async def _push_llm_text(self, text):
            if text and not self.measured_first:
                self.measured_first = True
                t.log("model_token_before_gate")
            await super()._push_llm_text(text)

    class Speech(ElevenLabsTTSService):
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
        ),
    )
    stt = Flux(
        api_key=os.environ["DEEPGRAM_API_KEY"],
        url=STT_URL,
        sample_rate=16000,
        enable_eager_end_of_turn="eager_eot_threshold" in opts,
        vad_force_turn_endpoint=False,
        settings=DeepgramFluxSTTService.Settings(**opts),
    )
    llm = Chat(
        api_key=os.environ["OPENAI_API_KEY"],
        service_tier="priority" if general else None,
        settings=Chat.Settings(
            model=CHAT_MODEL, temperature=0, max_completion_tokens=32, extra={"store": False}
        ),
    )
    voice = Speech(
        api_key=os.environ["ELEVENLABS_API_KEY"],
        auto_mode=True,
        sample_rate=24000,
        settings=Speech.Settings(model=TTS_MODEL, voice=VOICE),
    )
    messages = [{"role": "system", "content": DRAFT_PROMPTS.get(spec["condition"], PROMPT)}]
    if spec.get("history"):
        messages.append({"role": "assistant", "content": spec["history"]})
    agg = LLMContextAggregatorPair(LLMContext(messages))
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
        t.log("provider_end", text=text)
        t.receiving = False

    @agg.user().event_handler("on_user_turn_stopped")
    async def commit(aggregator, strategy, message):
        t.log("committed", text=message.content)

    @agg.assistant().event_handler("on_assistant_turn_stopped")
    async def answer(aggregator, message):
        t.log("answer", text=message.content, interrupted=message.interrupted)

    async def warm():
        try:
            await llm._client.models.retrieve(CHAT_MODEL, timeout=5)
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
