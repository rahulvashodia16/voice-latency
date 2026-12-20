"""Regional Flux English, with a local decoder used only for private previews."""

import asyncio
import json

from control.rooms import ROOT, child_env, terminate
from workers.common import PREVIEW_ASR, STT_MODEL
from workers.voice_input import Flux
from workers.voice_streams import ProviderFault


class Assisted(Flux):
    model = STT_MODEL
    rate = 20_000
    end_confidence = 0.7
    offset_ms = 0
    decoder = "parakeet-tdt-110m"
    ears = None
    warmup_limit = 32000 * 4  # four seconds of mono PCM16 at 16 kHz

    def __init__(self, session, trace, meter, *, preview_asr=None, vocabulary=None):
        super().__init__(session, trace, meter, vocabulary=vocabulary)
        if preview_asr is not None and preview_asr not in PREVIEW_ASR:
            raise ValueError("Unknown local recognizer")
        self.preview_asr = preview_asr or "small"
        self._startup = self._terminating = self._warming = None
        if self.preview_asr.split("-")[0] == "v2":
            self.decoder = "parakeet-tdt-0.6b-v2-int8"

    async def _prepare(self):
        self.ears = await asyncio.create_subprocess_exec(
            ROOT / "workers/pipecat/.venv/bin/python",
            "-m",
            "workers.recognize",
            "private-preview",
            self.preview_asr,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=child_env(),
        )
        if await self.ears.stdout.readline() != b"ready\n":
            raise ProviderFault("Local preview unavailable")

    def _unavailable(self, reason):
        if self._warming is not None:
            self.trace.log("preview_unavailable", kind=reason)
            self._warming = None

    async def _initialize(self):
        # Never hold the primary connection or caller admission behind the
        # optional model. Until handoff only a bounded private PCM copy exists.
        try:
            async with asyncio.timeout(8):
                await self._prepare()
        except Exception as error:
            # A decoder failure is non-fatal. Cancellation still propagates.
            self._unavailable(type(error).__name__)
            self._retire_decoder()
            return
        if self._warming is None:
            return
        # Atomic with respect to send(). A single initial block goes before
        # all live frames and retains the original sample origin. The feeder
        # and consumer enforce their normal backpressure and age limits.
        size = len(self._warming)
        if size:
            self.preview.put_nowait(bytes(self._warming))
        self._warming = None
        self.preview_enabled = True
        self.trace.log(
            "preview_connected",
            models=[self.decoder],
            offset_ms=0,
            source="local",
            mode=self.preview_asr,
            buffered_ms=size / 32,
            elapsed_ms=round(1000 * (asyncio.get_running_loop().time() - self.started)),
        )
        self.tasks.extend([asyncio.create_task(self._feed()), asyncio.create_task(self._listen())])

    async def start(self):
        self.preview = asyncio.Queue(30)
        self.started = asyncio.get_running_loop().time()
        self._warming = bytearray()
        self._startup = asyncio.create_task(self._initialize())
        self.tasks.append(self._startup)
        try:
            self.primary = await self._socket(self.model, False)
            self.tasks.append(asyncio.create_task(self._read(self.primary)))
            await asyncio.sleep(0)
        except BaseException:
            self._unavailable("startup_aborted")
            self._startup.cancel()
            raise

    async def send(self, pcm, **kwargs):
        await super().send(pcm, **kwargs)
        if self._warming is not None:
            if len(self._warming) + len(pcm) > self.warmup_limit:
                self._unavailable("warmup_capacity")
                self._startup.cancel()
                self._retire_decoder()
            else:
                self._warming.extend(pcm)

    def _retire_decoder(self):
        if self.ears is not None and self._terminating is None:
            self._terminating = asyncio.create_task(terminate(self.ears))

    def _disable(self, reason):
        super()._disable(reason)
        self._retire_decoder()

    async def _feed(self):
        try:
            while self.preview_enabled:
                frame = await self.preview.get()
                self.ears.stdin.write(frame)
                async with asyncio.timeout(0.4):
                    await self.ears.stdin.drain()
        except (OSError, TimeoutError):
            self._disable("local backpressure")

    def _fresh(self, event, sample):
        age = (self.count // 2 - sample) / 16
        if 0 <= age <= (160 if event == "start" else 450):
            return True
        self.trace.log("preview_dropped", reason="lag", lag_ms=age)
        return False

    async def receive(self):
        # Primary traffic can overtake a preview while more PCM arrives.
        # Enforce the same sample-clock limit again at the point of use.
        while True:
            source, item = await super().receive()
            if source != "local" or self._fresh(item["event"], item["sample"]):
                return source, item

    async def _listen(self):
        segment_start = None
        try:
            while self.preview_enabled and (line := await self.ears.stdout.readline()):
                event, text, sample = json.loads(line)
                if (
                    type(sample) is not int or not 0 <= sample <= self.count // 2
                    or (event != "redecode" and (not isinstance(text, str) or len(text) > 4096))
                ):
                    self.trace.log("preview_dropped", reason="malformed")
                    continue
                if event == "redecode":
                    self.trace.log("preview_redecode", recovered=bool(text), sample=sample)
                    continue
                if event == "start":
                    # Even a delayed onset can locate subsequent revisions.
                    # It cannot trigger an acoustic hold after its deadline.
                    segment_start = sample
                if not self._fresh(event, sample):
                    continue
                if event == "start" and self.preview_enabled:
                    self.emit(dict(event=event, sample=sample), "local")
                if event in {"partial", "draft", "end"} and text and self.preview_enabled:
                    self.emit(
                        dict(event=event, transcript=text, sample=sample, segment_start_sample=segment_start),
                        "local",
                    )
        except (OSError, TypeError, ValueError):
            pass
        self._disable("local preview stopped")

    async def close(self):
        self._unavailable("closed_during_warmup")
        self.preview_enabled = False
        if self._startup and not self._startup.done():
            self._startup.cancel()
        try:
            await super().close()
        finally:
            self._retire_decoder()
            if self._terminating:
                await asyncio.shield(self._terminating)
