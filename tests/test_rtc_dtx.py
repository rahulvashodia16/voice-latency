import asyncio
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

from bench import rtc_dtx
from bench.rtc_dtx import Cue, inspect_return, interval, packet_end, publish_options, schedule, summarize


def stats(ts=1000, packets=100, samples=2000):
    return dict(
        id="rtp", peer=0, ssrc=77, timestamp=ts, frames=ts * 48,
        packetsReceived=packets, packetsLost=0, packetsDiscarded=2,
        jitter=0.002, jitterBufferDelay=samples * 0.04, jitterBufferTargetDelay=samples * 0.03,
        jitterBufferEmittedCount=samples, concealedSamples=12, silentConcealedSamples=5,
    )


def test_default_publish_does_not_set_dtx_or_change_red():
    assert publish_options("default") == {}
    assert publish_options("off") == {"dtx": False}
    with pytest.raises(ValueError):
        publish_options("on")


def test_packet_end_is_exclusive_and_requires_contiguous_pcm():
    packet = b"PCM1" + (3).to_bytes(4, "little") + bytes(960)
    assert packet_end(packet, 3) == 1920
    for bad in (packet[:-2], b"ABC1" + packet[4:], packet[:4] + bytes(4) + packet[8:]):
        with pytest.raises(ValueError):
            packet_end(bad, 3)


def test_counter_deltas_use_elapsed_rtp_time_and_emitted_samples():
    first = stats()
    second = dict(stats(2250, 110, 2500), frames=94000, concealedSamples=60)
    result = interval(first, second)
    assert result["packets_per_s"] == 8
    assert result["mean_buffer_ms"] == 40
    assert result["target_ms"] == 30
    assert result["concealed_samples"] == 48
    assert interval(first, stats(2000, 100, 2000))["mean_buffer_ms"] is None


@pytest.mark.parametrize("change", [dict(ssrc=0), dict(peer=2), dict(timestamp=999),
                                   dict(packetsReceived=99), dict(jitterBufferDelay=0)])
def test_reject_counter_resets_or_new_track(change):
    with pytest.raises(ValueError):
        interval(stats(), dict(stats(2000, 105, 2500), **change))


def fixture():
    source = np.zeros(24 * 500, dtype="<i2")
    source[24 * 50:24 * 350] = 1800
    source[24 * 150:24 * 180] = 0
    cue = Cue("example", 48000, source.tobytes())
    stereo = np.zeros((144000, 2), dtype="<i2")
    start = cue.frame + 48 * 120
    stereo[start:start + 2 * len(source), 1] = np.repeat(source, 2)
    return cue, stereo


def test_same_clock_opening_and_tail_include_the_actual_leading_silence():
    cue, stereo = fixture()
    item, = inspect_return(stereo, [cue], [])
    assert item["onset_ms"] == 170
    assert item["tail_ms"] == 470
    assert item["span_change_ms"] == 0
    assert item["reference_onset_ms"] == 50
    stereo[cue.frame + 48 * 400:, 1] = 0
    short, = inspect_return(stereo, [cue], [])
    assert short["span_change_ms"] == -70


def test_no_valid_measurement_on_gaps_missing_audio_or_pretrigger_audio():
    cue, stereo = fixture()
    with pytest.raises(ValueError, match="discontinuity"):
        inspect_return(stereo, [cue], [[8192, -128]])
    with pytest.raises(ValueError, match="Missing"):
        inspect_return(stereo * 0, [cue], [])
    stereo[9600:14400, 1] = 1400
    with pytest.raises(ValueError, match="Unexpected"):
        inspect_return(stereo, [cue], [])


def test_cross_call_summary_uses_matching_phrases_not_temporal_order():
    def call(arm, values):
        turns = [dict(phrase=name, onset_ms=x, span_change_ms=0, quiet=dict(packets_per_s=5),
                      response=dict(mean_buffer_ms=33, concealed_samples=0)) for name, x in values]
        return dict(block=1, arm=arm, turns=turns)
    a = call("default", [("a", 90), ("b", 140)])
    b = call("off", [("b", 120), ("a", 100)])
    report = summarize([a, b])
    assert {p["phrase"]: p["off_minus_default_ms"] for p in report["pairs"]} == {"a": 10, "b": -20}
    assert report["median_off_minus_default_ms"] == -5
    with pytest.raises(ValueError, match="pair"):
        summarize([a])
    with pytest.raises(ValueError, match="pair"):
        summarize([a, b, b])

def test_schedule_grids_the_uplink_and_leaves_idle_time_without_trimming_tail():
    # Artificial levels are used in memory, with no audio I/O.
    source = np.zeros(12127, dtype="<i2")
    source[700:9800] = -1500
    bank = {s: [source.tobytes()] for s in ("a", "b")}
    a, b = schedule(bank, ("a", "b"))
    assert a.frame == 120000 and b.frame % 480 == 0
    assert 120000 <= b.frame - a.end < 120480
    assert a.pcm == b.pcm == source[700-192:].tobytes()
    with pytest.raises(ValueError, match="Silent"):
        schedule({"a": [bytes(400)]}, ["a"])


def test_drive_acknowledges_only_the_caller_and_cleans_up(monkeypatch):
    async def run():
        sender = dict(writes=[])
        calls = []
        served = asyncio.Event()

        async def publish(data, **kwargs):
            calls.append((data, kwargs))

        async def fake_phrase(source, cue, received):
            served.set()
            return dict(trigger_frame=cue.frame)

        monkeypatch.setattr(rtc_dtx, "send_phrase", fake_phrase)
        listeners = {}

        def register(name):
            def decorator(fn):
                listeners[name] = fn
                return fn
            return decorator

        def remove(name, fn):
            assert listeners.pop(name) is fn

        room = SimpleNamespace(
            on=register, off=remove, local_participant=SimpleNamespace(publish_data=publish)
        )
        cue = Cue("example", 960, b"")
        pump = asyncio.create_task(rtc_dtx.drive(room, None, [cue], sender))
        await asyncio.sleep(0)
        try:
            def packet(data, identity="caller"):
                listeners["data_received"](
                    SimpleNamespace(
                        data=data, topic="pcm", participant=SimpleNamespace(identity=identity)
                    )
                )

            packet(b"PCM?", identity="other")
            packet(b"PCM?")
            for seq in range(2):
                packet(b"PCM1" + seq.to_bytes(4, "little") + bytes(960))
            await asyncio.wait_for(served.wait(), 1)
        finally:
            pump.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pump
        assert calls == [(b"PCM!", dict(reliable=True, destination_identities=["caller"]))]
        assert not listeners
        assert sender == dict(packets=2, writes=[dict(trigger_frame=960)])

    asyncio.run(run())


def test_submit_guard_keeps_tail_and_only_pads_last_quantum(monkeypatch):
    class Frame:
        def __init__(self, data, sample_rate, num_channels, samples_per_channel):
            self.data = memoryview(data).cast("h")
            self.sample_rate, self.num_channels = sample_rate, num_channels
            self.samples_per_channel = samples_per_channel

    class Source:
        queued_duration = 0.0

        def __init__(self):
            self.blocks = []
            self.drained = False

        async def capture_frame(self, frame):
            self.blocks.append(bytes(frame.data))

        async def wait_for_playout(self):
            self.drained = True

        def clear_queue(self):
            raise AssertionError("Unexpected clear")

    rtc = SimpleNamespace(AudioFrame=Frame, AudioSource=Source)
    monkeypatch.setitem(sys.modules, "livekit", SimpleNamespace(rtc=rtc))
    native = Source()
    pcm = bytes(480) + np.full(265, -3210, dtype="<i2").tobytes()
    info = asyncio.run(rtc_dtx.send_phrase(native, Cue("synthetic", 480, pcm), time.monotonic_ns()))
    assert [len(block) for block in native.blocks] == [480, 480, 480]
    assert b"".join(native.blocks) == pcm + bytes(430)
    assert native.drained
    assert info["first_voiced"]["submit_after_packet_ms"] >= info["first"]["submit_after_packet_ms"]
