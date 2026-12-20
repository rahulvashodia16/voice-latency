"""Run an explicitly dispatched LiveKit agent on a pre-authorized room."""

import asyncio
import json
import logging
import os
from dataclasses import replace

import aiohttp
from livekit import rtc
from livekit.agents import Agent, AgentSession, APIConnectOptions, llm, room_io, stt, tokenize
from livekit.agents.utils import http_context
from livekit.agents.voice.agent_session import SessionConnectOptions
from livekit.plugins import deepgram, elevenlabs, openai
from openai.types.realtime.realtime_audio_input_turn_detection import SemanticVad

from workers.anticipate import Prediction
from workers.common import (
    CHAT_MODEL,
    LIVE_MODEL,
    LOCAL_MODEL,
    PACKET_MS,
    RT_MODEL,
    SENTENCE_GRACE,
    STT_URL,
    TTS_MODEL,
    VOICE,
    config,
    ends_sentence,
    instructions,
    serve,
)
from workers.endpoint import QuietEnd
from workers.quick import DRAFT_PROMPTS, GeneralDraft


def speech_session_options(spec):
    if not spec.get("cloud"):
        return {}
    # Cloud adapters authorize and often render complete phrases before
    # LiveKit consumes them. Its default Markdown and emoji filters can
    # change or split a phrase, which the release guard must then reject.
    # Preserve the selected words, phrase boundaries and generation check.
    return {"vad": None, "tts_text_transforms": None}


class Chat(openai.LLM):
    async def _prewarm_impl(self):
        await self._client.models.retrieve(self.model, timeout=5)


class LiveSentenceStream(tokenize.BufferedSentenceStream):
    timer = None

    def push_text(self, text):
        super().push_text(text)
        if not text.strip():
            return
        if self.timer:
            self.timer.cancel()
        if ends_sentence(text):
            self.timer = asyncio.get_running_loop().call_later(SENTENCE_GRACE, self.flush)

    def flush(self):
        if self.timer:
            self.timer.cancel()
        if not self.closed:
            super().flush()


class LiveSentences(tokenize.blingfire.SentenceTokenizer):
    def stream(self, *, language=None):
        return LiveSentenceStream(tokenizer=self.tokenize, min_token_len=1, min_ctx_len=1)


class Desk(Agent):
    def __init__(self, trace, history, condition, local_end=None, notes="", *, local_prompt=""):
        on_device = bool(local_prompt)
        self.predict = local_end or (
            Prediction(trace, condition == "F") if condition in ("F", "N") else None
        )
        if (trace.live or condition in DRAFT_PROMPTS) and not local_end and not on_device:
            self.predict = GeneralDraft(trace)
        ctx = llm.ChatContext()
        if history:
            ctx.add_message(role="assistant", content=history)
        super().__init__(instructions=local_prompt or instructions(condition, notes), chat_ctx=ctx)
        self.trace = trace
        self.on_device = on_device

    async def stt_node(self, audio, model_settings):
        async def measured():
            async for frame in audio:
                self.trace.input(frame.duration, frame.data)
                yield frame

        has_text = False
        async for event in Agent.default.stt_node(self, measured(), model_settings):
            label = event.type.value
            t = self.trace
            if label == "start_of_speech":
                has_text = False
                t.begin()
                if self.on_device and self.session.current_speech:
                    self.session.interrupt()
            if (
                self.predict
                and event.alternatives
                and label in {"interim_transcript", "preflight_transcript", "final_transcript"}
            ):
                alt = event.alternatives[0]
                if label == "final_transcript":
                    text = self.predict.final(alt.text)
                    event = replace(event, alternatives=[replace(alt, text=text)])
                else:
                    t.log("raw_interim", text=alt.text)
                    state, text = (
                        self.predict.update(alt.text, eager=label == "preflight_transcript")
                        if t.live
                        else self.predict.update(alt.text)
                    )
                    if state == "hold":
                        continue
                    kind = (
                        stt.SpeechEventType.PREFLIGHT_TRANSCRIPT
                        if state == "prepare"
                        else stt.SpeechEventType.INTERIM_TRANSCRIPT
                    )
                    event = replace(event, type=kind, alternatives=[replace(alt, text=text)])
                    label = kind.value
            if label in {"interim_transcript", "preflight_transcript", "final_transcript"}:
                if label == "final_transcript":
                    has_text = True
                t.begin()
                t.log(
                    {
                        "preflight_transcript": "proposal",
                        "interim_transcript": "interim",
                        "final_transcript": "final",
                    }[label],
                    text=event.alternatives[0].text if event.alternatives else "",
                )
            if label == "end_of_speech":
                if not self.on_device or has_text:
                    t.log("provider_end")
                t.receiving = False
            yield event

    async def llm_node(self, chat_ctx, tools, model_settings):
        t = self.trace
        t.request()
        parts = []
        try:
            async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
                bit = (
                    chunk
                    if isinstance(chunk, str)
                    else getattr(getattr(chunk, "delta", None), "content", None)
                )
                if bit:
                    # LiveKit shares the per-reply ModelSettings across these
                    # two nodes, even when TTS starts after the LLM finishes.
                    extra = getattr(getattr(chunk, "delta", None), "extra", None)
                    if extra and "voice_generation" in extra:
                        model_settings.voice_generation = extra["voice_generation"]
                    if not parts:
                        t.log("first_token")
                    parts.append(bit)
                usage = getattr(chunk, "usage", None)
                if usage:
                    t.log(
                        "usage", input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens
                    )
                yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            t.log("cancelled", partial="".join(parts))
            raise
        else:
            t.log("generated", text="".join(parts))

    async def tts_node(self, text, model_settings):
        t = self.trace
        generation = getattr(model_settings, "voice_generation", None)
        if generation:
            from workers.adaptive import Released

        async def measured():
            started = False
            async for piece in text:
                t.text(piece)
                if not started:
                    t.log("tts_first_token")
                    started = True
                yield Released(piece, generation) if generation else piece

        async for frame in Agent.default.tts_node(self, measured(), model_settings):
            if generation and generation != self.session.tts.audio.generation:
                return
            t.audio(frame.data)
            yield frame


class MeasuredRealtime(openai.realtime.RealtimeModel):
    def __init__(self, trace, eagerness, accepted):
        self.trace = trace
        self.accepted = accepted
        self.expected = eagerness
        super().__init__(
            model=RT_MODEL,
            voice="marin",
            input_audio_transcription=None,
            turn_detection=SemanticVad(
                type="semantic_vad", eagerness=eagerness, create_response=True, interrupt_response=True
            ),
        )

    def session(self, **kwargs):
        s = super().session(**kwargs)
        s.on("openai_server_event_received", self.received)
        return s

    def received(self, event):
        label = event.get("type")
        if label == "session.updated":
            turn = event["session"].get("audio", {}).get("input", {}).get("turn_detection") or {}
            self.trace.log(
                "realtime_settings",
                type=turn.get("type"),
                eagerness=turn.get("eagerness"),
                model=event["session"].get("model"),
            )
            if turn.get("type") == "semantic_vad" and turn.get("eagerness") == self.expected:
                self.accepted.set()
        elif label == "input_audio_buffer.speech_started":
            self.trace.begin()
        elif label == "input_audio_buffer.speech_stopped":
            self.trace.log("provider_end")
            self.trace.receiving = False
        elif label == "response.created":
            self.trace.request()
        elif (
            label in ("response.output_audio.delta", "response.audio.delta")
            and not self.trace.audio_seen
        ):
            self.trace.audio_seen = True
            self.trace.log("first_pcm")
        elif label == "response.output_audio_transcript.done":
            self.trace.log("generated", text=event.get("transcript", ""))
        elif label == "response.done":
            if event["response"].get("status") == "failed":
                self.trace.failure(event["response"].get("status_details"))
            usage = event["response"].get("usage") or {}
            self.trace.log(
                "usage", input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens")
            )


async def run(spec, t, stop):
    room = rtc.Room()
    realtime = spec["worker"] == "livekit_realtime"
    accepted = asyncio.Event()
    async with http_context.open():
        net = APIConnectOptions(max_retry=0, timeout=12)
        connected = asyncio.Event()
        trace = aiohttp.TraceConfig()

        async def upgraded(_, ctx, params):
            if params.url.host == "api.in.deepgram.com" and params.response.status == 101:
                connected.set()
                t.log("stt_connected")
            if params.url.host == "api.elevenlabs.io" and params.response.status == 101:
                t.log("tts_connected")

        trace.on_request_end.append(upgraded)

        local_end = QuietEnd(t) if spec["condition"] in ("G", "G5") else None

        class Wire(aiohttp.ClientWebSocketResponse):
            async def receive(self, *args, **kwargs):
                msg = await super().receive(*args, **kwargs)
                if local_end and msg.type == aiohttp.WSMsgType.TEXT and '"EndOfTurn"' in msg.data:
                    data = json.loads(msg.data)
                    if data.get("event") == "EndOfTurn":
                        t.log("flux_trigger", trigger=data.get("trigger"))
                return msg

            async def send_json(self, data, **kwargs):
                if isinstance(data, dict) and data.get("text"):
                    t.charge_speech(data["text"])
                    if data["text"].strip():
                        t.log("synthesis_input", text=data["text"])
                return await super().send_json(data, **kwargs)

            async def send_bytes(self, data, *args, **kwargs):
                t.sent(len(data))
                result = await super().send_bytes(data, *args, **kwargs)
                if local_end and local_end.request_end(data):
                    await self.send_json({"type": "ForceEndTurn"})
                return result

        http = aiohttp.ClientSession(trace_configs=[trace], ws_response_class=Wire)
        connect = SessionConnectOptions(stt_conn_options=net, llm_conn_options=net, tts_conn_options=net)
        if spec.get("local") or spec.get("cloud"):
            from workers.livekit.local import CloudChat, Microphone, Speaker

            recog = Microphone(spec["audio"])
            speech = Speaker(spec["audio"])
            model = CloudChat(spec["audio"]) if spec.get("cloud") else openai.LLM(
                model=spec.get("local_model", LOCAL_MODEL), temperature=0, max_retries=0, **spec["local"]
            )
            early = not spec.get("cloud")
            connected.set()
        elif realtime:
            model = MeasuredRealtime(t, spec["eagerness"], accepted)
            session = AgentSession(llm=model, conn_options=connect, user_away_timeout=None)
        else:
            opts = config(spec)
            recog = deepgram.STTv2(
                **opts,
                sample_rate=16000,
                audio_chunk_duration_ms=PACKET_MS,
                base_url=STT_URL,
                http_session=http,
            )
            model = Chat(
                model=LIVE_MODEL if t.live else CHAT_MODEL,
                **(
                    {"reasoning_effort": "none"}
                    if t.live
                    else {"temperature": 0, "max_completion_tokens": 32}
                ),
                max_retries=0,
                store=False,
                **({"service_tier": "priority"} if spec["condition"] in DRAFT_PROMPTS else {}),
            )
            speech = elevenlabs.TTS(
                model=TTS_MODEL,
                voice_id=VOICE,
                api_key=os.environ["ELEVENLABS_API_KEY"],
                encoding="pcm_24000",
                auto_mode=True,
                **(
                    {"word_tokenizer": LiveSentences(min_sentence_len=1, retain_format=True)}
                    if t.live
                    else {}
                ),
                http_session=http,
            )
            early = "eager_eot_threshold" in opts
        if not realtime:
            session = AgentSession(
                stt=recog,
                # A headset or independent digital feed cannot echo our first reply.
                # Otherwise keep the SDK's participant-specific echo protection.
                **({"aec_warmup_duration": None} if spec.get("isolated_input") is True else {}),
                # The SDK otherwise constructs a bundled Silero detector even in STT mode.
                **speech_session_options(spec),
                llm=model,
                tts=speech,
                conn_options=connect,
                user_away_timeout=None,
                turn_handling=dict(
                    turn_detection="stt",
                    endpointing=dict(mode="fixed", min_delay=0.0, max_delay=3.0),
                    preemptive_generation=dict(
                        enabled=early,
                        preemptive_tts=t.live or spec["condition"] in ("E", "F", "G", *DRAFT_PROMPTS),
                        # A local recognizer can revise several brief pauses in one sentence.
                        **({"max_retries": 12} if spec.get("local") else {}),
                    ),
                ),
            )

        @session.on("conversation_item_added")
        def message(ev):
            item = ev.item
            if item.type == "message":
                if spec.get("cloud") and item.role == "assistant":
                    audio = spec["audio"]
                    if hasattr(audio, "generation"):
                        audio.remember(
                            item.text_content, item.interrupted,
                            generation=(item.extra or {}).get("voice_generation"),
                        )
                    else:
                        audio.remember(item.text_content, item.interrupted)
                t.log(
                    "committed" if item.role == "user" else "answer",
                    text=item.text_content or "",
                    interrupted=item.interrupted,
                )

        @session.on("agent_state_changed")
        def state(ev):
            t.log("state", state=ev.new_state)

        @session.on("error")
        def fault(ev):
            t.log("provider_error", kind=type(ev.error).__name__, cause=type(ev.error.error).__name__)
            t.failure(ev.error.error, recoverable=ev.error.recoverable)
            if not ev.error.recoverable:
                stop.set()

        try:
            await room.connect(spec["url"], spec["token"])
            packets = spec.get("cloud") and spec.get("pcm")
            if packets:
                from workers.livekit.local import packet_input
                session.input.audio = packet_input(
                    room, t, stop, spec["caller_identity"],
                    window=getattr(spec["audio"], "packet_window", None),
                )
            room_opts = room_io.RoomOptions(
                participant_identity=spec.get("caller_identity", "caller"),
                text_input=False,
                text_output=False,
                audio_input=False if packets else room_io.AudioInputOptions(
                    sample_rate=24000 if realtime else 16000, frame_size_ms=20
                ),
                audio_output=room_io.AudioOutputOptions(sample_rate=24000),
                close_on_disconnect=False,
            )
            await session.start(
                agent=Desk(
                    t,
                    spec.get("history"),
                    spec["condition"],
                    local_end,
                    spec.get("notes", ""),
                    local_prompt=(spec["audio"].prompt if spec.get("cloud") else spec.get("local_prompt"))
                    or (instructions("local", spec.get("notes", "")) if spec.get("local") else ""),
                ),
                room=room,
                room_options=room_opts,
                record=False,
            )
            if realtime:
                await asyncio.wait_for(accepted.wait(), 12)
            else:
                await asyncio.wait_for(connected.wait(), 13)
            t.log("ready")
            await stop.wait()
        finally:
            await session.aclose()
            await room.disconnect()
            await model.aclose()
            if not realtime:
                await speech.aclose()
                await recog.aclose()
            await http.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(serve(run))
