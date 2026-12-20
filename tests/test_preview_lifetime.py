"""Offline edge cases for private recognition and SDK shutdown."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from workers.adaptive import Adaptive
from workers.assisted import Assisted
from workers.turn_policy import Floor


@pytest.mark.asyncio
@pytest.mark.parametrize(("event", "age_ms"), [("start", 160), ("partial", 450)])
async def test_private_recognition_checks_sample_age_when_consumed(event, age_ms):
    source = Assisted(None, MagicMock(), None)
    source.count = 32000
    sample = source.count // 2 - age_ms * 16
    source.emit(dict(event=event, sample=sample), "local")
    assert (await source.receive())[1]["sample"] == sample
    source.emit(dict(event=event, sample=sample), "local")
    source.count += 640  # A single microphone packet while the SDK was busy.
    source.emit(dict(event="Update", turn_index=2))
    assert (await source.receive())[0] == "primary"
    async with asyncio.timeout(1):
        asyncio.get_running_loop().call_soon(
            source.emit, dict(event="EndOfTurn", turn_index=2)
        )
        assert (await source.receive())[0] == "primary"
    source.trace.log.assert_called_once_with("preview_dropped", reason="lag", lag_ms=age_ms + 20)


def shutdown_worker():
    # Mirror the ordinary constructor's disabled optional controls. These
    # isolated shutdown tests do not open sockets or load speech models.
    worker = Adaptive.__new__(Adaptive)
    worker.controls = None
    worker.clarify_missed = False
    worker.trace = SimpleNamespace(ended=False)
    return worker


@pytest.mark.asyncio
async def test_sdk_shutdown_padding_does_not_advance_input_or_private_recognition():
    worker = shutdown_worker()
    worker.floor, worker.mic = Floor(), bytearray()
    worker.active, worker.selected, worker.playout = False, None, None
    worker.native_end, worker.threshold = True, 220
    worker.input = SimpleNamespace(send=AsyncMock())
    await worker.send(bytes(640))
    worker.trace.ended = True
    for _ in range(10):
        await worker.send(bytes(6400))
    assert worker.floor.total == 20
    assert not worker.mic
    worker.input.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_sdk_shutdown_does_not_restart_a_queued_turn():
    worker = shutdown_worker()
    worker.selected, worker.final = None, None
    worker.finished, worker.interjection = -1, None
    worker.playout, worker.active = None, False
    worker._start = MagicMock(return_value=True)

    async def receive():
        worker.trace.ended = True
        return "primary", dict(event="StartOfTurn", turn_index=3)

    worker.input = SimpleNamespace(receive=receive)
    assert await anext(worker.events(), None) is None
    worker._start.assert_not_called()


@pytest.mark.asyncio
async def test_shutdown_during_primary_write_suppresses_automatic_endpoint():
    worker = shutdown_worker()
    worker.floor, worker.mic = Floor(), bytearray()
    worker.floor.quiet = worker.floor.total = 500
    worker.active, worker.selected, worker.playout = True, None, None
    worker.native_end, worker.threshold, worker.forced = False, 220, False
    worker.words, worker.turn, worker.eager = 4, 3, True
    worker.decoded_ms = 500
    worker.current_text = "Which direction is north?"

    async def write(*args, **kwargs):
        worker.trace.ended = True

    worker.input = SimpleNamespace(send=write, force=AsyncMock(return_value=False))
    await worker.send(bytes(640))
    worker.input.force.assert_not_awaited()
