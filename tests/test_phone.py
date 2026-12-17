import asyncio
import json
import os
from base64 import b64decode

import numpy as np
import pytest

from bench.fixtures import FIXTURES
from bench.peer import Peer
from bench.phone import Phone, decode, encode, schedule
from control.rooms import Lab


def test_wire_vectors():
    zero = bytes(320)
    wire = encode(zero, 8000)
    assert b64decode(wire) == bytes([255]) * 160
    assert decode(wire, 8000) == zero
    assert decode(encode(bytes(640), 16000), 16000) == bytes(640)
    with pytest.raises(ValueError):
        encode(bytes(40), 8000)
    with pytest.raises(ValueError):
        decode("not-a-frame", 8000)


def test_paired_phone_plan():
    rows = schedule({"livekit": "A", "pipecat": "B1"})
    assert len(rows) == 120 == len({r["trial_id"] for r in rows})
    pairs = {(r["pair_id"], r["worker"]) for r in rows}
    for key in pairs:
        assert {r["route"] for r in rows if (r["pair_id"], r["worker"]) == key} == {
            "pcm",
            "pcmu",
            "impaired",
        }


@pytest.mark.skipif(os.environ.get("MEDIA_TEST") != "1", reason="requires a LiveKit server binary")
@pytest.mark.asyncio
async def test_gateway_media_and_reconnect():
    async with Lab() as lab:
        for route in ("pcmu", "pcm"):
            room = "room-" + route
            bot = {"url": lab.url, "token": lab.token(room, "test-bot")}
            caller = {"url": lab.url, "token": lab.token(room, "caller")}
            clip = "dev-short-01"
            end = json.loads((FIXTURES / "index.json").read_text())[clip]["end"]
            job = asyncio.create_task(Phone(route).capture(caller, clip, end))
            async with Peer(bot) as peer:
                async with asyncio.timeout(7):
                    async for msg in peer.stream:
                        if np.max(abs(np.frombuffer(msg.frame.data, "<i2"))) > 1200:
                            break
                await asyncio.sleep(0.85)
                for i in range(30):
                    samples = np.arange(i * 320, i * 320 + 320)
                    await peer.put(
                        (8000 * np.sin(2 * np.pi * 530 * samples / 16000)).astype("<i2").tobytes()
                    )
                    await asyncio.sleep(0.02)
                meta, pcm = await job
                assert np.max(abs(pcm[:, 1])) > 800 and meta["network"]["down"] > 15
