"""Primary independence, full audio handoff and cleanup of the local preview."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from workers import assisted

pytestmark = pytest.mark.asyncio


def fixture(monkeypatch):
    start, live = asyncio.Event(), asyncio.Event()
    ready = asyncio.Event()
    proc = SimpleNamespace(stdin=MagicMock(), stdout=asyncio.StreamReader(), returncode=None)
    proc.stdin.drain = AsyncMock()
    killed = []

    async def retire(p):
        if p:
            killed.append(p)
            p.returncode = 1

    monkeypatch.setattr(assisted, "terminate", retire)
    c = assisted.Assisted(None, MagicMock(), MagicMock())
    primary = AsyncMock()

    async def connect(*args):
        live.set()
        return primary

    async def boot():
        c.ears = proc
        start.set()
        await ready.wait()

    async def read(*args):
        await asyncio.Event().wait()

    c._prepare = boot
    c._socket = connect
    c._read = read
    return c, primary, proc, killed, start, live, ready


async def eventually(condition):
    async with asyncio.timeout(2):
        while not condition():
            await asyncio.sleep(0)


async def test_primary_live_before_local_and_handoff_is_contiguous(monkeypatch):
    c, primary, proc, killed, start, live, ready = fixture(monkeypatch)
    try:
        await asyncio.wait_for(c.start(), 1)
        assert live.is_set() and start.is_set() and not ready.is_set()
        first, second, third = (bytes([i]) * 320 for i in range(1, 4))
        await c.send(first)
        assert primary.send_bytes.await_args.args == (first,) and not proc.stdin.write.called
        # Delay the second send precisely across the handoff.
        gate = asyncio.Event()

        async def wait(data):
            await gate.wait()

        primary.send_bytes.side_effect = wait
        sending = asyncio.create_task(c.send(second))
        await eventually(lambda: primary.send_bytes.await_count == 2)
        ready.set()
        await eventually(lambda: c.preview_enabled)
        gate.set()
        await sending
        await c.send(third)
        await eventually(lambda: proc.stdin.write.call_count >= 3)
        got = b"".join(e.args[0] for e in proc.stdin.write.call_args_list)
        assert got == first + second + third
        assert c.count == len(got) and c._warming is None
        proc.stdout.feed_data((json.dumps(["partial", "Current text", len(got) // 2]) + "\n").encode())
        source, item = await asyncio.wait_for(c.receive(), 1)
        assert source == "local" and item["transcript"] == "Current text"
    finally:
        await c.close()
    assert killed == [proc] and all(t.done() for t in c.tasks)


@pytest.mark.parametrize("shutdown", ["close", "overflow", "failure", "cancel"])
async def test_early_close_or_overflow_never_leaks_preview(monkeypatch, shutdown):
    c, primary, proc, killed, start, live, ready = fixture(monkeypatch)
    try:
        if shutdown == "failure":

            async def fail(*args):
                await start.wait()
                raise OSError("unavailable")

            c._socket = fail
            with pytest.raises(OSError):
                await c.start()
        elif shutdown == "cancel":

            async def hang(*args):
                await asyncio.Event().wait()

            c._socket = hang
            t = asyncio.create_task(c.start())
            await start.wait()
            t.cancel()
            with pytest.raises(asyncio.CancelledError):
                await t
        else:
            await asyncio.wait_for(c.start(), 1)
            await c.send(bytes(c.warmup_limit))
            assert len(c._warming) == c.warmup_limit
            if shutdown == "overflow":
                await c.send(bytes(640))
                assert c._warming is None
                await c.send(bytes(640))
                assert primary.send_bytes.await_count == 3
                await eventually(lambda: bool(killed))
    finally:
        await c.close()
    assert not c.preview_enabled and c._warming is None
    assert killed == [proc]
    assert all(t.done() for t in c.tasks)
    assert sum(e.args[0] == "preview_unavailable" for e in c.trace.log.call_args_list) == 1


@pytest.mark.parametrize("problem", [OSError, RuntimeError, TimeoutError])
async def test_secondary_failure_does_not_break_primary(monkeypatch, problem):
    c, primary, proc, killed, start, live, ready = fixture(monkeypatch)

    async def fail():
        c.ears = proc
        raise problem("private setup")

    c._prepare = fail
    try:
        await c.start()
        await c.send(bytes(960))
        primary.send_bytes.assert_awaited_once()
        assert not c.preview_enabled and c._warming is None
    finally:
        await c.close()
    assert killed == [proc]


async def test_late_local_partial_after_handoff_is_never_released(monkeypatch):
    c, _, proc, _, _, _, ready = fixture(monkeypatch)
    try:
        await c.start()
        await c.send(bytes(64000))
        ready.set()
        await eventually(lambda: c.preview_enabled)
        for sample, text in [(320, "stale"), (31000, "new")]:
            proc.stdout.feed_data((json.dumps(["partial", text, sample]) + "\n").encode())
        _, item = await asyncio.wait_for(c.receive(), 1)
        assert item["transcript"] == "new"
        assert any(e.args[0] == "preview_dropped" for e in c.trace.log.call_args_list)
    finally:
        await c.close()
