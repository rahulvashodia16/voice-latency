"""Matched complete-sentence Flash measurement on the live multi-context protocol.

Both settings keep forced normalization, the same voice, one explicit flush
and close, and no other active speech. Reverse the order in a second block
with two fresh connections. The first audible PCM block is what the private
voice gate actually waits for. No microphone or caller timing is implied.
"""

import argparse
import asyncio
import json
import random
import time
from contextlib import AsyncExitStack, closing
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf

from bench.trial import durable, sha
from bench.voice_values import TESTS, Trace
from control.admission import RecordedMeter
from workers.cloud import LEDGER
from workers.voice_output import Flash
from workers.voice_streams import ProviderFault

PHRASES = [spoken for _, spoken in TESTS] + [
    "Take the stairs.",
    "Which one do you mean?",
    "The return date is missing.",
    "You can collect a printed copy only if you bring the original receipt.",
]


def plan(seed):
    rng = random.Random(seed)
    indexes = list(range(len(PHRASES)))
    rng.shuffle(indexes)
    lead = {k: i % 2 for i, k in enumerate(indexes)}
    order = []
    for block in (1, 2):
        rng.shuffle(indexes)
        for i in indexes:
            arms = ["manual", "automatic"]
            if (lead[i] + block) % 2:
                arms.reverse()
            for position, arm in enumerate(arms, 1):
                order.append(dict(block=block, index=i + 1, position=position, arm=arm, text=PHRASES[i]))
    return order


async def measure(talker, phrase, dest):
    body = bytearray()
    first = ready = None
    started = time.monotonic()
    async with asyncio.timeout(12):
        async for block in talker.chunks(phrase):
            if not block:
                continue
            now = time.monotonic()
            if len(block) % 2 or len(body) + len(block) > 24000 * 2 * 45:
                raise ProviderFault("invalid PCM")
            if first is None:
                first = now
            if ready is None and any(abs(i) > 140 for i in memoryview(block).cast("h")):
                ready = now
            body.extend(block)
    if ready is None:
        raise ProviderFault("silent result")
    end = time.monotonic()
    x = np.frombuffer(body, dtype="<i2")
    sf.write(dest, x, 24000, subtype="PCM_16")
    return dict(
        first_ms=round(1000 * (first - started), 3),
        ready_ms=round(1000 * (ready - started), 3),
        done_ms=round(1000 * (end - started), 3),
        duration_ms=round(len(x) / 24, 3),
        recording=dest.name,
        sha256=sha(dest),
    )


async def run(folder, seed, paid):
    offers = plan(seed)
    print(len(offers), "offers", sum(len(s["text"]) + 2 for s in offers), "reserved characters")
    if not paid:
        return
    folder.mkdir(exist_ok=False, parents=True)
    files = [
        Path(__file__),
        Path("bench/voice_values.py"),
        Path("workers/voice_output.py"),
        Path("workers/voice_streams.py"),
    ]
    data = dict(seed=seed, offers=offers, hashes={p.name: sha(p) for p in files})
    (folder / "plan.json").write_text(json.dumps(data, indent=2) + "\n")
    trace = Trace()
    with (folder / "offers.jsonl").open("x") as out, closing(RecordedMeter(LEDGER, trace)) as meter:
        for block in (1, 2):
            active = {}
            async with AsyncExitStack() as stack:
                client = await stack.enter_async_context(aiohttp.ClientSession())
                for row in (s for s in offers if s["block"] == block):
                    arm = row["arm"]
                    name = f"{block}-{row['index']:02d}-{arm}.flac"
                    durable(out, dict(**row, state="begin"))
                    try:
                        if arm not in active:
                            voice = Flash(client, trace, meter)
                            voice.channel.params["auto_mode"] = str(arm == "automatic").lower()
                            stack.push_async_callback(voice.close)
                            await voice.start()
                            active[arm] = voice
                        info = await measure(active[arm], row["text"], folder / name)
                    except Exception as exc:
                        durable(out, dict(**row, state="failed", error=type(exc).__name__))
                        raise
                    durable(
                        out,
                        dict(
                            **row,
                            state="recorded",
                            model=active[arm].model,
                            voice=active[arm].voice,
                            **info,
                        ),
                    )
                    print(name, info["ready_ms"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, default=181044)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(cli.parse_args())))
