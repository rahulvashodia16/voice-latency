"""Measure the incremental value of one delayed backup lane at the first phrase.

Both lanes are metered and their complete outcomes retained. This fixed test
has no speech input, endpoint, synthesis or caller timing claims.
"""

import argparse
import asyncio
import json
import random
import time
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp

from bench.turn_replay import replay
from control.budget import CloudMeter
from workers.answer import boundary, instructions
from workers.cloud import LEDGER
from workers.tiers import charge, request_body
from workers.voice_input import auth
from workers.voice_streams import Channel

URL = "wss://api.openai.com/v1/responses"


async def stream(chan, meter, question, profile, origin, token):
    row = dict(profile=profile)
    parts = [dict(role="system", content=instructions("")), dict(role="user", content=question)]
    body = request_body(profile, parts)
    text = ""

    def stamp():
        return round(1000 * (time.monotonic() - origin), 1)

    try:
        receipt = charge(meter, body, lambda **kw: row.update(kw))
        row["start"] = stamp()
        async with asyncio.timeout(7):
            async for e in chan.request(body, receipt=receipt):
                if e["type"] == "response.output_text.delta":
                    if not text:
                        row["ttft"] = stamp()
                        token.set()
                    text += e["delta"]
                    if boundary(text):
                        row.setdefault("opening", stamp())
                elif e["type"] == "response.completed" and text:
                    row.setdefault("opening", stamp())
                    row.update(complete=stamp(), answer=text)
                    return row
        raise RuntimeError("Incomplete generation")
    except (TimeoutError, RuntimeError) as e:
        if "spending limit" in str(e):
            raise
        row["error"] = type(e).__name__
        return row


async def run(args):
    inputs = [r["transcript"] for r in replay(["public23"]) if r["recording"].startswith("livekit")]
    random.Random(1081).shuffle(inputs)
    meter = CloudMeter(LEDGER)
    async with AsyncExitStack() as stack:
        stack.callback(meter.close)
        client = await stack.enter_async_context(aiohttp.ClientSession())
        sockets = [
            await stack.enter_async_context(Channel(client, "openai", URL, auth())) for _ in range(2)
        ]
        with args.out.open("x") as f:
            for i, prompt in enumerate(inputs[: args.count]):
                a, b = sockets[:: (-1 if i % 2 else 1)]
                start = time.monotonic()
                ready = asyncio.Event()
                base = asyncio.create_task(stream(a, meter, prompt, "luna-default", start, ready))
                backup = None
                try:
                    await asyncio.wait_for(ready.wait(), args.delay / 1000)
                except TimeoutError:
                    if not base.done() and not ready.is_set():
                        backup = asyncio.create_task(
                            stream(b, meter, prompt, args.profile, start, asyncio.Event())
                        )
                result = [await base]
                if backup:
                    result.append(await backup)
                row = dict(i=i + 1, prompt=prompt, delay=args.delay, results=result)
                print(
                    i + 1, [(r.get("tier"), r.get("ttft"), r.get("opening")) for r in result], flush=True
                )
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                if any(r.get("error") for r in result):
                    raise RuntimeError("Provider failure retained")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--paid", action="store_true", required=True)
    cli.add_argument("--profile", choices=["luna-default", "luna-fast"], default="luna-fast")
    cli.add_argument("--delay", type=int, default=260)
    cli.add_argument("--count", type=int, default=31)
    asyncio.run(run(cli.parse_args()))
