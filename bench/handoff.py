"""Exercise the installed LiveKit text transforms, streaming speaker and real release guard.

Use deterministic PCM or real offline recordings from bench.marked_speech.
No provider calls or room. Feed whole approved phrases as the
live adapter does. Keep generation checks active and compare the released order.
"""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

from livekit.agents import AgentSession, APIConnectOptions
from livekit.agents.voice.agent_session import SessionConnectOptions
from livekit.agents.voice.generation import perform_tts_inference

from bench.marked_speech import CASES, recordings
from workers import cloud
from workers.adaptive import Adaptive, Audio, Draft
from workers.livekit import agent
from workers.livekit.local import Speaker


class Trace:
    def __init__(self):
        self.release = []
        self.input = []
        self.pcm = bytearray()

    def log(self, event, **values):
        if event == "release":
            self.release.append(values["text"])

    def text(self, piece):
        self.input.append(str(piece))

    def audio(self, data):
        self.pcm.extend(memoryview(data).cast("B"))


def build(mode, phrases, trace, pcm):
    adaptive = mode == "adaptive"
    if adaptive:
        audio = Adaptive.__new__(Adaptive)
        audio.epoch = 1
        audio.delivered = False
        audio.playout = None
        audio.speech = SimpleNamespace(spare=lambda: False)
        audio.selected_at = 1
        audio.final = Draft("An ordinary question", "An ordinary question", generation="new")
    else:
        audio = cloud.Cloud.__new__(cloud.Cloud)
        audio.final = cloud.Draft("An ordinary question")
        audio.prepared = set()
    audio.trace = trace
    audio.audio = {}
    for i, phrase in enumerate(phrases):
        audio.final.phrases.put_nowait(phrase)
        queue = asyncio.Queue()
        for k in range(0, len(pcm[i]), 4096):
            queue.put_nowait(pcm[i][k : k + 4096])
        queue.put_nowait(None)
        audio.audio[phrase] = Audio(chunks=queue, ready=True) if adaptive else queue
    audio.final.phrases.put_nowait(None)
    return audio


async def exercise(mode, name, phrases, original=False, *, stale=False, voices=None):
    trace = Trace()
    pcm = voices[name] if voices else [bytes([16 + i, 2]) * 2400 for i in range(len(phrases))]
    audio = build(mode, phrases, trace, pcm)
    output = bytearray()
    speaker = Speaker(audio)
    settings = {} if original else agent.speech_session_options({"cloud": True})
    session = AgentSession(
        tts=speaker,
        conn_options=SessionConnectOptions(tts_conn_options=APIConnectOptions(max_retry=0)),
        **settings,
    )
    facade = SimpleNamespace(tts=speaker, session=session, _resolve_expressive_options=lambda: None)
    self = SimpleNamespace(trace=trace, session=session, _get_activity_or_raise=lambda: facade)
    model = SimpleNamespace(voice_generation="old" if stale else getattr(audio, "generation", None))

    async def node(text, model_settings):
        async for frame in agent.Desk.tts_node(self, text, model_settings):
            yield frame

    error = ""
    task, result = perform_tts_inference(
        node=node,
        input=audio.reply(audio.final.text),
        model_settings=model,
        text_transforms=session.options.tts_text_transforms,
    )
    try:
        async with asyncio.timeout(3):
            async for frame in result.audio_ch:
                output.extend(memoryview(frame.data).cast("B"))
            await task
    except asyncio.CancelledError:
        if not task.cancelled():
            raise
        error = "cancelled"
    except Exception as exc:
        error = type(exc).__name__
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await speaker.aclose()
    return dict(
        setting="sdk" if original else "exact",
        mode=mode,
        case=name,
        expected=phrases,
        received=trace.input,
        released=trace.release,
        delivered=trace.release == phrases and trace.pcm == output == b"".join(pcm) and not error,
        samples=len(output) // 2,
        internal_samples=len(trace.pcm) // 2,
        source_samples=sum(map(len, pcm)) // 2,
        source="recorded" if voices else "synthetic",
        error=error,
    )


async def run(out=None, voices=None):
    if voices:
        voices = recordings(voices)
    if agent.speech_session_options({}) or agent.speech_session_options({"cloud": False}):
        raise RuntimeError("Changed unrelated speech defaults")
    rows = []
    for mode in ("adaptive", "overlap"):
        for name, phrases in CASES:
            for baseline in (True, False):
                row = await exercise(mode, name, phrases, baseline, voices=voices)
                rows.append(row)
                print(
                    row["mode"],
                    name,
                    row["setting"],
                    row["delivered"],
                    row["samples"],
                    row["error"],
                    flush=True,
                )
    stale = await exercise("adaptive", CASES[0][0], CASES[0][1], stale=True, voices=voices)
    stale["case"] = "stale"
    rows.append(stale)
    if out:
        with out.open("x") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
            f.write("\n")
    if any(not r["delivered"] for r in rows[:-1] if r["setting"] == "exact"):
        raise RuntimeError("Failed to deliver an approved phrase")
    if stale["samples"] or stale["internal_samples"] or stale["released"]:
        raise RuntimeError("A superseded generation escaped")
    print("stale blocked", stale["error"])


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path, nargs="?")
    cli.add_argument("--voices", type=Path)
    asyncio.run(run(**vars(cli.parse_args())))
