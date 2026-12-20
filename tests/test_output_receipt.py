"""Only acknowledged answers may enter assisted conversation history."""

import asyncio
from array import array
from types import SimpleNamespace

import pytest

from workers.adaptive import Adaptive, Audio, Draft
from workers.playout import Playout

pytestmark = pytest.mark.asyncio
RATE = 24000
ASK = "What happens next?"
WORDS = ("Move ahead.", "Wait for the signal.")
ANSWER = " ".join(WORDS)


def sound(n, offset):
    return array("h", [(i * 29 + offset) % 31003 + 500 for i in range(n)]).tobytes()


class Frame:
    def __init__(self, data, rate=RATE, channels=1, count=None):
        self.data = memoryview(data).cast("h")
        self.sample_rate = rate
        self.num_channels = channels
        self.samples_per_channel = count or len(self.data) // channels


class Source:
    sample_rate = RATE
    num_channels = 1
    queued_duration = 0.0

    def __init__(self):
        self._ffi_handle = SimpleNamespace(disposed=False)
        self.waiting, self.release = asyncio.Event(), asyncio.Event()
        self.sent = []
        self.failure = None

    async def wait_for_playout(self):
        self.waiting.set()
        await self.release.wait()
        self.queued_duration = 0.0

    async def record(self, frame):
        if self.failure:
            raise self.failure
        if not self._ffi_handle.disposed:
            self.sent.append(bytes(frame.data))


class Call(Adaptive):
    def __init__(self):
        self.trace = SimpleNamespace(log=lambda *a, **kw: None, ended=False)
        self.epoch, self.history, self.tasks = 0, [], set()
        self.audio, self.drafts = {}, {}
        self.floor = SimpleNamespace(quiet=0, resumed=False, mark=lambda: None)
        self._gap_before = self._stall_timer = self.note_sounds = None
        self.join_previews = self.clarify_missed = False
        self.max_drafts, self.strategy = 8, "assisted"
        self.speech = SimpleNamespace(spare=lambda: False)
        self.source = Source()
        self.playout = Playout(Source.record, lambda s: None, self.trace)
        self.sink = self.playout.sink(self.source)
        self.clear()

    def turn(self):
        self.clear()
        self.permission = True
        self.selected = self.drafts[ASK] = Draft(ASK, ASK)
        self.confirm()
        for i, phrase in enumerate(WORDS):
            self.selected.phrases.put_nowait(phrase)
            buf = self.audio[phrase] = Audio()
            self._queue_audio(phrase, buf, bytes(666) + sound(733 + i, 101 + i))
            self._queue_audio(phrase, buf, sound(60, 901 + i))
            buf.chunks.put_nowait(None)
        self.selected.phrases.put_nowait(None)

    async def packets(self):
        self.turn()
        output = []
        async for piece in self.reply(ASK):
            output.append(b"".join([p async for p in self.speak(piece)]))
        assert self.final.complete and self.final.voiced == len(WORDS)
        # The source is measured after the worker's normal pre-roll trim.
        assert output[0] == bytes(384) + sound(733, 101) + sound(60, 901)
        return output

    def stop(self, *, interrupted=False):
        self.remember(ANSWER, interrupted, generation=self.generation)

    def answers(self):
        return [m["content"] for m in self.history if m["role"] == "assistant"]

    async def settle(self):
        async with asyncio.timeout(1):
            while self.tasks:
                await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
                await asyncio.sleep(0)


def pad(packet):
    return packet + bytes(-len(packet) % 960)


async def send(sink, packet, size=960):
    for i in range(0, len(packet), size):
        await sink.write(Frame(packet[i : i + size]))


@pytest.mark.parametrize("size", [480, 960, 2400])
@pytest.mark.parametrize("mode", ["exact", "tail", "marker", "two_stops"])
async def test_holds_and_sdk_padding_keep_clean_audio(size, mode):
    c = Call()
    parts = await c.packets()
    raw = b"".join(parts)
    packet = dict(
        exact=raw, tail=pad(raw), marker=raw + bytes(480), two_stops=b"".join(map(pad, parts))
    )[mode]
    c.playout.hold(pending=True)
    task = asyncio.create_task(send(c.sink, packet, size))
    for _ in range(3):
        await asyncio.sleep(0)
    assert not task.done() and not c.source.sent
    c.playout.resume()
    await task
    c.stop()
    c.stop()
    await c.settle()
    assert c.answers() == [ANSWER]
    assert b"".join(c.source.sent) == packet


@pytest.mark.parametrize(
    "mode",
    [
        "nothing",
        "middle",
        "tail",
        "replace",
        "reorder",
        "extra",
        "interior_zeros",
        "lost_second",
        "insert",
        "repeated",
        "clear",
        "closed",
        "disposed",
        "two_tracks",
        "interrupt",
        "failure",
        "write_timeout",
        "state_changed",
        "hidden_tail",
        "bad_format",
    ],
)
async def test_native_loss_cannot_commit_matching_text(mode):
    c = Call()
    a, b = await c.packets()
    raw = a + b
    if mode in {"failure", "write_timeout"}:
        await send(c.sink, raw[:960])
        c.source.failure = RuntimeError("InvalidState") if mode == "failure" else TimeoutError()
        with pytest.raises(type(c.source.failure)):
            await send(c.sink, raw[960:1920])
        c.source.failure = None
        if mode == "failure":
            await send(c.sink, raw[1920:])
    elif mode == "two_tracks":
        await send(c.sink, a)
        await send(c.playout.sink(Source()), b)
    elif mode == "bad_format":
        await c.sink.write(Frame(raw, 16000))
    else:
        if mode == "disposed":
            c.source._ffi_handle.disposed = True
        packet = {
            "nothing": b"",
            "middle": raw[:960] + raw[1920:],
            "tail": raw[:-12],
            "lost_second": a,
            "replace": raw[:1190] + b"\x12\x34" + raw[1192:],
            "reorder": b + a,
            "extra": raw + sound(4, 37),
            "insert": raw[:958] + bytes(180) + raw[958:],
            "interior_zeros": raw[:960] + bytes(960) + raw[1920:],
            "repeated": raw[:960] + raw,
            "hidden_tail": pad(raw[:-8]),
        }.get(mode, raw)
        await send(c.sink, packet)
        if mode == "interrupt":
            c.playout.interrupt()
        elif mode == "clear":
            c.sink.clear()
        elif mode == "closed":
            await c.sink.close()
        elif mode == "state_changed":
            c.source._ffi_handle.disposed = True
    c.stop()
    await c.settle()
    assert c.answers() == []
    if mode not in {"disposed", "state_changed", "closed", "write_timeout"}:
        # Reusing the exact same words later is safe with fresh native evidence.
        await send(c.sink, b"".join(await c.packets()))
        c.stop()
        await c.settle()
        assert c.answers() == [ANSWER]


@pytest.mark.parametrize("event", ["drained", "cut", "replacement", "failed", "closed"])
async def test_sdk_finished_while_pcm_still_queued(event):
    c = Call()
    await send(c.sink, b"".join(await c.packets()))
    c.source.queued_duration = 0.042
    if event == "failed":

        async def fail():
            c.source.waiting.set()
            raise RuntimeError("closed")

        c.source.wait_for_playout = fail
    c.stop()
    assert c.answers() == []
    async with asyncio.timeout(1):
        await c.source.waiting.wait()
    if event == "cut":
        c.playout.interrupt()
    elif event == "replacement":
        c.turn()
    elif event == "closed":
        await c.sink.close()
    c.source.release.set()
    await c.settle()
    assert c.answers() == ([ANSWER] if event == "drained" else [])


async def test_cancelled_write_does_not_grant_history_when_native_later_returns():
    c = Call()
    raw = b"".join(await c.packets())
    began, unblock = asyncio.Event(), asyncio.Event()

    async def last_callback(source, frame):
        await source.record(frame)
        began.set()
        await unblock.wait()

    await send(c.sink, raw[:-200])
    c.sink.capture = last_callback
    task = asyncio.create_task(c.sink.write(Frame(raw[-200:])))
    await began.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    unblock.set()
    await asyncio.gather(*tuple(c.sink.outstanding))
    c.stop()
    assert not c.answers()
    await send(c.sink, b"".join(await c.packets()))
    c.stop()
    assert c.answers() == [ANSWER]


@pytest.mark.parametrize("terminate", ["settled", "interrupt", "ended"])
async def test_drain_rechecks_interruption_before_committing_history(terminate):
    c = Call()
    await send(c.sink, b"".join(await c.packets()))
    c.source.queued_duration = 0.04
    c.stop()
    assert c.answers() == []
    async with asyncio.timeout(1):
        await c.source.waiting.wait()
    if terminate == "interrupt":
        c.stop(interrupted=True)
    elif terminate == "ended":
        c.trace.ended = True
    else:
        c.remember(ANSWER, True, generation="a stale answer")
        c.stop()
    c.source.release.set()
    await c.settle()
    assert c.answers() == ([ANSWER] if terminate == "settled" else [])


async def test_capture_timeout_quarantines_even_if_clear_raises():
    c = Call()
    raw = b"".join(await c.packets())
    c.source.failure = TimeoutError()

    def broken(source):
        raise OSError("closed")

    c.sink.flush = broken
    with pytest.raises(OSError):
        await send(c.sink, raw)
    c.stop()
    assert not c.answers() and not c.sink.running


@pytest.mark.parametrize("destination", ["deferred", "synchronous"])
async def test_stream_starts_before_destination_or_later_parts_exist(destination):
    c = Call()
    c.turn()
    sink = None
    source = c.source if destination == "deferred" else object()
    c.playout = Playout(lambda _, f: c.source.record(f), lambda s: None, c.trace)
    async for piece in c.reply(ASK):
        async for data in c.speak(piece):
            sink = sink or c.playout.sink(source)
            await send(sink, data, 176)
    c.stop()
    assert c.answers() == [ANSWER]


@pytest.mark.parametrize("mode", ["late_repair", "unused_capacity"])
async def test_receipt_compares_only_the_samples_given_to_native_writes(mode):
    c = Call()
    raw = b"".join(await c.packets())
    if mode == "late_repair":
        # A writer repairing the *parent* frame after its first copied quantum
        # reached capture cannot retroactively change the submitted bytes.
        mutable = bytearray(raw)
        mutable[410] ^= 1

        async def capture(source, frame):
            await source.record(frame)
            mutable[410] = raw[410]

        c.sink.capture = capture
        await c.sink.write(Frame(mutable))
        assert bytes(mutable) == raw != b"".join(c.source.sent)
    else:
        for i in range(0, len(raw), 480):
            packet = raw[i : i + 480]
            await c.sink.write(Frame(packet + sound(4, 93), count=len(packet) // 2))
    c.stop()
    assert c.answers() == ([] if mode == "late_repair" else [ANSWER])


async def test_reauthorization_while_held_skips_the_old_frame():
    c = Call()
    old = b"".join(await c.packets())
    c.playout.hold(pending=True)
    pending = asyncio.create_task(c.sink.write(Frame(old)))
    for _ in range(3):
        await asyncio.sleep(0)
    assert not pending.done() and not c.source.sent
    replacement = b"".join(await c.packets())
    c.playout.resume()
    await pending
    await send(c.sink, replacement)
    c.stop()
    assert b"".join(c.source.sent) == replacement
    assert c.answers() == [ANSWER]


async def test_disposed_track_cannot_authorize_a_recovery_prompt():
    c = Call()
    c.playout.interrupt()
    assert c.playout.missed_sink() is c.sink
    c.source._ffi_handle.disposed = True
    assert c.playout.missed_sink() is None
