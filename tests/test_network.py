from unittest.mock import Mock

import numpy as np
import pytest

from bench.network import Link, PacketSchedule, Receiver, inbound_delta


def test_seeded_loss_jitter_and_reorder_cover_both_directions():
    def sequence(seed, direction):
        p = PacketSchedule("burst", seed, direction)
        return [p.delay(i) for i in range(500)]

    a = sequence(1, "down")
    assert a == sequence(1, "down")
    assert a != sequence(1, "up") and a != sequence(2, "down")
    assert any(a[i] is None and a[i + 1] is None for i in range(499))
    assert any(x is not None and y is not None and x > y + 20 for x, y in zip(a, a[1:], strict=False))
    assert PacketSchedule("clear", 0, "up").delay(1) == 0
    with pytest.raises(ValueError):
        PacketSchedule("invalid", 0, "up")


def test_rtp_decode_clock_handles_wrap_holes_late_and_reordered_without_compression():
    data = np.zeros((5000, 2), dtype="<i2")
    s = {}
    sink = Receiver(data, s)

    def packet(i, t):
        sink.receive((65535 + i) % 65536, (2**32 - 160 + 160 * i) % 2**32, bytes([5 + i]) * 160, t)

    packet(0, 400)
    assert sink.heard(550) == 0
    assert sink.heard(730) == 720
    packet(2, 739)
    packet(1, 761)  # arrived after scheduled playout
    packet(3, 931)
    packet(3, 957)
    packet(5, 1102)
    packet(4, 1140)
    assert s["late"] == 1 and s["duplicate"] == 1 and s["reordered"] == 2
    assert np.all(data[560:720, 1]) and not np.any(data[720:880, 1])
    assert np.all(data[880:1520, 1])
    assert sink.heard(980) == 0 + 720
    assert sink.heard(1900) == 1520
    assert sink.heard(1910) == 1520


def test_never_count_future_voice_toward_barge_in_or_play_silent_packet():
    pcm = np.zeros((5000, 2), dtype="<i2")
    s = {}
    sink = Receiver(pcm, s)
    sink.receive(9, 0, bytes([90]) * 160, 0)
    sink.receive(10, 160, bytes([255]) * 160, 131)
    assert sink.heard(100) == 0
    assert sink.heard(319) == 0
    assert sink.heard(320) == 320
    assert sink.heard(480) == 320


def test_browser_interval_requires_unchanged_stream_and_advancing_counters():
    r = dict(
        id="first",
        ssrc=1,
        peer=0,
        jitterBufferEmittedCount=10,
        jitterBufferDelay=0.4,
        concealedSamples=4,
        packetsDiscarded=14,
        packetsLost=3,
        packetsReceived=60,
    )
    n = dict(
        r,
        jitterBufferEmittedCount=30,
        jitterBufferDelay=0.6,
        packetsLost=2,
        packetsReceived=95,
        packetsDiscarded=16,
        concealedSamples=10,
    )
    d = inbound_delta([r], [n])
    assert d["residence_ms"] == 10 and d["concealedSamples"] == 6
    assert d["packetsLost"] == -1 and d["packetsDiscarded"] == 2
    for bad in [
        dict(n, ssrc=2),
        dict(n, id="next"),
        dict(n, jitterBufferDelay=0.1),
        dict(n, jitterBufferEmittedCount=10),
        dict(n, packetsReceived=20),
    ]:
        assert inbound_delta([r], [bad]) is None
    assert inbound_delta([], []) is None


@pytest.mark.asyncio
async def test_retirement_cancels_pending_deliveries():
    out = Mock()
    line = Link("fixed", 22, "down", out)
    line.submit(1)
    assert line.stats["offered"] == 1 and len(line.pending) == 1
    line.close()
    assert line.stats["cancelled"] == 1 and not line.pending
    out.assert_not_called()
