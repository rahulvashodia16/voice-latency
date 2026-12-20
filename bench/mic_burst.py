"""Test actual LiveKit PCM packet decoding under deterministic receive bursts.

No room, provider or real microphone. No answer score. Run with the LiveKit
worker environment. The input is identical in each adjacent pair.
"""

import argparse
import asyncio
import hashlib
import json
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from workers.cloud import MicrophonePackets
from workers.livekit.local import packet_input
from workers.packet_window import PacketWindow


class Trace:
    def __init__(self):
        self.errors = []
        self.events = []

    def log(self, event, **fields):
        self.events.append((event, fields))

    def failure(self, exc):
        self.errors.append(type(exc).__name__)


class Room:
    def on(self, event):
        assert event == "data_received"

        def register(fn):
            self.receive = fn
            return fn

        return register


def packet(index, rng):
    return SimpleNamespace(
        topic="pcm",
        participant=SimpleNamespace(identity="sender"),
        data=b"PCM1" + index.to_bytes(4, "little") + rng.randbytes(960),
    )


async def attempt(n, protected, *, drain=False, gap=False):
    trace = Trace()
    room, stop = Room(), asyncio.Event()
    window = PacketWindow(trace) if protected else None
    rng = random.Random(910287)
    reference = hashlib.sha256()
    actual = hashlib.sha256()
    count = received = 0
    peak = 0

    class ObservedDecoder(MicrophonePackets):
        # Independent live resamplers can differ in their low bits. Tap the
        # real decoder before the queue, and compare those exact bytes after
        # handoff. Never substitute a test implementation for the decoder.
        def decode(self, data, identity):
            nonlocal count
            frames = super().decode(data, identity)
            for frame in frames:
                assert frame.samples_per_channel == PacketWindow.samples_per_packet
                reference.update(bytes(frame.data))
                count += 1
            return frames

    with patch("workers.cloud.MicrophonePackets", ObservedDecoder):
        source = packet_input(room, trace, stop, "sender", window=window)

    async def pull():
        nonlocal received
        async with asyncio.timeout(1):
            frame = await anext(source)
        actual.update(bytes(frame.data))
        received += 1
        return frame

    # Simulate data events running together after a loop stall. The drain
    # variant empties the SDK-facing queue but stalls final STT processing.
    for i in range(n):
        value = packet(i, rng)
        if gap and i == 5:
            value.data = b"PCM1" + (i + 1).to_bytes(4, "little") + value.data[8:]
        room.receive(value)
        if window:
            peak = max(peak, window.pending)
        if drain and not stop.is_set():
            while received < count:
                await pull()

    held = window.blocked if window else None
    if not stop.is_set():
        while received < count:
            frame = await pull()
            if window:
                window.advance(frame.samples_per_channel)
        if drain and window:
            window.advance(window.pending)
        if count != n or received != n or reference.digest() != actual.digest():
            raise RuntimeError("Queue changed the delivered PCM")
        if window and (window.blocked or window.pending):
            raise RuntimeError("Dropped, reordered or stale input")

    hard = gap or not drain and n > (PacketWindow.capacity if protected else 50)
    hard = hard or drain and protected and n > PacketWindow.capacity
    if bool(stop.is_set()) != bool(hard) or len(trace.errors) != int(hard):
        raise RuntimeError("Wrong overload behavior")
    if window and not gap and held != (count > 50):
        raise RuntimeError("Expected a hold above normal capacity")
    return dict(
        variant="window" if protected else "control",
        frames=n,
        stalled_after_read=drain,
        discontinuity=gap,
        stopped=stop.is_set(),
        errors=trace.errors,
        peak_ms=peak / 16 if window else None,
        hold=held,
        reference=reference.hexdigest(),
        actual=actual.hexdigest() if not stop.is_set() else None,
    )


async def run(out):
    rows = [
        await attempt(size, active, drain=drain, gap=gap)
        for size, drain, gap in [(x, False, False) for x in (20, 50, 80, 250, 400, 420)]
        + [(250, True, False), (420, True, False), (20, False, True)]
        for active in (False, True)
    ]
    out.write_text(json.dumps(rows, indent=2) + "\n")
    print(len(rows), "cases tested")
    for x, y in zip(rows[::2], rows[1::2], strict=True):
        print(
            x["frames"],
            "draining",
            x["stalled_after_read"],
            "gap",
            x["discontinuity"],
            "control",
            x["errors"] or "intact",
            "window",
            y["errors"] or "intact",
            "peak ms",
            y["peak_ms"],
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    asyncio.run(run(p.parse_args().out))
