"""Local SDK readers and RTC frames, with no room, sockets or native audio device."""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from livekit import rtc

from workers.adaptive import Adaptive
from workers.playout import protect_playout
from workers.voice_input import Input

VOICE = b"\x00\x08\x00\xf8" * 160
QUIET = bytes(640)
QUESTION = "Would you mind repeating that last bit?"
PCM = b"\x00\x04\x00\xfc" * 4800
OLD = "Which entrance was that?"
NEXT = "What is your name?"


class Mic(Input):
    offset_ms = 0

    def __init__(self):
        super().__init__(None, None, None)
        self.caught_up = asyncio.Event()

    async def send(self, block, *, floor, **settings):
        if floor.quiet >= 1200:
            self.caught_up.set()

    def emit_turn(self, event, index=1, text="", **kwargs):
        self.emit(dict(event=event, turn_index=index, transcript=text, **kwargs))


@asynccontextmanager
async def livekit(agent):
    from livekit.agents import APIConnectOptions

    from workers.livekit.local import Microphone

    mic = Microphone(agent)
    stream = mic.stream(conn_options=APIConnectOptions(max_retry=0, timeout=1))

    async def read():
        event = await anext(stream)
        return event.type.value, [x.text for x in event.alternatives]

    async def feed(pcm):
        for start in range(0, len(pcm), 640):
            stream.push_frame(rtc.AudioFrame(pcm[start:start + 640], 16000, 1, 320))

    try:
        yield read, feed
    finally:
        await stream.aclose()
        await mic.aclose()


@asynccontextmanager
async def pipecat(agent):
    from pipecat.frames import frames as F

    from workers.pipecat.local import Microphone

    mic = Microphone(agent)
    events = asyncio.Queue()

    async def broadcast(cls):
        assert cls in {F.ProposedUserStartedSpeakingFrame, F.ProposedUserStoppedSpeakingFrame}
        kind = "start_of_speech" if cls is F.ProposedUserStartedSpeakingFrame else "end_of_speech"
        events.put_nowait((kind, []))

    async def push(frame):
        assert type(frame) is F.TranscriptionFrame and frame.finalized
        events.put_nowait(("final_transcript", [frame.text]))

    async def error(*args, **kwargs):
        events.put_nowait(("error", [repr(kwargs.get("exception"))]))

    async def feed(pcm):
        for start in range(0, len(pcm), 640):
            assert [x async for x in mic.run_stt(pcm[start:start + 640])] == [None]

    mic.broadcast_frame, mic.push_frame, mic.push_error = broadcast, push, error
    reader = asyncio.create_task(mic.receive())
    try:
        yield events.get, feed
    finally:
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)


async def main(driver):
    turns = []
    selected, sent = asyncio.Event(), asyncio.Event()
    frames, calls = [], []

    def log(kind, **fields):
        if kind == "selection":
            selected.set()
        if kind == "missed_question_sent":
            sent.set()
        turns.append(kind)

    def init(source, rate, channels, queue_size_ms, loop):
        assert queue_size_ms == 60
        source._sample_rate, source._num_channels = rate, channels

    async def capture(source, frame):
        assert frame.samples_per_channel <= 240
        frames.append(bytes(frame.data))

    async def drain(source):
        return

    async def request(body, *, before_send):
        if body["max_output_tokens"] == 16:
            answer = "1"
        else:
            before_send()
            calls.append(body)
            answer = QUESTION
        yield {"type": "response.output_text.delta", "delta": answer}
        yield {"type": "response.completed", "response": {"status": "completed"}}

    async def voice(text, *, live):
        assert text == QUESTION and live()
        yield PCM

    trace = SimpleNamespace(log=log, turn=1, attempt=0, ended=False)
    spec = dict(cloud_strategy="adaptive", eagerness="high",
                experiment={"clarify_missed": True, "confirmed_only": True})
    with patch.dict(os.environ, OPENAI_API_KEY="unused", ELEVENLABS_API_KEY="unused"):
        a = Adaptive(None, trace, spec, MagicMock())
    a.input = Mic()
    a.speech.chunks = voice
    a.llm.request = request
    with (
        patch.object(rtc.AudioSource, "__init__", init),
        patch.object(rtc.AudioSource, "capture_frame", capture),
        patch.object(rtc.AudioSource, "clear_queue", lambda _: None),
        patch.object(rtc.AudioSource, "wait_for_playout", drain),
    ):
        async with protect_playout(trace, clarify_missed=True) as a.playout, driver(a) as (read, feed):
            rtc.AudioSource(24000, 1)
            try:
                async with asyncio.timeout(2):
                    a.input.emit_turn("StartOfTurn")
                    assert await read() == ("start_of_speech", [])
                    await feed(VOICE * 12 + QUIET * 12 + VOICE * 4 + QUIET * 60)
                    await a.input.caught_up.wait()
                    a.input.emit_turn("EndOfTurn", text=OLD, audio_window_end=.24)
                    await selected.wait()
                    assert a.floor.resumed
                    a.selected_at -= 3.1
                    assert await read() == ("end_of_speech", [])
                    await sent.wait()
                    assert len(calls) == 1 and OLD not in str(calls[0])
                    assert b"".join(frames) == PCM
                    assert not a.history and not a.generation and "confirmed" not in turns
                    a.input.emit_turn("StartOfTurn", index=2)
                    assert await read() == ("start_of_speech", [])
                    a.input.emit_turn("EndOfTurn", index=2, text=NEXT)
                    assert await read() == ("final_transcript", [NEXT])
                    assert await read() == ("end_of_speech", [])
                    assert a.history == [{"role": "user", "content": NEXT}]
                    print(driver.__name__, "OK, empty end, isolated question, next primary intact")
            finally:
                a.clear()
                await asyncio.gather(*tuple(a.tasks), return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main({"livekit": livekit, "pipecat": pipecat}[sys.argv[1]]))
