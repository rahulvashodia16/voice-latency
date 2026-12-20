"""Audio readiness has no authority over recognition or the microphone."""

import asyncio
from unittest.mock import MagicMock

import pytest

from workers.voice_input import Input

pytestmark = pytest.mark.asyncio


async def test_one_wakeup_without_using_a_primary_slot():
    rec = Input(None, MagicMock(), None)
    pending = asyncio.create_task(rec.receive())
    await asyncio.sleep(0)
    assert not pending.done()
    for _ in range(500):
        rec.reconsider()
    assert rec.inbox.empty() and not rec.failed
    assert await asyncio.wait_for(pending, 1) == ("recheck", None)
    waiting = asyncio.create_task(rec.receive())
    await asyncio.sleep(0)
    assert not waiting.done()
    rec.emit({"event": "StartOfTurn"})
    assert await waiting == ("primary", {"event": "StartOfTurn"})


async def test_primary_has_priority_even_if_audio_wakes_first():
    rec = Input(None, MagicMock(), None)
    waiting = asyncio.create_task(rec.receive())
    await asyncio.sleep(0)
    rec.reconsider()
    rec.emit({"event": "partial", "sample": 8000}, source="local")
    rec.emit({"event": "EndOfTurn"})
    assert await waiting == ("primary", {"event": "EndOfTurn"})
    assert await rec.receive() == ("recheck", None)
    assert not rec._hints

