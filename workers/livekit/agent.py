"""Run an explicitly dispatched LiveKit agent on a pre-authorized room."""
import asyncio
import logging
import aiohttp
import os

from livekit import rtc
from livekit.agents import Agent, AgentSession, llm, room_io, APIConnectOptions
from livekit.agents.voice.agent_session import SessionConnectOptions
from livekit.agents.utils import http_context
from livekit.plugins import deepgram, elevenlabs, openai
from openai.types.realtime.realtime_audio_input_turn_detection import SemanticVad

from workers.common import CHAT_MODEL, PROMPT, RT_MODEL, TTS_MODEL, VOICE, config, serve, STT_URL, PACKET_MS


class Chat(openai.LLM):
    async def _prewarm_impl(self):
        await self._client.models.retrieve(CHAT_MODEL,timeout=5)


class Desk(Agent):
    def __init__(self, trace, history):
        ctx=llm.ChatContext()
        if history:
            ctx.add_message(role="assistant",content=history)
        super().__init__(instructions=PROMPT,chat_ctx=ctx)
        self.trace=trace

    async def stt_node(self, audio, model_settings):
        async def measured():
            async for frame in audio:
                self.trace.input(frame.duration,frame.data)
                yield frame
        async for event in Agent.default.stt_node(self,measured(),model_settings):
            label=event.type.value
            t=self.trace
            if label=="start_of_speech":
                t.begin()
            if label in {"interim_transcript","preflight_transcript","final_transcript"}:
                t.begin()
                t.log({"preflight_transcript":"proposal","interim_transcript":"interim",
                       "final_transcript":"final"}[label],
                       text=event.alternatives[0].text if event.alternatives else "")
            if label=="end_of_speech":
                t.log("provider_end")
                t.receiving=False
            yield event

    async def llm_node(self, chat_ctx, tools, model_settings):
        t=self.trace
        t.request()
        parts=[]
        try:
            async for chunk in Agent.default.llm_node(self,chat_ctx,tools,model_settings):
                bit=chunk if isinstance(chunk,str) else getattr(getattr(chunk,"delta",None),"content",None)
                if bit:
                    if not parts:
                        t.log("first_token")
                    parts.append(bit)
                usage=getattr(chunk,"usage",None)
                if usage:
                    t.log("usage",input_tokens=usage.prompt_tokens,output_tokens=usage.completion_tokens)
                yield chunk
        except (asyncio.CancelledError,GeneratorExit):
            t.log("cancelled",partial="".join(parts))
            raise
        else:
            t.log("generated",text="".join(parts))

    async def tts_node(self,text,model_settings):
        t=self.trace
        async def measured():
            started=False
            async for piece in text:
                t.text(piece)
                if not started:
                    t.log("tts_first_token")
                    started=True
                yield piece
        async for frame in Agent.default.tts_node(self,measured(),model_settings):
            t.audio(frame.data)
            yield frame


class MeasuredRealtime(openai.realtime.RealtimeModel):
    def __init__(self,trace,eagerness,accepted):
        self.trace=trace
        self.accepted=accepted
        self.expected=eagerness
        super().__init__(model=RT_MODEL,voice="marin",input_audio_transcription=None,
            turn_detection=SemanticVad(type="semantic_vad",eagerness=eagerness,
                                       create_response=True,interrupt_response=True))

    def session(self,**kwargs):
        s=super().session(**kwargs)
        s.on("openai_server_event_received",self.received)
        return s

    def received(self,event):
        label=event.get("type")
        if label=="session.updated":
            turn=event["session"].get("audio",{}).get("input",{}).get("turn_detection") or {}
            self.trace.log("realtime_settings",type=turn.get("type"),eagerness=turn.get("eagerness"),
                           model=event["session"].get("model"))
            if turn.get("type")=="semantic_vad" and turn.get("eagerness")==self.expected:
                self.accepted.set()
        elif label=="input_audio_buffer.speech_started":
            self.trace.begin()
        elif label=="input_audio_buffer.speech_stopped":
            self.trace.log("provider_end")
            self.trace.receiving=False
        elif label=="response.created":
            self.trace.request()
        elif label in ("response.output_audio.delta","response.audio.delta") and not self.trace.audio_seen:
            self.trace.audio_seen=True
            self.trace.log("first_pcm")
        elif label=="response.output_audio_transcript.done":
            self.trace.log("generated",text=event.get("transcript",""))
        elif label=="response.done":
            usage=event["response"].get("usage") or {}
            self.trace.log("usage",input_tokens=usage.get("input_tokens"),output_tokens=usage.get("output_tokens"))


async def run(spec,t,stop):
    room=rtc.Room()
    realtime=spec["worker"]=="livekit_realtime"
    accepted=asyncio.Event()
    async with http_context.open():
        net=APIConnectOptions(max_retry=0,timeout=12)
        connected=asyncio.Event()
        trace=aiohttp.TraceConfig()
        async def upgraded(_,ctx,params):
            if params.url.host=="api.in.deepgram.com" and params.response.status==101:
                connected.set()
                t.log("stt_connected")
            if params.url.host=="api.elevenlabs.io" and params.response.status==101:
                t.log("tts_connected")
        trace.on_request_end.append(upgraded)
        class Wire(aiohttp.ClientWebSocketResponse):
            async def send_json(self,data,**kwargs):
                if isinstance(data,dict) and data.get("text","").strip():
                    t.log("synthesis_input",text=data["text"])
                return await super().send_json(data,**kwargs)
            async def send_bytes(self,data,*args,**kwargs):
                t.sent(len(data))
                return await super().send_bytes(data,*args,**kwargs)
        http=aiohttp.ClientSession(trace_configs=[trace],ws_response_class=Wire)
        connect=SessionConnectOptions(stt_conn_options=net,llm_conn_options=net,tts_conn_options=net)
        if realtime:
            model=MeasuredRealtime(t,spec["eagerness"],accepted)
            session=AgentSession(llm=model,conn_options=connect, user_away_timeout=None)
        else:
            opts=config(spec)
            recog=deepgram.STTv2(**opts,sample_rate=16000,audio_chunk_duration_ms=PACKET_MS,base_url=STT_URL,http_session=http)
            model=Chat(model=CHAT_MODEL,temperature=0,max_completion_tokens=32,
                             max_retries=0,store=False)
            speech=elevenlabs.TTS(model=TTS_MODEL,voice_id=VOICE,
                api_key=os.environ["ELEVENLABS_API_KEY"],encoding="pcm_24000",auto_mode=True,http_session=http)
            early="eager_eot_threshold" in opts
            session=AgentSession(stt=recog,llm=model,tts=speech,conn_options=connect,
                user_away_timeout=None,turn_handling=dict(
                    turn_detection="stt",endpointing=dict(mode="fixed",min_delay=0.0,max_delay=3.0),
                    preemptive_generation=dict(enabled=early,preemptive_tts=spec["condition"]=="E"),
                ))
        @session.on("conversation_item_added")
        def message(ev):
            item=ev.item
            if item.type=="message":
                t.log("committed" if item.role=="user" else "answer",text=item.text_content or "",
                      interrupted=item.interrupted)
        @session.on("agent_state_changed")
        def state(ev):
            t.log("state",state=ev.new_state)
        @session.on("error")
        def fault(ev):
            t.log("provider_error",kind=type(ev.error).__name__,cause=type(ev.error.error).__name__)
            if not ev.error.recoverable:
                stop.set()
        try:
            await room.connect(spec["url"],spec["token"])
            room_opts=room_io.RoomOptions(
                participant_identity="caller",text_input=False,text_output=False,
                audio_input=room_io.AudioInputOptions(sample_rate=24000 if realtime else 16000,frame_size_ms=20),
                audio_output=room_io.AudioOutputOptions(sample_rate=24000),close_on_disconnect=False)
            await session.start(agent=Desk(t,spec.get("history")),room=room,room_options=room_opts,record=False)
            if realtime:
                await asyncio.wait_for(accepted.wait(),12)
            else:
                await asyncio.wait_for(connected.wait(),13)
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


if __name__=="__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(serve(run))
