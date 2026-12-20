"""Small deterministic stream probes with no installed recognition models."""

import io

import numpy as np
import pytest

from bench.stream_preview import DECODERS, FRAME, Online, run


class Stream:
    def __init__(self):
        self.blocks = []
        self.next = 2

    def accept_waveform(self, rate, x):
        assert rate == 16000 and x.dtype == np.float32 and len(x) == FRAME
        self.blocks.append(np.rint(x * 32768).astype("<i2").tobytes())


class Model:
    def __init__(self):
        self.streams = []

    def create_stream(self):
        self.streams.append(Stream())
        return self.streams[-1]

    def is_ready(self, s):
        return len(s.blocks) >= s.next

    def decode_stream(self, s):
        s.next += 2

    def get_result(self, s):
        return str(s.next // 4)


def block(index):
    return np.full(FRAME, index, dtype="<i2").tobytes()


def test_no_skips_duplicates_padding_or_endpoint():
    raw = io.BytesIO(b"".join(block(i) for i in range(30)))
    model = Model()
    seen = []
    tap = Online(raw, model, lambda *item: seen.append(item))
    for i in range(13):
        assert tap.read(1024) == block(i)
    assert not seen and not model.streams
    tap.start()
    for i in range(13, 19):
        assert tap.read(1024) == block(i)
    tap.end()
    assert model.streams[0].blocks == [block(i) for i in range(3, 19)]
    # Onset is found at block thirteen. A result produced from the first
    # two retained blocks keeps that older sample clock during catch-up.
    assert seen[0] == ("start", "", 13 * FRAME)
    assert seen[1] == ("partial", "1", 5 * FRAME)
    assert [t for event, t, _ in seen if event == "partial"] == ["1", "2", "3", "4"]
    assert all(event in {"start", "partial"} for event, _, _ in seen)
    tap.read(1024)
    tap.start()
    tap.read(1024)
    tap.end()
    assert model.streams[1].blocks == [block(19), block(20)]
    assert seen[-1] == ("partial", "1", 21 * FRAME)


def test_cannot_skip_or_replay_audio():
    tap = Online(io.BytesIO(block(1)), Model(), lambda *args: None)
    with pytest.raises(ValueError):
        tap.start()
    tap.read(1024)
    tap.start()
    for sample in (0, FRAME, 2 * FRAME, 3 * FRAME):
        with pytest.raises(ValueError):
            tap.feed(block(2), sample)
    with pytest.raises(ValueError):
        tap.start()
    with pytest.raises(ValueError):
        tap.read(320)


@pytest.mark.parametrize("delay,count", [(176, 2), (560, 1)])
def test_received_quiet_resets_a_stream_only_once(delay, count):
    class VAD:
        def voice_confidence(self, data):
            return float(any(data))

    samples = [0] * 12 + [3120] * 17 + [0] * 10 + [4800] * 11 + [0] * 30
    raw = io.BytesIO(b"".join(block(i) for i in samples))
    model = Model()
    updates = []
    run(raw, model, VAD(), delay, lambda *e: updates.append(e))
    assert len(model.streams) == count
    assert sum(e[0] == "start" for e in updates) == count
    assert not any(e[0] == "end" for e in updates)
    assert all(0 < r[2] <= len(samples) * FRAME for r in updates)
    for i in (3120, 4800):
        assert sum(s.blocks.count(block(i)) for s in model.streams) == samples.count(i)


def test_shared_quiet_and_bounded_evaluation_modes():
    assert DECODERS["v2-retry"] == (176, 3)
    assert DECODERS["nemotron"] == DECODERS["zipformer"] == (560, 1)
    assert DECODERS["v2-long"] == (560, 3)
