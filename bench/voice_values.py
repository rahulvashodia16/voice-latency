"""Audit pronunciation on the actual Flash voice in an isolated synthesis test.

No call, no recognizer, and no caller timing result. The worker does not import
this module. Each phrase is a fictional diagnostic, never an answer template.
"""

import argparse
import asyncio
import json
import random
import time
from contextlib import AsyncExitStack
from pathlib import Path

import aiohttp
import numpy as np
import soundfile as sf

from bench.trial import durable, sha
from control.admission import RecordedMeter
from workers.cloud import LEDGER
from workers.voice_output import Flash
from workers.voice_streams import ProviderFault

TESTS = [
    ("The PIN is 0086.", "The PIN is zero zero eight six."),
    ("The balance is $14.05.", "The balance is fourteen dollars and five cents."),
    ("Please arrive at 9:08 a.m.", "Please arrive at nine oh eight in the morning."),
    ("The total is ₹1,450.", "The total is one thousand four hundred fifty rupees."),
    ("The temperature is -3.5 degrees.", "The temperature is minus three point five degrees."),
    ("The discount is 0.75%.", "The discount is zero point seven five percent."),
    ("The item weighs 2.05 kg.", "The item weighs two point zero five kilograms."),
    ("The appointment is 2027-02-03.", "The appointment is February third, twenty twenty-seven."),
]


class Trace:
    def log(self, name, **fields):
        if name == "reservations":
            print("Ledger", fields["micros"])


def plan(seed):
    rng = random.Random(seed)
    order = []
    for i, (written, spoken) in enumerate(TESTS, 1):
        group = [("default", written), ("on", written), ("spoken", spoken)]
        rng.shuffle(group)
        for arm, text in group:
            order.append(dict(index=i, arm=arm, text=text))
    return order


async def record(talker, phrase, out):
    blocks = []
    started = time.monotonic()
    first = None
    async with asyncio.timeout(12):
        async for pcm in talker.chunks(phrase):
            if pcm:
                if first is None:
                    first = time.monotonic()
                blocks.append(pcm)
    if first is None:
        raise ProviderFault("silent result")
    signal = np.frombuffer(b"".join(blocks), dtype="<i2")
    peak = np.flatnonzero(np.abs(signal.astype(np.int32)) > 140)
    if not peak.size:
        raise ProviderFault("silent result")
    sf.write(out, signal, 24000, subtype="PCM_16")
    return dict(
        ttfb_ms=round((first - started) * 1000, 3),
        leading_ms=round(peak[0] / 24, 3),
        duration_ms=round(len(signal) / 24, 3),
        recording=out.name,
        sha256=sha(out),
    )


async def run(folder, seed, paid):
    offers = plan(seed)
    if not paid:
        print(len(offers), "diagnostics. Use --paid for synthesis.")
        return
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "plan.json").write_text(json.dumps(offers, ensure_ascii=False, indent=2) + "\n")
    trace = Trace()
    active = {}
    refused = set()
    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(aiohttp.ClientSession())
        meter = RecordedMeter(LEDGER, trace)
        stack.callback(meter.close)
        with (folder / "offers.jsonl").open("x") as file:
            for offer in offers:
                arm = offer["arm"]
                key = "on" if arm == "on" else "default"
                name = f"{offer['index']:02d}-{arm}.flac"
                if key in refused:
                    durable(file, dict(**offer, state="unavailable"))
                    continue
                durable(file, dict(**offer, state="begin"))
                try:
                    if key not in active:
                        voice = Flash(client, trace, meter)
                        if key == "on":
                            voice.channel.params["apply_text_normalization"] = "on"
                        else:
                            voice.channel.params.pop("apply_text_normalization", None)
                        stack.push_async_callback(voice.close)
                        await voice.start()
                        active[key] = voice
                    info = await record(active[key], offer["text"], folder / name)
                except (ProviderFault, aiohttp.ClientError, TimeoutError, OSError) as exc:
                    durable(file, dict(**offer, state="failed", error=type(exc).__name__))
                    if key != "on" or "quota" in str(exc):
                        raise
                    refused.add(key)
                    continue
                durable(
                    file,
                    dict(
                        **offer,
                        state="recorded",
                        model=active[key].model,
                        voice=active[key].voice,
                        **info,
                    ),
                )
                print(name, info["ttfb_ms"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, default=20813)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(cli.parse_args())))
