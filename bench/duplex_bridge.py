"""One raw LiveKit RTC call through the normal 48 kHz browser recorder."""

import asyncio
import math
import os
import re
import secrets
import shutil
import sys
import time
from contextlib import AsyncExitStack

import aiohttp
from livekit import rtc

from bench.device import browser_call
from control.ports import room_ports
from control.rooms import LOCAL, Lab, child_env, finish_cleanup, terminate
from workers.cloud import MicrophonePackets
from workers.playout import Destination

INPUT_FRAMES = 50  # Same 10 ms window as workers.livekit.local.packet_input.
SOURCE_MS = 40
CALLER = "caller"
LABEL = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,63}")


class BridgeError(RuntimeError):
    """The public error contains only a fixed stage and a private capture attachment."""


def _ms(ns):
    return round(ns / 1_000_000, 3)


class _Bridge:
    def __init__(self, factory):
        self.factory = factory
        self.notes = None
        self.events = []
        self.stats = dict(
            transport="livekit_rtc", dtx=False, source_ms=SOURCE_MS, source_hz=24000,
            input_hz=16000, packet_ms=10, input_capacity=INPUT_FRAMES,
            rejected_packets=0, input_errors=0, input_overflows=0, output_overflows=0,
            input_packets=0, sent_packets=0, peak_input_frames=0, peak_input_queue_ms=0,
            peak_input_gap_ms=0, peak_send_ms=0, output_samples=0, submitted_samples=0,
            early_return_samples=0, peak_source_queue_ms=0, peak_capture_ms=0,
            silence_after_stop=0, signal_after_stop=0,
        )
        self.frames = asyncio.Queue(maxsize=INPUT_FRAMES)
        self.decoder = MicrophonePackets(self, CALLER)
        self.room = self.source = self.sink = None
        self.provider = self.ack = self.closing = None
        self.failure = self.abort = None
        self.ready = self.writing = False
        self.last_input = None

    def log(self, event, **fields):
        self.events.append(dict(event=event, ns=time.monotonic_ns(), **fields))

    def provider_log(self, event, **fields):
        # Provider messages, credentials, session IDs, audio and transcripts stay out.
        if (not isinstance(event, str) or not LABEL.fullmatch(event)
                or any(k == "ns" or not LABEL.fullmatch(k)
                       or type(v) not in (bool, int, float) or not math.isfinite(v)
                       for k, v in fields.items())):
            self.fail("provider_log")
            return
        self.log(event, **fields)
        if event in {"provider_error", "error", "failure"}:
            self.fail("provider_error")

    def fail(self, stage, exc=None):
        self.log("bridge_failure", stage=stage, **({"kind": type(exc).__name__} if exc else {}))
        if self.failure is None:
            self.failure = stage
            if self.abort and not self.closing:
                self.abort()

    async def connect(self, url, token):
        self.room = rtc.Room()
        self.source = rtc.AudioSource(24000, 1, queue_size_ms=SOURCE_MS)
        self.sink = Destination(self.source, self.capture, rtc.AudioSource.clear_queue, self)
        self.room.on("data_received", self.receive)
        self.room.on("disconnected", self.disconnected)
        async with asyncio.timeout(10):
            await self.room.connect(url, token, rtc.RoomOptions(auto_subscribe=False))
            track = rtc.LocalAudioTrack.create_audio_track("voice", self.source)
            options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE, dtx=False)
            await self.room.local_participant.publish_track(track, options)
        self.log("rtc_source", rate=24000, depth_ms=SOURCE_MS, dtx=False)

    def disconnected(self, *_):
        if not self.closing:
            self.fail("rtc_disconnected")

    def receive(self, packet):
        if self.closing or self.failure or packet.topic != "pcm":
            return
        try:
            # LiveKit may deliver an initial hello before resolving the participant.
            if (not packet.participant or packet.participant.identity != CALLER
                    or self.notes is None):
                self.stats["rejected_packets"] += 1
                self.log("rejected_packet", hello=packet.data == b"PCM?")
                return
            if packet.kind != rtc.DataPacketKind.KIND_RELIABLE:
                raise ValueError("Unreliable input")
            if packet.data == b"PCM?":
                if self.provider is None:
                    self.log("pcm_hello")
                    self.provider = asyncio.create_task(self.serve())
                elif self.ready:
                    self.acknowledge()
                return
            if not self.ready or packet.data[:4] != b"PCM1":
                raise ValueError("Invalid microphone header or premature input")
            now = time.monotonic_ns()
            frames = self.decoder.decode(packet.data, CALLER)
            self.stats["input_packets"] = self.decoder.sequence
            if self.last_input is not None:
                self.peak("input_gap_ms", _ms(now - self.last_input))
            self.last_input = now
            frame, = frames
            if (frame.sample_rate, frame.num_channels, frame.samples_per_channel) != (16000, 1, 160):
                raise ValueError("Unexpected resampler output")
            self.frames.put_nowait((now, bytes(frame.data)))
            self.peak("input_frames", self.frames.qsize())
        except asyncio.QueueFull as exc:
            self.stats["input_overflows"] += 1
            self.fail("input_overflow", exc)
        except Exception as exc:
            self.stats["input_errors"] += 1
            self.fail("input_packet", exc)

    def peak(self, field, value):
        key = "peak_" + field
        self.stats[key] = max(self.stats[key], value)

    def acknowledge(self):
        # Coalesce repeated hellos while setup or the previous reply is in flight.
        if not self.ack or self.ack.done():
            self.ack = asyncio.create_task(self._reply())

    async def _reply(self):
        try:
            async with asyncio.timeout(1):
                await self.room.local_participant.publish_data(
                    b"PCM!", reliable=True, destination_identities=[CALLER]
                )
            self.log("pcm_ack")
        except Exception as exc:
            self.fail("pcm_ack", exc)

    async def serve(self):
        stage = "provider_open"
        try:
            async with AsyncExitStack() as stack:
                # The client retries PCM? for six seconds. No audio backlog during setup.
                async with asyncio.timeout(5):
                    send = await stack.enter_async_context(
                        self.factory(self.notes, self.emit, self.provider_log)
                    )
                if not callable(send):
                    raise TypeError("Expected an async sender")
                if self.failure or self.closing:
                    return
                self.ready = True
                self.log("provider_ready")
                self.acknowledge()
                try:
                    while not self.failure and not self.closing:
                        stage = "input_timeout"
                        async with asyncio.timeout(2):
                            arrived, pcm = await self.frames.get()
                        before = time.monotonic_ns()
                        self.peak("input_queue_ms", _ms(before - arrived))
                        stage = "provider_send"
                        try:
                            async with asyncio.timeout(1):
                                await send(pcm)
                        finally:
                            self.peak("send_ms", _ms(time.monotonic_ns() - before))
                        self.stats["sent_packets"] += 1
                except Exception as exc:
                    # Signal failure before the provider runs potentially slow teardown.
                    self.fail(stage, exc)
                    raise
                finally:
                    self.ready = False
        except asyncio.CancelledError:
            if not self.closing:
                self.fail("provider_cancelled")
            raise
        except Exception as exc:
            if not self.failure or self.closing:
                self.fail("provider_close" if self.closing else stage, exc)
        else:
            if not self.closing and not self.failure:
                self.fail("provider_ended")

    async def capture(self, source, part):
        queued = round(1000 * source.queued_duration, 3)
        self.peak("source_queue_ms", queued)
        start = time.monotonic_ns()
        try:
            await source.capture_frame(part)
        finally:
            self.peak("capture_ms", _ms(time.monotonic_ns() - start))
        self.stats["submitted_samples"] += part.samples_per_channel

    async def emit(self, pcm):
        # The reader owns backpressure. No unbounded Python queue, trimming or padding.
        if self.failure:
            raise BridgeError("output_closed")
        if self.closing:
            # The duplex transport continues to supply clocked room silence
            # during teardown. Never forward it to an already retired sink.
            if not isinstance(pcm, bytes) or len(pcm) % 2:
                self.fail("output_write")
                raise BridgeError("output_write")
            peak = max(map(abs, memoryview(pcm).cast("h")), default=0)
            if peak > 80:
                self.stats["signal_after_stop"] += len(pcm) // 2
                self.fail("audio_after_stop")
                raise BridgeError("audio_after_stop")
            self.stats["silence_after_stop"] += len(pcm) // 2
            return
        if self.writing:
            self.stats["output_overflows"] += 1
            self.fail("output_overflow")
            raise BridgeError("output_overflow")
        self.writing = True
        try:
            if not isinstance(pcm, bytes) or len(pcm) % 2:
                raise ValueError("Expected PCM16 bytes")
            count = len(pcm) // 2
            self.stats["output_samples"] += count
            if not count:
                return
            if self.last_input is None:
                peak = max(map(abs, memoryview(pcm).cast("h")))
                if peak > 400:
                    self.stats["early_return_samples"] += count
                    self.log("early_return", samples=count, peak=peak)
            start = time.monotonic_ns()
            # Destination bounds native writes to 10 ms and owns callbacks across cancellation.
            await self.sink.write(rtc.AudioFrame(pcm, 24000, 1, count))
            self.log("rtc_write", samples=count, elapsed_ms=_ms(time.monotonic_ns() - start))
        except asyncio.CancelledError:
            if not self.closing:
                self.fail("output_cancelled")
            raise
        except Exception as exc:
            self.fail("output_write", exc)
            raise BridgeError("output_write") from None
        finally:
            self.writing = False

    def begin_close(self):
        if self.closing is None:
            self.closing = asyncio.create_task(self._close())

    async def close(self):
        self.begin_close()
        await asyncio.shield(self.closing)

    async def _close(self):
        if self.room:
            self.room.off("data_received", self.receive)
            self.room.off("disconnected", self.disconnected)
        tasks = [t for t in (self.ack, self.provider) if t]
        for task in tasks:
            task.cancel()
        if tasks:
            # The voice connection waits up to 15 s for its final usage event.
            # Keep the output closed during this independent billing handshake.
            _, pending = await asyncio.wait(tasks, timeout=18)
            if pending:
                self.fail("provider_close_timeout")
                for task in pending:
                    task.cancel()
        if self.source:
            self.stats["queued_at_stop_ms"] = round(self.source.queued_duration * 1000, 3)
        for stage, resource, method in (
            ("sink_close", self.sink, "close"), ("rtc_disconnect", self.room, "disconnect"),
            ("source_close", self.source, "aclose"),
        ):
            if resource is not None:
                try:
                    async with asyncio.timeout(2):
                        await getattr(resource, method)()
                except Exception as exc:
                    self.fail(stage, exc)
        self.stats["unsent_packets"] = self.stats["input_packets"] - self.stats["sent_packets"]
        self.stats["unsubmitted_samples"] = (
            self.stats["output_samples"] - self.stats["submitted_samples"]
        )
        self.log("bridge_stopped", **self.stats)


class _SingleLab(Lab):
    """Reuse Lab.token and the ordinary app. No workers, usage files or Budget object."""

    # These flags select the private app's existing raw-microphone form.
    cloud = paid = pcm = True
    local = False
    cloud_strategy = "raw-rtc"
    preview_asr = None

    def __init__(self, bridge):
        self.bridge = bridge
        self.key = "bench" + secrets.token_hex(6)
        self.secret = secrets.token_urlsafe(36)
        self.session = "lab-" + secrets.token_hex(12)
        self.active = self.server = None
        self.active_info = {}
        self.consumed = False

    async def _spawn(self):
        # The production Lab constructor and server launcher write a permanent
        # ledger and server log. Keep only ephemeral loopback state here.
        exe = (os.getenv("LIVEKIT_SERVER") or shutil.which("livekit-server")
               or str(LOCAL / "bin/livekit-server"))
        port, tcp, udp = room_ports()
        self.url = f"ws://127.0.0.1:{port}"
        self.server = await asyncio.create_subprocess_exec(
            exe, "--bind", "127.0.0.1", "--node-ip", "127.0.0.1",
            "--rtc.enable_loopback_candidate", "--port", str(port),
            "--rtc.tcp_port", str(tcp), "--udp-port", str(udp),
            env={**child_env(), "LIVEKIT_KEYS": f"{self.key}: {self.secret}"},
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )

    async def __aenter__(self):
        try:
            await finish_cleanup(self._spawn())
            async with (asyncio.timeout(8),
                        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1)) as client):
                while self.server.returncode is None:
                    try:
                        async with client.get(self.url.replace("ws:", "http:") + "/",
                                              allow_redirects=False) as response:
                            if response.status == 200 and self.server.returncode is None:
                                break
                    except (aiohttp.ClientError, TimeoutError):
                        pass
                    await asyncio.sleep(0.1)
                else:
                    raise BridgeError("server_exit")
            await self.bridge.connect(self.url, self.token(self.session, "agent-duplex"))
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def start(self, worker, condition, history="", eagerness="medium", notes=""):
        if (worker != "livekit" or condition != "live" or history or eagerness != "medium"
                or len(notes) > 600 or "\x00" in notes):
            raise ValueError("Expected a live microphone call")
        if self.consumed or self.bridge.closing or self.bridge.failure:
            raise RuntimeError("Another session has already used this room")
        self.consumed = True
        self.active_info = dict(session_id=self.session)
        self.active = self.bridge
        self.bridge.notes = notes.strip()
        return dict(room=self.session, url=self.url, token=self.token(self.session, CALLER),
                    seconds=None, warning="")

    async def stop(self, room=None):
        if room is not None and (not self.active or room != self.session):
            return []
        self.consumed = True
        self.active = None
        await self.bridge.close()
        return self.bridge.events

    async def _retire_server(self):
        try:
            await self.stop()
        finally:
            await terminate(self.server)

    async def __aexit__(self, *exc):
        await finish_cleanup(self._retire_server())


async def run_browser(factory, scenario, clips, *, call_limit=90):
    """Return the original browser stereo PCM16, events, frame offsets and network stats."""
    if not math.isfinite(call_limit) or call_limit <= 0 or sys.byteorder != "little":
        raise ValueError("Expected a finite positive timeout and little-endian PCM")
    bridge = _Bridge(factory)
    result = None
    stage = "rtc_setup"
    deadline = asyncio.timeout(call_limit)
    try:
        async with deadline, _SingleLab(bridge) as lab:
            stage = "browser"
            call = asyncio.create_task(browser_call(lab, "livekit", "medium", scenario, clips))
            bridge.abort = call.cancel
            try:
                result = await asyncio.shield(call)
            except asyncio.CancelledError as cancelled:
                # Stop paid I/O immediately, in parallel with browser_call's bounded
                # attempt to retrieve evidence from the recorder on cancellation.
                bridge.abort = None
                bridge.begin_close()
                if not call.done():
                    call.cancel()
                    await asyncio.wait([call], timeout=10)
                if call.done():
                    try:
                        result = call.result()
                    except BaseException as inner:
                        cancelled.incomplete_browser_call = getattr(
                            inner, "incomplete_browser_call", None
                        )
                else:
                    call.cancel()
                    bridge.log("recorder_close_timeout")
                raise
            finally:
                bridge.abort = None
            stage = "shutdown"
        data, events, offsets, network = result
        if data.ndim != 2 or data.shape[1] != 2 or data.dtype != "<i2" or not len(data):
            bridge.fail("recorder_format")
        if not bridge.stats["sent_packets"]:
            bridge.fail("no_microphone")
        if bridge.failure:
            raise BridgeError(bridge.failure)
        # Worklet gaps can add explicitly marked silence to its recorder only.
        padded = sum(n for _, n in network["gaps"] if 0 < n <= 48000)
        expected = (len(data) - padded) // 480
        bridge.stats.update(recorder_frames=len(data), recorder_padding=padded,
                            packet_delta=expected - bridge.stats["input_packets"])
        bridge.log("recorder_check", frames=len(data), padding=padded,
                   packet_delta=bridge.stats["packet_delta"])
        network["bridge"] = bridge.stats
        return data, events, offsets, network
    except BaseException as exc:
        cancelled = isinstance(exc, asyncio.CancelledError) and asyncio.current_task().cancelling()
        if not bridge.failure:
            if deadline.expired():
                stage = "call_limit"
            bridge.fail("cancelled" if cancelled else stage, exc)
        detail = getattr(exc, "incomplete_browser_call", None)
        if detail is None and isinstance(exc, TimeoutError):
            detail = getattr(exc.__cause__, "incomplete_browser_call", None)
        if detail is None:
            detail = dict(offsets=[], inbound=[])
        if result is not None:
            samples, _, offsets, network = result
            detail.update(samples=samples, offsets=offsets, recorder=network)
        detail.update(events=bridge.events, bridge=bridge.stats)
        if cancelled or isinstance(exc, (KeyboardInterrupt, SystemExit)):
            exc.incomplete_browser_call = detail
            raise
        error = BridgeError(bridge.failure)
        error.incomplete_browser_call = detail
        raise error from None
