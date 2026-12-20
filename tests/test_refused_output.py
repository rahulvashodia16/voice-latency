"""A single lost write must not be followed by the rest of the same answer."""

import asyncio

import pytest

from tests.test_output_receipt import ANSWER, Call, Frame, send

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("failure", ["exception", "negative", "disposed"])
@pytest.mark.parametrize("once", [1, 2, 3])
@pytest.mark.parametrize("parallel", [False, True])
async def test_no_continuation_after_native_refusal(failure, once, parallel):
    call = Call()
    pcm = b"".join(await call.packets())
    original = call.sink.capture
    opening = asyncio.Event()
    resume = asyncio.Event()
    writes = 0

    async def submit(source, frame):
        nonlocal writes
        writes += 1
        if writes == once:
            opening.set()
            await resume.wait()
            if failure == "negative":
                return False
            if failure == "exception":
                raise RuntimeError("InvalidState")
            source._ffi_handle.disposed = True
        return await original(source, frame)

    call.sink.capture = submit
    first = asyncio.create_task(call.sink.write(Frame(pcm[:1920])))
    await asyncio.wait_for(opening.wait(), 1)
    if parallel:
        other = asyncio.create_task(call.sink.write(Frame(pcm[1920:2880])))
        for _ in range(3):
            await asyncio.sleep(0)
        assert not other.done()
    resume.set()
    if failure == "exception":
        with pytest.raises(RuntimeError, match="InvalidState"):
            await first
    else:
        await first
    if parallel:
        await other
    else:
        await send(call.sink, pcm[1920:2880])
    call.source._ffi_handle.disposed = False
    await send(call.sink, pcm[2880:])
    call.stop()
    await call.settle()
    assert not call.answers()
    assert writes == once
    assert b"".join(call.source.sent) == pcm[:480 * (once - 1)]
    call.source.sent.clear()
    replacement = b"".join(await call.packets())
    await send(call.sink, replacement)
    call.stop()
    await call.settle()
    assert b"".join(call.source.sent) == replacement
    assert call.answers() == [ANSWER]


@pytest.mark.parametrize("failure", ["exception", "negative"])
async def test_refusal_on_retired_write_cannot_mute_new_owner(failure):
    call = Call()
    pcm = b"".join(await call.packets())
    original = call.sink.capture
    waiting = asyncio.Event()
    resume = asyncio.Event()

    async def submit(source, frame):
        if not waiting.is_set():
            waiting.set()
            await resume.wait()
            if failure == "exception":
                raise RuntimeError("InvalidState")
            return False
        return await original(source, frame)

    call.sink.capture = submit
    first = asyncio.create_task(call.sink.write(Frame(pcm)))
    await asyncio.wait_for(waiting.wait(), 1)
    call.playout.interrupt()
    fresh = b"".join(await call.packets())
    next_task = asyncio.create_task(send(call.sink, fresh))
    resume.set()
    if failure == "exception":
        with pytest.raises(RuntimeError, match="InvalidState"):
            await first
    else:
        await first
    await next_task
    call.stop()
    await call.settle()
    assert b"".join(call.source.sent) == fresh
    assert call.answers() == [ANSWER]


async def test_submission_count_excludes_sdk_padding():
    from unittest.mock import MagicMock

    from tests.test_output_receipt import pad

    call = Call()
    call.trace.log = MagicMock()
    raw = b"".join(await call.packets())
    assert len(pad(raw)) > len(raw)
    await send(call.sink, pad(raw))
    call.stop()
    await call.settle()
    assert call.answers() == [ANSWER]
    call.trace.log.assert_any_call("history_committed", phrases=2, native_samples=len(raw) // 2)

