"""Synthetic RTC boundaries only. Never launch Chromium, a server, or a provider."""

import asyncio
import importlib.util
import json
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
from livekit import rtc

path = Path(__file__).resolve().parents[1] / "bench" / "duplex_bridge.py"
spec = importlib.util.spec_from_file_location("duplex_bridge", path)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


def packet(value, *, topic="pcm", caller="caller", reliable=True):
    if isinstance(value, int):
        value = b"PCM1" + value.to_bytes(4, "little") + b"\x00\x10" * 480
    return rtc.DataPacket(
        data=value, topic=topic,
        participant=SimpleNamespace(identity=caller) if caller else None,
        kind=rtc.DataPacketKind.KIND_RELIABLE if reliable else rtc.DataPacketKind.KIND_LOSSY,
    )


class FakeRoom(rtc.EventEmitter):
    def __init__(self):
        super().__init__()
        self.local_participant = SimpleNamespace(publish_data=AsyncMock(), publish_track=AsyncMock())
        self.disconnect = AsyncMock()
        self.connect = AsyncMock()


class FakeSource:
    queued_duration = 0.012

    def __init__(self, rate=24000, channels=1, queue_size_ms=40):
        assert (rate, channels, queue_size_ms) == (24000, 1, 40)
        self.frames = []
        self.aclose = AsyncMock()
        self.clears = 0

    def clear_queue(self):
        self.clears += 1

    async def capture_frame(self, frame):
        self.frames.append(frame)


async def eventually(condition):
    async with asyncio.timeout(1):
        while not condition():
            await asyncio.sleep(0)


class Synthetic(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.opened = []
        self.closed = 0
        self.sent = []
        self.room = FakeRoom()
        self.source = FakeSource()
        self.startup = asyncio.Event()
        self.release = asyncio.Event()
        self.release.set()
        self.flow = bridge._Bridge(self.factory)
        self.enterContext(patch.object(bridge.rtc, "Room", return_value=self.room))
        self.enterContext(patch.object(bridge.rtc, "AudioSource", FakeSource))
        self.enterContext(patch.object(bridge.rtc.LocalAudioTrack, "create_audio_track"))
        await self.flow.connect("loopback-stub", "stub")
        self.flow.notes = "limited notes"
        self.source = self.flow.source
        self.addAsyncCleanup(self.flow.close)

    @asynccontextmanager
    async def factory(self, notes, emit, log):
        self.opened.append(notes)
        self.startup.set()
        try:
            await self.release.wait()
            self.emit = emit
            self.log = log

            async def send(frame):
                self.sent.append(frame)

            yield send
        finally:
            self.closed += 1

    async def hello(self):
        self.room.emit("data_received", packet(b"PCM?"))
        await eventually(lambda: self.room.local_participant.publish_data.await_count)

    async def test_authenticated_handshake_and_production_resampler(self):
        self.release.clear()
        self.flow.receive(packet(b"PCM?", caller="different"))
        self.flow.receive(packet(b"PCM?", caller=None))
        self.flow.receive(packet(b"PCM?", topic="unrelated"))
        self.assertIsNone(self.flow.provider)
        self.assertEqual(self.flow.stats["rejected_packets"], 2)
        self.flow.receive(packet(b"PCM?"))
        await self.startup.wait()
        for _ in range(6):
            self.flow.receive(packet(b"PCM?"))
        self.room.local_participant.publish_data.assert_not_awaited()
        self.release.set()
        await eventually(lambda: self.flow.ready)
        await eventually(lambda: self.room.local_participant.publish_data.await_count)
        self.room.local_participant.publish_data.assert_awaited_once_with(
            b"PCM!", reliable=True, destination_identities=["caller"]
        )
        self.assertEqual(self.opened, ["limited notes"])
        self.assertFalse(self.room.connect.await_args.args[2].auto_subscribe)
        options = self.room.local_participant.publish_track.await_args.args[1]
        self.assertTrue(options.HasField("dtx") and not options.dtx)
        self.flow.receive(packet(0, caller="stranger"))
        self.flow.receive(packet(0))
        self.flow.receive(packet(1))
        await eventually(lambda: len(self.sent) == 2)
        self.assertEqual([len(frame) for frame in self.sent], [320, 320])
        self.assertTrue(all(isinstance(frame, bytes) for frame in self.sent))
        self.assertTrue(np.allclose(np.frombuffer(self.sent[1], "<i2"), 4096, atol=2))
        self.assertEqual(self.flow.stats["input_packets"], 2)
        self.assertIsNone(self.flow.failure)

    async def test_sequence_gap_and_invalid_packet(self):
        await self.hello()
        self.flow.receive(packet(0))
        self.flow.receive(packet(2))
        self.assertEqual(self.flow.failure, "input_packet")
        self.assertEqual(self.flow.stats["input_errors"], 1)
        gap, = [e for e in self.flow.events if e["event"] == "packet_gap"]
        self.assertEqual((gap["expected"], gap["actual"]), (1, 2))

    async def test_malformed_and_lossy(self):
        for bad in [packet(b"PCM1"), packet(0, reliable=False), packet(b"nope")]:
            flow = bridge._Bridge(None)
            flow.notes = ""
            flow.ready = True
            flow.receive(bad)
            self.assertEqual(flow.failure, "input_packet")
            self.assertEqual(flow.stats["input_packets"], 0)

    async def test_overflow_cannot_hide_missing_input(self):
        await self.hello()
        for seq in range(bridge.INPUT_FRAMES + 1):
            self.flow.receive(packet(seq))
        self.assertEqual(self.flow.failure, "input_overflow")
        self.assertEqual(self.flow.stats["input_overflows"], 1)
        self.assertEqual(self.flow.frames.qsize(), bridge.INPUT_FRAMES)
        await self.flow.close()
        self.assertGreater(self.flow.stats["unsent_packets"], 0)

    async def test_untrimmed_output_and_pre_recording_disclosure(self):
        await self.hello()
        early = bytes(480) + b"\x00\xfc" * 17
        await self.emit(bytes(480))
        await self.emit(early)
        self.flow.receive(packet(0))
        await self.emit(b"\x01\x05" * 250)
        frames = self.source.frames
        self.assertTrue(all(f.sample_rate == 24000 and f.num_channels == 1 for f in frames))
        self.assertEqual([f.samples_per_channel for f in frames], [240, 240, 17, 240, 10])
        self.assertEqual(b"".join(bytes(f.data) for f in frames),
                         bytes(480) + early + b"\x01\x05" * 250)
        self.assertEqual(self.flow.stats["early_return_samples"], 257)
        self.assertEqual(self.flow.stats["peak_source_queue_ms"], 12)
        self.assertEqual(self.flow.stats["submitted_samples"], 747)
        self.assertEqual(sum(e["event"] == "early_return" for e in self.flow.events), 1)

    async def test_blocked_capture_overflow_and_close(self):
        await self.hello()
        blocked = asyncio.Event()
        released = asyncio.Event()

        async def capture(frame):
            blocked.set()
            await released.wait()

        self.source.capture_frame = capture
        writer = asyncio.create_task(self.emit(bytes(960)))
        await blocked.wait()
        with self.assertRaises(bridge.BridgeError):
            await self.emit(bytes(480))
        self.assertEqual(self.flow.failure, "output_overflow")
        writer.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await writer
        close = asyncio.create_task(self.flow.close())
        await eventually(lambda: self.closed)
        self.source.aclose.assert_not_awaited()
        released.set()
        await close
        self.source.aclose.assert_awaited_once()
        self.assertGreater(self.source.clears, 0)

    async def test_setup_cancellation_repeated_close(self):
        self.release.clear()
        self.flow.receive(packet(b"PCM?"))
        await self.startup.wait()
        await asyncio.gather(self.flow.close(), self.flow.close())
        self.assertEqual(self.closed, 1)
        self.room.disconnect.assert_awaited_once()
        self.source.aclose.assert_awaited_once()
        self.room.local_participant.publish_data.assert_not_awaited()
        self.assertIsNone(self.flow.failure)

    async def test_private_log_and_invalid_output(self):
        await self.hello()
        self.log("provider_ping", packets=1)
        self.log("provider_metadata", payload="DO-NOT-STORE", ns=0)
        self.assertEqual(self.flow.failure, "provider_log")
        events = json.dumps(self.flow.events, allow_nan=False)
        self.assertNotIn("DO-NOT-STORE", events)
        self.assertNotIn("limited notes", events)
        self.assertTrue(all(e["ns"] > 0 for e in self.flow.events))

    async def test_continuous_silence_during_close_is_counted_but_never_sent(self):
        await self.hello()
        self.flow.begin_close()
        await self.emit(bytes(480))
        await self.emit(b"\x02\x00" * 32)
        self.assertEqual(self.flow.stats["silence_after_stop"], 272)
        self.assertIsNone(self.flow.failure)
        self.assertFalse(self.source.frames)
        with self.assertRaises(bridge.BridgeError):
            await self.emit(b"\x00\xf1" * 40)
        self.assertEqual(self.flow.failure, "audio_after_stop")
        self.assertEqual(self.flow.stats["signal_after_stop"], 40)
        self.assertFalse(self.source.frames)

    async def test_invalid_return(self):
        await self.hello()
        with self.assertRaises(bridge.BridgeError):
            await self.emit(b"x")
        self.assertEqual(self.flow.failure, "output_write")
        self.assertFalse(self.source.frames)


class Wrapper(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.notes = []
        self.seen = asyncio.Event()
        self.closed = asyncio.Event()
        self.mode = "normal"
        self.samples = np.zeros((1920, 2), dtype="<i2")
        self.samples[3, 1] = 5000
        self.scenario = {"notes": "lab notes", "turns": [{"text": "private", "end_ms": 100}]}

        async def enter(lab):
            lab.url = "test-stub"
            lab.bridge.room = FakeRoom()
            self.lab = lab
            return lab

        self.enterContext(patch.object(bridge._SingleLab, "__aenter__", enter))
        self.enterContext(patch.object(bridge._SingleLab, "token", return_value="opaque-test"))
        self.enterContext(patch.object(bridge, "browser_call", self.driver))
        self.enterContext(patch.object(bridge, "terminate", AsyncMock()))

    @asynccontextmanager
    async def provider(self, notes, emit, log):
        self.notes.append(notes)
        try:
            if self.mode == "open_stall":
                self.seen.set()
                await asyncio.Event().wait()
            if self.mode == "open_failure":
                raise ValueError("private-open-failure")

            async def send(frame):
                self.assertEqual(len(frame), 320)
                self.seen.set()
                if self.mode == "failure":
                    log("provider_error", code=5)
                if self.mode == "send_failure":
                    raise RuntimeError("private-send-failure")
                if self.mode == "send_stall":
                    await asyncio.Event().wait()

            yield send
        finally:
            self.closed.set()

    async def driver(self, lab, worker, setting, scenario, clips):
        self.assertEqual((worker, setting), ("livekit", "medium"))
        endpoint = await lab.start(worker, "live", notes=" lab notes ")
        self.assertEqual(await lab.stop("wrong-room"), [])
        with self.assertRaises(RuntimeError):
            await lab.start(worker, "live")
        state = lab.active
        try:
            state.receive(packet(b"PCM?"))
            await eventually(lambda: state.ready)
            for n in range(3):
                state.receive(packet(n))
            if self.mode == "normal":
                await eventually(lambda: state.stats["sent_packets"] == 3)
            else:
                await asyncio.Event().wait()
        except asyncio.CancelledError as exc:
            # A private capture survives even if cleanup and failure race.
            exc.incomplete_browser_call = dict(samples=self.samples, offsets=[17], inbound=[])
            raise
        events = await lab.stop(endpoint["room"])
        with self.assertRaises(RuntimeError):
            await lab.start(worker, "live")
        return self.samples, events, [17], dict(gaps=[[100, 480]], inbound=[[]])

    async def test_preserve_recorder_and_single_use(self):
        data, events, offsets, network = await bridge.run_browser(self.provider, self.scenario, [])
        self.assertIs(data, self.samples)
        self.assertEqual(data[3, 1], 5000)
        self.assertEqual(offsets, [17])
        self.assertEqual(network["gaps"], [[100, 480]])
        self.assertEqual(network["bridge"]["recorder_padding"], 480)
        self.assertEqual(network["bridge"]["packet_delta"], 0)
        self.assertEqual(self.notes, ["lab notes"])
        self.assertTrue(self.closed.is_set())
        self.assertNotIn("private", json.dumps(events))

    async def test_failure_keeps_partial_capture(self):
        for mode, stage in (("failure", "provider_error"), ("open_failure", "provider_open"),
                            ("send_failure", "provider_send")):
            with self.subTest(mode=mode):
                self.mode = mode
                self.closed.clear()
                with self.assertRaisesRegex(bridge.BridgeError, stage) as caught:
                    await bridge.run_browser(self.provider, self.scenario, [], call_limit=1)
                detail = caught.exception.incomplete_browser_call
                self.assertIs(detail["samples"], self.samples)
                self.assertEqual(detail["offsets"], [17])
                self.assertNotIn("private", json.dumps(detail["events"]))
                self.assertTrue(self.closed.is_set())

    async def test_call_timeout_and_external_cancellation(self):
        self.mode = "send_stall"
        with self.assertRaisesRegex(bridge.BridgeError, "call_limit") as caught:
            await bridge.run_browser(self.provider, self.scenario, [], call_limit=0.1)
        self.assertTrue(self.closed.is_set())
        self.assertIs(caught.exception.incomplete_browser_call["samples"], self.samples)
        self.seen.clear()
        self.closed.clear()
        self.mode = "open_stall"
        work = asyncio.create_task(bridge.run_browser(self.provider, self.scenario, []))
        await asyncio.wait_for(self.seen.wait(), 1)
        work.cancel()
        with self.assertRaises(asyncio.CancelledError) as cancelled:
            await work
        self.assertTrue(self.closed.is_set())
        self.assertIs(cancelled.exception.incomplete_browser_call["samples"], self.samples)


if __name__ == "__main__":
    unittest.main()
