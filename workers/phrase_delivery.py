"""Measure a phrase at the decoder and optionally keep the entire PCM private.

This is a delivery boundary, not an assertion about pronunciation or caller
timing. Only the trusted owner may put the result in the playback queue.
"""

import time

from workers.voice_streams import ProviderFault

BYTES_PER_SECOND = 24000 * 2
MAX_PHRASE = BYTES_PER_SECOND * 45


class PhraseAudio:
    """One object per attempt, never shared across retries or callers."""

    def __init__(self, trace, *, complete, epoch, attempt):
        self.trace = trace
        self.epoch = epoch
        self.attempt = attempt
        self.private = bytearray() if complete else None
        self.size = self.blocks = 0
        self.first = self.last = None
        self.gap = self.deficit = 0.0
        self.started = time.monotonic()
        self.finished = False

    def receive(self, pcm):
        if not pcm:
            return
        if self.finished or len(pcm) % 2 or len(pcm) > MAX_PHRASE:
            raise ProviderFault("invalid PCM")
        if self.private is not None:
            if self.size + len(pcm) > MAX_PHRASE:
                raise ProviderFault("excess phrase audio")
            self.private.extend(pcm)
        now = time.monotonic()
        if self.first is None:
            self.first = now
        else:
            self.gap = max(self.gap, now - self.last)
            # Continuous playback from the first block, with no trimming or
            # extra playout buffer. This estimate does not measure RTC loss.
            self.deficit = max(self.deficit, now - self.first - self.size / BYTES_PER_SECOND)
        self.last = now
        self.blocks += 1
        self.size += len(pcm)

    def finish(self):
        """Call only after the selected transport has terminated cleanly."""
        if self.finished:
            raise ProviderFault("duplicate phrase completion")
        self.finished = True
        if self.private is not None:
            return bytes(self.private)

    def report(self):
        # Do not put text or audio into timing telemetry.
        now = time.monotonic()
        self.trace.log(
            "phrase_delivery",
            epoch=self.epoch,
            attempt=self.attempt,
            buffered=self.private is not None,
            clean=self.finished,
            blocks=self.blocks,
            pcm_ms=round(1000 * self.size / BYTES_PER_SECOND, 3),
            first_ms=None if self.first is None else round(1000 * (self.first - self.started), 3),
            last_ms=None if self.last is None else round(1000 * (self.last - self.started), 3),
            elapsed_ms=round(1000 * (now - self.started), 3),
            max_gap_ms=round(1000 * self.gap, 3),
            continuous_deficit_ms=round(1000 * self.deficit, 3),
        )
