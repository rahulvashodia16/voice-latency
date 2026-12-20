"""Manual speech commits belong to the microphone timeline even if recognizers finish out of order."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

from workers.voice_input import Transcription
from workers.voice_streams import ProviderFault

pytestmark = pytest.mark.asyncio


class Socket:
    def __init__(self):
        self.sent = []
        self.inbox = asyncio.Queue()

    async def send_json(self, msg):
        self.sent.append(msg)

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.inbox.get()
        return SimpleNamespace(json=lambda: event)

    def event(self, kind, key, **extra):
        self.inbox.put_nowait(dict(type=kind, item_id=key, **extra))


async def segment(c, at):
    floor = SimpleNamespace(total=at, quiet=0, voiced=40)
    await c.send(bytes(640), floor=floor, minimum=200)
    floor.total += 260
    floor.quiet = 260
    await c.send(bytes(640), floor=floor, minimum=200)


@pytest_asyncio.fixture()
async def stream():
    c = Transcription(None, MagicMock(), MagicMock())
    c.started = asyncio.get_running_loop().time()
    c.paid = 60
    c.ws = Socket()
    c.tasks.append(asyncio.create_task(c._read()))
    try:
        yield c
    finally:
        await c.close()


async def test_commits_in_order_completions_reversed(stream):
    c = stream
    await segment(c, 50)
    await segment(c, 350)
    c.ws.event("input_audio_buffer.committed", "a")
    c.ws.event("input_audio_buffer.committed", "b")
    c.ws.event("conversation.item.input_audio_transcription.delta", "b", delta="West")
    c.ws.event("conversation.item.input_audio_transcription.completed", "b", transcript="West.")
    c.ws.event("conversation.item.input_audio_transcription.completed", "a", transcript="East.")
    async with asyncio.timeout(1):
        events = []
        while len(events) < 4:
            _, e = await c.receive()
            if e["event"] != "Update":
                events.append((e["turn_index"], e["event"], e.get("transcript")))
            else:
                assert len(events) == 3 and e["turn_index"] == 2
    assert events == [
        (1, "StartOfTurn", None),
        (1, "EndOfTurn", "East."),
        (2, "StartOfTurn", None),
        (2, "EndOfTurn", "West."),
    ]


async def test_unfinished_commit_fails_without_advancing_to_later_text(stream):
    c = stream
    c.commit_timeout = 0.04
    await segment(c, 50)
    await segment(c, 350)
    assert (await c.receive())[1]["turn_index"] == 1
    async with asyncio.timeout(1):
        with pytest.raises(ProviderFault, match="timeout"):
            await c.receive()


async def test_streaming_uncommitted_delta_can_prepare_but_never_close(stream):
    c = stream
    await c.send(bytes(640), floor=SimpleNamespace(total=60, quiet=0, voiced=40), minimum=220)
    c.ws.event("conversation.item.input_audio_transcription.delta", "a", delta="This")
    async with asyncio.timeout(1):
        assert (await c.receive())[1]["event"] == "StartOfTurn"
        assert (await c.receive())[1] == dict(event="Update", transcript="This", turn_index=1)
    assert c.inbox.empty()
