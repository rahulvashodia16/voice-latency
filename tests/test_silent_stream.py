"""A single dead text stream must not end the call. All traffic is injected."""

import asyncio
from unittest.mock import MagicMock

import pytest
import pytest_asyncio

from control.budget import CloudMeter
from tests.test_voice_streams import Session
from workers.adaptive import Adaptive
from workers.voice_streams import Channel, ProviderFault

pytestmark = pytest.mark.asyncio
QUESTION = "Where should I enter?"


@pytest_asyncio.fixture
async def live(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("ELEVENLABS_API_KEY", "fake")
    meter = CloudMeter(tmp_path / "spend.sqlite")
    agent = Adaptive(Session(), MagicMock(), {"cloud_strategy": "assisted", "eagerness": "high"}, meter)
    # Shorten the transport inactivity check only. The selection, speech
    # permissions and maximum number of attempts are production behavior.
    monkeypatch.setattr(agent, "stall_delay", 0.1, raising=False)
    monkeypatch.setattr(agent.llm, "idle_limit", 0.06, raising=False)
    agent.speech.spare = lambda: True
    agent.render = MagicMock()
    await agent.llm.connect()
    try:
        yield agent
    finally:
        agent.clear()
        await asyncio.gather(*tuple(agent.tasks), return_exceptions=True)
        await agent.llm.close()
        meter.close()


def respond(s, text, *, complete=True):
    label = s.sent[-1]["stream_id"]
    s.put(dict(stream_id=label, type="response.output_text.delta", delta=text))
    if complete:
        s.put(dict(stream_id=label, type="response.completed", response={}))


async def socket_after(c, n):
    async with asyncio.timeout(1):
        while len(c.llm.session.sockets) < n:
            await asyncio.sleep(0.005)
        ws = c.llm.session.sockets[n - 1]
        await ws.sent_count(1)
    return ws


async def test_stalled_confirmed_request_reconnects_once_and_rejects_orphan(live):
    c = live
    c.propose(QUESTION, "primary", eager=True)
    old = await socket_after(c, 1)
    await asyncio.sleep(0.14)
    assert len(c.llm.session.sockets) == 1  # No speculative recovery.
    c.select(QUESTION)
    c.confirm()
    first = c.meter.total()["openai"]
    new = await socket_after(c, 2)
    assert old.closed and new.sent[0]["input"] == old.sent[0]["input"]
    assert len(old.sent) == len(new.sent) == 1 and c.recovered
    assert c.meter.total()["openai"] == first * 2
    respond(old, "Orphan.")
    respond(new, "Enter through the courtyard.")
    assert [str(x) async for x in c.reply(QUESTION)] == ["Enter through the courtyard. "]
    await asyncio.sleep(0.16)
    assert len(c.llm.session.sockets) == 2
    assert c.history == [dict(role="user", content=QUESTION)]


@pytest.mark.parametrize(
    "condition",
    [
        "new_audio",
        "new_generation",
        "partial",
        "not_permitted",
        "voice_busy",
        "recent",
        "delivered",
        "already_retried",
    ],
)
async def test_stall_timer_never_retries_outside_eligibility(live, condition):
    c = live
    c.select(QUESTION)
    if condition != "not_permitted":
        c.confirm()
    ws = await socket_after(c, 1)
    if condition == "new_audio":
        c.floor.resumed = True
    if condition == "new_generation":
        c.clear()
    if condition == "partial":
        respond(ws, "I", complete=False)
    if condition == "voice_busy":
        c.speech.spare = lambda: False
    if condition == "delivered":
        c.delivered = True
    if condition == "already_retried":
        c.recovered = True
    if condition == "recent":
        await asyncio.sleep(0.075)
        ws.put(dict(stream_id=ws.sent[0]["stream_id"], type="response.in_progress"))
    await asyncio.sleep(0.16)
    assert not ws.closed and len(c.llm.session.sockets) == 1 and len(ws.sent) == 1


async def test_stalled_retry_cannot_trigger_a_third_generation(live):
    c = live
    c.select(QUESTION)
    c.confirm()
    new = await socket_after(c, 2)
    await asyncio.sleep(0.16)
    assert not new.closed
    new.put(None)
    with pytest.raises(ProviderFault):
        await anext(c.reply(QUESTION))
    assert len(c.llm.session.sockets) == 2


async def test_idle_retirement_never_fails_another_live_consumer():
    async with Channel(Session(), "openai", "", {}) as ch:
        ch.idle_limit = 0
        jobs = [asyncio.create_task(anext(ch.request({}))) for _ in range(2)]
        await ch.ws.sent_count(2)
        try:
            assert not ch.retire_idle(jobs[0])
            assert not ch.retire_idle(asyncio.current_task())
            assert not ch.ws.closed
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)


async def test_frozen_close_does_not_block_the_fresh_socket(live):
    c = live
    c.select(QUESTION)
    c.confirm()
    old = await socket_after(c, 1)
    old_reader = c.llm.reader
    cancelled = asyncio.Event()

    async def wait_forever():
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    old.close = wait_forever
    fresh = await socket_after(c, 2)
    assert cancelled.is_set() and old_reader.done()
    respond(fresh, "Use the side door.")
    assert [str(x) async for x in c.reply(QUESTION)] == ["Use the side door. "]
    assert not c.llm.pending


async def test_stall_over_a_loopback_connection(live):
    from aiohttp import ClientSession, web
    from aiohttp.test_utils import TestServer

    requests = []
    closed = asyncio.Event()

    async def endpoint(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        item = await ws.receive_json()
        requests.append(item)
        if len(requests) == 1:
            # Connection accepted and body received but no data ever arrives.
            await ws.receive()
            closed.set()
        else:
            for payload in (
                dict(type="response.output_text.delta", delta="Use the main door."),
                dict(type="response.completed", response={}),
            ):
                await ws.send_json(dict(stream_id=item["stream_id"], **payload))
            await ws.receive()
        return ws

    app = web.Application()
    app.router.add_get("/responses", endpoint)
    c = live
    await c.llm.close()
    async with TestServer(app) as server, ClientSession() as session:
        url = server.make_url("/responses").with_scheme("ws")
        async with Channel(session, "openai", url, {}) as ch:
            c.llm = ch
            c.stall_delay = 0.25
            ch.idle_limit = 0.1
            c.select(QUESTION)
            c.confirm()
            async with asyncio.timeout(2):
                heard = [str(part) async for part in c.reply(QUESTION)]
                await closed.wait()
            assert heard == ["Use the main door. "]
            assert c.recovered and not ch.pending
            assert len(requests) == 2 and requests[0]["input"] == requests[1]["input"]
            assert requests[0]["stream_id"] != requests[1]["stream_id"]
        assert ch.reader.done()


async def test_new_audio_during_retry_backoff_withdraws_the_request(live, monkeypatch):
    c = live
    c.select(QUESTION)
    c.confirm()
    old = await socket_after(c, 1)
    monkeypatch.setattr("workers.adaptive.random.uniform", lambda *_: 0.05)
    old.put(None)
    async with asyncio.timeout(1):
        while not c.recovered:
            await asyncio.sleep(0)
        c.floor.resumed = True
        await c.selected.writer
    assert len(c.llm.session.sockets) == 1 and len(old.sent) == 1
    assert c.selected.error is not None


async def test_new_audio_during_handshake_cancels_before_reservation(live, monkeypatch):
    c = live
    c.select(QUESTION)
    c.confirm()
    old = await socket_after(c, 1)
    before = c.meter.total()["openai"]
    original = c.llm.session.ws_connect

    async def reconnect(*args, **kwargs):
        connection = await original(*args, **kwargs)
        c.floor.resumed = True
        return connection

    monkeypatch.setattr(c.llm.session, "ws_connect", reconnect)
    old.put(None)
    async with asyncio.timeout(1):
        await c.selected.writer
    assert len(c.llm.session.sockets) == 2
    assert not c.llm.ws.sent and not c.llm.pending
    assert c.meter.total()["openai"] == before
    assert isinstance(c.selected.error, ProviderFault)


@pytest.mark.parametrize("partial", [False, True])
async def test_old_deadline_does_not_cost_a_confirmed_answer_or_its_retry(live, partial):
    """Force the old timer while the next, confirmed writer owns another lane."""
    c = live
    c.propose(QUESTION, "primary", eager=True)
    ws = await socket_after(c, 1)
    first = ws.sent[0]["stream_id"]
    retired = c.llm.pending[first]
    jobs = tuple(c.tasks)
    c.clear()
    await asyncio.gather(*jobs, return_exceptions=True)
    assert retired.abandoned

    c.select(QUESTION)
    c.confirm()
    await ws.sent_count(2)
    active = next(label for label, lane in c.llm.pending.items() if lane.owner is c.selected.writer)
    assert active != first
    reserved = c.meter.total()
    if partial:
        ws.put(dict(type="response.output_text.delta", stream_id=active, delta="Use "))
        async with asyncio.timeout(1):
            while not c.selected.has_token:
                await asyncio.sleep(0)

    c.llm._expire(first, retired)
    assert active in c.llm.pending
    ws.put(dict(type="response.output_text.delta", stream_id=first, delta="Old."))
    ws.put(dict(type="response.failed", stream_id=first, error={"code": "server_error"}))
    words = "the east door." if partial else "Use the east door."
    ws.put(dict(type="response.output_text.delta", stream_id=active, delta=words))
    ws.put(dict(type="response.completed", stream_id=active, response={}))
    async with asyncio.timeout(1):
        assert [str(x) async for x in c.reply(QUESTION)] == ["Use the east door. "]
    assert not c.recovered and c.meter.total() == reserved
    assert not c.llm.pending and len(c.llm.session.sockets) == 1
