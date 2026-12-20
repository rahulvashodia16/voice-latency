"""Transport faults and cancellations with no provider credentials or traffic."""

import asyncio
from types import SimpleNamespace

import pytest

from workers.voice_streams import Channel, ProviderFault

pytestmark = pytest.mark.asyncio


class Socket:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.sent = []
        self.changed = asyncio.Event()
        self.closed = False
        self.fail_write = False

    async def send_json(self, message):
        if self.fail_write:
            raise ConnectionResetError()
        self.sent.append(message)
        self.changed.set()

    def __aiter__(self):
        return self

    async def __anext__(self):
        data = await self.inbox.get()
        if data is None:
            self.closed = True
            raise StopAsyncIteration
        return SimpleNamespace(json=lambda: data)

    def put(self, msg):
        self.inbox.put_nowait(msg)

    async def close(self):
        if not self.closed:
            self.closed = True
            self.put(None)

    async def sent_count(self, count):
        async with asyncio.timeout(1):
            while len(self.sent) < count:
                self.changed.clear()
                await self.changed.wait()


class Session:
    def __init__(self):
        self.sockets = []

    async def ws_connect(self, *_, **__):
        s = Socket()
        self.sockets.append(s)
        return s


async def collect(channel, receipt=None, body=None):
    return [part async for part in channel.request(body or {}, receipt=receipt)]


async def test_one_reader_demultiplexes_streams_and_finishes_cancelled_receipts():
    c = Channel(Session(), "openai", "", {})
    seen = []
    async with c:
        socket = c.ws
        a = asyncio.create_task(collect(c, seen.append))
        await socket.sent_count(1)
        ia = socket.sent[0]["stream_id"]
        a.cancel()
        with pytest.raises(asyncio.CancelledError):
            await a
        assert ia in c.pending
        b = asyncio.create_task(collect(c))
        await socket.sent_count(2)
        ib = socket.sent[1]["stream_id"]
        assert ib != ia
        socket.put(dict(type="response.output_text.delta", stream_id=ia, delta="unwanted"))
        socket.put(dict(type="response.output_text.delta", stream_id=ib, delta="wanted"))
        for label in (ia, ib):
            socket.put(dict(type="response.completed", stream_id=label))
        assert [item.get("delta") for item in await b] == ["wanted", None]
        assert seen == [dict(type="response.completed", stream_id=ia)]
        assert not c.pending
    assert socket.closed


async def test_disconnect_fails_all_inflight_and_reconnects():
    c = Channel(Session(), "openai", "", {})
    async with c:
        work = [asyncio.create_task(collect(c)) for _ in range(2)]
        await c.ws.sent_count(2)
        socket = c.ws
        socket.put(None)
        for task in work:
            with pytest.raises(ProviderFault) as exc:
                await task
            assert exc.value.retryable
        assert not c.pending
        await c.connect()
        assert c.ws is not socket
        c.ws.fail_write = True
        with pytest.raises(ProviderFault):
            await collect(c)
        assert not c.pending


async def test_context_cap_and_overflow_without_reader_deadlock():
    c = Channel(Session(), "elevenlabs", "", {}, queue_size=1)
    async with c:
        socket = c.ws
        jobs = [asyncio.create_task(collect(c, body=str(i))) for i in range(5)]
        await socket.sent_count(20)
        with pytest.raises(ProviderFault, match="capacity"):
            await collect(c, body="also")
        assert len(c.pending) == 5
        for msg in socket.sent[::4]:
            label = msg["context_id"]
            socket.put(dict(contextId=label, audio="aaaa"))
            socket.put(dict(contextId=label, audio="bbbb"))
            socket.put(dict(contextId=label, isFinal=True))
        async with asyncio.timeout(1):
            for task in jobs:
                with pytest.raises(ProviderFault, match="backpressure"):
                    await task
        assert not c.pending
        assert all(m.get("close_context") for m in socket.sent[3::4])


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("insufficient_quota", "quota"),
        ("rate_limit_exceeded", "rate limit"),
        ("invalid_api_key", "authentication"),
        ("invalid_request_error", "rejected"),
    ],
)
async def test_error_is_sanitized_and_non_retryable(code, kind):
    async with Channel(Session(), "openai", "", {}) as c:
        result = asyncio.create_task(collect(c))
        await c.ws.sent_count(1)
        label = c.ws.sent[0]["stream_id"]
        c.ws.put(dict(type="error", error=dict(code=code, message="private"), stream_id=label))
        with pytest.raises(ProviderFault, match=kind) as exc:
            await result
        assert not exc.value.retryable and "private" not in str(exc.value)
        assert not c.pending


async def test_orphan_without_terminal_event_expires_and_frees_lane():
    async with Channel(Session(), "openai", "", {}, expiry=0.05) as c:
        async with asyncio.timeout(1):
            with pytest.raises(ProviderFault):
                await collect(c)
            assert not c.pending
            await c.connect()
            assert len(c.session.sockets) == 2


async def test_terminal_is_not_exposed_before_usage_settlement():
    def fail(_):
        raise OSError("diagnostic with private fields")

    c = Channel(Session(), "openai", "", {})
    async with c:
        request = c.request({}, receipt=fail)
        first = asyncio.create_task(anext(request))
        await c.ws.sent_count(1)
        label = c.ws.sent[0]["stream_id"]
        c.ws.put(dict(type="response.completed", stream_id=label))
        with pytest.raises(ProviderFault, match="usage settlement failed"):
            await first
        assert not c.pending


@pytest.mark.parametrize("provider", ["openai", "elevenlabs"])
async def test_terminal_control_does_not_displace_a_full_valid_payload(provider):
    async with Channel(Session(), provider, "", {}, queue_size=1) as c:
        receipts = []
        body = "ok" if provider == "elevenlabs" else {}
        job = asyncio.create_task(collect(c, receipt=receipts.append, body=body))
        await c.ws.sent_count(1)
        if provider == "openai":
            label = c.ws.sent[0]["stream_id"]
            payload = dict(stream_id=label, type="response.output_text.delta", delta="ok")
            final = dict(stream_id=label, type="response.completed")
        else:
            label = c.ws.sent[0]["context_id"]
            payload = dict(contextId=label, audio="aaaa")
            final = dict(contextId=label, isFinal=True)
        c.ws.put(payload)
        c.ws.put(final)
        async with asyncio.timeout(1):
            assert await job == [payload, final]
        assert receipts == [final]
        assert not c.pending


async def test_terminal_error_after_valid_burst_retains_its_category():
    async with Channel(Session(), "openai", "", {}, queue_size=1) as c:
        job = asyncio.create_task(collect(c))
        await c.ws.sent_count(1)
        label = c.ws.sent[0]["stream_id"]
        c.ws.put(dict(stream_id=label, type="response.output_text.delta", delta="ok"))
        c.ws.put(dict(stream_id=label, type="error", error=dict(code="rate_limit_exceeded")))
        async with asyncio.timeout(1):
            with pytest.raises(ProviderFault, match="rate limit"):
                await job
        assert not c.pending
