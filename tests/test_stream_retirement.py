"""A failed reader cannot accept a new request during close."""

import asyncio

import pytest

from tests.test_voice_streams import Session, collect
from workers.voice_streams import Channel, ProviderFault

pytestmark = pytest.mark.asyncio


def freeze(socket):
    closing = asyncio.Event()

    async def stall():
        closing.set()
        await asyncio.Future()

    socket.close = stall
    return closing


@pytest.mark.parametrize("provider", ["openai", "elevenlabs"])
@pytest.mark.parametrize("socket_closed", [False, True])
async def test_failed_reader_detaches_before_waiting_for_close(provider, socket_closed):
    ch = Channel(Session(), provider, "", {})
    await ch.connect()
    old = ch.ws
    closing = freeze(old)
    first = asyncio.create_task(collect(ch, body="old" if provider == "elevenlabs" else {}))
    repair = None
    try:
        await old.sent_count(1)
        sent = old.sent.copy()
        old.closed = socket_closed
        old.put(dict(type="error", error=dict(code="server_error")))
        async with asyncio.timeout(1):
            await closing.wait()
            with pytest.raises(ProviderFault, match="unavailable"):
                await first
            repair = asyncio.create_task(collect(ch, body="current" if provider == "elevenlabs" else {}))
            while ch.ws is old:
                assert old.sent == sent
                await asyncio.sleep(0.01)
            await ch.ws.sent_count(1)
            if provider == "openai":
                ch.ws.put(dict(stream_id=ch.ws.sent[0]["stream_id"], type="response.completed"))
            else:
                ch.ws.put(dict(contextId=ch.ws.sent[0]["context_id"], isFinal=True))
            assert len(await repair) == 1
            assert old.sent == sent and not ch.pending
    finally:
        del old.close
        tasks = [task for task in (first, repair) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await ch.close()


@pytest.mark.parametrize("provider", ["openai", "elevenlabs"])
@pytest.mark.parametrize("write_failed", [False, True])
async def test_silent_peer_cannot_hold_the_channel_lock(provider, write_failed):
    ch = Channel(Session(), provider, "", {})
    await ch.connect()
    old = ch.ws
    freeze(old)
    await asyncio.sleep(0)
    try:
        async with asyncio.timeout(1):
            if write_failed:
                old.fail_write = True
                with pytest.raises(ProviderFault, match="send failed"):
                    await collect(ch, body="current" if provider == "elevenlabs" else {})
                await ch.connect()
                assert ch.ws is not old
            await ch.close()
            assert ch.reader.done() and not ch.pending and not ch.lock.locked()
    finally:
        del old.close
        await ch.close()


@pytest.mark.parametrize("provider", ["openai", "elevenlabs"])
async def test_stalled_write_cannot_keep_admission_lock_past_deadline(provider):
    ch = Channel(Session(), provider, "", {}, expiry=0.05)
    await ch.connect()
    old = ch.ws
    canceled = asyncio.Event()
    submitted = asyncio.Event()
    receipts = []

    async def stall(_):
        try:
            await asyncio.Future()
        finally:
            canceled.set()

    old.send_json = stall
    try:
        request = ch.request(
            "audio" if provider == "elevenlabs" else {}, receipt=receipts.append, submitted=submitted
        )
        async with asyncio.timeout(0.9):
            with pytest.raises(ProviderFault):
                await anext(request)
            assert canceled.is_set() and not submitted.is_set()
            assert not receipts and not ch.pending and not ch.lock.locked()
            await ch.connect()
            assert ch.ws is not old and old.closed
    finally:
        await ch.close()


@pytest.mark.parametrize("scope", ["context", "connection"])
@pytest.mark.parametrize("step", [1, 2, 3])
async def test_provider_refusal_stops_in_flight_speech_writes(scope, step):
    submitted = asyncio.Event()
    async with Channel(Session(), "elevenlabs", "", {}) as ch:
        ws = ch.ws
        send = ws.send_json

        async def refuse(message):
            await send(message)
            if len(ws.sent) == step:
                error = dict(type="error", error={"code": "quota"})
                if scope == "context":
                    error["contextId"] = message["context_id"]
                ws.put(error)
                async with asyncio.timeout(1):
                    while ch.pending:
                        await asyncio.sleep(0.01)

        ws.send_json = refuse
        with pytest.raises(ProviderFault, match="quota"):
            await anext(ch.request("private", submitted=submitted))
        assert len(ws.sent) == step and not submitted.is_set()
        await ch.connect()
        assert (ws is ch.ws) == (scope == "context")


async def test_success_during_flush_still_sends_close_context():
    submitted = asyncio.Event()
    async with Channel(Session(), "elevenlabs", "", {}) as ch:
        ws = ch.ws
        send = ws.send_json

        async def finish(message):
            await send(message)
            if message.get("flush"):
                ws.put(dict(contextId=message["context_id"], audio="AAAA", isFinal=True))
                async with asyncio.timeout(1):
                    while ch.pending:
                        await asyncio.sleep(0.01)

        ws.send_json = finish
        delivered = [item async for item in ch.request("private", submitted=submitted)]
        assert len(delivered) == 1 and submitted.is_set()
        assert len(ws.sent) == 4 and ws.sent[-1]["close_context"]
