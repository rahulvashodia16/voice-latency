"""Shared audio services for a single on-device call. No access to the test caller."""

import asyncio
import json
import re
import socket
from contextlib import asynccontextmanager

import numpy as np

from control.rooms import LOCAL, ROOT, child_env, terminate


class DraftOrder:
    """Serialize Pipecat's ordinary draft frames and high-priority withdrawals.

    A recognition revision can arrive in the same read as its predecessor.
    A SystemFrame cancelling that draft can pass a queued EagerTranscriptionFrame.
    Wait for the language service to receive each command before sending the next.
    Only queue handoff is acknowledged here, never token or audio generation.
    """

    def __init__(self):
        self.started = asyncio.Event()
        self.withdrawn = asyncio.Event()

    async def submit(self, enqueue, *args, **kwargs):
        self.started.clear()
        await enqueue(*args, **kwargs)
        await asyncio.wait_for(self.started.wait(), timeout=1)

    async def cancel(self, enqueue):
        self.withdrawn.clear()
        await enqueue()
        await asyncio.wait_for(self.withdrawn.wait(), timeout=1)


class Phrases:
    """Release the first clause early. Keep more context for later prosody."""

    def __init__(self):
        self.pending = ""
        self.first = True

    def feed(self, token):
        self.pending += token
        while True:
            boundary = re.search(r"""(?<=[.?!])["'”’)]*\s+|(?<=[,;:])\s+""", self.pending)
            limit = 3 if self.first else 22
            words = list(re.finditer(r"\s+", self.pending))
            if boundary and (len(words) < limit or boundary.start() <= words[limit - 1].start()):
                cut = boundary.end()
            elif len(words) >= limit:
                cut = words[limit - 1].end()
            else:
                return
            phrase, self.pending = self.pending[:cut].strip(), self.pending[cut:]
            if phrase:
                self.first = False
                yield phrase

    def flush(self):
        text = self.pending.strip()
        self.pending = ""
        self.first = True
        return text


class LocalAudio:
    def __init__(self, ears, voice, control=None):
        self.ears, self.voice, self.control = ears, voice, control

    def change_pause(self, level, request_id):
        # Keep binary PCM and control traffic on independent channels.
        self.control.send(json.dumps([level, request_id]).encode())

    async def send(self, data):
        self.ears.stdin.write(data)
        await self.ears.stdin.drain()

    async def events(self):
        while line := await self.ears.stdout.readline():
            event, text = json.loads(line)
            if event == "pause_applied":
                from workers.common import send

                send(event, **text)
                continue
            if event in {"retry","syntax"}:
                from workers.common import send

                if event=="retry":
                    send("recognition_retry", recovered=text)
                else:
                    send("syntax_check", direct=text)
                continue
            yield event, text
        raise RuntimeError("Recognizer disconnected")

    def chunks(self, text):
        parts = []
        emitted = False
        with self.voice.stream(text) as stream:
            for block in stream:
                parts.append(block)
                if emitted:
                    continue
                pcm = np.concatenate(parts)
                heard = np.flatnonzero(np.abs(pcm) > 0.008)
                if heard.size and len(pcm) - heard[0] >= 1920:
                    yield encode(pcm[max(0, heard[0] - 480) :])
                    parts.clear()
                    emitted = True
        if parts:
            pcm = np.concatenate(parts)
            heard = np.flatnonzero(np.abs(pcm) > 0.004)
            if heard.size:
                start = 0 if emitted else max(0, heard[0] - 480)
                yield encode(pcm[start : heard[-1] + 2160])

    async def speak(self, text):
        samples = self.chunks(text)
        while part := await asyncio.to_thread(next, samples, None):
            yield part


def encode(samples):
    return (samples.clip(-1, 1) * 32767).astype("<i2").tobytes()


@asynccontextmanager
async def local_audio(eagerness):
    import ptts

    control, child = socket.socketpair(type=socket.SOCK_DGRAM)
    control.setblocking(False)
    try:
        with child:
            ears = await asyncio.create_subprocess_exec(
                ROOT / "workers/pipecat/.venv/bin/python",
                "-m", "workers.recognize", eagerness, "--pause-fd", str(child.fileno()),
                pass_fds=(child.fileno(),),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                env=child_env(),
            )
    except BaseException:
        control.close()
        raise
    try:
        ptts.set_num_threads(2)
        voice = ptts.TTS(str(LOCAL / "models/phonon"), lang="en", device="cpu", quant="q8_0")
        # Load kernels before admitting a caller. No warmup samples are retained.
        voice.synth("Warm up.")
        if await ears.stdout.readline() != b"ready\n":
            raise RuntimeError("Speech recognition failed to start")
        yield LocalAudio(ears, voice, control)
    finally:
        control.close()
        await terminate(ears)
