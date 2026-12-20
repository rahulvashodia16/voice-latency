"""Optional one-way pause control for an interruption during agent speech.

A short local reading can only withdraw speech. It cannot supply words, finish
a question, add to conversation history, or authorize a voice or action.
"""

import asyncio
import re
from collections import deque
from pathlib import Path

from workers.turn_policy import tokens

ASSETS = Path(__file__).resolve().parents[1] / ".local/models/spoken-controls"
KEYWORDS = Path(__file__).with_name("controls.txt")
# A spoken control only stops playback. It never cancels an external task.
_PAUSE = re.compile(
    r"(?:please )?(?:(?:stop|wait|pause|cancel|hold on|hang on|hush|be quiet|quiet|"
    r"one moment|one second|just a moment|that's enough|let me (?:finish|speak))"
    r"(?: please| speaking| talking| for a moment| a second)?)"
)
_REJECTION = re.compile(r"(?:no|nope|no thanks|no thank you|no no|don't|not now)")


def control(text, *, answering=False):
    """Reject an unsolicited continuation. Preserve an answer to an agent question."""
    phrase = " ".join(tokens(text)).replace("’", "'")
    return (
        bool(phrase)
        and not text.rstrip().endswith("?")
        and bool(_PAUSE.fullmatch(phrase) or (not answering and _REJECTION.fullmatch(phrase)))
    )


def spotter():
    import sherpa_onnx

    return sherpa_onnx.KeywordSpotter(
        tokens=str(ASSETS / "tokens.txt"),
        keywords_file=str(KEYWORDS),
        num_threads=1,
        encoder=str(ASSETS / "encoder.int8.onnx"),
        decoder=str(ASSETS / "decoder.int8.onnx"),
        joiner=str(ASSETS / "joiner.int8.onnx"),
    )


def detect(model, pcm):
    """Run once after real quiet. Pad the decoder privately for right context."""
    import numpy as np

    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    stream = model.create_stream()
    stream.accept_waveform(16000, np.pad(x, (0, 16000)))
    while model.is_ready(stream):
        model.decode_stream(stream)
        if model.get_result(stream):
            return True
    return False


class Controls:
    """At most one bounded acoustic check for an overlap. No continuous ASR."""

    def __init__(self, model, read=detect):
        self.model, self.read = model, read
        self.tail = deque(maxlen=12)
        self.task = None
        self.checked_onset = -1
        self.reset()

    def reset(self):
        self.onset = -1
        self.pcm = None
        self.detected = False
        self.generation = None
        self.checking = False

    def feed(self, block, floor, audible, generation, trace):
        self.tail.append(block)
        now = floor.total
        # A distinct onset or a long continuous phrase invalidates any private
        # decision. Never let a late result govern the next request.
        if self.onset >= 0 and (
            self.onset != floor.last_restart
            or now - floor.quiet - self.onset > 1150
            or now - self.onset > 3500
        ):
            self.reset()
        if self.task is not None and self.task.done():
            try:
                found = self.task.result()
            except Exception as exc:
                trace.log("control_unavailable", kind=type(exc).__name__)
                found = False
            self.task = None
            if self.onset >= 0 and self.checked_onset == self.onset:
                self.checking = False
                self.detected = found
                trace.log("control_checked", matched=found, elapsed_ms=now - self.onset)
        if self.onset < 0:
            if not (
                audible
                and generation
                and 0 <= floor.last_restart <= now
                and now - floor.last_restart <= 60
                and floor.last_restart > self.checked_onset
            ):
                return
            self.onset = floor.last_restart
            self.generation = generation
            self.pcm = bytearray(b"".join(self.tail))
        elif self.pcm is not None:
            self.pcm.extend(block)
        if self.pcm is not None and floor.quiet >= 180:
            pcm, self.pcm = bytes(self.pcm), None
            if self.task is None and now - floor.quiet - self.onset >= 80:
                self.checked_onset = self.onset
                self.checking = True
                self.task = asyncio.create_task(asyncio.to_thread(self.read, self.model, pcm))

    def pending(self, floor):
        return (
            self.onset >= 0
            and floor.total - self.onset < 1400
            and (self.pcm is not None or self.checking)
        )

    def veto(self, text):
        # An independent command is only support for a single short ambiguity.
        # Never consume the rest of a question or a multi-word correction.
        return bool(self.detected and len(tokens(text)) == 1 and not text.rstrip().endswith("?"))

    async def close(self):
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)
        self.reset()
