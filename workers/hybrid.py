"""Opt-in comparison using local speech I/O and the same metered OpenAI text path."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

from workers.local import local_audio
from workers.voice_input import Input
from workers.voice_streams import ProviderFault

RECOGNIZER = "parakeet-tdt-110m"
SPEAKER = "phonon-31m-en"


def recognizer_model(strategy):
    return {"hybrid": RECOGNIZER, "hybrid-v2": "parakeet-tdt-0.6b-v2-int8"}[strategy]


class HybridInput(Input):
    model = RECOGNIZER
    offset_ms = 0

    def __init__(self, session, trace, meter, *, strategy="hybrid"):
        super().__init__(session, trace, meter)
        self.model = recognizer_model(strategy)
        self.mode = "primary-v2" if strategy == "hybrid-v2" else "preview"
        self.context = None
        self.local = None

    async def start(self):
        ctx = local_audio(self.mode)
        self.local = await ctx.__aenter__()
        self.context = ctx
        self.trace.log("stt_connected", models=[self.model], offset_ms=0)
        self.tasks.append(asyncio.create_task(self._read()))

    async def _observations(self):
        if self.mode == "preview":
            async for event, text in self.local.events():
                yield event, text, None
            return
        start = observed = previous = 0
        while line := await self.local.ears.stdout.readline():
            event, text, covered, cursor = json.loads(line)
            if (
                type(covered) is not int or type(cursor) is not int
                or covered % 512 or cursor % 512
                or not 0 < covered <= cursor <= self.count // 2
                or cursor < observed or covered < previous
                or (event in {"start", "resume"} and covered != cursor)
            ):
                raise ProviderFault("invalid local sample clock")
            previous, observed = covered, cursor
            if event == "start":
                if start:
                    raise ProviderFault("overlapping local turn")
                start = covered
            if not start or covered < start:
                raise ProviderFault("missing local onset")
            if event == "retry":
                if type(text) is not bool:
                    raise ProviderFault("invalid local retry")
                self.trace.log("recognition_retry", recovered=text)
                continue
            if (
                not isinstance(text, str) or len(text) > 4096
                or (event in {"start", "resume"} and text)
                or (event in {"partial", "draft"} and not text.strip())
            ):
                raise ProviderFault("invalid local transcript")
            if event == "end":
                start = 0
            yield event, text, covered

    async def _read(self):
        turn = 0
        try:
            async for event, text, covered in self._observations():
                if event == "start":
                    turn += 1
                name = {
                    "partial": "Update",
                    "start": "StartOfTurn",
                    "draft": "EagerEndOfTurn",
                    "resume": "TurnResumed",
                    "end": "EndOfTurn",
                }[event]
                data = dict(event=name, turn_index=turn, transcript=text, trigger="local")
                if covered is not None:
                    # Even if recognition waited for trailing silence, the
                    # text can account for audio up to its decode only.
                    data["audio_window_end"] = covered / 16000
                self.emit(data)
        except Exception as exc:
            self.trace.log("recognition_reader_failed", kind=type(exc).__name__, secondary=False)
        self.emit(ProviderFault("local recognition disconnected"))

    async def receive(self):
        # A slow decode and an SDK stall can each leave old optional work
        # in the queue. Check freshness when the consumer is actually ready.
        while True:
            source, data = await super().receive()
            if (
                self.mode != "primary-v2" or source != "primary"
                or data["event"] not in {"Update", "EagerEndOfTurn"}
                or self.count // 2 - round(data["audio_window_end"] * 16000) <= 7200
            ):
                return source, data
            self.trace.log("local_update_dropped", reason="lag")

    async def send(self, pcm, **kwargs):
        self.count += len(pcm)
        async with asyncio.timeout(0.5):
            await self.local.send(pcm)

    async def force(self, index):
        return False

    async def close(self):
        await super().close()
        if self.context:
            await self.context.__aexit__(None, None, None)


class HybridSpeech:
    model, voice = SPEAKER, "default"

    def __init__(self, source, *, standalone=False):
        self.source = source
        self.standalone = standalone
        self.voice = "default"
        self.local = None
        self.lock = asyncio.Lock()
        self.thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice")

    async def start(self):
        if not self.standalone:
            return

        def load():
            import ptts

            from control.rooms import LOCAL
            from workers.local import LocalAudio

            ptts.set_num_threads(2)
            voice = ptts.TTS(str(LOCAL / "models/phonon"), lang="en", device="cpu", quant="q8_0")
            voice.synth("Warm up.")
            return LocalAudio(None, voice)

        self.local = await asyncio.get_running_loop().run_in_executor(self.thread, load)

    def spare(self):
        return not self.lock.locked()

    async def chunks(self, text):
        # Keep all native generator operations, including close after a canceled
        # next(), on the same thread. A model instance belongs to one worker.
        loop = asyncio.get_running_loop()
        async with self.lock:
            self.source.trace.log("synthesis_input", text=text, model=self.model)
            it = (self.local if self.standalone else self.source.local).chunks(text)
            try:
                while chunk := await loop.run_in_executor(self.thread, next, it, None):
                    yield chunk
            finally:
                await loop.run_in_executor(self.thread, it.close)

    async def close(self):
        await asyncio.to_thread(self.thread.shutdown)
