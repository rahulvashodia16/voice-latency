"""Warm HTTP stream versus a warm multi-context Flash socket. One sentence at a time.

Protocol, rate, voice, settings, and text are fixed before spending. Reconnects
and initial warm-ups have a visible record. Neither endpoint receives caller data.
"""

import argparse
import asyncio
import json
import os
import time
from contextlib import AsyncExitStack, closing
from pathlib import Path

import aiohttp

from bench.flash_mode import measure, plan
from bench.trial import durable, sha
from bench.voice_values import Trace
from control.admission import RecordedMeter
from workers.cloud import LEDGER
from workers.voice_output import Flash
from workers.voice_streams import ProviderFault


def schedule(seed):
    rows = []
    for block in (1, 2):
        arms = ["http", "socket"]
        if block == 2:
            arms.reverse()
        rows.extend(
            dict(
                block=block,
                index=0,
                position=i,
                arm=arm,
                text="The next train leaves at noon.",
                warmup=True,
            )
            for i, arm in enumerate(arms, 1)
        )
        for s in plan(seed):
            if s["block"] == block:
                rows.append(
                    {**s, "arm": "http" if s["arm"] == "automatic" else "socket", "warmup": False}
                )
    return rows


class Stream:
    model, voice = Flash.model, Flash.voice

    def __init__(self, session, meter):
        self.session, self.meter = session, meter
        self.url = f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice}/stream"

    async def chunks(self, text):
        api_key = os.environ["ELEVENLABS_API_KEY"]
        permit = self.meter.admission.request("elevenlabs")
        certain = True
        try:
            self.meter.reserve("elevenlabs", (len(text) + 2) * 180, self.model)
            certain = False
            async with self.session.post(
                self.url,
                headers={"xi-api-key": api_key},
                json=dict(text=text + " ", model_id=self.model, apply_text_normalization="on"),
                params={"output_format": "pcm_24000"},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise ProviderFault("HTTP status " + str(response.status))
                if response.content_type not in {
                    "audio/pcm",
                    "audio/x-pcm",
                    "audio/raw",
                    "application/octet-stream",
                }:
                    raise ProviderFault("Unexpected audio format " + response.content_type)
                pending = b""
                async for block in response.content.iter_any():
                    data = pending + block
                    cut = len(data) // 2 * 2
                    pending = data[cut:]
                    if cut:
                        yield data[:cut]
                certain = True
                if pending:
                    raise ProviderFault("Truncated sample")
        finally:
            permit.finish(certain=certain)


def connections(stats):
    config = aiohttp.TraceConfig()

    async def connected(*args):
        stats["connected"] += 1

    async def reused(*args):
        stats["reused"] += 1

    config.on_connection_create_end.append(connected)
    config.on_connection_reuseconn.append(reused)
    return config


async def run(folder, seed, paid):
    offers = schedule(seed)
    units = sum(len(r["text"]) + 2 for r in offers)
    print(len(offers), "syntheses incl warm-up", units, "reserved units", units * 180, "micros")
    if not paid:
        return
    folder.mkdir(parents=True, exist_ok=False)
    files = [
        Path(__file__),
        Path("bench/flash_mode.py"),
        Path("bench/voice_values.py"),
        Path("workers/voice_output.py"),
        Path("workers/voice_streams.py"),
    ]
    data = dict(
        seed=seed,
        offers=offers,
        hashes={p.name: sha(p) for p in files},
        model=Flash.model,
        voice=Flash.voice,
        rate=24000,
        normalization="on",
    )
    (folder / "plan.json").write_text(json.dumps(data, indent=2) + "\n")
    trace = Trace()
    with (folder / "offers.jsonl").open("x") as out, closing(RecordedMeter(LEDGER, trace)) as meter:
        for block in (1, 2):
            stats = dict(connected=0, reused=0)
            async with AsyncExitStack() as stack:
                http = await stack.enter_async_context(
                    aiohttp.ClientSession(trace_configs=[connections(stats)])
                )
                socket = await stack.enter_async_context(aiohttp.ClientSession())
                voice = Flash(socket, trace, meter)
                voice.channel.admission = meter.admission
                stack.push_async_callback(voice.close)
                active = dict(http=Stream(http, meter), socket=voice)
                for row in (s for s in offers if s["block"] == block):
                    arm = row["arm"]
                    path = folder / f"{block}-{row['index']:02d}-{arm}.flac"
                    durable(out, dict(**row, state="begin"))
                    old = stats.copy()
                    before = voice.channel.ws
                    t = time.monotonic()
                    try:
                        info = await measure(active[arm], row["text"], path)
                    except Exception as exc:
                        reason = str(exc) if isinstance(exc, ProviderFault) else type(exc).__name__
                        durable(
                            out,
                            dict(
                                **row,
                                state="failed",
                                reason=reason,
                                elapsed_ms=round((time.monotonic() - t) * 1e3, 2),
                            ),
                        )
                        print(path.name, reason)
                        raise RuntimeError("Synthesis failed. Check the journal.") from None
                    if arm == "http":
                        reuse = (
                            stats["reused"] > old["reused"] and stats["connected"] == old["connected"]
                        )
                    else:
                        reuse = before is not None and before is voice.channel.ws
                    durable(out, dict(**row, state="recorded", reused=reuse, **info))
                    print(path.name, reuse, info["ready_ms"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, default=19045)
    cli.add_argument("--paid", action="store_true")
    asyncio.run(run(**vars(cli.parse_args())))
