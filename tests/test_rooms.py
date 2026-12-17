"""Room grants and cleanup on a local LiveKit instance, without AI traffic."""

import asyncio
import os
from contextlib import AsyncExitStack

import pytest
from livekit import rtc

from control.rooms import Lab


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("MEDIA_TEST") != "1", reason="requires livekit-server")
async def test_room_grants_and_rejoin():
    async with Lab() as lab, AsyncExitStack() as stack, asyncio.timeout(35):

        async def join(room, identity):
            connection = rtc.Room()
            stack.push_async_callback(connection.disconnect)
            await connection.connect(lab.url, lab.token(room, identity))
            assert connection.name == room
            return connection

        caller = await join("a", "caller")
        outsider = await join("b", "other")
        left = asyncio.Event()
        caller.on("participant_disconnected", lambda participant: left.set())
        for _ in range(2):
            left.clear()
            agent = await join("a", "agent")
            while not caller.remote_participants:
                await asyncio.sleep(0.02)
            assert list(caller.remote_participants) == ["agent"]
            assert list(agent.remote_participants) == ["caller"]
            assert not outsider.remote_participants
            await agent.disconnect()
            await left.wait()
            assert not caller.remote_participants
