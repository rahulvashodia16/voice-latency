"""Late or crossed receipts must never settle another reservation."""

import asyncio

import pytest

from tests.test_voice_streams import Session, collect
from workers.voice_streams import Channel, ProviderFault

pytestmark = pytest.mark.asyncio


def notice(ws, stream_id, kind, uid=None, **kw):
    if uid is not None:
        kw["response"] = {"id": uid, "status": "completed" if kind == "completed" else "in_progress"}
    ws.put(dict(type=f"response.{kind}", stream_id=stream_id, **kw))


def settle_id(events):
    return [e["response"]["id"] for e in events]


@pytest.mark.parametrize("canceled", [True, False])
@pytest.mark.parametrize("wrong", ["another", ["malformed"], "", "collision"])
async def test_unrelated_terminal_cannot_steal_a_reservation_or_retire_another_lane(canceled, wrong):
    first, second = [], []
    async with Channel(Session(), "openai", "", {}) as channel:
        ws = channel.ws
        a = asyncio.create_task(collect(channel, first.append))
        await ws.sent_count(1)
        b = asyncio.create_task(collect(channel, second.append))
        await ws.sent_count(2)
        x, y = [m["stream_id"] for m in ws.sent]
        notice(ws, x, "created", "first")
        notice(ws, y, "created", "second")
        if canceled:
            a.cancel()
            with pytest.raises(asyncio.CancelledError):
                await a
        if wrong == "collision":
            notice(ws, x, "completed", "first", response_id="second")
        else:
            notice(ws, x, "completed", wrong)
        notice(ws, y, "completed", "second")
        assert settle_id(await b) == ["second", "second"]
        assert settle_id(second) == ["second"]
        if not canceled:
            with pytest.raises(ProviderFault, match="identity"):
                await a
        assert not first and x in channel.pending
        # Even a compact completion is now ambiguous. A matching real receipt can still reconcile.
        notice(ws, x, "completed")
        notice(ws, x, "completed", "first")
        async with asyncio.timeout(1):
            while channel.pending:
                await asyncio.sleep(0)
        assert settle_id(first) == ["first"]


@pytest.mark.parametrize("kind", ["created", "output_text.delta", "completed"])
async def test_old_reply_cannot_fulfil_a_recycled_stream(kind):
    async with Channel(Session(), "openai", "", {}) as channel:
        ws = channel.ws
        receipts = []
        for i in range(channel.capacity):
            job = asyncio.create_task(collect(channel, receipts.append))
            await ws.sent_count(i + 1)
            label = ws.sent[-1]["stream_id"]
            notice(ws, label, "completed", f"r{i}")
            await job
        n = len(receipts)
        assert n == channel.capacity
        next_turn = asyncio.create_task(collect(channel, receipts.append))
        await ws.sent_count(n + 1)
        label = ws.sent[-1]["stream_id"]
        assert label == ws.sent[0]["stream_id"]
        if kind == "output_text.delta":
            notice(ws, label, kind, response_id="r0", delta="obsolete")
        else:
            notice(ws, label, kind, "r0")
        notice(ws, label, "completed")
        with pytest.raises(ProviderFault, match="identity"):
            await next_turn
        assert len(receipts) == n


async def test_response_id_in_two_sibling_drafts_is_refused():
    a_receipts, b_receipts = [], []
    async with Channel(Session(), "openai", "", {}) as channel:
        ws = channel.ws
        a = asyncio.create_task(collect(channel, a_receipts.append))
        await ws.sent_count(1)
        b = asyncio.create_task(collect(channel, b_receipts.append))
        await ws.sent_count(2)
        x, y = [m["stream_id"] for m in ws.sent]
        notice(ws, x, "created", "kept")
        notice(ws, y, "completed", "kept")
        notice(ws, x, "completed", "kept")
        assert len(await a) == 2 and len(a_receipts) == 1
        with pytest.raises(ProviderFault, match="identity"):
            await b
        assert not b_receipts


async def test_response_ids_on_separate_connections_and_unidentified_streams():
    async with Channel(Session(), "openai", "", {}) as channel:
        receipts = []
        for i in range(2):
            await channel.connect()
            ws = channel.ws
            a = asyncio.create_task(collect(channel, receipts.append))
            await ws.sent_count(1)
            label = ws.sent[0]["stream_id"]
            notice(ws, label, "created", "test-identifier")
            notice(ws, label, "output_text.delta", delta="One.")
            notice(ws, label, "completed", "test-identifier")
            assert len(await a) == 3 and len(receipts) == i + 1
            await ws.close()
            await channel.reader
