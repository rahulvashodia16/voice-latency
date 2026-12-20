"""Collect raw output of the isolated question generator without any caller data."""

import argparse
import asyncio
import json
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp

from bench.reply_policy import Trace
from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.cloud import LEDGER
from workers.missed import _INSTRUCTION, repeat_question
from workers.tiers import DEFAULT, charge, request_body
from workers.voice_input import auth
from workers.voice_streams import Channel


async def run(folder, paid, n):
    body = request_body(
        DEFAULT,
        [
            dict(role="system", content=_INSTRUCTION),
            dict(role="user", content='{"audio":"unheard_tail"}'),
        ],
        40,
    )
    print(n, "text checks", flush=True)
    if not paid:
        return
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    plan = dict(
        count=n, body=body, checks={str(p): sha(p) for p in (Path("workers/missed.py"), Path(__file__))}
    )
    (folder / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    async with AsyncExitStack() as stack:
        meter = RecordedMeter(LEDGER, Trace())
        stack.callback(meter.close)
        client = await stack.enter_async_context(aiohttp.ClientSession())
        channel = Channel(client, "openai", "wss://api.openai.com/v1/responses", auth())
        channel.admission = meter.admission
        await stack.enter_async_context(channel)
        with (folder / "output.jsonl").open("x") as f:
            for i in range(n):
                durable(f, dict(index=i, state="started"))
                row = dict(index=i, state="collected")

                def bill(row=row):
                    return charge(meter, body, lambda **kw: row.update(kw))

                text = ""
                try:
                    async with asyncio.timeout(3):
                        async for event in channel.request(body, before_send=bill):
                            if event["type"] == "response.output_text.delta":
                                text += event["delta"]
                            elif event["type"] == "response.completed":
                                row["complete"] = event["response"].get("status") == "completed"
                except Exception as exc:
                    durable(f, dict(index=i, state="error", kind=type(exc).__name__))
                    raise
                ok = bool(row.get("complete") and len(text) <= 100 and repeat_question(text.strip()))
                durable(f, dict(row, text=text, accepted=ok))
                print(i, ok, text[:112], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--paid", action="store_true")
    p.add_argument("--n", type=int, choices=range(1, 33), default=12)
    asyncio.run(run(**vars(p.parse_args())))
