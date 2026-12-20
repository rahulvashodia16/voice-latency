"""Serialize interruptible RTC writes across native and Python task lifetimes.

A canceled Python await does not retract PCM already copied into the Rust FFI.
Hold the writer lock until its real callback, then clear stale samples again.
In particular, never submit a many-queue-length frame as one native request.
"""

import asyncio
import hashlib
import time
from collections import deque
from contextlib import asynccontextmanager
from unittest.mock import patch


def _zero_bytes(data):
    # Count whole silent PCM16 samples, never part of a sample.
    samples = memoryview(data).cast("h")
    return 2 * next((i for i, value in enumerate(samples) if value), len(samples))


def _disposed(source):
    # Both pinned livekit-rtc versions silently return on a disposed handle.
    return getattr(getattr(source, "_ffi_handle", None), "disposed", False) is True


class NativeReceipt:
    """One answer, one unfiltered mono PCM16 track, no retained speech.

    Hash the worker's post-trim bytes and the RTC sink's accepted bytes in
    order. The two SDKs use a 24 kHz source. Only at a phrase boundary can
    Pipecat pad the last 20 ms chunk or LiveKit add a 10 ms silent marker.
    A receipt attests to local submission, never remote audibility.
    """

    RATE = 24000
    MARKER = 2 * RATE // 100
    CHUNK = 2 * RATE // 50

    def __init__(self):
        self.source = None
        self.failed = False
        self.refused = False
        self.expected = hashlib.sha256()
        self.captured = hashlib.sha256()
        self.offered = self.taken = self.extra = self.zeros = 0
        self.starts = deque()

    def refuse(self):
        # A known lost write invalidates the remainder of this answer. Keep
        # this separate from post-hoc comparison and SDK padding diagnostics.
        self.failed = self.refused = True

    def expect(self, data, *, first):
        if first:
            self.starts.append((self.offered, _zero_bytes(data)))
        elif self.zeros and not self.starts:
            self.failed = True  # Surplus silence within a streaming phrase.
        self.expected.update(data)
        self.offered += len(data)

    def _padding(self, count):
        return count in (0, self.MARKER, -(self.taken + self.extra) % self.CHUNK)

    def accept(self, source, frame):
        if self.failed:
            return
        if self.source is None:
            self.source = source
        if (
            source is not self.source or _disposed(self.source)
            or frame.sample_rate != self.RATE or frame.num_channels != 1
            or len(frame.data) < frame.samples_per_channel
        ):
            self.failed = True
            return
        data = frame.data[:frame.samples_per_channel].cast("B")
        while data and not self.failed:
            if self.taken == self.offered:
                self.zeros += len(data)
                self.failed = any(data) or self.zeros > self.CHUNK
                return
            if self.starts and self.taken == self.starts[0][0]:
                zero = _zero_bytes(data)
                self.zeros += zero
                data = data[zero:]
                if not data:
                    return
                _, leading = self.starts.popleft()
                added = self.zeros - leading
                if not self._padding(added) or (not self.taken and added):
                    self.failed = True
                    return
                self.extra += added
                self.zeros = 0
                self.captured.update(bytes(leading))
                self.taken += leading
            until = self.starts[0][0] if self.starts else self.offered
            n = min(len(data), until - self.taken)
            self.captured.update(data[:n])
            self.taken += n
            data = data[n:]

    def matches(self):
        return (
            not self.failed and self.source is not None and not _disposed(self.source)
            and self.taken == self.offered > 0 and not self.starts and self._padding(self.zeros)
            and self.expected.digest() == self.captured.digest()
        )

    def pending(self):
        return getattr(self.source, "queued_duration", 0) > 0


class Destination:
    """One writer per output track, scoped to a single isolated call."""

    def __init__(self, source, capture, flush, trace=None):
        self.source = source
        self.capture = capture
        self.flush = flush
        self.trace = trace
        self.generation = 0
        self.writing = asyncio.Lock()
        self.outstanding = set()
        self.running = True
        self.blocked = False
        self.last_voice = -float("inf")
        self.resume = asyncio.Event()
        self.resume.set()
        self.timer = None
        self.receipt = None

    def hold(self, duration, *, pending=False):
        """Stop future submissions. Retain the current cursor during a short pause."""
        if not self.running or self.timer or (not pending and time.monotonic() - self.last_voice > 0.16):
            return False
        self.resume.clear()
        self.timer = asyncio.get_running_loop().call_later(duration, self._expired)
        return True

    def _expired(self):
        if self.trace:
            self.trace.log("hold_expired")
        self.continue_playing()

    def continue_playing(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.resume.set()

    def clear(self):
        if self.receipt:
            self.receipt.failed = True
        self.generation += 1
        self.continue_playing()
        if self.running:
            self.flush(self.source)

    def _done(self, task):
        self.outstanding.discard(task)
        if not task.cancelled():
            # A canceled framework task might no longer be there to retrieve it.
            exc = task.exception()
            if exc and self.trace:
                self.trace.log("output_fault", kind=type(exc).__name__)

    def write(self, frame):
        # Capture *both* permission and generation at invocation. Opening
        # the gate later cannot authorize a packet offered while it was shut.
        if self.blocked:
            return asyncio.sleep(0)
        return self._write(frame, self.generation, receipt=self.receipt)

    async def _write(self, frame, ticket, *, live=None, receipt=None):
        if ticket != self.generation or (live is None and receipt is not self.receipt):
            return
        if not self.running:
            raise RuntimeError("RTC output closed")
        if self.blocked and live is None:
            # SDK output buffers can continue draining between the speech event
            # and framework cancellation. Do not tag their tail as a new answer.
            await asyncio.sleep(0)
            return
        if receipt and receipt.refused:
            return
        if len(self.outstanding) >= 4:
            if receipt:
                receipt.refuse()
            raise RuntimeError("RTC output backpressure")
        native = asyncio.create_task(self._submit(ticket, frame, live, receipt))
        self.outstanding.add(native)
        native.add_done_callback(self._done)
        try:
            await asyncio.shield(native)
        except asyncio.CancelledError:
            # The actual native operation retains the lock across cancellation.
            if ticket == self.generation and (live is not None or receipt is self.receipt):
                self.clear()
            raise

    async def _submit(self, ticket, frame, live=None, receipt=None):
        async with self.writing:
            if (
                ticket != self.generation or not self.running
                or (live is None and receipt is not self.receipt)
            ):
                return
            try:
                # Use the smaller of the normal packet size and one RTC quantum.
                size = max(1, frame.sample_rate // 100)
                for start in range(0, frame.samples_per_channel, size):
                    await self.resume.wait()
                    if (
                        ticket != self.generation or not self.running
                        or (live is None and receipt is not self.receipt)
                        or (receipt is not None and receipt.refused)
                    ):
                        break
                    if live is not None and not live():
                        self.clear()
                        return
                    part = frame
                    if frame.samples_per_channel > size:
                        length = min(size, frame.samples_per_channel - start)
                        channels = frame.num_channels
                        data = frame.data[channels * start : channels * (start + length)].tobytes()
                        part = type(frame)(data, frame.sample_rate, channels, length)
                    if max(map(abs, part.data), default=0) > 400:
                        self.last_voice = time.monotonic()
                    async with asyncio.timeout(1):
                        accepted = await self.capture(self.source, part)
                    if receipt:
                        if accepted is False or _disposed(self.source):
                            receipt.refuse()
                            if self.trace:
                                self.trace.log("output_fault", kind="native_refusal")
                            return
                        receipt.accept(self.source, part)
            except BaseException as exc:
                if receipt:
                    receipt.refuse()
                if isinstance(exc, TimeoutError):
                    # Quarantine even if the native clear also fails.
                    self.running = False
                    self.flush(self.source)
                raise
            finally:
                if self.running and ticket != self.generation:
                    self.flush(self.source)
                    if self.trace:
                        self.trace.log("stale_capture_drained")

    async def close(self):
        if self.receipt:
            self.receipt.failed = True
        self.generation += 1
        self.continue_playing()
        # The SDK may have already disposed the source. Do not submit a
        # fresh clear against a disposed track on normal call shutdown.
        self.running = False
        await asyncio.gather(*tuple(self.outstanding), return_exceptions=True)


class Playout:
    def __init__(self, capture, flush, trace):
        self.destinations = {}
        self.receipt = None
        self.capture, self.flush, self.trace = capture, flush, trace
        self.held_at = -float("inf")
        self.extended = False
        self.until = -float("inf")
        self.blocked = False

    def sink(self, source):
        if source not in self.destinations:
            self.destinations[source] = Destination(source, self.capture, self.flush, self.trace)
            self.destinations[source].blocked = self.blocked
            self.destinations[source].receipt = self.receipt
            remaining = self.until - time.monotonic()
            if remaining > 0 and not self.blocked:
                self.destinations[source].hold(remaining, pending=True)
        return self.destinations[source]

    def missed_sink(self):
        if len(self.destinations) == 1:
            sink, = self.destinations.values()
            if (
                sink.running and not _disposed(sink.source)
                and getattr(sink.source, "sample_rate", None) == 24000
                and getattr(sink.source, "num_channels", None) == 1
            ):
                return sink

    async def play_missed(self, pcm, live):
        """Use the same RTC writer lock, keeping every delayed SDK packet blocked."""
        from livekit import rtc

        sink = self.missed_sink()
        if not sink or not self.blocked or not sink.blocked or not live():
            return False
        ticket = sink.generation

        def current():
            return self.blocked and sink.blocked and ticket == sink.generation and live()

        done = False
        try:
            frame = rtc.AudioFrame(pcm, 24000, 1, len(pcm) // 2)
            await sink._write(frame, ticket, live=current)
            if current():
                await sink.source.wait_for_playout()
                done = current()
            return done
        finally:
            if not done and ticket == sink.generation:
                sink.clear()

    def recently_audible(self):
        now = time.monotonic()
        return any(now - s.last_voice <= 0.38 or s.timer for s in self.destinations.values())

    def hold(self, *, pending=False):
        now = time.monotonic()
        if self.blocked or now < self.until or now - self.held_at < 0.6:
            return
        if not pending and not any(now - s.last_voice <= 0.16 for s in self.destinations.values()):
            return
        self.held_at = now
        self.until = now + 0.26
        self.extended = False
        for sink in self.destinations.values():
            sink.hold(0.26, pending=True)
        self.trace.log("output_held", pending=pending)

    def listen(self):
        """Confirmation can reclaim an expired short pause within its absolute limit."""
        if self.extended or self.blocked:
            return
        left = self.held_at + 1.25 - time.monotonic()
        if left <= 0:
            return
        self.until = self.held_at + 1.25
        for sink in self.destinations.values():
            sink.continue_playing()
            sink.hold(left, pending=True)
        self.extended = True
        self.trace.log("hold_extended")

    def resume(self):
        self.until = -float("inf")
        self.extended = True
        for sink in self.destinations.values():
            sink.continue_playing()

    def interrupt(self):
        if self.receipt:
            self.receipt.failed = True
        self.blocked = True
        self.until = self.held_at = -float("inf")
        self.extended = False
        for sink in self.destinations.values():
            sink.blocked = True
            sink.clear()

    def authorize(self):
        if self.receipt:
            self.receipt.failed = True
        self.receipt = NativeReceipt()
        self.blocked = False
        for sink in self.destinations.values():
            sink.blocked = False
            sink.receipt = self.receipt
        return self.receipt


@asynccontextmanager
async def protect_playout(trace, *, clarify_missed=False):
    # Each cloud worker has one call and one RTC output. Install only inside
    # that scoped worker, and retain the framework's instrumentation.
    from livekit import rtc

    guard = Playout(rtc.AudioSource.capture_frame, rtc.AudioSource.clear_queue, trace)

    def capture(source, frame):
        return guard.sink(source).write(frame)

    def clear(source):
        guard.sink(source).clear()

    init = rtc.AudioSource.__init__

    def configure(source, sample_rate, num_channels, queue_size_ms=1000, loop=None):
        # Match the sender queue across frameworks. Keep receiver recovery intact.
        depth = min(60, queue_size_ms)
        init(source, sample_rate, num_channels, queue_size_ms=depth, loop=loop)
        if clarify_missed:
            guard.sink(source)  # The first missed turn may precede any ordinary SDK output.
        trace.log("rtc_source", depth_ms=depth, rate=sample_rate)

    with (
        patch.object(rtc.AudioSource, "__init__", configure),
        patch.object(rtc.AudioSource, "capture_frame", capture),
        patch.object(rtc.AudioSource, "clear_queue", clear),
    ):
        try:
            yield guard
        finally:
            await asyncio.gather(
                *(s.close() for s in guard.destinations.values()), return_exceptions=True
            )
