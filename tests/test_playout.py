"""Exercise capture lifetime and frame ordering independently of provider calls."""

import asyncio
from array import array
from unittest.mock import MagicMock

import pytest

from workers.playout import Destination, Playout

pytestmark = pytest.mark.asyncio


class Frame:
    def __init__(self, data, rate=16000, channels=1, count=None):
        self.data = memoryview(data).cast("h")
        self.sample_rate = rate
        self.num_channels = channels
        self.samples_per_channel = count or len(self.data) // channels


def pcm(n=160, level=1500, channels=1):
    return Frame(array("h", [level] * n * channels).tobytes(), channels=channels)


async def test_cancel_waiter_then_revoke_blocks_late_reentry_and_keeps_replacement():
    sent = []
    received = []
    started = asyncio.Event()
    proceed = asyncio.Event()

    async def capture(source, frame):
        sent.append(frame.data[0])
        started.set()
        await proceed.wait()
        received.extend(frame.data)

    def flush(source):
        received.clear()

    sink = Destination(None, capture, flush)
    first = asyncio.create_task(sink.write(pcm(12480)))
    await started.wait()
    waiting = asyncio.create_task(sink.write(pcm(160, 1600)))
    await asyncio.sleep(0)
    sink.clear()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(sink.write(pcm(260, 2300)))
    await asyncio.sleep(0)
    assert sent == [1500]
    proceed.set()
    await asyncio.gather(waiting, second)
    assert received == [2300] * 260
    assert sent == [1500, 2300, 2300]
    await sink.close()


async def test_hold_keeps_exact_cursor_including_non_integral_stereo_tail():
    received = []
    started = asyncio.Event()

    async def capture(source, frame):
        if not received:
            assert sink.hold(0.3)
            started.set()
        received.extend(frame.data)

    sink = Destination(None, capture, lambda _: None)
    samples = array("h", range(600, 2202))
    original = Frame(samples.tobytes(), channels=2)
    task = asyncio.create_task(sink.write(original))
    await started.wait()
    assert len(received) == 320
    assert not task.done()
    sink.continue_playing()
    await task
    assert received == list(samples)
    await sink.close()


async def test_no_queue_growth_timeout_quarantines_native_generation():
    async def hang(source, frame):
        await asyncio.Event().wait()

    sink = Destination(None, hang, lambda _: None)
    tasks = [asyncio.create_task(sink.write(pcm())) for _ in range(4)]
    await asyncio.sleep(0)
    with pytest.raises(RuntimeError, match="backpressure"):
        await sink.write(pcm())
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert isinstance(results[0], TimeoutError)
    with pytest.raises(RuntimeError, match="closed"):
        await sink.write(pcm())
    await sink.close()


async def test_speech_evidence_extends_only_active_hold_and_blocks_old_sdk_frames():
    trace = MagicMock()
    sent = []

    async def capture(src, frame):
        sent.append(frame.data[0])

    guard = Playout(capture, lambda _: None, trace)
    sink = guard.sink(None)
    guard.hold()
    assert sink.resume.is_set()
    await sink.write(pcm())
    guard.hold()
    assert not sink.resume.is_set()
    first = sink.timer.when()
    guard.listen()
    assert first < sink.timer.when()
    last = sink.timer.when()
    guard.listen()
    assert sink.timer.when() == last
    guard.interrupt()
    await sink.write(pcm(160, 2000))
    assert sent == [1500]
    guard.authorize()
    await sink.write(pcm(160, 2500))
    assert sent == [1500, 2500]
    guard.listen()
    assert sink.resume.is_set()
    await sink.close()


async def test_first_frame_and_new_destination_honor_pending_caller_hold():
    sent = []

    async def capture(source, frame):
        sent.append(source)

    guard = Playout(capture, lambda source: None, MagicMock())
    guard.hold(pending=True)
    guard.listen()
    sink = guard.sink("first audio")
    pending = asyncio.create_task(sink.write(pcm()))
    await asyncio.sleep(0.01)
    assert not sent and not pending.done()
    guard.resume()
    await pending
    assert sent == ["first audio"]
    await sink.close()


async def test_corroboration_reclaims_short_hold_without_extending_absolute_cap():
    async def capture(source, frame):
        pass

    guard = Playout(capture, lambda source: None, MagicMock())
    sink = guard.sink(None)
    await sink.write(pcm())
    guard.hold()
    original = guard.held_at
    await asyncio.sleep(0.29)
    assert sink.resume.is_set()
    guard.listen()
    assert not sink.resume.is_set()
    assert sink.timer.when() <= original + 1.255
    guard.interrupt()
    guard.authorize()
    await sink.write(pcm())
    guard.hold()
    assert not sink.resume.is_set()
    assert guard.held_at > original
    guard.interrupt()
    await sink.close()


async def test_sdk_write_created_while_blocked_stays_blocked_after_authorization():
    sent = []

    async def capture(source, frame):
        sent.append(frame.data[0])

    playout = Playout(capture, lambda _: None, MagicMock())
    sink = playout.sink(None)
    playout.interrupt()
    stale = sink.write(pcm(level=1100))
    playout.authorize()
    await stale
    await sink.write(pcm(level=2200))
    await sink.close()
    assert sent == [2200]

