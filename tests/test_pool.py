"""Bounded admission and routing on one media server without paid traffic."""

import asyncio
import os
from contextlib import AsyncExitStack
from unittest.mock import AsyncMock

import aiohttp
import pytest
from livekit import rtc

from control import rooms
from control.app import configure
from control.pool import CloudPool, NoCapacity
from control.site import Site


@pytest.fixture
def calls(tmp_path, monkeypatch):
    executable = rooms.LOCAL / "bin/livekit-server"
    if executable.exists() and not os.environ.get("LIVEKIT_SERVER"):
        monkeypatch.setenv("LIVEKIT_SERVER", str(executable))
    monkeypatch.setattr(rooms, "LOCAL", tmp_path)
    for name in rooms.KEYS:
        monkeypatch.setenv(name, "unused")
    monkeypatch.setattr(rooms, "check_voice_credit", AsyncMock(return_value=""))
    monkeypatch.setattr(rooms.Worker, "boot", AsyncMock())

    async def fake_start(worker, spec):
        worker.events = [dict(event="final", text=spec["notes"])]

    monkeypatch.setattr(rooms.Worker, "start", fake_start)
    return dict(worker="livekit", condition="live", eagerness="high")


def test_invalid_capacity():
    for n in [True, 0, -1, 1.1, None, "4"]:
        with pytest.raises(ValueError):
            CloudPool(n)


@pytest.mark.asyncio
async def test_parallel_start_reserves_capacity_before_await(calls, monkeypatch):
    monkeypatch.setattr(rooms.Lab, "__aenter__", AsyncMock())
    entered = asyncio.Event()
    finish = asyncio.Event()

    async def hold(worker, spec):
        entered.set()
        await finish.wait()
        raise TimeoutError("bad startup")

    monkeypatch.setattr(rooms.Worker, "start", hold)
    async with CloudPool(1) as pool, asyncio.timeout(3):
        pool.slots[0].url = "ws://127.0.0.1"
        task = asyncio.create_task(pool.start(**calls))
        await entered.wait()
        with pytest.raises(NoCapacity):
            await pool.start(**calls)
        finish.set()
        with pytest.raises(TimeoutError):
            await task
        assert pool.available == 1
        finish.clear()
        entered.clear()
        task = asyncio.create_task(pool.start(**calls))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert pool.available == 1


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("MEDIA_TEST") != "1", reason="requires livekit-server")
async def test_private_room_routing_capacity_reuse_and_expiry(calls):
    async with CloudPool(2) as pool, AsyncExitStack() as stack, asyncio.timeout(30):
        site = Site()
        configure(site, pool)
        await stack.enter_async_context(site)
        client = await stack.enter_async_context(aiohttp.ClientSession(headers={"Origin": site.url}))

        async def request(route, status=200, **payload):
            async with client.post(site.url + "/api/" + route, json=payload) as r:
                assert r.status == status
                if status == 200:
                    return await r.json()
                if status == 429:
                    assert int(r.headers["Retry-After"]) > 0
                return await r.text()

        a, b = await asyncio.gather(
            *(request("start", clip="mic", notes=s, **calls) for s in ("first", "second"))
        )
        assert a["url"] == b["url"] and a["room"] != b["room"]
        assert pool.available == 0
        await request("start", 429, clip="mic", **calls)
        await request("session", 410, room="unknown", action="stop")
        participants = []
        for endpoint, notes in [(a, "first"), (b, "second")]:
            caller = rtc.Room()
            stack.push_async_callback(caller.disconnect)
            await caller.connect(endpoint["url"], endpoint["token"])
            participants.append(caller)
            assert caller.name == endpoint["room"]
            reply = await request("session", room=endpoint["room"], action="poll")
            assert reply == [{"event": "final", "text": notes}]
        first = pool.for_room(a["room"])
        second = pool.for_room(b["room"])
        assert first.active is not second.active
        agent = rtc.Room()
        stack.push_async_callback(agent.disconnect)
        await agent.connect(first.url, first.token(a["room"], "test-agent"))
        while not participants[0].remote_participants:
            await asyncio.sleep(0.01)
        assert not participants[1].remote_participants
        assert (await request("session", room=a["room"], action="stop"))[0]["text"] == "first"
        c = await request("start", clip="mic", notes="third", **calls)
        assert c["room"] != a["room"]
        await request("session", 410, room=a["room"], action="stop")
        assert (await request("session", room=c["room"], action="poll"))[0]["text"] == "third"
        second.active_info["heartbeat"] -= rooms.HEARTBEAT_SECONDS + 1
        while not pool.available:
            await asyncio.sleep(0.02)
        assert "browser" in await request("session", 410, room=b["room"], action="poll")
        await request("session", room=c["room"], action="stop")
        assert pool.available == 2
    assert all(s.watchdog is None for s in pool.slots)
    assert pool.slots[0].server.returncode is not None


@pytest.mark.asyncio
async def test_assisted_local_speech_never_requires_or_shares_elevenlabs(calls, monkeypatch):
    monkeypatch.setattr(rooms.Lab, "__aenter__", AsyncMock())
    monkeypatch.delenv("ELEVENLABS_API_KEY")
    async with CloudPool(1, strategy="local-voice") as pool:
        lab = pool.slots[0]
        lab.url = "ws://127.0.0.1"
        for worker in lab.workers.values():
            assert set(worker.provider_keys) == {"OPENAI_API_KEY", "DEEPGRAM_API_KEY"}
        info = await pool.start(**calls)
        rooms.check_voice_credit.assert_not_awaited()
        await pool.stop(info["room"])
