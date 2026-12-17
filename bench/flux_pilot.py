"""Compare official Deepgram endpoints on the same synthetic stream with a single clock."""

import asyncio
import json
import os
import secrets
import time
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from bench.fixtures import FIXTURES
from control.budget import Budget


async def trial(host, ms, clip="dev-simple-01"):
    meta = json.loads((FIXTURES / "index.json").read_text())[clip]
    audio, _ = sf.read(FIXTURES / (clip + ".wav"))
    signal = (np.clip(resample_poly(audio, 1, 3), -1, 1) * 32000).astype("<i2")
    payload = np.pad(signal, (0, 16000 * 10))
    cfg = dict(
        model="flux-general-en",
        encoding="linear16",
        sample_rate="16000",
        eot_threshold="0.7",
        eager_eot_threshold="0.4",
        eot_timeout_ms="5000",
    )
    auth = {"Authorization": "Token " + os.environ["DEEPGRAM_API_KEY"]}
    row = {"host": host, "frame_ms": ms, "clip": clip}
    try:
        async with asyncio.timeout(26), aiohttp.ClientSession() as c:
            begin = time.monotonic()
            async with c.ws_connect("wss://" + host + "/v2/listen", params=cfg, headers=auth) as ws:
                t = time.monotonic()
                row["connection_ms"] = round(1000 * (t - begin))

                async def publish():
                    for i in range(0, len(payload), ms * 16):
                        await asyncio.sleep(max(0, t + i / 16000 - time.monotonic()))
                        await ws.send_bytes(payload[i : i + ms * 16].tobytes())

                writer = asyncio.create_task(publish())
                try:
                    async with asyncio.timeout(11):
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            d = msg.json()
                            kind = d.get("event", d.get("type"))
                            row.setdefault(
                                kind, round((time.monotonic() - t - meta["end"] / 48000) * 1000)
                            )
                            if kind == "EndOfTurn":
                                row["text"] = d.get("transcript", "")
                                break
                finally:
                    writer.cancel()
                    await asyncio.gather(writer, return_exceptions=True)
                    await ws.send_json({"type": "CloseStream"})
    except (TimeoutError, aiohttp.ClientError) as exc:
        row["error"] = type(exc).__name__
        row["status"] = getattr(exc, "status", None)
    return row


async def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--paid", action="store_true", required=True)
    parser.parse_args()
    b = Budget(Path(".local/spending.sqlite"))
    out = Path("runs/flux-pilot")
    out.mkdir(exist_ok=True, parents=True)
    for i, frame in enumerate([20, 80, 40]):
        for host in ["api.in.deepgram.com", "api.deepgram.com"][:: (-1 if i == 1 else 1)]:
            b.reserve("flux-" + secrets.token_hex(8), "flux")
            row = await trial(host, frame)
            with (out / "samples.jsonl").open("a") as f:
                print(json.dumps(row), file=f)
            print(row, flush=True)
    b.close()


if __name__ == "__main__":
    asyncio.run(main())
