"""Protect callers while a burst of reliable PCM catches up after a stall."""

import asyncio

from workers.turn_policy import Floor


class PacketWindow:
    """Count accepted 16 kHz mono samples, including those still inside the SDK.

    No prefill or accelerated sample clock. The old 50-packet failure point
    starts a hold. Use at most the same four seconds as the private warmup
    copy, then end the call explicitly rather than dropping any caller audio.
    """

    capacity = 400
    normal = 50
    samples_per_packet = 160

    def __init__(self, trace, *, check_quiet=False):
        self.trace = trace
        self.check_quiet = check_quiet
        self.quiet_tail = 0
        self.pending = self.peak = 0
        self.blocked = self.failed = False
        self.drained = asyncio.Event()
        self.drained.set()

    def arrive(self, samples, *, pcm=None):
        if self.failed or self.pending + samples > self.capacity * self.samples_per_packet:
            self.abort()
            raise asyncio.QueueFull
        self.pending += samples
        if self.check_quiet:
            # No retained PCM, floor state advance or extra sample clock.
            if pcm is not None and samples == len(pcm) and Floor.certainly_quiet(pcm):
                self.quiet_tail += samples
            else:
                self.quiet_tail = 0
        if self.pending > self.normal * self.samples_per_packet and not self.blocked:
            self.blocked = True
            self.drained.clear()
            self.trace.log("mic_backlog", pending_ms=self.pending / 16)
        self.peak = max(self.peak, self.pending)

    def advance(self, samples):
        if self.failed:
            return
        self.pending = max(0, self.pending - samples)
        self.quiet_tail = min(self.quiet_tail, self.pending)
        if self.blocked and not self.pending:
            self.trace.log("mic_caught_up", peak_ms=self.peak / 16)
            self.peak = 0
            self.blocked = False
            self.drained.set()

    async def ready(self):
        while self.blocked and not self.failed:
            await self.drained.wait()
        return not self.failed

    def abort(self):
        if not self.failed:
            self.blocked = self.failed = True
            self.trace.log("mic_aborted", pending_ms=self.pending / 16)
            self.drained.set()
