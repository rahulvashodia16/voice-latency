"""Free transport sanity check. An actual participant sends a chirp back over WebRTC."""

import asyncio
import json

import numpy as np

from bench.browser import Browser
from bench.fixtures import FIXTURES
from bench.peer import Peer
from control.rooms import Lab


async def check():
    async with Lab() as lab, Browser() as browser:
        room = "test-loop"
        bot = {"url": lab.url, "token": lab.token(room, "test-bot")}
        caller = {"url": lab.url, "token": lab.token(room, "caller"), "room": room, "seconds": 20}
        fixture = json.loads((FIXTURES / "index.json").read_text())["dev-short-01"]
        send = asyncio.create_task(browser.capture(caller, "dev-short-01", fixture["end"]))
        heard = False
        async with Peer(bot) as peer:
            async with asyncio.timeout(7):
                async for packet in peer.stream:
                    if np.max(np.abs(np.frombuffer(packet.frame.data, "<i2"))) > 1200:
                        heard = True
                        break
            await asyncio.sleep(0.75)
            for offset in range(0, 8000, 320):
                samples = np.arange(offset, offset + 320)
                await peer.put(
                    (9000 * np.sin(samples * 2 * np.pi * 500 / 16000)).astype("<i2").tobytes()
                )
                await asyncio.sleep(0.02)
            for _ in range(8):
                await peer.put(bytes(640))
                await asyncio.sleep(0.02)
            meta, pcm = await send
        print("Sent", heard, "peak", np.max(abs(pcm), axis=0), "frames", meta["samples"])
        assert heard and np.max(abs(pcm[:, 1])) > 500, "silent return track"


if __name__ == "__main__":
    asyncio.run(check())
