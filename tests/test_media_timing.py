"""Offline fake-clock checks for experimental timing in the isolated worker."""

import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from livekit import rtc

from workers import common
from workers.playout import protect_playout


class Clock:
    def __init__(self):
        self.now = 0
        self.timers = []

    def advance(self, ms):
        self.now += ms * 1_000_000

    def call_later(self, seconds, callback):
        timer = SimpleNamespace(delay=seconds, callback=callback, cancel=Mock())
        self.timers.append(timer)
        return timer


@pytest.fixture
def messages(monkeypatch):
    rows = []
    monkeypatch.setattr(common, "send", lambda event, **data: rows.append(dict(event=event, **data)))
    return rows


@pytest.fixture
def clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(common, "time", SimpleNamespace(monotonic_ns=lambda: clock.now))
    monkeypatch.setattr(common, "asyncio", SimpleNamespace(get_running_loop=lambda: clock))
    return clock


def test_single_deadline_late_close_and_no_replay(clock, messages):
    trace = common.Trace(live=True, measure_media=True)
    trace.log("config")
    assert not clock.timers
    trace.log("ready")
    trace.log("ready")
    assert len(clock.timers) == 1
    ms = round(clock.timers[0].delay * 1000)
    clock.advance(ms + 110)
    trace.log("output_held", pending=True)
    assert messages[-1]["recent_media"] == {"overdue_ms": 110, "in_flight": 0}
    clock.timers[-1].callback()
    assert len(clock.timers) == 2
    clock.advance(ms + 1)
    trace.log("hold_expired")
    recent = messages[-1]["recent_media"]
    assert recent["loop_lag"] == {"ms": 110, "at_ns": (ms + 110) * 1_000_000}
    assert recent["overdue_ms"] == 1
    clock.timers[-1].callback()
    clock.advance(ms + 150)
    trace.end()
    trace.end()
    assert len(clock.timers) == 3
    clock.timers[-1].cancel.assert_called_once()
    summary, = [m["media"] for m in messages if m["event"] == "input_stats"]
    assert summary["loop_lag"] == {"count": 3, "peak_ms": 150, "peak_at_ns": clock.now}
    assert summary["capture_wait"] == {"count": 0}
    assert trace.media is None


@pytest.mark.asyncio
async def test_native_calls_ignore_pause_and_keep_drain_order(clock, messages, monkeypatch):
    trace = common.Trace(live=True, measure_media=True)
    trace.log("ready")
    calls = []
    source = type("Source", (), {"queued_duration": 0.014})()

    async def capture(self, frame):
        calls.append(frame.data[0])
        if frame.data[0] == 1800:
            clock.advance(6)
            guard.interrupt()
            clock.advance(53)
        else:
            clock.advance(2)

    def packet(value):
        return rtc.AudioFrame(struct.pack("<h", value) * 160, 16000, 1, 160)

    monkeypatch.setattr(rtc.AudioSource, "capture_frame", capture)
    monkeypatch.setattr(rtc.AudioSource, "clear_queue", lambda source: calls.append("clear"))
    with common.observe_output(trace):
        async with protect_playout(trace) as guard:
            await rtc.AudioSource.capture_frame(source, packet(0))
            guard.hold(pending=True)
            writer = asyncio.create_task(rtc.AudioSource.capture_frame(source, packet(1800)))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert calls == [0] and not writer.done()
            clock.advance(200)
            clock.timers[-1].callback()
            guard.resume()
            await writer
            assert calls == [0, 1800, "clear", "clear"]
            guard.authorize()
            await rtc.AudioSource.capture_frame(source, packet(1900))
    trace.end()
    assert rtc.AudioSource.capture_frame is capture
    accepted, = [m for m in messages if m["event"] == "output_accepted"]
    assert accepted["queued_ms"] == 14
    hold, = [m["recent_media"] for m in messages if m["event"] == "output_held"]
    drain, = [m["recent_media"] for m in messages if m["event"] == "stale_capture_drained"]
    assert hold["capture_wait"] == {"ms": 2, "at_ns": 2_000_000}
    assert drain["capture_wait"] == {"ms": 59, "at_ns": 261_000_000}
    assert drain["loop_lag"]["at_ns"] == 202_000_000
    assert messages[-1]["media"]["capture_wait"] == {"count": 3, "peak_ms": 59, "peak_at_ns": 261_000_000}


@pytest.mark.asyncio
async def test_failed_capture_and_late_completion_are_private(clock, messages, monkeypatch):
    trace = common.Trace(live=True, measure_media=True)
    trace.log("ready")
    source = SimpleNamespace(queued_duration=0)
    packet = SimpleNamespace(data=[1400])

    async def capture(self, frame):
        clock.advance(3)
        trace.log("output_held")
        if clock.now == 3_000_000:
            raise RuntimeError("private provider payload")
        trace.end()
        clock.advance(300)
        raise asyncio.CancelledError

    monkeypatch.setattr(rtc.AudioSource, "capture_frame", capture)
    with common.observe_output(trace):
        with pytest.raises(RuntimeError):
            await rtc.AudioSource.capture_frame(source, packet)
        with pytest.raises(asyncio.CancelledError):
            await rtc.AudioSource.capture_frame(source, packet)
    assert not any(m["event"] == "output_accepted" for m in messages)
    assert all(m["recent_media"]["in_flight"] == 1 for m in messages if m["event"] == "output_held")
    assert "private" not in json.dumps(messages)
    assert messages[-1]["media"]["capture_wait"] == {"count": 1, "peak_ms": 3, "peak_at_ns": 3_000_000}
    assert messages[-1]["media"]["in_flight"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("worker", ["livekit", "pipecat"])
async def test_serve_public_and_control_arm_isolation(worker, messages, monkeypatch):
    specs = [
        dict(action="start", worker=worker, condition="live", experiment=options)
        for options in ({}, {"native_end": False, "text_only": False, "max_drafts": None}, {})
    ]

    async def feed(factory, stream):
        protocol = factory()
        protocol.data_received(b"".join(json.dumps(s).encode() + b"\n" for s in specs))
        protocol.eof_received()

    async def run(spec, trace, stop):
        trace.log("ready")
        trace.log("hold_extended")

    monkeypatch.setattr(asyncio.get_running_loop(), "connect_read_pipe", feed)
    await common.serve(run)
    assert ["media" in m for m in messages if m["event"] == "input_stats"] == [False, True, False]
    assert ["recent_media" in m for m in messages if m["event"] == "hold_extended"] == [False, True, False]
